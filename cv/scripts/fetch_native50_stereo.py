"""Download original Middlebury materials for the expanded stereo split."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datasets.download import fetch
from harness.protocol import PRIVATE
BASE="https://vision.middlebury.edu/stereo/data/"
ADDITIONAL="Backpack Bicycle1 Cable Classroom1 Couch Flowers Mask Shopvac Sticks Storage Sword1 Sword2 Umbrella".split()
def sources():
    for year in (2005,2006):
        yield f"{year}/all.zip",f"{BASE}scenes{year}/ThirdSize/zip-2views/ALL-2views.zip"
    yield "2003/Cones.zip",BASE+"scenes2003/newdata/cones/cones-png-2.zip"
    for scene in ADDITIONAL:
        for name in ("im0.png","im1.png","disp0.pfm","disp1.pfm","calib.txt"):
            yield f"2014/{scene}/{name}",f"{BASE}scenes2014/datasets/{scene}-perfect/{name}"
def main():
    import os
    os.umask(0o077)
    folder=PRIVATE/"native50-v1/downloads/middlebury"
    def download(item):
        rel,url=item
        fetch(folder/rel,url)
        print(rel,(folder/rel).stat().st_size,flush=True)
    with ThreadPoolExecutor(6) as pool:list(pool.map(download,sources()))
if __name__=="__main__":main()
