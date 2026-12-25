"""Writing scan output: 16-bit TIFFs, converter layouts and sidecars."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

TARGETS = ("nlp", "negpy", "dng")
# Lossless TIFF compressions. Measured across four 4000 dpi Coolscan frames
# (3946x5959x3 uint16, 141.1 MB raw each): deflate+predictor 118/110/97/118 MB
# (0.5 s), zstd 117/108/94/117 MB (0.2 s), lzma 111/102/85/109 MB (6-7 s).
# JXL is smaller than lzma on every frame tested (see below), so it is the
# default; lzma is the fallback for the nlp target; deflate is what negpy
# itself writes; lzw is worse than raw.
#
# jxl is JPEG XL lossless inside the TIFF (compression tag 52546, the DNG 1.7
# code; 50002 is the older GDAL value). On a full frame it is ~86% of lzma -
# 94.2 MB against 109.6 MB - at effort 7 in ~10 s. It needs imagecodecs and
# rowsperstrip=256 (long strips; at the 7-row default JXL loses ~2.4%), and it
# is read by tifffile/imagecodecs readers only: libtiff, Pillow and anything
# without libjxl cannot open it.
COMPRESSIONS = {"none": None, "deflate": "zlib", "zstd": "zstd", "lzma": "lzma",
                "jxl": "jpegxl_dng"}
JXL_EFFORT = 7
JXL_ROWS_PER_STRIP = 256
# jxl is refused with the nlp target because the files are opened in Lightroom
# by Negative Lab Pro, whose TIFF reader does not decode compression tag 52546
# (libtiff and Pillow cannot either).  The target layout is unrelated: nlp
# writes an RGB TIFF only, with our ICE already applied.
JXL_REFUSED_TARGETS = ("nlp",)
OUT_DPIS = (4000, 3000)
DEFAULT_COMPRESS = "jxl"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def downsample(arr, factor):
    """Lanczos-resample a uint16 frame by `factor` (<1 shrinks), per channel."""
    import numpy as np
    from PIL import Image

    h, w = arr.shape[:2]
    nw, nh = round(w * factor), round(h * factor)

    def one(a):
        im = Image.fromarray(a.astype(np.float32), mode="F").resize((nw, nh), Image.LANCZOS)
        return np.clip(np.rint(np.asarray(im)), 0, 65535).astype(np.uint16)

    if arr.ndim == 2:
        return one(arr)
    return np.stack([one(arr[:, :, c]) for c in range(arr.shape[2])], axis=-1)


def xmp_packet(meta: dict) -> bytes:
    """A small XMP packet describing the frame: what, which roll and frame."""
    from xml.sax.saxutils import escape

    def tag(name, value):
        return f"     <nkfilm:{name}>{escape(str(value))}</nkfilm:{name}>"

    lines = ["<?xpacket begin='\ufeff' id='W5M0MpCehiHzreSzNTczkc9d'?>",
             '<x:xmpmeta xmlns:x="adobe:ns:meta/">',
             ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">',
             '  <rdf:Description rdf:about="" '
             'xmlns:dc="http://purl.org/dc/elements/1.1/" '
             'xmlns:nkfilm="urn:nkfilm:scanner">',
             '   <dc:format>image/tiff</dc:format>']
    desc = meta.get("description") or f"film scan {meta.get('stem', '')}"
    lines.append(f"   <dc:description><rdf:Alt><rdf:li xml:lang='x-default'>"
                 f"{escape(desc)}</rdf:li></rdf:Alt></dc:description>")
    for k in ("film", "format", "film_stock", "roll", "strip", "frame", "dpi",
              "out_dpi", "target", "samples", "exposure_factor", "passes",
              "hdr_stops", "offset_mm", "written"):
        if meta.get(k) is not None:
            lines.append(tag(k, meta[k]))
    lines += ['  </rdf:Description>', ' </rdf:RDF>', '</x:xmpmeta>',
              "<?xpacket end='w'?>"]
    return "\n".join(lines).encode("utf-8")


def _compression_kwargs(kwargs, compress):
    """Add tifffile compression arguments for `compress` to kwargs."""
    codec = COMPRESSIONS.get(compress or "none")
    if codec == "zstd":
        # zstd in TIFF needs the imagecodecs package, which the system python
        # (the installed nkfilm) does not have: fall back to deflate, also
        # lossless and only ~1% larger.
        try:
            import imagecodecs  # noqa: F401
        except ImportError:
            codec = "zlib"
    if codec in ("jpegxl_dng", "jpegxl"):
        try:
            import imagecodecs  # noqa: F401
        except ImportError as exc:
            raise RuntimeError(
                "jxl compression needs imagecodecs in this python; run nkfilm from "
                "its venv") from exc
        kwargs["compression"] = codec
        kwargs["compressionargs"] = {"effort": JXL_EFFORT}
        kwargs["rowsperstrip"] = JXL_ROWS_PER_STRIP
        return kwargs
    if codec:
        kwargs["compression"] = codec
        kwargs["predictor"] = True
    return kwargs


def default_compress(target):
    """The compression a target gets when --compress is not given.

    jxl everywhere except the nlp target: Negative Lab Pro reads the file in
    Lightroom, which cannot decode tag 52546, so nlp falls back to lzma.
    """
    return "lzma" if target in JXL_REFUSED_TARGETS else DEFAULT_COMPRESS


def validate_compress(target, compress):
    """Return an error message for a refused target/compression pair, else None."""
    if (compress or "").lower() == "jxl" and target in JXL_REFUSED_TARGETS:
        return (f"jxl compression is not offered with the {target} target: Negative Lab Pro "
                f"opens the file in Lightroom, whose TIFF reader cannot decode tag 52546; "
                f"use negpy or dng for jxl")
    return None


def existing_outputs(out_dir, stem, target):
    """Files this frame would overwrite, under `target`'s layout."""
    paths = target_paths(out_dir, stem, target)
    return [str(p) for k, p in paths.items() if k in ("rgb", "ir") and Path(p).exists()]


def _fsync(path):
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


@contextmanager
def atomic_files(targets):
    """Yield {target: temp}; rename every temp onto its target on clean exit.

    Temps sit beside the target (same filesystem, so os.replace is atomic).
    A crash, a full disk or a kill leaves a temp file, never a truncated
    master under the final name; on any error every temp is removed.
    """
    targets = [Path(t) for t in targets]
    temps = {}
    try:
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.",
                                       suffix=target.suffix or ".tmp",
                                       dir=str(target.parent))
            os.close(fd)
            temps[target] = Path(tmp)
        yield temps
        for tmp in temps.values():
            _fsync(tmp)
        for target, tmp in temps.items():
            os.replace(str(tmp), str(target))
        for directory in {t.parent for t in targets}:
            _fsync(directory)
    except BaseException:
        for tmp in temps.values():
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass
        raise


def sha256_file(path) -> str:
    """Lowercase SHA-256 of a file's exact bytes."""
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def file_sha256(path) -> str:
    """Alias kept for callers that ask for the frame file's digest."""
    return sha256_file(path)


def write_text_atomic(path, text) -> Path:
    """Write a small text file (sidecar, manifest) through a temp and replace."""
    path = Path(path)
    with atomic_files([path]) as temps:
        temps[path].write_text(text)
    return path


def file_record(path) -> dict:
    """Name, exact size and SHA-256 of a written file (sidecar/manifest entry)."""
    p = Path(path)
    return {"name": p.name, "bytes": p.stat().st_size, "sha256": sha256_file(p)}


def _write_tiff(path, arr, dpi=None, icc=None, compress=None, meta=None):
    import tifffile

    kwargs = {}
    if dpi:
        kwargs["resolution"] = (dpi, dpi)
    if icc:
        kwargs["iccprofile"] = icc
    if meta:
        xmp = xmp_packet(meta)
        kwargs["description"] = (f"{meta.get('film', '')} scan "
                                 f"{meta.get('roll', '')} frame {meta.get('frame', '')}").strip()
        kwargs["extratags"] = [(700, "B", len(xmp), xmp, False)]
    kwargs = _compression_kwargs(kwargs, compress)
    if arr.ndim == 3 and arr.shape[2] == 3:
        tifffile.imwrite(path, arr, photometric="rgb", **kwargs)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        tifffile.imwrite(path, arr, photometric="rgb", planarconfig="separate", **kwargs)
    elif arr.ndim == 2:
        tifffile.imwrite(path, arr, photometric="minisblack", **kwargs)
    else:
        tifffile.imwrite(path, arr, **kwargs)


def save_tiff16(path, arr, dpi=None, icc=None, compress=None, meta=None):
    """Write a uint16 array (rows, cols[, 3]) as a 48-bit / 16-bit TIFF.

    compress: None/"none", "deflate" (zlib, what negpy itself writes), "zstd", "lzma"
    or "jxl" (JPEG XL lossless, tag 52546; tifffile/imagecodecs readers only).
    meta: optional dict; its XMP is embedded (tag 700) and a description (270).
    Written through a temp file and renamed into place.
    """
    path = Path(path)
    with atomic_files([path]) as temps:
        _write_tiff(temps[path], arr, dpi=dpi, icc=icc, compress=compress, meta=meta)
    return str(path)


# DNG tags for a 4-sample LinearRaw frame (RGB + IR), the layout negpy,
# OpenCoolScan and openICE all read.  A DNG is TIFF underneath: the tags are
# what make it one.
DNG_LINEAR_RAW = 34892          # PhotometricInterpretation
DNG_TAGS = [
    (50706, "B", 4, (1, 4, 0, 0), False),      # DNGVersion 1.4
    (50707, "B", 4, (1, 1, 0, 0), False),      # DNGBackwardVersion
    (50708, "s", None, "nkfilm film scan", False),   # UniqueCameraModel
]


def _write_dng(path, rgb, ir, dpi=None, icc=None, compress=None, meta=None):
    """Write a 4-sample LinearRaw DNG: RGB + the IR plane.

    One file instead of a TIFF and an _IR.tif: negpy's loader reads a 4-sample
    LinearRaw DNG into (rgb, ir) directly (`_peek_linearraw_4ch`), as does
    OpenCoolScan's raw format and openICE.  Compression is the same lossless
    TIFF codec set as for TIFF: deflate is the DNG-native one (tag value 8);
    lzma (TIFF codec 34925) is smaller but outside the DNG writers' list -
    tifffile-based readers still read it.
    """
    import numpy as np
    import tifffile

    arr = np.concatenate([np.asarray(rgb, dtype=np.uint16),
                          np.asarray(ir, dtype=np.uint16)[..., None]], axis=2)
    kwargs = {"photometric": DNG_LINEAR_RAW, "planarconfig": "contig"}
    if dpi:
        kwargs["resolution"] = (dpi, dpi)
    if icc:
        kwargs["iccprofile"] = icc
    extratags = [tuple(t) for t in DNG_TAGS]
    if meta:
        xmp = xmp_packet(meta)
        extratags.append((700, "B", len(xmp), xmp, False))
        kwargs["description"] = (f"{meta.get('film', '')} scan "
                                 f"{meta.get('roll', '')} frame {meta.get('frame', '')}").strip()
    kwargs["extratags"] = extratags
    kwargs = _compression_kwargs(kwargs, compress)
    tifffile.imwrite(path, arr, **kwargs)


def save_dng16(path, rgb, ir, dpi=None, icc=None, compress=None, meta=None):
    """Write one frame as a 4-sample LinearRaw DNG, atomically."""
    path = Path(path)
    with atomic_files([path]) as temps:
        _write_dng(temps[path], rgb, ir, dpi=dpi, icc=icc, compress=compress, meta=meta)
    return str(path)


def target_paths(out_dir: Path, stem: str, target: str) -> dict:
    """Paths one frame occupies under a converter layout.

    nlp   - RGB TIFF only, with our own IR cleaning already applied
            (the IR plane is used to make it and then not kept: Negative
            Lab Pro has no place for a separate IR file).
    negpy - the raw RGB TIFF plus a grayscale <stem>_IR.tif sibling, the
            layout negpy's own scan writer produces and its loader reads;
            negpy does its own IR cleaning.
    """
    if target not in TARGETS:
        raise ValueError(f"unknown target {target!r}")
    out_dir = Path(out_dir)
    if target == "dng":
        # rgb is the 4-sample DNG itself; the IR plane lives inside it
        return {"rgb": out_dir / f"{stem}.dng", "ir_in_dng": True}
    paths = {"rgb": out_dir / f"{stem}.tif"}
    if target == "negpy":
        paths["ir"] = out_dir / f"{stem}_IR.tif"
    return paths


def save_outputs(out_dir: Path, stem: str, arr, ir, dpi, icc, target: str,
                  out_dpi=None, compress=None, meta=None, allow_overwrite=False):
    """Write one frame's files in the layout the converter expects.

    out_dpi: if given and lower than the scan dpi, the frame is
    Lanczos-downsampled to it on the way out (3000 from a 4000 dpi capture).
    meta: optional dict; its XMP is embedded in the written file(s).
    allow_overwrite: refuse by default when a file of that name already exists,
    so a re-run cannot silently replace a capture.  Both files of a pair are
    written to temps and renamed together; a failure leaves the old pair.
    """
    err = validate_compress(target, compress)
    if err:
        raise ValueError(f"{stem}: {err}")
    paths = target_paths(out_dir, stem, target)
    if not allow_overwrite:
        clash = existing_outputs(out_dir, stem, target)
        if clash:
            raise FileExistsError(
                f"{stem}: {clash[0]} already exists (pass --overwrite to replace it)")
    if out_dpi and out_dpi < dpi:
        factor = out_dpi / float(dpi)
        arr = downsample(arr, factor)
        ir = downsample(ir, factor) if ir is not None else None
        dpi = out_dpi
    if paths.get("ir_in_dng"):
        if ir is None:
            raise ValueError(f"{stem}: dng layout needs the IR plane but none was returned")
        save_dng16(paths["rgb"], arr, ir, dpi=dpi, icc=icc, compress=compress, meta=meta)
        return [str(paths["rgb"])]
    if "ir" in paths and ir is None:
        raise ValueError(f"{stem}: negpy layout needs the IR plane but none was returned")
    targets = [paths["rgb"]] + ([paths["ir"]] if "ir" in paths else [])
    with atomic_files(targets) as temps:
        _write_tiff(temps[paths["rgb"]], arr, dpi=dpi, icc=icc,
                    compress=compress, meta=meta)
        if "ir" in paths:
            _write_tiff(temps[paths["ir"]], ir, dpi=dpi, compress=compress, meta=meta)
    return [str(t) for t in targets]


def write_sidecar(out_dir: Path, stem: str, meta: dict) -> Path:
    """Write <stem>.json beside the frame: how, when and with what it was made."""
    path = Path(out_dir) / f"{stem}.json"
    record = dict(meta)
    record.setdefault("written", now_iso())
    return write_text_atomic(path, json.dumps(record, indent=2) + "\n")
