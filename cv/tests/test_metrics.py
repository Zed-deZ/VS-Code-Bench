"""CPU-only smoke tests. No upstream downloads or author code."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from evaluate import evaluate
from evaluators.upstream import score
from harness.upstream import task_for


class Metrics(unittest.TestCase):
    def test_restoration(self):
        y = np.full((24, 24), 100, np.uint8)
        self.assertAlmostEqual(score("denoising", [(y, {"y": y})])["SSIM"], 1.)
        rgb = np.repeat(y[..., None], 3, axis=2)
        pred = rgb.copy()
        pred[:2] = 0
        self.assertAlmostEqual(score("super_resolution", [(pred, {"y": rgb})])["SSIM_Y"], 1.)
        with self.assertRaises(ValueError):
            score("denoising", [(y.astype(float), {"y": y})])

    def test_epe(self):
        valid = np.array([[1, 0]], bool)
        target = np.zeros((1, 2, 2))
        flow = np.array([[[3., 4.], [20., 40.]]])
        result = score("optical_flow", [(flow, {"y": target, "valid": valid})])
        self.assertAlmostEqual(result["EPE"], 5.)
        disp = flow[..., 0]
        truth = {"y": target[..., 0], "valid": valid, "nonoccluded": valid}
        self.assertEqual(score("stereo", [(disp, truth)])["Bad2All"], 1.)

    def test_segmentation_ignore_void(self):
        y = np.array([[1, 20, 255]], np.uint8)
        pred = np.array([[1, 20, 0]], np.uint8)
        family = task_for("segmentation").family
        self.assertEqual(score(family, [(pred, {"y": y, "valid": y != 255})])["mIoU"], 1.)
        with self.assertRaises(ValueError):
            score(family, [(y, {"y": y, "valid": y != 255})])

    def test_anomaly_ranking(self):
        mask = np.eye(6, dtype=bool)
        normal = np.zeros_like(mask)
        pairs = [(p.astype(float), {"y": p}) for p in (normal, mask)]
        self.assertEqual(score("anomaly_detection", pairs)["AUROC"], 1.)
        with self.assertRaises(ValueError):
            score("anomaly_detection", pairs[:1])

    def test_boundary_validation(self):
        truth = {"y": np.zeros((4, 8, 8), bool)}
        for pred in (np.ones((8, 8)) * 2, np.ones((4, 4)), np.full((8, 8), np.nan)):
            with self.assertRaises(ValueError):
                score("edge_detection", [(pred, truth)])

    def test_partial_predictions(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            (root / "denoising").mkdir()
            (root / "selection-cv.csv").write_text("uid,shared_349\n" + "".join(
                f"denoising:test-{i:03d},1\n" for i in range(1, 51)))
            y = np.full((12, 12), 50, np.uint8)
            np.savez(root / "test-001.truth.npz", y=y)
            np.save(root / "denoising/test-001.npy", y)
            args = ("denoising", root, root, root, "full")
            with self.assertRaisesRegex(ValueError, "49 missing"):
                evaluate(*args, False)
            result = evaluate(*args, True)
            self.assertEqual((result["assigned"], result["scored"]), (50, 1))


if __name__ == "__main__":
    unittest.main()
