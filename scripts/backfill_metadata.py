#!/usr/bin/env python3
"""Backfill the standard TIFF tags + widened XMP into an already-scanned roll.

Rewrites each frame's TIFF / _IR.tif pair with Perf4000's current metadata writer
(tags 271 Make, 272 Model, 305 Software, 306 DateTime and the full XMP), keeps
the pixel data identical, and refreshes the sha256 in the sidecars and the roll
manifest so the recorded hashes keep matching the files on disk.

    backfill_metadata.py OUT_DIR [--dry-run]

Each pair is written to a scratch directory first and checked (decoded arrays
must be equal to the originals) before the two files are moved into place, so a
failed check leaves the originals untouched.
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import tifffile

import perf4000
from perf4000 import outputs


def load_manifest(out_dir: Path):
    for p in out_dir.glob("*.json"):
        try:
            d = json.loads(p.read_text())
        except Exception:
            continue
        if isinstance(d, dict) and "frames" in d and "roll" in d:
            return p, d
    raise SystemExit("no roll manifest found")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    out_dir = Path(args.out_dir)
    man_path, man = load_manifest(out_dir)
    print(f"Perf4000 {perf4000.__version__}  manifest {man_path.name}  frames {len(man['frames'])}")

    changed = 0
    for entry in man["frames"]:
        rgb_name = entry["file"]
        ir_name = entry.get("ir_file")
        stem = Path(rgb_name).stem
        side_path = out_dir / f"{stem}.json"
        side = json.loads(side_path.read_text())
        dpi = side.get("dpi")
        out_dpi = side.get("out_dpi")
        compress = side.get("compress")
        target = side.get("target", "negpy")

        rgb = tifffile.imread(out_dir / rgb_name)
        ir = tifffile.imread(out_dir / ir_name) if ir_name else None
        with tifffile.TiffFile(out_dir / rgb_name) as t:
            icc = t.pages[0].iccprofile

        with tempfile.TemporaryDirectory(dir=out_dir.parent) as td:
            paths = outputs.save_outputs(Path(td), stem, rgb, ir, dpi, icc, target,
                                         out_dpi=out_dpi, compress=compress, meta=side,
                                         allow_overwrite=True)
            made = {Path(p).name: Path(p) for p in paths}
            assert rgb_name in made, f"{stem}: writer did not produce {rgb_name}"
            if not np.array_equal(tifffile.imread(made[rgb_name]), rgb):
                raise SystemExit(f"{stem}: RGB pixels differ after rewrite - aborted")
            if ir_name:
                if ir_name not in made or not np.array_equal(tifffile.imread(made[ir_name]), ir):
                    raise SystemExit(f"{stem}: IR pixels differ after rewrite - aborted")

            hashes = {}
            for name, p in made.items():
                hashes[name] = outputs.sha256_file(p)
            if args.dry_run:
                print(f"{stem}: ok (dry run) {sorted(made)}")
                continue
            for name, p in made.items():
                os.replace(p, out_dir / name)

        # sidecar
        for f in side.get("files", []):
            f["bytes"] = (out_dir / f["name"]).stat().st_size
            f["sha256"] = hashes[f["name"]]
        for name in list(side.get("sha256", {})):
            if name in hashes:
                side["sha256"][name] = hashes[name]
        side["metadata_software"] = f"Perf4000 {perf4000.__version__}"
        outputs.write_text_atomic(side_path, json.dumps(side, indent=1) + "\n")
        # manifest
        for name in list(entry.get("sha256", {})):
            if name in hashes:
                entry["sha256"][name] = hashes[name]
        changed += 1
        print(f"{stem}: rewrote {sorted(made)}")
    if not args.dry_run:
        man["updated"] = outputs.now_iso()
        outputs.write_text_atomic(man_path, json.dumps(man, indent=1) + "\n")
    print(f"done: {changed} frames")
    return 0


if __name__ == "__main__":
    sys.exit(main())
