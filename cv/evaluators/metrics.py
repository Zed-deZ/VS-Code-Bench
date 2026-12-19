import math

import cv2
import numpy as np
from scipy.ndimage import label
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_bipartite_matching
from scipy.spatial import cKDTree
from scipy.stats import rankdata
from skimage.metrics import structural_similarity

IMAGE_FAMILIES = {"denoising", "super_resolution"}
MASK_FAMILIES = {"segmentation", "video_segmentation"}
PROBABILITY_FAMILIES = {"edge_detection", "anomaly_detection"}
EDGE_THRESHOLDS = np.linspace(0.01, 0.99, 33)

def validate(pred, truth, family):
    shape = truth["y"].shape
    if family == "edge_detection":
        shape = shape[-2:]
    validate_array(pred, shape, family)
    return pred.astype(np.float64)

def validate_array(pred, shape, family):
    if family == "semantic_segmentation" and (pred.dtype.kind not in "ui" or pred.min() < 0 or pred.max() > 20):
        raise ValueError("VOC predictions must contain integer class IDs from 0 to 20")
    if pred.shape != shape:
        raise ValueError(f"Expected prediction shape {shape}, got {pred.shape}")
    if pred.dtype.kind not in "bifu" or not np.isfinite(pred).all():
        raise ValueError("Predictions must be real, numeric and finite")
    if family in IMAGE_FAMILIES and pred.dtype != np.uint8:
        raise ValueError("Restored images must be uint8")
    if family in MASK_FAMILIES and not np.isin(pred, (0, 1)).all():
        raise ValueError("Masks must contain only 0 and 1")
    if family in PROBABILITY_FAMILIES and (pred.min() < 0 or pred.max() > 1):
        raise ValueError("Confidence maps must lie in [0,1]")
    if family == "counting" and (pred < 0 or pred > 1e6):
        raise ValueError("Count outside supported range [0,1e6]")

def edge_counts(pred, truth):
    available = truth.get("valid", np.ones(pred.shape, bool))
    radius = max(1.0, 0.0075 * math.hypot(*pred.shape))
    targets = [np.argwhere(mask & available) for mask in truth["y"]]
    trees = [cKDTree(target) for target in targets]
    counts = []
    for threshold in EDGE_THRESHOLDS:
        points = np.argwhere((pred >= threshold) & available)
        matched = np.zeros(len(points), bool)
        hit_truth = 0
        if len(points):
            tree = cKDTree(points)
            for target, target_tree in zip(targets, trees):
                matches = tree.query_ball_tree(target_tree, radius)
                lengths = np.array([len(row) for row in matches])
                if lengths.sum():
                    ptr = np.r_[0, np.cumsum(lengths)]
                    cols = np.concatenate([row for row in matches if row]).astype(np.int32)
                    matrix = csr_matrix((np.ones(len(cols), np.uint8), cols, ptr),
                                        shape=(len(points), len(target)))
                    match = maximum_bipartite_matching(matrix, perm_type="column") >= 0
                    matched |= match
                    hit_truth += int(match.sum())
        counts.append([matched.sum(), len(points), hit_truth, sum(map(len, targets))])
    return np.array(counts, dtype=np.float64)

def f_curve(counts):
    tp, p, tr, r = counts.T
    precision = np.divide(tp, p, out=np.zeros_like(p), where=p != 0)
    recall = np.divide(tr, r, out=np.zeros_like(r), where=r != 0)
    return np.divide(2 * precision * recall, precision + recall, out=np.zeros_like(p),
                     where=(precision + recall) != 0)

def iou(pred, truth):
    intersection = np.count_nonzero(pred & truth)
    union = np.count_nonzero(pred | truth)
    return intersection / union if union else 1.0

def boundary(mask):
    result = np.zeros(mask.shape, bool)
    result[:, :-1] |= mask[:, :-1] != mask[:, 1:]
    result[:-1, :] |= mask[:-1, :] != mask[1:, :]
    result[:-1, :-1] |= mask[:-1, :-1] != mask[1:, 1:]
    return result.astype(np.uint8)

def boundary_f(pred, truth):
    first, second = boundary(pred), boundary(truth)
    first_count, second_count = first.sum(), second.sum()
    if not first_count or not second_count:
        return float(first_count == second_count)
    radius = math.ceil(0.008 * math.hypot(*pred.shape))
    xy = np.arange(-radius, radius + 1)
    disk = (xy[:, None] ** 2 + xy[None, :] ** 2 <= radius ** 2).astype(np.uint8)
    precision = (first & cv2.dilate(second, disk)).sum() / first_count
    recall = (second & cv2.dilate(first, disk)).sum() / second_count
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0

def anomaly_scores(pairs):
    positive = np.array([bool(t["y"].any()) for _, t in pairs])
    scores = np.array([p.max() for p, _ in pairs])
    n_pos, n_neg = positive.sum(), (~positive).sum()
    if not n_pos or not n_neg:
        raise ValueError("AUROC requires both normal and anomalous test cases")
    auroc = (rankdata(scores)[positive].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)

    weights, background, pixel_scores = [], [], []
    components = 0
    for pred, truth in pairs:
        regions, count = label(truth["y"], structure=np.ones((3, 3)))
        areas = np.bincount(regions.ravel())
        lookup = np.r_[0.0, 1.0 / areas[1:]]
        weights.append(lookup[regions].ravel())
        background.append((regions == 0).ravel())
        pixel_scores.append(pred.ravel())
        components += count
    scores = np.concatenate(pixel_scores)
    indices = np.argsort(-scores, kind="stable")
    groups = np.r_[np.flatnonzero(np.diff(scores[indices])), len(indices) - 1]
    bg = np.concatenate(background)[indices]
    if not bg.any() or not components:
        raise ValueError("AUPRO requires background pixels and connected defect regions")
    fpr = np.r_[0.0, np.cumsum(bg)[groups] / bg.sum()]
    pro = np.r_[0.0, np.cumsum(np.concatenate(weights)[indices])[groups] / components]
    cutoff = 0.30
    limit = np.searchsorted(fpr, cutoff, side="right")
    clipped_fpr = np.r_[fpr[:limit], cutoff]
    clipped_pro = np.r_[pro[:limit], np.interp(cutoff, fpr, pro)]
    return {"AUROC": float(auroc), "AUPRO": float(np.trapz(clipped_pro, clipped_fpr) / cutoff)}

def geometric_error(family, pred, truth):
    y = truth["y"]
    if family == "registration":
        corners = truth["corners"]
        projected = np.c_[corners, np.ones(len(corners))] @ pred.T
        if (np.abs(projected[:, 2]) < 1e-12).any() or np.linalg.matrix_rank(pred) < 3:
            raise ValueError("Degenerate homography")
        cartesian = projected[:, :2] / projected[:, 2:]
        return {"CornerError": float(np.linalg.norm(cartesian - truth["target_corners"], axis=1).mean())}
    valid = truth["valid"].astype(bool)
    if not valid.any():
        raise ValueError("Empty valid geometry mask")
    delta = pred[valid] - y[valid]
    if family == "stereo":
        err = np.abs(delta)
        return {"EPE": float(err.mean()), "BadPixel": float((err > 2).mean())}
    return {"EPE": float(np.linalg.norm(delta, axis=-1).mean())}

def per_case(family, pred, truth):
    if family in IMAGE_FAMILIES:
        y = truth["y"]
        border = int(truth.get("border", 0))
        pred = pred[border:-border, border:-border] if border else pred
        y = y[border:-border, border:-border] if border else y
        mse = np.square(pred - y).mean()
        ssim = structural_similarity(y, pred, data_range=255, channel_axis=-1 if y.ndim == 3 else None)
        return {"PSNR": 10 * math.log10(255**2 / max(mse, 255**2 * 1e-12)), "SSIM": float(ssim)}
    if family == "segmentation":
        valid = truth["valid"].astype(bool)
        y, pred = truth["y"][valid].astype(bool), pred[valid].astype(bool)
        return {"IoU": iou(pred, y), "mIoU": (iou(pred, y) + iou(~pred, ~y)) / 2}
    if family == "video_segmentation":
        available = truth["valid"].astype(bool)
        pred, y = pred[available].astype(bool), truth["y"][available].astype(bool)
        j = float(np.mean([iou(p, t) for p, t in zip(pred, y)]))
        f = float(np.mean([boundary_f(p, t) for p, t in zip(pred, y)]))
        return {"J": j, "F": f, "J&F": (j + f) / 2}
    return geometric_error(family, pred, truth)

def evaluate(family, pairs):
    if not pairs:
        raise ValueError("No scoring cases")
    checked = [(validate(pred, truth, family), truth) for pred, truth in pairs]
    if family == "edge_detection":
        curves = [edge_counts(pred, truth) for pred, truth in checked]
        return {"ODS": float(f_curve(np.sum(curves, axis=0)).max()),
                "OIS": float(np.mean([f_curve(curve).max() for curve in curves]))}
    if family == "anomaly_detection":
        return anomaly_scores(checked)
    if family == "counting":
        errors = np.array([float(p - t["y"]) for p, t in checked])
        return {"MAE": float(np.abs(errors).mean()), "RMSE": float(np.linalg.norm(errors) / np.sqrt(len(errors)))}
    scores = [per_case(family, p, t) for p, t in checked]
    return {metric: float(np.mean([row[metric] for row in scores])) for metric in scores[0]}
