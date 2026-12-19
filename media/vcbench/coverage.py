"""Source denominators are distinct from metric applicability."""
from collections import Counter, defaultdict
from pathlib import Path

from .core import read


def numeric_paths(value, prefix=""):
    if type(value) in (int,float):
        yield prefix
    elif isinstance(value,dict):
        for name,child in value.items():
            yield from numeric_paths(child, (prefix+"." if prefix else "")+name)


def metric_coverage(cfg,results):
    manifest = cfg.get("scoring",{}).get("metric_manifest")
    registered = read((cfg["_base"]/manifest).resolve()) if manifest else {}
    coverage=defaultdict(lambda:defaultdict(Counter))
    for r in results:
        source,uid=r["source"],r["uid"]
        returned=set(numeric_paths(r.get("metrics",{})))
        declared=registered.get(uid)
        if source=="image/sample-pixels":
            declared=["sample_blue_pixel_fraction"]
        if declared is not None and (not isinstance(declared,list) or not all(isinstance(x,str) for x in declared) or len(set(declared))!=len(declared)):
            raise ValueError("Invalid source metric manifest for "+uid)
        for k in set(declared or []) | returned:
            counts=coverage[source][k]
            if declared is not None and k in declared:
                counts["declared_expected"]+=1
                counts["declared_scored" if k in returned else r["status"] if r["status"]!="scored" else "missing_metric"]+=1
            if k in returned:
                counts["observed_scored"]+=1
    summary={}
    for source,items in coverage.items():
        complete=all(r["uid"] in registered or source=="image/sample-pixels" for r in results if r["source"]==source)
        summary[source]={name:{**dict(counts),"expected":counts["declared_expected"] if complete else None,
                               "applicability_manifest_complete":complete} for name,counts in items.items()}
    return summary
