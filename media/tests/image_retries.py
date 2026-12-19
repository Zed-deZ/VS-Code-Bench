"""Verify the pinned native image execution boundaries using technical fixtures."""
import sys
import tempfile
from pathlib import Path

from vcbench.core import catalog, config, ProtocolError, read, save
from vcbench.images import answer_image
from vcbench.resources import bind


def main():
    cfg=config(sys.argv[1])
    row=next(r for r in catalog(module="image") if r["source"]=="paintbench")
    root=Path(cfg["output"])/"retry-fixtures"
    root.mkdir(parents=True,exist_ok=True)
    results=[]
    for valid_on in (2,None):
        work=Path(tempfile.mkdtemp(dir=root))
        bound=bind(cfg,row,work/"inputs")
        consumed=[]
        def submit(content):
            consumed.append(1)
            if len(consumed)==valid_on:
                return "ROUTE=pil\nimage = input_image.copy()"
            return "invalid source fixture"
        try:
            answer_image(cfg,row,bound,work,"tool-assisted",submit)
        except ProtocolError:
            if valid_on:
                raise
        rec=read(work/"tool-assisted/record.json")
        assert len(rec["attempts"])==(valid_on or 4)
        assert rec["status"]==("succeeded" if valid_on else "failed")
        results.append({"attempts":len(consumed),"status":rec["status"]})
    save(root/"check.json",results)
    print(results)


if __name__=="__main__":
    main()
