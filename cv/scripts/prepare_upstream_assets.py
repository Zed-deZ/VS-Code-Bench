"""Install the pinned BSDS evaluation extension only."""
import argparse
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
import zipfile

from datasets.download import digest, fetch
from harness.upstream import ROOT

REPOS = {
    "bsds-eval": ("Britefury/py-bsds500", "79da036c6facf8f121f482b59f782551fe7a9123", "ad89e728e4af970c07701b4e566b1e4a752b2573135a0797b0c2697d9bcc19da"),
}

def verified_file(path, url, expected, verify_only):
    if not path.is_file() and url and not verify_only:
        with TemporaryDirectory(dir=path.parent) as tmp:
            candidate = Path(tmp)/"download"
            fetch(candidate, url)
            if digest(candidate) != expected:
                raise ValueError(f"Upstream content changed: {path.name}")
            candidate.replace(path)
    if not path.is_file() or digest(path) != expected:
        raise ValueError(f"Missing or unexpected asset: {path}")

def unpack(archive, target):
    if target.is_dir():
        return
    with TemporaryDirectory(dir=target.parent) as tmp, zipfile.ZipFile(archive) as zipped:
        folder = Path(tmp)/"source"
        folder.mkdir()
        for name in zipped.namelist():
            member = PurePosixPath(name)
            if member.is_absolute() or ".." in member.parts:
                raise ValueError("Invalid ZIP path")
            rel = Path(*member.parts[1:])
            if rel.suffix not in {".py", ".pyx", ".hh", ".cc", ".h", ".cpp"}:
                continue
            dest = folder/rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = zipped.read(name)
            if target.name == "bsds-eval" and rel.suffix in {".py",".pyx"}:
                data = re.sub(rb"\bnp\.(bool|int|float)\b",
                              lambda m: {b"bool":b"np.bool_",b"float":b"float",b"int":b"int"}[m[1]], data)
            if target.name == "bsds-eval" and rel.as_posix() == "src/csa.hh":
                data = data.replace(b"fprintf(stderr,nomem_msg)", b'fprintf(stderr,"%s",nomem_msg)')
            dest.write_bytes(data)
        folder.rename(target)

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Read-only archive and scorer verification")
    args = parser.parse_args(argv)
    os.umask(0o077)
    root = ROOT/"models"
    if not args.verify:
        root.mkdir(parents=True, exist_ok=True)
    for name, (repo, commit, checksum) in REPOS.items():
        archive = root/(name+".zip")
        verified_file(archive, f"https://codeload.github.com/{repo}/zip/{commit}", checksum, args.verify)
        if not args.verify:
            unpack(archive, root/name)
    extension = root/"bsds-eval"
    if not any((extension/"bsds").glob("correspond_pixels*.so")) and not args.verify:
        subprocess.run([sys.executable,"setup.py","build_ext","--inplace"], cwd=extension, check=True)
    sys.path.insert(0, str(extension))
    from bsds.evaluate_boundaries import pr_evaluation
    print("Verified pinned BSDS archive and scorer.")

if __name__ == "__main__":
    main()
