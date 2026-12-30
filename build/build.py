#!/usr/bin/env python3
"""Build the LiquidGram portable archive and Windows installer from upstream MawGram.

The build starts from the upstream MawGram portable zip and applies two binary
patch stages without recompiling:

  1. tools/rebrand/patch.py       - rebrand MawGram -> LiquidGram, custom icon,
                                     purple accent defaults.
  2. tools/rebrand/features_patch.py - translucent grouped rows, "Profile
                                     backgrounds" toggle, cats off by default.

Outputs (in dist/):
  LiquidGram-<version>-portable-x64.zip
  LiquidGram-<version>-setup-x64.exe   (requires Inno Setup 6 / ISCC)

Usage:
  python build/build.py --mawgram-zip path\\to\\MawGram-portable-x64.zip
  python build/build.py --version 0.7.0            # downloads upstream zip
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPSTREAM_URL = (
    "https://github.com/mawwki/MawGram/releases/download/v{version}/MawGram-portable-x64.zip"
)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd: list[str]) -> None:
    print("+", " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True)


def find_iscc() -> str | None:
    candidates = [
        os.environ.get("ISCC"),
        shutil.which("ISCC"),
        shutil.which("iscc"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return None


def download(url: str, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "LiquidGram-build"})
    with urllib.request.urlopen(req) as r, open(dst, "wb") as f:
        shutil.copyfileobj(r, f, 1024 * 1024)


def build_portable(version: str, repo: str, upstream_dir: Path, work: Path) -> Path:
    rebranded = work / "LiquidGram.rebranded.exe"
    featured = work / "LiquidGram.exe"

    run([
        sys.executable, ROOT / "tools" / "rebrand" / "patch.py",
        "--src", upstream_dir / "MawGram.exe",
        "--dst", rebranded,
        "--version", version,
        "--repo", repo,
    ])
    print(f"rebranded sha256 {sha256(rebranded)}")

    run([
        sys.executable, ROOT / "tools" / "rebrand" / "features_patch.py",
        "--in", rebranded,
        "--out", featured,
    ])
    print(f"features  sha256 {sha256(featured)}")

    portable_root = work / "portable"
    if portable_root.exists():
        shutil.rmtree(portable_root)
    app_dir = portable_root / f"LiquidGram-{version}-portable"
    app_dir.mkdir(parents=True)

    for src in upstream_dir.iterdir():
        if src.name.lower() == "mawgram.exe":
            continue
        if src.name.lower() == "tdata":
            continue
        dst = app_dir / src.name
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

    shutil.copy2(featured, app_dir / "LiquidGram.exe")
    shutil.copy2(ROOT / "assets" / "icon" / "liquidgram.ico", app_dir / "LiquidGram.ico")
    shutil.copy2(ROOT / "build" / "portable-readme.txt", app_dir / "README.txt")
    return app_dir


def make_zip(app_dir: Path, zip_path: Path) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()
    files = sorted(p for p in app_dir.rglob("*") if p.is_file())
    print(f"zipping {len(files)} files -> {zip_path}")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in files:
            z.write(p, p.relative_to(app_dir.parent).as_posix())


def make_setup(version: str, app_dir: Path, dist: Path) -> Path:
    iscc = find_iscc()
    if not iscc:
        raise SystemExit("ISCC.exe (Inno Setup 6) not found; install Inno Setup or pass --skip-setup")
    run([
        iscc,
        f"/DAppVersion={version}",
        f"/DSourceDir={app_dir}",
        f"/DOutputDir={dist}",
        f"/DRepoRoot={ROOT}",
        ROOT / "build" / "liquidgram.iss",
    ])
    setup = dist / f"LiquidGram-{version}-setup-x64.exe"
    if not setup.is_file():
        raise SystemExit(f"setup exe was not produced: {setup}")
    return setup


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", default="0.8.1", help="LiquidGram version (default 0.8.1)")
    ap.add_argument("--mawgram-version", default="0.7.0",
                    help="upstream MawGram version to download (default 0.7.0)")
    ap.add_argument("--repo", default="icyzeNGH/LiquidGram",
                    help="GitHub owner/repo baked into the updater (default icyzeNGH/LiquidGram)")
    ap.add_argument("--mawgram-zip", help="path to upstream MawGram-portable-x64.zip")
    ap.add_argument("--mawgram-url", help="custom URL for the upstream portable zip")
    ap.add_argument("--skip-portable", action="store_true", help="skip the portable zip")
    ap.add_argument("--skip-zip", action="store_true", help="build portable dir but skip zip")
    ap.add_argument("--skip-setup", action="store_true", help="skip the installer (no Inno Setup needed)")
    args = ap.parse_args()

    version = args.version
    mawgram_version = args.mawgram_version
    work = ROOT / "build" / "work"
    cache = ROOT / "build" / "cache"
    dist = ROOT / "dist"
    dist.mkdir(parents=True, exist_ok=True)

    if args.mawgram_zip:
        upstream_zip = Path(args.mawgram_zip).resolve()
        if not upstream_zip.is_file():
            raise SystemExit(f"upstream zip not found: {upstream_zip}")
    else:
        url = args.mawgram_url or DEFAULT_UPSTREAM_URL.format(version=mawgram_version)
        upstream_zip = cache / f"MawGram-{mawgram_version}-portable-x64.zip"
        if not upstream_zip.is_file():
            download(url, upstream_zip)
        else:
            print(f"using cached {upstream_zip}")

    upstream_root = work / "upstream"
    if upstream_root.exists():
        shutil.rmtree(upstream_root)
    upstream_root.mkdir(parents=True)
    print(f"extracting {upstream_zip}")
    with zipfile.ZipFile(upstream_zip) as z:
        z.extractall(upstream_root)
    exes = list(upstream_root.rglob("MawGram.exe"))
    if len(exes) != 1:
        raise SystemExit(f"expected one MawGram.exe in upstream zip, found {len(exes)}")
    upstream_dir = exes[0].parent

    app_dir = build_portable(version, args.repo, upstream_dir, work)

    outputs: list[Path] = []
    if not args.skip_portable and not args.skip_zip:
        zip_path = dist / f"LiquidGram-{version}-portable-x64.zip"
        make_zip(app_dir, zip_path)
        outputs.append(zip_path)

    if not args.skip_setup:
        outputs.append(make_setup(version, app_dir, dist))

    print("\n=== done ===")
    for p in outputs:
        print(f"{p}  {p.stat().st_size / (1024 * 1024):.1f} MB  sha256={sha256(p)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
