"""Metrics for the original-resolution subset; shared by both agents and specialists."""
import sys

import numpy as np
from skimage.metrics import structural_similarity
from evaluators.metrics import anomaly_scores, evaluate, validate_array
from harness.upstream import ROOT


def score(family, pairs):
    if not pairs:
        raise ValueError("At least one scored prediction is required")
    for pred,truth in pairs:
        validate_array(pred,truth["y"].shape[-2:] if family=="edge_detection" else truth["y"].shape,family)
    if family in {"optical_flow","denoising"}:
        return evaluate(family,pairs)
    if family=="anomaly_detection":
        return anomaly_scores(pairs)
    if family=="semantic_segmentation":
        confusion=np.zeros((21,21), np.int64)
        for pred,t in pairs:
            y=t["y"][t["valid"]].astype(np.int64)
            confusion+=np.bincount(21*y+pred[t["valid"]],minlength=441).reshape(21,21)
        hits=confusion.diagonal()
        unions=confusion.sum(1)+confusion.sum(0)-hits
        return {"mIoU":float((hits[unions>0]/unions[unions>0]).mean()),"PixelAccuracy":float(hits.sum()/confusion.sum())}
    if family=="stereo":
        rows=[]
        for pred,t in pairs:
            err=np.abs(pred.astype(float)-t["y"])
            valid=t["valid"]; noc=valid & t["nonoccluded"]
            rows.append([err[valid].mean(),(err[valid]>2).mean(),(err[noc]>2).mean()])
        return dict(zip(("EPE","Bad2All","Bad2Noc"),map(float,np.mean(rows,axis=0))))
    if family=="super_resolution":
        weights=np.array([65.738,129.057,25.064])/256.
        rows=[]
        for pred,t in pairs:
            p=16+pred[2:-2,2:-2]@weights
            y=16+t["y"][2:-2,2:-2]@weights
            mse=np.mean((p-y)**2)
            rows.append([10*np.log10(255**2/max(mse,255**2*1e-12)),
                         structural_similarity(y,p,gaussian_weights=True,sigma=1.5,use_sample_covariance=False,data_range=255.)])
        return dict(zip(("PSNR_Y","SSIM_Y"),map(float,np.mean(rows,axis=0))))
    if family=="edge_detection":
        sys.path.insert(0,str(ROOT/"models/bsds-eval"))
        from bsds.evaluate_boundaries import pr_evaluation
        _,_,r=pr_evaluation(99,range(len(pairs)),lambda i:list(pairs[i][1]["y"]),lambda i:pairs[i][0])
        return {"ODS":float(r.f1),"OIS":float(r.best_f1)}
    if family=="video_segmentation":
        sys.path.insert(0,str(ROOT/"models/davis-eval"))
        from davis2017.metrics import db_eval_boundary,db_eval_iou
        rows=[]
        for pred,t in pairs:
            pred=pred[1:-1].astype(bool)
            target=t["y"][1:-1]
            rows.append([np.mean(db_eval_iou(target,pred)),np.mean(db_eval_boundary(target,pred))])
        j,f=map(float,np.mean(rows,axis=0))
        return {"J":j,"F":f,"J&F":(j+f)/2}
    raise ValueError(f"Unknown upstream family {family}")
