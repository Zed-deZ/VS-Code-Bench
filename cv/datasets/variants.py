"""Deterministic operators shared by real dataset and test-fixture preparation."""
import cv2
import numpy as np

def u8(image):
    return np.clip(np.rint(image), 0, 255).astype(np.uint8)

def gray(image):
    return image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)

def resize(image, shape, interpolation=cv2.INTER_AREA):
    return cv2.resize(image, (int(shape[1]), int(shape[0])), interpolation=interpolation)

def jpeg(image, quality):
    encoded = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
    ok, buf = cv2.imencode(".jpg", encoded, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("JPEG encode failed")
    decoded = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED)
    return decoded if image.ndim == 2 else cv2.cvtColor(decoded, cv2.COLOR_BGR2RGB)

def impulse(image, rng, probability):
    noise = rng.random(image.shape[:2])
    result = image.copy()
    result[noise < probability / 2] = 0
    result[noise > 1 - probability / 2] = 255
    return result

def occlusion(image):
    h, w = image.shape[:2]
    observed = np.ones((h, w), bool)
    observed[h//4:3*h//4, 2*w//5:3*w//5] = False
    result = image.copy()
    result[~observed] = 0
    return result, observed

def shift(image, dx=0, dy=0):
    h, w = image.shape[:2]
    return cv2.warpAffine(image, np.float32([[1, 0, dx], [0, 1, dy]]), (w,h),
                          borderMode=cv2.BORDER_REFLECT_101)

def denoising(variant, sample, rng):
    y = gray(sample["image"])
    h, w = y.shape
    normal = rng.normal(0, 1, y.shape)
    extras = {}
    if variant == "gaussian":
        x = y + 25 * normal
    elif variant == "impulse":
        x = impulse(y, rng, 0.12)
    elif variant == "photon":
        extras["peak"] = np.array(20)
        x = rng.poisson(y / 255 * 20) * (255 / 20)
    elif variant == "speckle":
        x = y * (1 + 0.26 * normal)
    elif variant == "correlated":
        correlated = cv2.GaussianBlur(normal, (0, 0), 1.1)
        x = y + 22 * correlated / max(correlated.std(), 1e-6)
    elif variant == "heteroscedastic":
        extras["sigma"] = np.broadcast_to(np.linspace(8, 42, w, dtype=np.float32), (h,w)).copy()
        x = y + extras["sigma"] * normal
    elif variant == "banding":
        x = y + 21 * rng.normal(size=(h,1)) + 5 * normal
    elif variant == "burst":
        frames = u8(y + rng.normal(0, 28, (4, h, w)))
        return {"frames": frames}, {"y": y}
    elif variant == "dead-pixels":
        extras["valid"] = rng.random((h,w)) > 0.16
        x = np.where(extras["valid"], y + 10*normal, 0)
    else:
        x = jpeg(u8(y + normal * 15), 27)
    return {"image": u8(x), **extras}, {"y": y}

def super_resolution(variant, sample, rng):
    image = sample["image"]
    sy, sx = {"decimation": (3,3), "anisotropic": (2,3), "compressed": (3,3),
              "pixel-binning": (4,4)}.get(variant, (2,2))
    h, w = image.shape[:2]
    y = image[:h-h%sy, :w-w%sx]
    shape = (y.shape[0]//sy, y.shape[1]//sx)
    x = {"size": np.array(y.shape[:2])}
    truth = {"y": y, "border": np.array(max(sx, sy))}
    if variant == "shifted-burst":
        phases = [(0,0),(1,0),(0,1),(1,1)]
        x.update(phases=np.array(phases), frames=np.stack([y[dy::2, dx::2] for dy, dx in phases]))
        # Sensor noise keeps this from being an exact interleaving puzzle.
        frames = x["frames"]
        x["frames"] = u8(frames + rng.normal(0, 8, frames.shape))
        return x, truth
    if variant == "chroma":
        ycc = cv2.cvtColor(y, cv2.COLOR_RGB2YCrCb)
        x.update(image=ycc[..., 0], chroma=resize(ycc[..., 1:], shape))
        return x, truth
    if variant == "decimation":
        low = y[::sy, ::sx]
    elif variant == "motion":
        kernel = np.ones((1, 7), np.float32) / 7
        low = cv2.filter2D(y, -1, kernel)[::sy, ::sx]
        x["kernel"] = kernel
    else:
        interpolation = cv2.INTER_AREA if variant == "pixel-binning" else cv2.INTER_CUBIC
        low = resize(y, shape, interpolation)
    if variant == "missing":
        x["valid"] = rng.random(shape) > 0.14
        low[~x["valid"]] = 0
    if variant == "compressed":
        low = jpeg(low, 23)
    if variant == "low-light":
        x["peak"] = np.array(40)
        low = u8(rng.poisson(low / 255 * 40) * (255 / 40))
    return {**x, "image": low}, truth

def edge_detection(variant, sample, rng):
    image, y = sample["image"], sample["y"]
    x, truth = {}, {"y": y}
    if variant == "blur":
        image = cv2.GaussianBlur(image, (0, 0), 2.0)
    elif variant == "dark":
        image = u8((image / 255.0) ** 2.5 * 90)
    elif variant == "luminance":
        image = gray(image)
    elif variant == "jpeg":
        image = jpeg(image, 19)
    elif variant == "downsampled":
        x["size"] = np.array(image.shape[:2])
        image = resize(image, (image.shape[0]//3, image.shape[1]//3))
    elif variant == "impulse":
        image = impulse(image, rng, 0.08)
    elif variant == "cast":
        image = u8(image * np.array([0.45, 1.55, 0.65]))
    elif variant == "occluded":
        image, available = occlusion(image)
        truth["valid"] = cv2.erode(available.astype(np.uint8), np.ones((7,7),np.uint8)).astype(bool)
        x["valid"] = available
    elif variant == "exposures":
        return {"frames": np.stack([u8(image*0.55), u8(image*1.8)])}, truth
    return {**x, "image": image}, truth

def stereo(variant, sample, rng):
    left, right, y, valid, ndisp = [sample[key] for key in ("left","right","y","valid","ndisp")]
    valid = valid & np.isfinite(y)
    x = {}
    if variant == "radiometry":
        right = u8((right / 255.0) ** 1.8 * 255)
    elif variant == "vertical-offset":
        x["shift_y"] = np.array(4)
        right = shift(right, dy=4)
        valid[-4:] = False
    elif variant == "occlusion":
        right, x["valid"] = occlusion(right)
        row, col = np.indices(y.shape)
        match = np.clip(np.rint(col - np.where(valid, y, 0)).astype(int), 0, y.shape[1]-1)
        valid &= x["valid"][row, match]
    elif variant == "motion-blur":
        right = cv2.filter2D(right, -1, np.ones((1, 9), np.float32)/9)
    elif variant == "grayscale":
        left, right = gray(left), gray(right)
    elif variant == "half-grid":
        h, w = y.shape
        shape = (h//2, w//2)
        left, right = resize(left, shape), resize(right, shape)
        y = resize(np.where(valid, y, 0), shape, cv2.INTER_NEAREST) * (shape[1] / w)
        valid = resize(valid.astype(np.uint8), shape, cv2.INTER_NEAREST).astype(bool)
        ndisp = max(16, int(ndisp * shape[1] / w))
    elif variant == "read-noise":
        left = u8(left + rng.normal(0, 14, left.shape))
        right = u8(right + rng.normal(0, 14, right.shape))
    elif variant == "low-overlap":
        h, w = y.shape
        crop = np.s_[h//6:5*h//6, w//5:4*w//5]
        left, right, y, valid = [v[crop] for v in (left, right, y, valid)]
        valid &= np.indices(y.shape)[1] >= np.where(valid, y, 0)
        ndisp = min(ndisp, w//3)
    elif variant == "mirrored-right":
        right = right[:, ::-1].copy()
    return {**x, "left": left, "right": right, "ndisp": np.array(ndisp)}, {"y": y, "valid": valid}

def optical_flow(variant, sample, rng):
    first, second = sample["clean"] if variant == "clean" else sample["final"]
    y, valid = sample["y"].copy(), sample["valid"].copy()
    x = {}
    if variant == "monochrome":
        first, second = gray(first), gray(second)
    elif variant == "relighting":
        second = u8((second / 255.0) ** 1.8 * 180)
    elif variant == "half-scale":
        h,w = y.shape[:2]
        shape = (h//2, w//2)
        first, second = resize(first, shape), resize(second, shape)
        y = resize(y, shape, cv2.INTER_NEAREST) * np.float32([shape[1]/w,shape[0]/h])
        valid = resize(valid.astype(np.uint8), shape, cv2.INTER_NEAREST).astype(bool)
    elif variant == "flipped":
        first, second, valid, y = [v[:, ::-1].copy() for v in (first, second, valid, y)]
        y[...,0] *= -1
    elif variant == "quarter-turn":
        first, second, valid, y = [np.rot90(v).copy() for v in (first,second,valid,y)]
        y = np.stack([y[...,1], -y[...,0]], axis=-1)
    elif variant == "camera-offset":
        offset = 8
        second = shift(second, dy=offset)
        y[...,1] += offset
        row = np.indices(valid.shape)[0] + y[...,1]
        valid &= (row >= offset) & (row < second.shape[0])
        x["offset_y"] = np.array(offset)
    elif variant == "occlusion":
        second, x["valid"] = occlusion(second)
        row, col = np.indices(valid.shape)
        yy = np.clip(np.rint(row+y[...,1]).astype(int), 0, valid.shape[0]-1)
        xx = np.clip(np.rint(col+y[...,0]).astype(int), 0, valid.shape[1]-1)
        valid &= x["valid"][yy,xx] & ~sample["occluded"]
    elif variant == "rolling-exposure":
        gain = np.linspace(0.47,1.26,first.shape[0])[:,None,None]
        first, second = u8(first*gain), u8(second*gain[::-1])
    return {**x, "first": first, "second": second}, {"y": y, "valid": valid}

def rotate_map(width):
    return np.array([[0,1,0],[-1,0,width-1],[0,0,1]], float)

def registration(variant, sample, rng):
    source, bridge, target, matrix = [sample[k] for k in ("source","bridge","target","h")]
    transform_source, transform_target = np.eye(3), np.eye(3)
    h, w = target.shape[:2]
    x = {}
    if variant == "rotated":
        target, transform_target = np.rot90(target).copy(), rotate_map(w)
    elif variant == "cropped":
        dx,dy = w//7, h//7
        target = target[dy:h-dy, dx:w-dx]
        transform_target = np.array([[1,0,-dx],[0,1,-dy],[0,0,1]])
    elif variant == "unequal-grid":
        target = resize(target, (h//2,w//2))
        sx, sy = target.shape[1]/w, target.shape[0]/h
        transform_target = np.array([[sx,0,(sx-1)/2],[0,sy,(sy-1)/2],[0,0,1]])
    elif variant == "masked":
        target, x["valid"] = occlusion(target)
    elif variant == "bridge":
        x["bridge"] = bridge
    elif variant == "low-contrast":
        target = u8(np.round((target.astype(float)*0.24 + 75) / 5)*5)
    elif variant == "mirrored":
        target = target[:,::-1].copy()
        transform_target = np.array([[-1,0,w-1],[0,1,0],[0,0,1]])
    elif variant == "partial-source":
        sh, sw = source.shape[:2]
        dx,dy = sw//5, sh//5
        crop = source[dy:sh-dy,dx:sw-dx]
        source = np.rot90(crop).copy()
        transform_source = rotate_map(crop.shape[1]) @ np.array([[1,0,-dx],[0,1,-dy],[0,0,1]])
    h,w = source.shape[:2]
    corners = np.array([[0,0],[w-1,0],[w-1,h-1],[0,h-1]], float)
    homography = transform_target @ matrix @ np.linalg.inv(transform_source)
    truth = cv2.perspectiveTransform(corners[None], homography)[0]
    return {**x, "source": source, "target": target}, {"y": homography, "corners": corners, "target_corners": truth}

def mask_box(mask, padding=0):
    y, x = np.nonzero(mask)
    h,w = mask.shape
    return np.array([max(0, x.min()-padding), max(0, y.min()-padding),
                     min(w, x.max()+padding+1), min(h, y.max()+padding+1)])

def mask_seeds(mask, variant, valid):
    seeds = np.full(mask.shape, -1, np.int8)
    distance_fg = cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5)
    distance_bg = cv2.distanceTransform((~mask & valid).astype(np.uint8), cv2.DIST_L2, 5)
    fg = np.unravel_index(distance_fg.argmax(), mask.shape)
    bg = np.unravel_index(distance_bg.argmax(), mask.shape)
    if variant == "trimap":
        seeds[(distance_fg >= max(2, distance_fg.max() * .36))] = 1
        seeds[(distance_bg >= max(2, distance_bg.max() * .20))] = 0
    elif variant == "scribble":
        for center, value, dist in ((fg,1,distance_fg),(bg,0,distance_bg)):
            h,w = mask.shape
            row, col = np.indices(mask.shape)
            ink = ((np.abs(row-center[0]) <= 2) & (np.abs(col-center[1]) <= max(4,w//13)) & (dist >= 2))
            seeds[ink] = value
    seeds[fg], seeds[bg] = 1, 0
    return seeds

def coarse_mask(y):
    shape = (max(2,y.shape[0]//16), max(2,y.shape[1]//16))
    result = resize(resize(y.astype(np.uint8)*255, shape), y.shape, cv2.INTER_LINEAR) > 110
    return result if result.any() else y

def segmentation(variant, sample, rng):
    image, y, valid = sample["image"], sample["y"], sample["valid"]
    x = {}
    if variant in {"box","loose-box","box-points","grayscale"}:
        x["box"] = mask_box(y, max(y.shape)//8 if variant in {"loose-box","box-points"} else 2)
    if variant in {"points","scribble","box-points","low-contrast","trimap"}:
        x["seeds"] = mask_seeds(y, variant, valid)
    if variant == "coarse-mask":
        x["coarse"] = coarse_mask(y)
    if variant == "low-contrast":
        image = u8(image * 0.37 + 74)
    if variant == "partial-box":
        distance = cv2.distanceTransform(y.astype(np.uint8), cv2.DIST_L2, 5)
        row,col = np.unravel_index(distance.argmax(), y.shape)
        d = max(1, int(distance.max()/2))
        x["box"] = np.array([max(0,col-d), max(0,row-d), min(y.shape[1],col+d+1), min(y.shape[0],row+d+1)])
    if variant == "grayscale":
        image = gray(image)
    return {**x, "image": image}, {"y": y, "valid": valid}

def anomaly_detection(variant, sample, rng):
    image, references, y = sample["image"], sample["references"], sample["y"]
    x = {}
    if variant == "one-shot":
        references = references[:1]
    elif variant == "brightness":
        references = u8(references*0.64 + 3)
    elif variant == "misalignment":
        references = np.stack([shift(ref, dx=i*6-9, dy=3-i*2) for i,ref in enumerate(references)])
    elif variant == "low-resolution-reference":
        references = np.stack([resize(ref, (ref.shape[0]//3, ref.shape[1]//3)) for ref in references])
    elif variant == "monochrome":
        image, references = gray(image), np.stack([gray(ref) for ref in references])
    elif variant == "compressed-query":
        image = jpeg(image, 21)
    elif variant == "defocused-query":
        image = cv2.GaussianBlur(image, (0,0), 2.4)
    elif variant == "partial-reference":
        partials = [occlusion(ref) for ref in references]
        references = np.stack([part[0] for part in partials])
        x["ref_valid"] = np.stack([part[1] for part in partials])
    elif variant == "mirror-reference":
        references = references[:,:,::-1].copy()
    return {**x, "image": image, "references": references}, {"y": y}

def counting(variant, sample, rng):
    image, boxes, points = sample["image"], sample["boxes"].copy(), sample["points"]
    h,w = image.shape[:2]
    x = {}
    if variant == "one-exemplar":
        boxes = boxes[:1]
    elif variant in {"external-templates","asymmetric-templates"}:
        crops = []
        for x0,y0,x1,y1 in boxes:
            crop = image[y0:y1,x0:x1]
            if variant == "asymmetric-templates":
                crop = gray(cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE))
            crops.append(resize(crop, (32,32)))
        x["templates"] = np.stack(crops)
    elif variant == "regional":
        x0, y0, x1, y1 = w//5, h//5, 4*w//5, 4*h//5
        x["region"] = np.array([x0,y0,x1,y1])
        px,py = points.T
        points = points[(px>=x0) & (px<x1) & (py>=y0) & (py<y1)]
    elif variant == "half-resolution":
        image = resize(image, (h//2,w//2))
        boxes = np.rint(boxes * np.array([image.shape[1]/w,image.shape[0]/h]*2)).astype(int)
        boxes[:, 2:] = np.maximum(boxes[:, 2:], boxes[:, :2]+1)
        boxes[:, 2:] = np.minimum(boxes[:, 2:], [image.shape[1],image.shape[0]])
        boxes[:, :2] = np.minimum(boxes[:, :2], boxes[:, 2:]-1)
    elif variant == "monochrome":
        image = gray(image)
    elif variant == "loose-exemplars":
        d = np.maximum(2, (boxes[:, 2:] - boxes[:, :2])//4)
        boxes[:, :2] = np.maximum(0, boxes[:, :2]-d)
        boxes[:, 2:] = np.minimum([w,h], boxes[:, 2:]+d)
    elif variant == "blurred":
        image = cv2.GaussianBlur(image, (0,0), 2.0)
    elif variant == "unlabeled-roi":
        row,col = np.indices((h,w))
        x["region_mask"] = ((row-h/2)/(h*.43))**2 + ((col-w/2)/(w*.36))**2 < 1
        px = np.clip(points[:,0].astype(int),0,w-1)
        py = np.clip(points[:,1].astype(int),0,h-1)
        points = points[x["region_mask"][py,px]]
    if "templates" not in x:
        x["boxes"] = boxes
    return {**x, "image": image}, {"y": np.array(len(points))}

def video_segmentation(variant, sample, rng):
    frames, y = sample["frames"], sample["y"]
    if variant == "stride":
        frames, y = frames[::2], y[::2]
    if variant == "reverse":
        frames, y = frames[::-1].copy(), y[::-1].copy()
    x, anchors = {}, np.array([0])
    if variant == "mid-clip-anchor":
        anchors = np.array([len(y)//2])
    if variant == "two-anchors":
        anchors = np.array([0,len(y)-1])
    if variant == "first-box":
        x["box"] = mask_box(y[0], 3)
    elif variant == "scribble":
        x["seeds"] = mask_seeds(y[0], "scribble", np.ones(y.shape[1:], bool))
    elif variant == "coarse-mask":
        x["masks"] = coarse_mask(y[0])[None].astype(np.uint8)
    else:
        x["masks"] = y[anchors].astype(np.uint8)
    if variant == "monochrome":
        frames = np.stack([gray(frame) for frame in frames])
    if variant == "exposure":
        frames = np.stack([u8(frame*gain) for frame,gain in zip(frames,np.linspace(.54,1.5,len(frames)))])
    valid = np.ones(len(y), bool)
    valid[anchors] = False
    return {**x, "frames": frames, "anchors": anchors}, {"y": y, "valid": valid}
