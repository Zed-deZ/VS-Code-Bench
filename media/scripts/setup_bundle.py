#!/usr/bin/env python3
"""Install the reviewed Linux x86_64 bundle without model calls."""
import argparse, ctypes.util, hashlib, json, os, platform, shlex, shutil
import subprocess, sys, tarfile, venv, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def checked_file(row):
    path = (ROOT / row["file"]).resolve()
    if not path.is_relative_to(ROOT) or not path.is_file():
        raise RuntimeError("Missing bundled resource: " + row["file"])
    if path.stat().st_size != row["bytes"] or sha(path) != row["sha256"]:
        raise RuntimeError("Resource checksum mismatch: " + row["file"])
    return path

def unpack(archive, target):
    target.mkdir(parents=True, exist_ok=True)
    target = target.resolve()
    with tarfile.open(archive) as tar:
        members = tar.getmembers()
        for m in members:
            dest = target / m.name
            if not dest.resolve().is_relative_to(target) or m.name.startswith("/"):
                raise RuntimeError("Unsafe archive path")
            if m.isdev() or m.isfifo():
                raise RuntimeError("Special archive member forbidden")
            if m.issym() or m.islnk():
                linked = (dest.parent if m.issym() else target) / m.linkname
                if not linked.resolve().is_relative_to(target):
                    raise RuntimeError("Unsafe archive link")
        for m in members:
            if m.isfile() or m.isdir():
                m.mode &= 0o777
            tar.extract(m, target)

def call(argv, **kw):
    subprocess.run([str(x) for x in argv], check=True, **kw)

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--destination", type=Path, default=Path("workspace"))
    ap.add_argument("--mode", choices=["core", "image", "video", "all"], default="all")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--ffprobe", default="ffprobe")
    args = ap.parse_args()
    if sys.platform != "linux" or platform.machine() not in ("x86_64", "AMD64"):
        ap.error("This offline bundle supports Linux x86_64")
    if sys.version_info[:2] != (3, 10):
        ap.error("Bundled binary wheels target Python 3.10; use Python 3.10 for this installer")
    image = args.mode in ("image", "all")
    video = args.mode in ("video", "all")
    required = (["node", "bwrap", "tesseract"] if image else []) + (["docker", args.ffmpeg, args.ffprobe] if video else [])
    missing = [x for x in required if not shutil.which(x)]
    if image and not ctypes.util.find_library("seccomp"):
        missing.append("libseccomp")
    if missing:
        ap.error("Install system dependencies first: " + ", ".join(missing) + "; see QUICKSTART.md")
    dest = args.destination.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    # Never overwrite an operator's model configuration or installation.
    if (dest / "installation.json").exists() or (dest / "model.toml").exists():
        ap.error("Destination already installed; choose a fresh directory")
    lock = json.loads((ROOT / "resources.lock.json").read_text())
    selected = [x for x in lock["archives"] if args.mode == "all" or
                (video and x["module"] in ("video", "video-generation", "video-editing")) or
                (image and x["module"] == "image")]
    verified = {}
    for row in selected:
        print("Verify", row["file"], flush=True)
        verified[row["file"]] = checked_file(row)
    wheel_lock = json.loads((ROOT / "wheelhouse.lock.json").read_text())
    for row in wheel_lock["files"]:
        checked_file(row)
    venv.EnvBuilder(with_pip=False).create(dest / ".venv")
    py = dest / ".venv/bin/python"
    pip_wheel = next((ROOT / "wheelhouse").glob("pip-*.whl"))
    env = dict(os.environ, PYTHONPATH=str(pip_wheel))
    call([py, "-m", "pip", "install", "--no-index", "--find-links", ROOT / "wheelhouse", "pip", "setuptools", "wheel"], env=env)
    dist_row = json.loads((ROOT / "distribution.lock.json").read_text())
    wheel = checked_file(dist_row)
    call([py, "-m", "pip", "install", "--no-index", "--find-links", ROOT / "wheelhouse", str(wheel) + "[video]"])
    for row in selected:
        path = verified[row["file"]]
        if row.get("extract_to"):
            unpack(path, dest / row["extract_to"])
        elif row["file"].endswith("editing-large.zip"):
            target = dest / "packages/video-editing/large.zip"
            try:
                os.link(path, target)
            except OSError:
                shutil.copyfile(path, target)
        elif row["file"].endswith(".tar.xz"):
            unpack(path, dest / "tools")
    if image:
        call([py, "-m", "pip", "install", "--no-index", "--find-links", ROOT / "wheelhouse",
              "-r", dest / "packages/image/requirements.txt"])
    if video:
        row = next(x for x in selected if x["file"].endswith("video-renderer.tar.gz"))
        needs_load = any(subprocess.run(["docker", "image", "inspect", ident], stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL).returncode for ident in row["images"])
        if needs_load:
            call(["docker", "load", "--input", verified[row["file"]]])
        for ident in row["images"]:
            data = json.loads(subprocess.check_output(["docker", "image", "inspect", ident]))
            if len(data) != 1 or data[0]["Id"] != ident:
                raise RuntimeError("Docker image identity mismatch")
        shutil.copyfile(ROOT / "examples/runtime.json", dest / "runtime.json")
    cfg = (ROOT / "examples/bundle-model.toml").read_text()
    if video:
        cfg = cfg.replace('ffmpeg = "ffmpeg"', "ffmpeg = " + json.dumps(shutil.which(args.ffmpeg)))
        cfg = cfg.replace('ffprobe = "ffprobe"', "ffprobe = " + json.dumps(shutil.which(args.ffprobe)))
    (dest / "model.toml").write_text(cfg)
    lines = ["export PATH=" + shlex.quote(str(dest / ".venv/bin")) + ':"$PATH"']
    if image:
        lines += ["export BLENDER_BINARY=" + shlex.quote(str(dest / "tools/blender-4.5.14-linux-x64/blender")),
                  "export NODE_BINARY=" + shlex.quote(shutil.which("node"))]
    (dest / "env.sh").write_text("\n".join(lines) + "\n")
    record = {"mode": args.mode, "python": sys.version, "resources": selected,
              "model_calls": 0, "next": "source env.sh; configure model.toml and API environment"}
    (dest / "installation.json").write_text(json.dumps(record, indent=2))
    print("Installed:", dest)
    print("Next: source", dest / "env.sh")
    print("No model request or scoring job was started.")

if __name__ == "__main__":
    main()
