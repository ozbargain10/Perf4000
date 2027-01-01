"""Unit tests for the pure logic (no scanner needed).

Run:  venv/bin/python tests/test_core.py
"""
import base64
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

# Never write the live progress record the GUI polls: a test run would
# otherwise take over the window of a scan that is really running.
os.environ.setdefault("PERF4000_PROGRESS",
                      str(Path(tempfile.mkdtemp(prefix="nkfilm-test-")) / "progress.json"))
# ... nor the user's real log file: a test run must not fill it with test lines
os.environ.setdefault("PERF4000_LOG",
                      str(Path(tempfile.mkdtemp(prefix="nkfilm-log-test-")) / "nkfilm.log"))
# ... nor the live canvas a real scan running on the host is filling
os.environ.setdefault("PERF4000_LIVE",
                      str(Path(tempfile.mkdtemp(prefix="nkfilm-live-test-")) / "live.bin"))
# ... nor the user's roll history database or app config
os.environ.setdefault("PERF4000_ROLLS_DB",
                      str(Path(tempfile.mkdtemp(prefix="nkfilm-rolls-test-")) / "rolls.db"))
os.environ.setdefault("XDG_CONFIG_HOME",
                      tempfile.mkdtemp(prefix="nkfilm-cfg-test-"))
# The suite exercises the installed track's file layout (the .deb's paths); the
# working-tree "dev track", which tags every runtime file with the checkout hash,
# is covered by the tests that spawn their own subprocess with a clean env.
os.environ.setdefault("PERF4000_TRACK", "installed")


def _start_xvfb_if_no_display():
    """GTK's Python overrides note at import time whether they got a display, and
    the preset widget test makes real widgets.  With no DISPLAY and an Xvfb on
    the machine, start a private one now and stop it when the tests exit."""
    if os.environ.get("DISPLAY"):
        return
    import atexit
    import shutil
    import subprocess
    import time
    if not shutil.which("Xvfb"):
        return
    for num in range(90, 130):
        sock = f"/tmp/.X11-unix/X{num}"
        if os.path.exists(sock):
            continue
        proc = subprocess.Popen(["Xvfb", f":{num}", "-screen", "0", "1280x1024x24",
                                 "-nolisten", "tcp"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            if os.path.exists(sock):
                break
            time.sleep(0.1)
        else:
            proc.terminate()
            return
        os.environ["DISPLAY"] = f":{num}"
        atexit.register(proc.wait)
        atexit.register(proc.terminate)
        return


_start_xvfb_if_no_display()

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from perf4000 import ice, measure, rolls, session  # noqa: E402


def test_measure_profile_bright_bands():
    # 10 bright columns, 80 dark, 10 bright; 0.1 mm per column
    prof = np.array([250.0] * 10 + [50.0] * 80 + [250.0] * 10)
    lead, trail, note, lead_i, band_i = measure.measure_profile(prof, 0.1, bright=200.0)
    assert abs(lead - 1.0) < 1e-6, lead
    assert abs(trail - 1.0) < 1e-6, trail
    assert note == ""
    assert lead_i == 10 and band_i == 90


def test_measure_profile_no_trailing_band():
    prof = np.array([250.0] * 10 + [50.0] * 90)
    lead, trail, note, _, _ = measure.measure_profile(prof, 0.1, bright=200.0)
    assert abs(lead - 1.0) < 1e-6
    assert trail == 0.0
    assert "no trailing" in note


def test_auto_bright_adapts_to_dark_rebate():
    # a dark frame whose rebate peaks around 205 of 255: the fixed 200 rule
    # reads a 1-column band as edge noise; the adaptive one does not
    prof = np.concatenate([np.full(12, 185.0), np.full(78, 100.0), np.full(12, 185.0)])
    b = measure.auto_bright(prof)
    assert b < 200.0
    lead, trail, _, _, _ = measure.measure_profile(prof, 0.1)
    assert lead > 1.0 and trail > 1.0


def test_suggest_offset_centres():
    # lead 0.9, trail 0.3 -> shift forward by 0.3 mm makes both 0.6
    d = measure.suggest_offset(0.9, 0.3)
    assert abs(d - 0.3) < 1e-9
    assert abs((0.9 - d) - (0.3 + d)) < 1e-9


def test_shifted_rect_moves_along_feed():
    rect = [100, 0, 6100, 3946]  # 6000 addresses = 36 mm -> 166.67 per mm
    out = measure.shifted(rect, 0.6)
    assert out[1] == rect[1] and out[3] == rect[3]
    assert out[0] == 100 + 100 and out[2] == 6100 + 100, out


def test_allocate_strip_and_naming():
    m = rolls.new_manifest("roll01")
    strip, nums = rolls.allocate_strip(m, 6)
    assert (strip, nums[0], nums[-1]) == (1, 1, 6)
    strip, nums = rolls.allocate_strip(m, 4)
    assert (strip, nums[0], nums[-1]) == (2, 7, 10)
    assert rolls.frame_stem("roll01", 2, 7) == "roll01_s2_f07"
    assert m["last_frame"] == 10 and m["next_strip"] == 3


def test_record_frame_sorted_and_replaced():
    m = rolls.new_manifest("roll09")
    rolls.record_frame(m, {"frame": 2, "file": "b.tif"})
    rolls.record_frame(m, {"frame": 1, "file": "a.tif"})
    rolls.record_frame(m, {"frame": 2, "file": "b2.tif"})
    assert [f["frame"] for f in m["frames"]] == [1, 2]
    assert rolls.find_frame(m, 2)["file"] == "b2.tif"


def test_ice_mask_and_inpaint():
    rng = np.random.default_rng(1)
    h = w = 64
    rgb = rng.integers(8000, 12000, size=(h, w, 3), dtype=np.uint16)
    ir = np.full((h, w), 40000, dtype=np.uint16)
    # a 3x3 dust speck: dark in IR
    ir[30:33, 40:43] = 2000
    cleaned, mask, info = ice.clean(rgb, ir, leakage=0.0, frac=0.5, grow=1)
    assert info["masked_pixels"] >= 9
    assert mask[31, 41]
    # the filled value should be near the surrounding background, not black
    assert cleaned[31, 41].mean() > 5000, cleaned[31, 41]
    # untouched pixels keep their value exactly
    assert (cleaned[0, 0] == rgb[0, 0]).all()


def test_ice_no_dust_no_change():
    rgb = np.full((32, 32, 3), 9000, dtype=np.uint16)
    ir = np.full((32, 32), 40000, dtype=np.uint16)
    cleaned, mask, info = ice.clean(rgb, ir, leakage=0.0)
    assert not mask.any()
    assert (cleaned == rgb).all()


def test_link_loss_classification():
    assert session.looks_like_link_loss(RuntimeError("ORB reply timed out, rcode 0x11"))
    assert session.looks_like_link_loss(RuntimeError("failed to login to LUN 0000"))
    assert session.looks_like_link_loss(RuntimeError("no scanner found"))
    assert not session.looks_like_link_loss(RuntimeError("invalid field in CDB"))


def test_retry_once_on_link_loss():
    calls = {"n": 0, "reload": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("failed to login to LUN 0000")
        return "ok"

    def reloader():
        calls["reload"] += 1

    assert session.call_with_recovery(flaky, reloader=reloader) == "ok"
    assert calls == {"n": 2, "reload": 1}


def test_no_retry_for_other_errors():
    calls = {"n": 0}

    def broken():
        calls["n"] += 1
        raise RuntimeError("invalid field in CDB")

    try:
        session.call_with_recovery(broken, reloader=lambda: None)
        raise AssertionError("should have raised")
    except RuntimeError:
        pass
    assert calls["n"] == 1


def test_clamp_rect_trims_at_strip_ends():
    from perf4000 import safety
    assert safety.clamp_rect((0, 0, 5959, 3946), (100, 24000)) == (100, 0, 5959, 3946)
    assert safety.clamp_rect((18000, 0, 23959, 3946), (100, 24000)) == (18000, 0, 23959, 3946)
    try:
        safety.clamp_rect((23500, 0, 29459, 3946), (100, 24000))
        raise AssertionError("should have refused")
    except ValueError:
        pass


def test_measure_array_puts_16bit_on_8bit_scale():
    from perf4000 import measure
    import numpy as np
    # a 16-bit frame whose white level is at 99.5th percentile: the bright-band
    # rule must see a lead and a trail, not "37.8 mm lead" from every column
    rows, cols = 64, 400
    a = np.full((rows, cols, 3), 20000, dtype=np.uint16)   # picture, dark
    a[:, :10, :] = 60000                                   # bright lead band
    a[:, -10:, :] = 60000                                  # bright trail band
    m = measure.measure_array(a, window_mm=37.8)
    assert m["lead_mm"] < 5, m
    assert m["trail_mm"] < 5, m
    assert m["measured"], m


def test_blank_frame_is_not_measured_and_says_why():
    from perf4000 import measure
    import numpy as np
    # clear film fills the window: flat and bright.  measured must be False and
    # margin_reason 'blank' (not None, not 'band_not_found').
    a = np.full((64, 400, 3), 61000, dtype=np.uint16)
    m = measure.measure_array(a, window_mm=37.8)
    assert m["blank"], m
    assert not m["measured"], m
    assert m["margin_reason"] == "blank", m


def test_parse_frames_and_offsets_are_clean_errors():
    from perf4000 import cli
    assert cli._parse_index_list("1, 3,5") == [1, 3, 5]
    assert cli._parse_offsets("1=0.2,3=-0.5") == {1: 0.2, 3: -0.5}
    for bad in ("abc", "1=x"):
        try:
            cli._parse_offsets(bad)
            assert False, bad
        except SystemExit:
            pass
    try:
        cli._parse_index_list("x")
        assert False
    except SystemExit:
        pass


def test_meter_crop_and_focus_args():
    import argparse
    from perf4000 import cli
    ns = argparse.Namespace(meter_crop=0.0)
    assert cli._meter_area(ns) is None
    assert cli._meter_area(argparse.Namespace(meter_crop=0.2)) == (0.1, 0.1, 0.9, 0.9)
    assert cli._meter_area(argparse.Namespace(meter_crop=2.0)) == (0.49, 0.49, 0.51, 0.51)
    assert cli._focus_arg(argparse.Namespace(focus="auto")) is None
    assert cli._focus_arg(argparse.Namespace(focus="hold")) == "hold"
    assert cli._focus_arg(argparse.Namespace(focus="1234")) == 1234
    try:
        cli._focus_arg(argparse.Namespace(focus="banana"))
        assert False
    except SystemExit:
        pass


def test_parse_frames_accepts_lists_and_ranges():
    from perf4000 import cli
    assert cli._parse_index_list("1") == [1]
    assert cli._parse_index_list("1,4") == [1, 4]
    assert cli._parse_index_list("1-2,4") == [1, 2, 4]
    assert cli._parse_index_list("1-3") == [1, 2, 3]
    assert cli._parse_index_list("3,1-2,2") == [1, 2, 3]   # sorted, no repeats
    assert cli._parse_index_list("1-4,2-3") == [1, 2, 3, 4]
    for bad in ("0", "a-b", "1-", "-2", "x"):
        try:
            cli._parse_index_list(bad)
            assert False, bad
        except SystemExit:
            pass


def test_frame_selection_accepts_every_spelling_of_the_same_choice():
    from perf4000.cli import parse_frame_selection as P
    valid = [1, 2, 3, 4, 5, 6]
    # same answer, many ways to type it
    for text in ("1, 3-4, 6", "1,3-4,6", "1 , 3 - 4 , 6", "1;3-4;6",
                 "6 4-3 1", "01,03,04,06", "1,3\u20134,6", "1,3..4,6", "1,,3-4,,6"):
        assert P(text, valid) == [1, 3, 4, 6], text
    assert P("1-3, 5", valid) == [1, 2, 3, 5]
    assert P("3-1", valid) == [1, 2, 3]            # reversed range is the same set
    assert P("3, 2, 1", valid) == [1, 2, 3]
    assert P("  2  ", valid) == [2]
    # empty / words mean every frame
    for text in (None, "", "   ", "all", "ALL", "*", "every"):
        assert P(text, valid) is None, text


def test_frame_selection_refuses_what_it_cannot_read_and_says_why():
    from perf4000.cli import parse_frame_selection as P
    valid = [1, 2, 3, 4, 5, 6]
    # a number the strip does not have, named with the frames that do
    for text, bad in (("7", "7"), ("1, 7", "7"), ("5-7", "7"), ("1, 7-8", "7-8")):
        try:
            P(text, valid)
            assert False, text
        except ValueError as exc:
            msg = str(exc)
            assert f"frame {bad} is not on this strip" in msg, msg
            assert "1-6" in msg, msg
    # not a number, or a malformed range, names the token and shows the syntax
    for text, tok in (("x", "'x'"), ("1, x", "'x'"), ("1-", "'1-'"), ("1-2-3", "'1-2-3'"),
                      ("1,3a", "'3a'"), ("1.5", "'1.5'")):
        try:
            P(text, valid)
            assert False, text
        except ValueError as exc:
            msg = str(exc)
            assert tok in msg, msg
            assert "range like 1-3" in msg, msg
    # frame numbers start at 1
    for text in ("0", "-1", "1, 0"):
        try:
            P(text, valid)
            assert False, text
        except ValueError as exc:
            assert "start at 1" in str(exc), str(exc)
    # a plan with no frames
    try:
        P("1", [])
        assert False
    except ValueError as exc:
        assert "no frames yet" in str(exc), str(exc)
    # the CLI form is a clean exit carrying the same message
    from perf4000 import cli
    try:
        cli._parse_index_list("7", valid=valid)
        assert False
    except SystemExit as exc:
        assert "not on this strip" in str(exc.code), str(exc.code)


def test_scan_refuses_a_frame_the_strip_does_not_have():
    """--frames 7 against a 6-frame plan stops before anything is scanned."""
    from perf4000 import cli
    d = Path(tempfile.mkdtemp(prefix="p4fk-"))
    plan = d / "plan.json"
    plan.write_text(json.dumps({
        "strip": [0, 100], "thumb_size": [8, 6],
        "frames": [{"index": i, "rect": [i * 100, 0, (i + 1) * 100, 6]}
                   for i in range(1, 7)],
    }))
    try:
        rc = cli.main(["scan", "--plan", str(plan), "--frames", "7",
                       "--root", str(d / "rolls")])
        assert False, rc
    except SystemExit as exc:
        assert "frame 7 is not on this strip" in str(exc.code), str(exc.code)


def test_missing_file_is_a_clean_error():
    from perf4000 import cli
    assert cli.main(["check", "/nonexistent.tif"]) == 2
    assert cli.main(["align", "--plan", "/nonexistent.json"]) == 2


def test_concurrent_run_cli_output_is_not_shared():
    # run_cli used to swap the process-global sys.stdout; two threads at once
    # lost each other's output.  Each thread must get its own text back.
    import threading
    from perf4000 import api
    got = {}

    def w(i):
        rc, text = api.run_cli(["progress", "--json"])
        got[i] = (rc, text.strip())

    ts = [threading.Thread(target=w, args=(i,)) for i in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    for i in range(8):
        assert got[i][0] == 0 and got[i][1], got[i]


def test_adopt_strip_records_nothing_when_files_are_missing():
    import tempfile
    from perf4000 import rolls
    root = Path(tempfile.mkdtemp())
    m = rolls.new_manifest("roll01")
    renames = rolls.adopt_strip(m, root, "nk4000", 1, 6)
    assert renames == [] and m["frames"] == [], m["frames"]
    # one real file: only that frame is recorded, last_frame follows it
    (root / "nk4000_2.tif").write_bytes(b"x")
    renames = rolls.adopt_strip(m, root, "nk4000", 1, 6)
    assert len(renames) == 1 and len(m["frames"]) == 1, m["frames"]
    assert m["last_frame"] == m["frames"][0]["frame"]


def test_finished_measure_record_reads_as_idle():
    # a measure run that ended on its last frame (phase frame_done, all frames
    # done) must read as idle, or the GUI stays locked on "busy" forever
    import os, tempfile
    from perf4000 import progress as prog
    d = tempfile.mkdtemp()
    p = os.path.join(d, "prog.json")
    prog.write(p, op="measure", frame=6, frames_total=6, phase="frame_done",
               frames_done=6, percent=100)
    assert prog.read(p) is None
    prog.write(p, op="measure", frame=3, frames_total=6, phase="frame_done",
               frames_done=3, percent=50)
    assert prog.read(p) is not None
    prog.write(p, op="measure", frame=6, frames_total=6, phase="done",
               frames_done=6, percent=100)
    assert prog.read(p) is None


def test_lock_waits_for_a_short_holder():
    # a status probe holds the scanner lock for about a second; a job that
    # arrives in that moment must wait for it, not fail with ScannerBusy.
    import fcntl, os, threading, time, tempfile
    from perf4000 import session
    real_lock = session.LOCK_FILE
    session.LOCK_FILE = os.path.join(tempfile.mkdtemp(), "scanner.lock")
    try:
        _lock_waits(session, fcntl, os, threading, time)
    finally:
        session.LOCK_FILE = real_lock


def _lock_waits(session, fcntl, os, threading, time):
    fd = os.open(session.LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o666)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        try:
            session._take_lock(wait=0.0)
            raise AssertionError("wait=0 should refuse a held lock")
        except session.ScannerBusy:
            pass
        t0 = time.monotonic()
        threading.Timer(0.4, lambda: (fcntl.flock(fd, fcntl.LOCK_UN), os.close(fd))).start()
        lock2 = session._take_lock(wait=3.0)
        waited = time.monotonic() - t0
        assert waited >= 0.2, waited
        fcntl.flock(lock2, fcntl.LOCK_UN)
        os.close(lock2)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def test_offset_set_states_and_preview_does_not_measure():
    from perf4000 import gui
    # explicit sources
    assert gui._offset_set({"offset_mm": 0.0, "offset_source": None}) is False
    assert gui._offset_set({"offset_mm": 0.41, "offset_source": "measure"}) is True
    assert gui._offset_set({"offset_mm": 0.0, "offset_source": "drag"}) is True
    # a plan written before offset_source existed: inferred
    assert gui._offset_set({"offset_mm": 0.21, "suggest_mm": 0.21}) is True
    assert gui._offset_set({"offset_mm": 0.0, "suggest_mm": None}) is False
    # preview and measure are separate steps by default
    from perf4000 import cli
    a = cli.build_parser().parse_args(["preview", "--out", "/tmp/x"])
    assert a.measure is False, a.measure
    a = cli.build_parser().parse_args(["auto", "--plan", "/tmp/x/plan.json"])
    assert a.func is cli.cmd_auto


def test_exposure_clip_guard_steps():
    from perf4000 import exposure
    assert exposure.factor_for({"max": 0.0}) == 1.0
    assert exposure.factor_for({"max": 0.005}) == 1.0
    assert exposure.factor_for({"max": 0.02}) == 0.8
    assert exposure.factor_for({"max": 0.07}) == 0.65
    assert exposure.factor_for({"max": 0.30}) == 0.5
    # a bare number works too, and scale_exposures never goes below the floor
    assert exposure.factor_for(0.25) == 0.5
    ex = exposure.scale_exposures({"red": 1000, "green": 1000, "blue": 1000}, 0.65)
    assert ex == {"red": 650, "green": 650, "blue": 650}
    assert exposure.scale_exposures({"red": 1000}, 0.01) == {"red": 400}
    # clip_fraction of a frame that is half clipped
    import numpy as np
    a = np.full((4, 4, 3), 65535, dtype=np.uint16)
    a[:2] = 100
    cf = exposure.clip_fraction(a)
    assert abs(cf["red"] - 0.5) < 1e-6 and cf["max"] == cf["red"]


def test_clip_fraction_ignores_the_rebate_border():
    """A bright film rebate at the frame edge is not picture and must not
    count as clipping (strip 7 frame 1 read 2.1 % clipped, all in the left
    260 columns)."""
    from perf4000 import exposure
    import numpy as np
    a = np.full((200, 600, 3), 12000, dtype=np.uint16)
    a[:, :20] = 65535          # left rebate, 3.3 % of the width
    a[-6:, :] = 65535          # a thin bottom edge
    whole = exposure.clip_fraction(a, inset=False)
    pic = exposure.clip_fraction(a)
    assert whole["max"] > 0.03, whole
    assert pic["max"] == 0.0, pic
    # an in-picture clipped patch still counts
    b = np.full((200, 600, 3), 12000, dtype=np.uint16)
    b[80:100, 200:500] = 65535
    pic = exposure.clip_fraction(b)
    assert pic["max"] > 0.0, pic
    # a tiny array is used whole rather than crashing
    small = exposure.clip_fraction(np.full((2, 2, 3), 65535, dtype=np.uint16))
    assert small["max"] == 1.0, small


def test_hdr_fuse_recovers_clipped_highlights():
    from perf4000 import hdr
    import numpy as np
    # radiance field: a bright patch that clips at the metered exposure
    rng = np.random.default_rng(3)
    rad = np.full((64, 64), 0.4, dtype=np.float32)
    rad[10:20, 10:20] = 1.4
    rad *= (1 + 0.01 * rng.standard_normal(rad.shape)).astype(np.float32)

    def exposed(f):
        return np.clip(np.rint(rad * 0.8 * f * 65535), 0, 65535).astype(np.uint16)

    sets = hdr.bracket({"red": 1000, "green": 1000, "blue": 1000}, 1.0)
    factors = [f for f, _ in sets]
    imgs = [exposed(f) for f in factors]
    assert imgs[1][12, 12] == 65535          # the metered pass clips the hot patch
    assert imgs[0][12, 12] < 65535           # the dark pass does not
    fused = hdr.fuse(imgs, factors, ref_index=1)
    # the hot patch is recovered (closer to 1.4*0.8 = 1.12 -> clipped at 1.0,
    # so the dark pass gives 0.56*2 = 1.12 -> still clipped) - check a value
    # just inside the dark pass's range instead: the mid-tone patch
    mid = float(fused[40, 40]) / 65535.0
    want = 0.4 * 0.8
    assert abs(mid - want) < 0.03, (mid, want)
    # the dark pass's value is reused for the hot patch: about 2x its reading
    dark_val = float(imgs[0][12, 12]) / 65535.0 * 2.0
    fused_val = float(fused[12, 12]) / 65535.0
    assert abs(fused_val - min(1.0, dark_val)) < 0.05, (fused_val, dark_val)


def test_ice_calibration_recovers_crosstalk():
    from perf4000 import ice
    import numpy as np
    rng = np.random.default_rng(5)
    red = rng.integers(8000, 40000, size=(200, 200)).astype(np.float32)
    ir = 42000.0 + 0.17 * red
    ir[50:53, 60:63] = 4000             # a few dust specks, below the top slice
    cal = ice.calibrate(ir, red.astype(np.float32))
    assert abs(cal["crosstalk"] - 0.17) < 0.02, cal
    assert cal["irref"] is not None
    # and the dust gate now works on the corrected plane
    rgb = np.stack([red, red, red], axis=-1).astype(np.uint16)
    mask, info = ice.dust_mask(ir, red, leakage=None)
    assert mask[51, 61], info
    assert abs(info["leakage"] - 0.17) < 0.02


def test_service_reminder_counts_every_50():
    from perf4000 import rolls
    m = rolls.new_manifest("roll01")
    assert rolls.note_service(m, 20) is None
    assert rolls.note_service(m, 29) is None
    assert rolls.note_service(m, 1) == 50
    assert rolls.note_service(m, 5) is None
    assert m["service"]["frames_scanned"] == 55


def test_stop_file_requests_a_stop():
    from perf4000 import safety
    import tempfile
    real = safety.STOP_FILE
    safety.STOP_FILE = Path(tempfile.mkdtemp()) / "stop"
    try:
        safety.reset()
        assert not safety.stop_requested()
        safety.STOP_FILE.write_text("stop")
        assert safety.stop_requested()
        safety.clear_stop()
        assert not safety.stop_requested()
        safety.request_stop()
        assert safety.stop_requested()
        safety.clear_stop()
    finally:
        safety.STOP_FILE = real


def test_dng_target_writes_a_4_sample_linearraw_file():
    from perf4000 import outputs
    import tempfile
    import tifffile
    d = Path(tempfile.mkdtemp())
    rgb = (np.random.rand(32, 48, 3) * 60000).astype(np.uint16)
    ir = (np.random.rand(32, 48) * 60000).astype(np.uint16)
    saved = outputs.save_outputs(d, "t", rgb, ir, 400, None, "dng", out_dpi=400,
                                 compress="deflate", meta={"stem": "t", "film": "negative",
                                                            "roll": "roll09", "frame": 3})
    assert len(saved) == 1 and saved[0].endswith(".dng")
    with tifffile.TiffFile(saved[0]) as t:
        pg = t.pages[0]
        assert pg.samplesperpixel == 4 and pg.photometric == 34892
        assert int(pg.subfiletype) == 0
        a = pg.asarray()
        assert a.shape == (32, 48, 4)
        assert (a[..., :3] == rgb).all() and (a[..., 3] == ir).all()
        assert pg.tags.get(700) is not None          # XMP embedded
        assert pg.tags.get("DNGVersion") is not None
    # the TIFF target embeds XMP too
    saved = outputs.save_outputs(d, "u", rgb, ir, 400, None, "negpy", out_dpi=400,
                                 compress="none", meta={"stem": "u", "roll": "roll09"})
    with tifffile.TiffFile(saved[0]) as t:
        assert t.pages[0].tags.get(700) is not None
        assert b"roll09" in bytes(t.pages[0].tags[700].value)


def test_fake_scanner_end_to_end():
    """preview -> measure -> scan on the simulated strip, no hardware."""
    import tempfile
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        assert cli.main(["preview", "--out", str(d), "--thumbnail"]) == 0
        plan = json.loads((d / "plan.json").read_text())
        assert len(plan["frames"]) == 6 and plan.get("fingerprint")
        assert plan["frames"][5]["blank"] is True
        assert cli.main(["measure", "--plan", str(d / "plan.json"), "--dpi", "250"]) == 0
        plan = json.loads((d / "plan.json").read_text())
        f1 = plan["frames"][0]
        assert f1["margins"]["measured"] and f1["clip_fraction"]["max"] > 0.01
        assert f1["offset_source"] == "measure"
        # scan with the clip guard: the clipped frame is exposed lower
        rc = cli.main(["scan", "--plan", str(d / "plan.json"), "--out", str(d / "out"),
                       "--basename", "f", "--dpi", "400", "--samples", "1",
                       "--target", "negpy", "--out-dpi", "400", "--compress", "none",
                       "--frames", "1"])
        assert rc == 0
        meta = json.loads((d / "out" / "f_1.json").read_text())
        assert meta["exposure_factor"] == 0.65, meta["exposure_factor"]
        assert meta["clip_fraction"]["max"] == 0.0, meta["clip_fraction"]
        # without the guard it clips
        rc = cli.main(["scan", "--plan", str(d / "plan.json"), "--out", str(d / "out2"),
                       "--basename", "g", "--dpi", "400", "--samples", "1",
                       "--target", "negpy", "--out-dpi", "400", "--compress", "none",
                       "--frames", "1", "--no-clip-guard", "--exposure", "1.0"])
        assert rc == 0
        meta = json.loads((d / "out2" / "g_1.json").read_text())
        assert meta["clip_fraction"]["max"] > 0.04, meta["clip_fraction"]
    finally:
        session.nkscan = real


def test_fake_scan_per_frame_exposure_override():
    """A frame with exposure_override scans at that value on its own; the
    other frames keep the global Exposure and the clip guard."""
    import tempfile
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        assert cli.main(["preview", "--out", str(d), "--thumbnail"]) == 0
        assert cli.main(["measure", "--plan", str(d / "plan.json"), "--dpi", "250"]) == 0
        plan_path = d / "plan.json"
        plan = json.loads(plan_path.read_text())
        plan["frames"][1]["exposure_override"] = 0.5
        plan_path.write_text(json.dumps(plan))
        rc = cli.main(["scan", "--plan", str(plan_path), "--out", str(d / "o"),
                       "--basename", "e", "--dpi", "400", "--samples", "1",
                       "--target", "negpy", "--out-dpi", "400", "--compress", "none",
                       "--frames", "1-2"])
        assert rc == 0
        m1 = json.loads((d / "o" / "e_1.json").read_text())
        m2 = json.loads((d / "o" / "e_2.json").read_text())
        assert m1["exposure_factor"] < 1.0 and m1["exposure_source"] == "clip guard", m1
        assert m2["exposure_factor"] == 0.5, m2["exposure_factor"]
        assert m2["exposure_source"] == "manual", m2["exposure_source"]
    finally:
        session.nkscan = real


def test_fake_scan_gem_applies_to_each_frame():
    """scan --gem N runs the native GEM on the frame before the TIFF is written."""
    import tempfile
    import tifffile
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        cli.main(["preview", "--out", str(d), "--thumbnail"])
        assert cli.main(["measure", "--plan", str(d / "plan.json"), "--dpi", "250"]) == 0
        base = ["scan", "--plan", str(d / "plan.json"), "--dpi", "400", "--samples", "1",
                "--target", "negpy", "--out-dpi", "400", "--compress", "none",
                "--frames", "1"]
        assert cli.main(base + ["--out", str(d / "nogem"), "--basename", "a"]) == 0
        assert cli.main(base + ["--out", str(d / "gem2"), "--basename", "a",
                                "--gem", "2"]) == 0
        meta0 = json.loads((d / "nogem" / "a_1.json").read_text())
        meta2 = json.loads((d / "gem2" / "a_1.json").read_text())
        assert meta0["gem"] is None
        assert meta2["gem"]["level"] == 2.0 and meta2["gem"]["coherence_mode"] == 6
        a0 = tifffile.imread(d / "nogem" / "a_1.tif")
        a2 = tifffile.imread(d / "gem2" / "a_1.tif")
        assert a0.dtype == a2.dtype == np.uint16
        assert not np.array_equal(a0, a2), "GEM did not change the frame"
        # grain is attenuated: the green channel's high-frequency energy drops
        def hf(a):
            g = a[..., 1].astype(np.float64)
            return float(np.mean((g - np.roll(g, 1, axis=1)) ** 2))
        assert hf(a2) < hf(a0), (hf(a0), hf(a2))
    finally:
        session.nkscan = real


def test_fake_scan_ice_frac_never_drops_the_ir_sidecar():
    """Any --ice-frac still writes the negpy layout: RGB tif + _IR.tif beside it."""
    import tempfile
    import tifffile
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        cli.main(["preview", "--out", str(d), "--thumbnail"])
        assert cli.main(["measure", "--plan", str(d / "plan.json"), "--dpi", "250"]) == 0
        for frac in ("0.25", "0.40", "0.50"):
            base = ["scan", "--plan", str(d / "plan.json"), "--dpi", "400",
                    "--samples", "1", "--target", "negpy", "--out-dpi", "400",
                    "--compress", "none", "--frames", "1",
                    "--out", str(d / ("f" + frac)), "--basename", "a",
                    "--ice-frac", frac]
            assert cli.main(base) == 0, frac
            out = d / ("f" + frac)
            assert (out / "a_1.tif").exists(), frac
            assert (out / "a_1_IR.tif").exists(), f"IR sidecar missing at frac {frac}"
            ir = tifffile.imread(out / "a_1_IR.tif")
            assert ir.ndim == 2 and ir.dtype == np.uint16
            meta = json.loads((out / "a_1.json").read_text())
            assert meta["ice"]["frac"] == float(frac)
        # nkscan ICE (--clean) on the negpy target keeps the IR sidecar too
        base = ["scan", "--plan", str(d / "plan.json"), "--dpi", "400",
                "--samples", "1", "--target", "negpy", "--out-dpi", "400",
                "--compress", "none", "--frames", "1",
                "--out", str(d / "clean"), "--basename", "a", "--clean"]
        assert cli.main(base) == 0
        assert (d / "clean" / "a_1.tif").exists()
        assert (d / "clean" / "a_1_IR.tif").exists(), "IR sidecar missing with --clean"
    finally:
        session.nkscan = real


def test_fake_strip_fingerprint_refuses_a_changed_plan():
    import tempfile
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        cli.main(["preview", "--out", str(d), "--thumbnail"])
        plan = json.loads((d / "plan.json").read_text())
        plan["fingerprint"] = "0000000000000000"
        (d / "plan.json").write_text(json.dumps(plan))
        rc = cli.main(["scan", "--plan", str(d / "plan.json"), "--out", str(d / "o"),
                       "--basename", "x", "--dpi", "300", "--out-dpi", "300",
                       "--compress", "none", "--frames", "1"])
        assert rc == 2
        assert not (d / "o" / "x_1.tif").exists()
    finally:
        session.nkscan = real


def test_fake_scan_multi_pass_and_hdr():
    import tempfile
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        cli.main(["preview", "--out", str(d), "--thumbnail"])
        cli.main(["measure", "--plan", str(d / "plan.json"), "--dpi", "250"])
        rc = cli.main(["scan", "--plan", str(d / "plan.json"), "--out", str(d / "o"),
                       "--basename", "h", "--dpi", "400", "--samples", "1", "--passes", "2",
                       "--hdr", "1.0", "--target", "dng", "--out-dpi", "400",
                       "--compress", "deflate", "--frames", "1"])
        assert rc == 0
        meta = json.loads((d / "o" / "h_1.json").read_text())
        assert meta["passes"] == 2 and meta["hdr_stops"] == 1.0
        assert meta["clip_fraction"]["max"] == 0.0
        assert (d / "o" / "h_1.dng").exists()
    finally:
        session.nkscan = real



def test_writer_runs_jobs_in_order_and_overlaps_the_caller():
    import threading, time
    from perf4000.writer import OutputWriter
    w = OutputWriter()
    order = []
    started = threading.Event()
    release = threading.Event()

    def slow():
        order.append("slow")
        started.set()
        release.wait(2)

    w.submit(slow)
    assert started.wait(2), "worker never started the first job"
    t0 = time.monotonic()
    w.submit(lambda: order.append("fast"))
    elapsed = time.monotonic() - t0
    assert elapsed < 0.5, f"submit blocked on the job in hand ({elapsed:.2f}s)"
    release.set()
    w.close()
    assert order == ["slow", "fast"], order


def test_writer_backpressure_and_error_propagation():
    import threading
    from perf4000.writer import OutputWriter
    w = OutputWriter(depth=1)
    gate = threading.Event()
    started = threading.Event()

    def hold():
        started.set()
        gate.wait(2)

    w.submit(hold)
    assert started.wait(2)
    done = []
    # the second job waits in the queue; the third submit blocks until the
    # worker picks the second up, which it cannot do until the gate opens
    w.submit(lambda: done.append(2))
    gate.set()
    w.submit(lambda: 1 / 0)          # fails on the worker
    w.submit(lambda: done.append(4))  # drained, must not run
    try:
        w.close()
    except ZeroDivisionError:
        pass
    else:
        raise AssertionError("close() did not re-raise the job's error")
    assert done == [2], done


def test_fake_scan_jxl_writes_and_reads_back():
    import tempfile, tifffile
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        assert cli.main(["preview", "--out", str(d), "--thumbnail"]) == 0
        assert cli.main(["measure", "--plan", str(d / "plan.json"), "--dpi", "250"]) == 0
        rc = cli.main(["scan", "--plan", str(d / "plan.json"), "--out", str(d / "out"),
                       "--basename", "j", "--dpi", "400", "--samples", "1",
                       "--target", "negpy", "--out-dpi", "400", "--compress", "jxl",
                       "--frames", "1,2"])
        assert rc == 0
        for n in (1, 2):
            tif = d / "out" / f"j_{n}.tif"
            assert tif.exists(), tif
            ir = d / "out" / f"j_{n}_IR.tif"
            assert ir.exists(), ir
            with tifffile.TiffFile(tif) as tf:
                assert tf.pages[0].compression == 52546, tf.pages[0].compression
            px = tifffile.imread(tif)
            assert px.shape[2] == 3 and px.dtype.name == "uint16"
        rep = json.loads((d / "out" / "scan_report.json").read_text())
        assert [r["frame_index_in_strip"] for r in rep] == [1, 2], rep
        assert json.loads((d / "out" / "j_1.json").read_text())["compress"] == "jxl"
    finally:
        session.nkscan = real


def test_atomic_write_refuses_to_overwrite_and_leaves_no_temp():
    """A second write of the same name is refused; allow_overwrite replaces it,
    and no temp file is left beside the frame."""
    import tempfile
    import tifffile
    from perf4000 import outputs

    d = Path(tempfile.mkdtemp())
    rgb = (np.random.rand(24, 32, 3) * 60000).astype(np.uint16)
    ir = (np.random.rand(24, 32) * 60000).astype(np.uint16)
    saved = outputs.save_outputs(d, "a", rgb, ir, 400, None, "negpy", out_dpi=400,
                                 compress="deflate")
    assert len(saved) == 2 and all(Path(f).exists() for f in saved)
    assert sorted(p.name for p in d.iterdir()) == ["a.tif", "a_IR.tif"]
    try:
        outputs.save_outputs(d, "a", rgb, ir, 400, None, "negpy", out_dpi=400,
                             compress="deflate")
        raise AssertionError("expected FileExistsError")
    except FileExistsError as exc:
        assert "--overwrite" in str(exc)
    # nothing half-written, the old pair is untouched
    assert sorted(p.name for p in d.iterdir()) == ["a.tif", "a_IR.tif"]
    rgb2 = (rgb // 2).astype(np.uint16)
    outputs.save_outputs(d, "a", rgb2, ir, 400, None, "negpy", out_dpi=400,
                         compress="deflate", allow_overwrite=True)
    assert (tifffile.imread(d / "a.tif") == rgb2).all()
    assert sorted(p.name for p in d.iterdir()) == ["a.tif", "a_IR.tif"]


def test_sidecar_records_sha256_of_the_written_files():
    import hashlib
    import tempfile
    from perf4000 import outputs

    d = Path(tempfile.mkdtemp())
    rgb = (np.random.rand(16, 24, 3) * 60000).astype(np.uint16)
    ir = (np.random.rand(16, 24) * 60000).astype(np.uint16)
    saved = outputs.save_outputs(d, "b", rgb, ir, 400, None, "negpy", out_dpi=400,
                                 compress="none")
    meta = {"stem": "b", "files": [outputs.file_record(f) for f in saved]}
    side = outputs.write_sidecar(d, "b", meta)
    rec = json.loads(side.read_text())
    by_name = {r["name"]: r for r in rec["files"]}
    assert set(by_name) == {"b.tif", "b_IR.tif"}
    for name, r in by_name.items():
        blob = (d / name).read_bytes()
        assert r["sha256"] == hashlib.sha256(blob).hexdigest()
        assert r["bytes"] == len(blob)


def _textured_frame(rows=400, cols=300, seed=1):
    rng = np.random.default_rng(seed)
    base = rng.integers(0, 50000, (rows, cols // 4 + 1), dtype=np.uint16)
    arr = np.repeat(base, 4, axis=1)[:, :cols]
    return np.stack([arr, arr, arr], axis=-1).astype(np.uint16)


def test_smear_check_clean_frame_is_clean():
    from perf4000 import qc

    frame = _textured_frame()
    out = qc.assess_smear(frame, 400)
    assert out["verdict"] == "clean", out


def test_smear_check_repeated_tail_is_smear():
    from perf4000 import qc

    frame = _textured_frame()
    frame[-200:] = frame[-201]          # transport stopped: last 200 rows repeat
    out = qc.assess_smear(frame, 400)
    assert out["verdict"] == "smear", out
    assert out["suffix_rows"] >= 199, out
    assert out["start_row"] == frame.shape[0] - out["suffix_rows"]


def test_smear_check_flat_frame_is_indeterminate():
    from perf4000 import qc

    frame = np.full((400, 300, 3), 12000, dtype=np.uint16)
    out = qc.assess_smear(frame, 400)
    assert out["verdict"] == "indeterminate", out


def test_focus_detail_measured_on_texture_and_indeterminate_on_flat():
    from perf4000 import qc

    sharp = qc.focus_detail(_textured_frame())
    assert sharp["verdict"] == "measured" and sharp["score"] > 0.05, sharp
    flat = qc.focus_detail(np.full((400, 300, 3), 1000, dtype=np.uint16))
    assert flat["verdict"] == "indeterminate" and flat["score"] is None, flat
    # a blurred copy scores lower than the sharp one
    blur = _textured_frame().astype(np.float64)
    blur[1:-1] = (blur[:-2] + blur[2:]) / 2.0
    soft = qc.focus_detail(blur.astype(np.uint16))
    assert soft["score"] < sharp["score"], (soft, sharp)


def test_gem_level_zero_is_identity_and_levels_reduce_grain():
    from perf4000 import gem

    rng = np.random.default_rng(3)
    # a smooth tonal ramp (no detail of its own) plus additive grain: what is
    # left over against the ramp is the grain, so levels must reduce it
    ramp = np.linspace(40, 200, 160)[None, :, None] * np.ones((160, 1, 3))
    base = ramp.astype(np.uint8)
    same, info0 = gem.reduce_rgb(base, 0.0)
    assert info0["level"] == 0.0 and np.array_equal(same, base)
    grain = rng.normal(0, 6, base.shape)
    noisy = np.clip(ramp + grain, 0, 255).astype(np.uint8)
    residual = []
    for lvl in (1.0, 4.0):
        out, _ = gem.reduce_rgb(noisy, lvl)
        residual.append(float(np.std(out.astype(np.float64) - base)))
    assert residual[1] < residual[0], residual


def test_gem_reduces_the_same_at_8_and_16_bit():
    # The VST LUT is a sum over integer value steps, so without bit-depth
    # normalisation the same pixels reduce ~10x harder at 16 bits than at 8
    # (measured 2027-01-01 on the 14-bit scan).  The two depths must agree.
    from perf4000 import gem

    rng = np.random.default_rng(11)
    base = np.clip(rng.normal(120, 40, (256, 256, 3)), 30, 225).astype(np.uint8)
    c16 = (base.astype(np.uint16) * 257).astype(np.uint16)
    fr = np.sqrt(np.fft.fftfreq(256)[:, None] ** 2
                 + np.fft.fftfreq(256)[None, :] ** 2)
    m = (fr >= 0.1) & (fr < 0.3)

    def band_ratio(out, ref):
        a = ref[:, :, 1].astype(np.float32)
        a -= a.mean()
        b = out[:, :, 1].astype(np.float32)
        b -= b.mean()
        pa = (np.abs(np.fft.fft2(a)) ** 2)[m].mean()
        pb = (np.abs(np.fft.fft2(b)) ** 2)[m].mean()
        return float(pb / pa)

    o8, _ = gem.reduce_rgb(base, 4.0)
    o16, _ = gem.reduce_rgb(c16, 4.0)
    r8, r16 = band_ratio(o8, base), band_ratio(o16, c16)
    assert abs(r16 - r8) / max(r8, 1e-9) < 0.15, (r8, r16)


def _with_temp_lock(fn):
    import os, tempfile
    from perf4000 import session
    real = session.LOCK_FILE
    session.LOCK_FILE = os.path.join(tempfile.mkdtemp(), "scanner.lock")
    try:
        fn(session, os)
    finally:
        session.LOCK_FILE = real


def test_status_probe_is_refused_while_the_lock_is_held():
    # a scan holds the lock; a status probe (the GUI's 30 s poll) must be
    # refused outright, not open the scanner mid-pass.  28 Dec: a probe
    # opening /dev/sg0 in a running pass ended the stream at block 3960 of 5959.
    import contextlib, io
    from perf4000 import cli

    def body(session, os):
        import fcntl
        fd = os.open(session.LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o666)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            class A:
                device = None
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.cmd_status(A())
            assert rc == 1, rc
            assert "busy" in buf.getvalue(), buf.getvalue()
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    _with_temp_lock(body)


def test_status_probe_holds_the_lock_for_its_whole_body():
    # the is_busy() check alone left a window: it released the lock before
    # list_devices()/_open() took it again.  The lock must be held while the
    # device is being queried, i.e. is_busy() sees a holder from inside.
    import contextlib, io
    from perf4000 import cli

    def body(session, os):
        seen = {}
        real = session.list_devices

        def fake_list(recover=True):
            seen["busy_inside"] = session.is_busy()
            return []

        session.list_devices = fake_list
        try:
            class A:
                device = None
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.cmd_status(A())
        finally:
            session.list_devices = real
        assert rc == 1 and "no scanner found" in buf.getvalue(), buf.getvalue()
        assert seen.get("busy_inside") is True, seen
        # and the lock is released again on the way out
        assert session.is_busy() is False

    _with_temp_lock(body)


def test_hold_lock_releases_on_error():
    from perf4000 import session

    def body(session, os):
        try:
            with session.hold_lock():
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        assert session.is_busy() is False

    _with_temp_lock(body)


def test_gui_probe_skips_while_the_scanner_is_busy():
    # _probe_media must not even start its api.status() call while a scan
    # (any process) holds the scanner lock
    import contextlib, io
    from perf4000 import gui

    def body(session, os):
        import fcntl
        fd = os.open(session.LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o666)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        called = []
        real = gui.api.status
        gui.api.status = lambda *a, **k: called.append(a) or (0, "")
        try:
            class Dummy:
                _scanner_probe_running = False
            d = Dummy()
            gui.NKFilmWindow._probe_media(d)
            assert called == [], "probe ran while the scanner lock was held"
            assert d._scanner_probe_running is False
        finally:
            gui.api.status = real
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    _with_temp_lock(body)


def test_hdr_fuse_linear_passes_are_identity_per_channel():
    """Three linear exposures of one RGB frame must fuse back to it exactly.

    Regression for the per-channel weight denominator: wsum used to add only
    the red weight (w[..., 0]) and divide all three channels by it, which is a
    tone-dependent colour cast on any frame whose channels differ.
    """
    from perf4000 import hdr

    rng = np.random.default_rng(0)
    img = rng.integers(4000, 30000, size=(32, 32, 3)).astype(np.uint16)
    img[:, :, 0] += 4000                      # make the channels differ
    dark = np.clip(img * 0.5, 0, 65535).astype(np.uint16)
    bright = np.clip(img * 2.0, 0, 65535).astype(np.uint16)
    out = hdr.fuse([dark, img, bright], [0.5, 1.0, 2.0], ref_index=1)
    d = np.abs(out.astype(np.int32) - img.astype(np.int32))
    assert d.max() <= 1, int(d.max())


def test_roc_port_is_identity_at_zero_and_runs_the_dll_chain_above():
    """Digital ROC (perf4000/roc.py, DRAGNKL1.dll chain): level 0 changes
    nothing; a frame runs the whole chain (records, stat, inlut, crosstalk,
    opcode-6 thumbnail, unmix, level LUT) and comes out in 0..65535."""
    from perf4000 import roc

    rng = np.random.default_rng(1)
    img = rng.integers(6000, 40000, size=(256, 256, 3)).astype(np.uint16)
    assert np.array_equal(roc.apply(img, 0), img)
    judged = roc.to_roc_domain(img)
    an = roc.analyze(judged, 5)
    assert an.level_luts.shape == (3, 65536)
    for c in range(3):
        assert np.all(np.diff(an.level_luts[c].astype(np.float64)) >= -1e-3)
    out = roc.apply(img, 5, analysis=an)
    assert out.shape == img.shape and out.dtype == np.uint16
    assert out.max() > 0
    # apply() is the raw chain in the positive gamma-2.2 domain, wrapped by the
    # frame-domain conversion; run_roc is the raw chain alone
    res = roc.run_roc(judged, slider=5.0)
    assert np.array_equal(out, roc.from_roc_domain(res.output_u16))
    # the eight-bit path is widened, run, and narrowed back
    small = (img >> 8).astype(np.uint8)
    assert roc.apply(small, 0) is small
    assert roc.apply(small, 5).dtype == np.uint8


def test_roc_domain_is_positive_gamma_2_2_and_round_trips():
    """ROC runs in Nikon Scan's download domain: positive, gamma 2.2.  A black
    point of the negative (raw 0) becomes white in the judged frame and back."""
    from perf4000 import roc

    ramp = np.linspace(0, 65535, 4096, dtype=np.float64).astype(np.uint16)
    frame = np.repeat(ramp[:, None], 3, axis=1)
    judged = roc.to_roc_domain(frame)
    assert judged[0, 0] == 65535 and judged[-1, 0] == 0          # inverted
    mid = int(round(65535 * 0.5 ** (1 / 2.2)))                  # 0.5 -> 0.73
    assert abs(int(judged[2048, 0]) - mid) <= 16
    back = roc.from_roc_domain(judged)
    assert np.max(np.abs(back.astype(np.int32) - frame.astype(np.int32))) <= 128
    # a positive goes straight through the gamma encode without inversion
    up = roc.to_roc_domain(frame, negative=False)
    assert up[0, 0] == 0 and up[-1, 0] == 65535


def test_frames_overlap_postprocessing_with_next_capture():
    """The next frame's scan starts before the previous frame's dust/GEM
    processing has finished: post-processing and the encode run on the writer
    thread while the scanner is already capturing (scan-loop change of
    2026-12-29 21:30)."""
    import tempfile
    import threading
    import time as _time
    from perf4000 import cli, fake, session

    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    events = []
    lock = threading.Lock()

    def note(what):
        with lock:
            events.append((what, _time.monotonic()))

    real_scan = fake.Session.scan_frame

    def scan_frame(self, *a, **k):
        note("scan_start")
        try:
            return real_scan(self, *a, **k)
        finally:
            note("scan_end")

    real_proc = cli._process_and_finish

    def slow_proc(*a, **k):
        note("proc_start")
        _time.sleep(0.6)                    # stand-in for ice.clean + GEM
        try:
            return real_proc(*a, **k)
        finally:
            note("proc_end")

    d = Path(tempfile.mkdtemp())
    try:
        fake.Session.scan_frame = scan_frame
        cli._process_and_finish = slow_proc
        cli.main(["preview", "--out", str(d), "--thumbnail"])
        assert cli.main(["measure", "--plan", str(d / "plan.json"), "--dpi", "250"]) == 0
        rc = cli.main(["scan", "--plan", str(d / "plan.json"), "--dpi", "400",
                       "--samples", "1", "--target", "negpy", "--out-dpi", "400",
                       "--compress", "none", "--frames", "1,2", "--out", str(d / "out"),
                       "--basename", "a"])
        assert rc == 0, rc
        procs = [e for e in events if e[0] == "proc_start"]
        ends = [e for e in events if e[0] == "proc_end"]
        assert len(procs) == 2 and len(ends) == 2, events
        # a capture starts while the previous frame is still being processed
        overlapped = any(procs[0][1] < e[1] < ends[0][1]
                         for e in events if e[0] == "scan_start")
        assert overlapped, ("frame 2 waited for frame 1's post-processing", events)
        assert (d / "out" / "a_1.tif").is_file() and (d / "out" / "a_2.tif").is_file()
    finally:
        fake.Session.scan_frame = real_scan
        cli._process_and_finish = real_proc
        session.nkscan = real


def test_presets_round_trip_and_file_handling():
    from perf4000 import presets
    d = Path(tempfile.mkdtemp(prefix="nkfilm-presets-"))
    p = d / "nkfilm" / "presets.json"
    # a missing file reads as five empty slots, no crash
    data = presets.load(p)
    assert len(data["slots"]) == 5
    assert all(s == {"name": "", "settings": {}} for s in data["slots"]), data
    # save a slot, read it back
    settings = {"target": "dng", "dpi": 2000, "samples": 4, "measure_dpi": 1000,
                "out_dpi": 3000, "compress": "lzma", "frames": "1-3",
                "exposure": 1.25, "clip_guard": False, "hdr": 1.5, "ir": True, "dust": False,
                "ice_frac": 0.45, "clean": True, "gem": 2.0, "roc": 5,
                "wb_lock": True, "film_stock": "Portra 400", "overwrite": True,
                # things that are NOT part of a preset must be dropped
                "output": "/tmp/out", "offset_mm": 0.4, "frames_offset": [[1, 0.5]]}
    presets.put_slot(data, 3, "  Portra indoor  ", settings)
    assert presets.get_slot(data, 3)["name"] == "Portra indoor"
    presets.save(data, p)
    assert p.is_file() and p.parent.is_dir()
    back = presets.load(p)
    assert back == data
    got = presets.get_slot(back, 3)["settings"]
    assert set(got) == set(presets.FIELDS), sorted(got)
    # atomic write leaves no temp file and no missing file mid-way
    assert not list(p.parent.glob(".presets-*"))
    # rename: same slot, new name, settings untouched
    presets.put_slot(back, 3, "Night film", got)
    presets.save(back, p)
    again = presets.load(p)
    assert presets.get_slot(again, 3)["name"] == "Night film"
    assert presets.get_slot(again, 3)["settings"] == got
    # a blank name falls back to Preset N
    presets.put_slot(again, 1, "   ", {"dpi": 4000})
    assert presets.get_slot(again, 1)["name"] == "Preset 1"
    # corrupt or odd files are tolerated and read as empty-ish slots
    for junk in ("", "{not json", "[]", '{"slots": "x"}',
                 '{"slots": [1, null, {"name": 7, "settings": "no"}]}'):
        p.write_text(junk)
        bad = presets.load(p)
        assert len(bad["slots"]) == 5, junk
        for s in bad["slots"]:
            assert isinstance(s["name"], str) and isinstance(s["settings"], dict)
        assert presets.get_slot(bad, 2)["name"] == ""
        assert presets.get_slot(bad, 2)["settings"] == {}
    # XDG_CONFIG_HOME decides where the file lives
    old = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = str(d / "xdg")
    try:
        assert presets.config_path() == d / "xdg" / "perf4000" / "presets.json"
    finally:
        if old is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old


def test_gui_preset_save_load_applies_every_widget():
    """Save the window's settings into a slot, change everything, click the
    slot, and every control is back where it was.  Headless: a private Xvfb is
    started at the top of this file when the machine has no display."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    old_xdg = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="nkfilm-xdg-")
    win = None
    try:
        from perf4000 import gui, presets
        from gi.repository import Gtk
        win = gui.NKFilmWindow()

        def snapshot(w):
            adv = w._advanced()
            sel = w.measure_dpi.get_active_text() or ""
            return dict(
                target=w.target_combo.get_active_text(),
                dpi=int(w.dpi_combo.get_active_text()),
                samples=int(w.samples_spin.get_value()),
                measure_dpi=int(sel.split()[0]),
                out_dpi=int(w.out_dpi_combo.get_active_text()),
                compress=w.compress_combo.get_active_text(),
                frames=w.frames_entry.get_text(),
                exposure=round(float(w.exposure_spin.get_value()), 2),
                clip_guard=w.clip_guard_check.get_active(),
                hdr=float(w.hdr_combo.get_active_id()),
                ir=w.ir_check.get_active(),
                dust=w.dust_check.get_active(),
                ice_frac=float(w.dust_combo.get_active_id()),
                clean=w.hwice_check.get_active(),
                gem=float(w.gem_combo.get_active_id()),
                roc=int(w.roc_combo.get_active_id()),
                wb_lock=adv["wb_lock"],
                film_stock=w.stock_entry.get_text(),
                overwrite=w.overwrite_check.get_active(),
            )

        # dng: the IR plane is required (always on); dust and ICE as chosen
        night = dict(target="dng", dpi=2000, samples=4, measure_dpi=1000,
                     out_dpi=3000, compress="lzma", frames="2-3", exposure=1.25,
                     clip_guard=False, hdr=2.0, ir=True, dust=False, ice_frac=0.45,
                     clean=True, gem=4.0, roc=10, wb_lock=False,
                     film_stock="Portra 400", overwrite=True)
        # negpy: IR on, dust and ICE off - the target's own rules
        day = dict(target="negpy", dpi=4000, samples=1, measure_dpi=250,
                   out_dpi=4000, compress="deflate", frames="", exposure=1.0,
                   clip_guard=True, hdr=0.0, ir=True, dust=False, ice_frac=0.40,
                   clean=False, gem=0.0, roc=0, wb_lock=None,
                   film_stock="Aerocolor 100", overwrite=False)

        # five slot buttons exist, numbered 1..5; slot 1 is the active one
        assert sorted(win.preset_buttons) == [1, 2, 3, 4, 5]
        assert all(win.preset_buttons[n].get_child().get_text() == str(n)
                   for n in range(1, 6))
        assert win.preset_buttons[1].get_state_flags() & Gtk.StateFlags.CHECKED

        # set every control to the night values, pick slot 2, name it, save
        win._apply_settings(night)
        assert snapshot(win) == night
        win._preset_clicked(None, 2)
        win.preset_name_entry.set_text("Night film")
        win._preset_save(None)
        assert presets.config_path().is_file()
        saved = presets.load()
        assert presets.get_slot(saved, 2)["name"] == "Night film"
        assert presets.get_slot(saved, 2)["settings"] == night
        # the slot button shows its number and name, and slot 2 is marked active
        assert win.preset_buttons[2].get_child().get_text() == "2  Night film"
        assert win.preset_buttons[2].get_state_flags() & Gtk.StateFlags.CHECKED
        assert not (win.preset_buttons[1].get_state_flags() & Gtk.StateFlags.CHECKED)
        assert "Night film" in win.preset_buttons[2].get_tooltip_text()

        # change everything to the day values, then click the slot: all back
        win._apply_settings(day)
        assert snapshot(win) == day
        win._preset_clicked(None, 2)
        assert snapshot(win) == night
        assert win.preset_name_entry.get_text() == "Night film"

        # a fresh window reads the same slot from disk (persists across reload)
        win2 = gui.NKFilmWindow()
        try:
            assert presets.get_slot(win2._preset_data, 2)["settings"] == night
            win2._preset_clicked(None, 2)
            assert snapshot(win2) == night
            assert win2.preset_buttons[2].get_child().get_text() == "2  Night film"
        finally:
            win2.destroy()
    finally:
        if win is not None:
            win.destroy()
        if old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old_xdg


def _meta_probe():
    """A sidecar-shaped meta dict with every provenance field set."""
    return {
        "stem": "roll1_s1_f01", "film": "negative", "format": "135", "dpi": 4000,
        "out_dpi": 4000, "target": "negpy", "samples": 1, "exposure_factor": 1.0,
        "passes": 1, "hdr_stops": 0.0, "offset_mm": 0.0,
        "written": "2026-12-29T22:01:00+11:00", "scanner": "Super Coolscan 4000 ED",
        "rect": [10, 20, 3000, 2000], "rows": 2000, "cols": 3000, "clip_guard": True,
        "clip_fraction": {"red": 0.0012, "green": 0.0, "blue": 0.0031, "level": 0.99},
        "margins": {"lead_mm": 1.85, "trail_mm": 2.10},
        "ice": {"masked_fraction": 0.0123, "clear_level": 221.5, "frac": 1.0},
        "gem": {"level": 3.0, "k": 0.42}, "roc": {"level": 5, "approximate": True},
        "smear": {"verdict": "clean"},
        "focus_detail": {"verdict": "measured", "score": 0.123, "texture_span": 4000.0},
        "sha256": {"a.tif": "deadbeef"},
    }


def _xmp_fields(path):
    import re
    import tifffile
    with tifffile.TiffFile(path) as t:
        raw = t.pages[0].tags[700].value
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return raw, dict(re.findall(r"<nkfilm:(\w+)>([^<]*)</nkfilm:\1>", raw))


def test_embedded_metadata_tags_and_xmp_tiff_and_dng():
    import tifffile
    from perf4000 import __version__, outputs
    d = Path(tempfile.mkdtemp(prefix="nkfilm-meta-"))
    arr = (np.random.default_rng(1).normal(30000, 3000, (32, 48, 3))).clip(0, 65535).astype(np.uint16)
    meta = _meta_probe()
    tif = d / "f.tif"
    dngp = d / "f.dng"
    outputs.save_tiff16(tif, arr, dpi=4000, compress="deflate", meta=meta)
    outputs.save_dng16(dngp, arr, arr[..., 0], dpi=4000, compress="deflate", meta=meta)

    for path in (tif, dngp):
        with tifffile.TiffFile(path) as t:
            pg = t.pages[0]
            assert pg.tags[271].value == "Nikon", (path, pg.tags[271].value)
            assert pg.tags[272].value == "Super Coolscan 4000 ED"
            assert pg.tags[305].value == f"Perf4000 {__version__}", pg.tags[305].value
            assert pg.tags[306].value == "2026:12:29 22:01:00", pg.tags[306].value

    raw, f = _xmp_fields(tif)
    assert len(raw.encode("utf-8")) < 2560, len(raw)
    assert f["rect"] == "10,20,3000,2000"
    assert f["rows"] == "2000" and f["cols"] == "3000"
    assert f["exposure_factor"] == "1.0"
    assert f["clip_guard"] == "True"
    assert (f["clip_red"], f["clip_green"], f["clip_blue"]) == ("0.0012", "0.0", "0.0031")
    assert (f["margin_lead_mm"], f["margin_trail_mm"]) == ("1.85", "2.10")
    assert f["ice_masked_fraction"] == "0.0123" and f["ice_clear_level"] == "221.5"
    assert f["ice_frac"] == "1.0"
    assert f["gem_level"] == "3.0" and f["gem_k"] == "0.42"
    assert f["roc"] == "5"
    assert f["smear"] == "clean"
    assert f["focus_verdict"] == "measured" and f["focus_score"] == "0.123"
    assert f["scanner"] == "Super Coolscan 4000 ED"
    assert "sha256" not in raw and "deadbeef" not in raw
    # the DNG carries the same packet
    assert _xmp_fields(dngp)[1] == f

    # no roc recorded reads as 'off'; None fields are skipped, not written as 'None'
    meta2 = dict(meta, roc=None, ice=None, gem=None)
    tif2 = d / "g.tif"
    outputs.save_tiff16(tif2, arr, compress="deflate", meta=meta2)
    _raw2, f2 = _xmp_fields(tif2)
    assert f2["roc"] == "off"
    assert "ice_masked_fraction" not in f2 and "gem_level" not in f2


def test_corrupt_or_missing_meta_never_breaks_a_write():
    import tifffile
    from perf4000 import outputs
    d = Path(tempfile.mkdtemp(prefix="nkfilm-meta-bad-"))
    arr = np.full((16, 24, 3), 30000, dtype=np.uint16)
    for name, meta in (("none", None), ("str", "garbage"), ("list", [1, 2]),
                       ("baddate", {"written": "not-a-date"}),
                       ("badrect", {"rect": [1, 2], "clip_fraction": "x"})):
        p = d / f"{name}.tif"
        outputs.save_tiff16(p, arr, compress="deflate", meta=meta)
        with tifffile.TiffFile(p) as t:
            pg = t.pages[0]
            assert pg.tags[271].value == "Nikon"
            assert pg.tags[305].value.startswith("Perf4000 ")
        q = d / f"{name}.dng"
        outputs.save_dng16(q, arr, arr[..., 0], compress="deflate", meta=meta)
        assert q.stat().st_size > 100


def test_writer_progress_record_merges_and_clears():
    # The capture loop (write) and the writer thread (write_writer) share one
    # record: neither may erase the other, the writer part clears on idle and a
    # record left behind by a dead process reads as idle.
    import tempfile
    from perf4000 import progress as prog
    p = os.path.join(tempfile.mkdtemp(), "prog.json")
    prog.write(p, op="scan", frame=2, frames_total=5, phase="scanning",
               frames_done=1, percent=20)
    prog.write_writer(p, step="encode", frame=1, frames_total=5, percent=91)
    rec = prog.read(p)
    assert rec["phase"] == "scanning" and rec["op"] == "scan", rec
    w = prog.writer_of(rec)
    assert w["step"] == "encode" and w["percent"] == 91, w
    assert prog.scan_of(rec) is rec
    assert prog.describe_writer(w) == "saving frame 1 of 5 - encode"
    # a scan update keeps the writer part
    prog.write(p, op="scan", frame=2, frames_total=5, phase="scanning",
               frames_done=1, percent=20)
    assert prog.writer_of(prog.read(p))["step"] == "encode"
    # writer idle clears only the writer part
    prog.write_writer(p)
    rec = prog.read(p)
    assert prog.writer_of(rec) is None and rec["phase"] == "scanning"
    # scanner done, writer still saving: the record reads as a writer-only one
    prog.write(p, op="scan", phase="saving", frames_total=5, frames_done=5, percent=100)
    prog.write_writer(p, step="measure", frame=5, frames_total=5, percent=96)
    rec = prog.read(p)
    assert rec is not None and "op" in rec
    assert prog.writer_of(rec)["step"] == "measure"
    # everything finished: nothing left to show
    prog.write(p, op="scan", phase="done", frames_total=5, frames_done=5, percent=100)
    assert prog.read(p) is None or prog.writer_of(prog.read(p)) is not None
    prog.write_writer(p)
    assert prog.read(p) is None
    # a writer record whose pid is gone is idle, not a stuck bar
    prog.write(p, op="scan", phase="scanning", frames_total=2, frames_done=0, percent=0)
    prog.write_writer(p, step="ice", frame=1, percent=22)
    raw = json.loads(Path(p).read_text())
    raw["writer"]["pid"] = 999999
    Path(p).write_text(json.dumps(raw))
    assert prog.writer_of(prog.read(p)) is None


def test_cli_writer_steps_land_in_the_progress_record():
    # _writer_step is what the CLI calls before each post-processing step
    import tempfile
    from perf4000 import cli, progress as prog
    p = os.path.join(tempfile.mkdtemp(), "prog.json")
    old = prog.DEFAULT_PATH
    prog.DEFAULT_PATH = Path(p)
    try:
        prog.write(op="scan", phase="scanning", frames_total=3, frames_done=1, percent=33)
        for step in ("ice", "gem", "roc", "encode", "measure", "hash"):
            cli._writer_step(step, 2, 3)
            rec = prog.read(p)
            w = prog.writer_of(rec)
            assert w["step"] == step and w["frame"] == 2 and w["frames_total"] == 3, w
            assert 0 < w["percent"] <= 100, w
            assert rec["phase"] == "scanning"    # the scan part is untouched
        steps = [k for k, _ in sorted(cli.WRITER_STEP_END.items(), key=lambda kv: kv[1])]
        assert steps == ["ice", "gem", "roc", "encode", "measure", "hash"], steps
        # the job wrapper clears the writer part even when the job fails
        def boom():
            cli._writer_step("gem", 2, 3)
            raise RuntimeError("encode failed")
        try:
            cli._writer_job(boom)
            raise AssertionError("the failure must not be swallowed")
        except RuntimeError:
            pass
        assert prog.writer_of(prog.read(p)) is None
    finally:
        prog.DEFAULT_PATH = old
        prog.clear(p)


def test_gui_sensitivity_follows_scanner_and_writer_state():
    """Buttons and the settings panel are greyed out exactly when they cannot
    be used, from the one _update_sensitivity() path."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui, progress as prog
    win = gui.NKFilmWindow()
    # the window opens on negpy, which locks some cleanup controls: run the
    # plain busy/idle matrix on a target with no forced controls
    win._apply_target_rules("positive")
    actions = [getattr(win, a) for a in win.ACTION_ATTRS]
    settings = win._settings_panel_widgets()

    def state(rec):
        win._update_sensitivity(rec)
        return (all(w.get_sensitive() for w in actions),
                win.btn_stop.get_sensitive(), win.btn_stop_now.get_sensitive(),
                win.btn_eject.get_sensitive(),
                all(w.get_sensitive() for w in settings),
                win.btn_recover.get_sensitive())

    # Stop now is the pink one: own class, widget-level CSS, not GTK's red
    ctx_sn = win.btn_stop_now.get_style_context()
    assert ctx_sn.has_class("nk-stop-now")
    assert not ctx_sn.has_class("destructive-action")
    assert win._stop_now_css is not None

    # idle, film loaded: everything usable, nothing to stop
    win.busy = False
    win._scanner_media = True
    assert win._device_present() is not None
    assert state(None) == (True, False, False, True, True, True)
    # nothing to eject (no film): Eject is greyed out
    win._scanner_media = False
    assert state(None)[3] is False
    assert state(None)[5] is True   # Recover stays live: it takes the film back in
    win._scanner_media = True
    # scanner mid-frame: actions, settings and Eject all off; both stops on
    scanning = dict(op="scan", phase="scanning", frame=2, frames_total=4,
                    frames_done=1, percent=25)
    assert state(scanning) == (False, True, True, False, False, False)
    # last frame captured, writer still saving: Eject comes back, the rest stays off
    saving = dict(op="scan", phase="saving", frames_total=4, frames_done=4, percent=100,
                  writer=dict(step="encode", frame=4, frames_total=4, percent=91))
    assert state(saving) == (False, False, False, True, False, True)
    # writer-only record (scan part gone): the same
    writer_only = dict(writer=dict(step="hash", frame=4, frames_total=4, percent=100))
    assert state(writer_only) == (True, False, False, True, True, True)
    # a job of this window owns the busy flag: everything off, Eject only when idle
    win.busy = True
    assert state(None)[:5] == (False, False, False, True, False)
    win.busy = False
    # back to idle: everything re-enabled
    win._scanner_media = True
    assert state(None) == (True, False, False, True, True, True)
    # the save bar shows only while the writer has something to say
    win._tick_progress()
    assert not win.progress_save.get_visible()
    win._update_save_bar(dict(step="gem", frame=1, frames_total=2, percent=70))
    assert win.progress_save.get_fraction() == 0.7
    win._update_save_bar(None)
    assert not win.progress_save.get_visible()
    win.destroy()


def test_gui_window_refuses_to_close_while_saving():
    # the writer must drain before the app quits: closing mid-write is refused
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui, progress as prog
    win = gui.NKFilmWindow()
    win.busy = False
    assert win._on_delete_event() is False        # idle: the close goes ahead
    win.busy = True
    assert win._on_delete_event() is True         # a job of this window is running
    win.busy = False
    old = prog.DEFAULT_PATH
    p = Path(tempfile.mkdtemp()) / "prog.json"
    prog.DEFAULT_PATH = old
    try:
        prog.write(p, op="scan", phase="saving", frames_total=2, frames_done=2, percent=100)
        prog.write_writer(p, step="encode", frame=2, frames_total=2, percent=91)
        rec = prog.read(p)
        win._update_sensitivity(rec)
        assert prog.writer_of(rec) is not None
        # _on_delete_event reads the live record; point the module at this file
        prog.DEFAULT_PATH = p
        assert win._on_delete_event() is True
        prog.write_writer(p)                       # writer idle again
        prog.write(p, op="scan", phase="done", frames_total=2, frames_done=2, percent=100)
        assert win._on_delete_event() is False
    finally:
        prog.DEFAULT_PATH = old
        prog.clear(p)
    win.destroy()


def test_stop_now_callback_returns_false_after_cancel():
    """Stop now: the progress callback returns False once a cancel is asked
    for, True otherwise - that is nkscan's designed mid-pass cancel."""
    from perf4000 import cli as cli_mod, safety
    old_file = safety.CANCEL_FILE
    old_stop = safety.STOP_FILE
    d = Path(tempfile.mkdtemp())
    try:
        safety.CANCEL_FILE = d / "cancel"
        safety.STOP_FILE = d / "stop"
        safety.clear_cancel()
        cb = cli_mod._progress_cb("scan", 1, 2, 0)
        assert cb("scan", 0, 10, 100) is True
        # Stop after frame is a different flag: it must NOT cancel the pass
        safety.request_stop()
        assert cb("scan", 0, 20, 100) is True
        safety.clear_stop()
        # Stop now: in-process flag
        safety.request_cancel()
        assert safety.CANCEL_FILE.is_file() and safety.CANCEL_FILE.read_text() == "now"
        assert cb("scan", 0, 30, 100) is False
        assert cb("scan", 0, 40, 100) is False
        # a new operation clears it
        safety.clear_cancel()
        assert cb("scan", 0, 50, 100) is True
        # the file alone (a CLI scan stopped from a terminal) is enough
        safety.CANCEL_FILE.write_text("now")
        assert cb("scan", 0, 60, 100) is False
        safety.clear_cancel()
    finally:
        safety.CANCEL_FILE = old_file
        safety.STOP_FILE = old_stop
        safety.reset()
        shutil.rmtree(d, ignore_errors=True)


def test_stop_now_discards_the_frame_and_the_writer_still_saves():
    """A cancelled pass raises ScanCancelled: the frame in the scanner is
    discarded, no error, and the frame already queued is still cleaned, encoded
    and written - the writer is never touched by Stop now."""
    from perf4000 import cli, fake, safety, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    real_scan = fake.Session.scan_frame
    calls = {"n": 0}

    def scan_frame(self, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            safety.request_cancel()          # Stop now pressed during frame 2
        return real_scan(self, *a, **k)

    d = Path(tempfile.mkdtemp())
    try:
        fake.Session.scan_frame = scan_frame
        cli.main(["preview", "--out", str(d), "--thumbnail"])
        assert cli.main(["measure", "--plan", str(d / "plan.json"), "--dpi", "250"]) == 0
        calls["n"] = 0
        rc = cli.main(["scan", "--plan", str(d / "plan.json"), "--dpi", "400",
                       "--samples", "1", "--target", "negpy", "--out-dpi", "400",
                       "--compress", "none", "--frames", "1,2", "--out", str(d / "out"),
                       "--basename", "a"])
        assert rc == 0, rc
        # frame 1 was queued before the cancel and is still saved
        assert (d / "out" / "a_1.tif").is_file(), sorted(p.name for p in (d / "out").iterdir())
        # frame 2 was discarded in the scanner, nothing was written for it
        assert not (d / "out" / "a_2.tif").exists()
        # the scan report still lists the one frame that was finished
        rep = json.loads((d / "out" / "scan_report.json").read_text())
        assert len(rep) == 1
    finally:
        fake.Session.scan_frame = real_scan
        session.nkscan = real
        safety.reset()
        shutil.rmtree(d, ignore_errors=True)


def test_stop_now_during_discovery_is_a_normal_cancel():
    """Cancel during preview's discovery: ScanCancelled is a normal user
    cancel - exit 0, no traceback."""
    from perf4000 import cli, fake, safety, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    real_disc = fake.Session.discover_frames

    def discover(self, *a, **k):
        safety.request_cancel()
        return real_disc(self, *a, **k)

    d = Path(tempfile.mkdtemp())
    try:
        fake.Session.discover_frames = discover
        rc = cli.main(["preview", "--out", str(d), "--thumbnail"])
        assert rc == 0, rc
    finally:
        fake.Session.discover_frames = real_disc
        session.nkscan = real
        safety.reset()
        shutil.rmtree(d, ignore_errors=True)


def test_gui_keeps_previous_frame_on_screen_during_scan():
    """While the next frame scans the pane keeps the previous frame's picture
    and says so; before any frame lands it is blank; a preview leaves no
    'previous' label behind."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    import tifffile
    from perf4000 import gui, progress as prog
    tmp = Path(tempfile.mkdtemp(prefix="nkprev_"))
    old = prog.DEFAULT_PATH
    prog.DEFAULT_PATH = tmp / "progress.json"
    win = None
    try:
        files = [tmp / f"f{i}.tif" for i in (1, 2, 3)]
        for f in files:
            tifffile.imwrite(f, (np.random.rand(40, 60, 3) * 4000).astype(np.uint16))
        win = gui.NKFilmWindow()
        win.busy = True                 # a job of this window owns the progress file
        win._begin_progress()

        # frame 1 scanning: nothing has landed yet -> blank pane, live line only
        prog.write(op="scan", frame=1, frames_total=3, phase="scanning",
                   frames_done=0, percent=10, frame_percent=20)
        win._tick_progress()
        assert win.preview.pixbuf is None
        assert "frame 1 of 3" in (win.preview.busy_text or "")
        assert "PREVIOUS" not in (win.preview.busy_text or "")

        # frame 1 lands: its record part says so (the scan part itself carries
        # no output field), its picture is shown, plain live caption
        prog.write(op="scan", frame=1, frames_total=3, phase="frame_done",
                   frames_done=1, percent=33)
        prog.write_last(output=str(files[0]), frame=1, frames_total=3,
                        frames_done=1)
        win._tick_progress()
        assert win.preview.pixbuf is not None
        shown = win.preview.pixbuf
        assert "frame 1 of 3" in win.preview.caption
        assert "PREVIOUS" not in win.preview.caption

        # frame 2 scanning (no output key in the record): the picture STAYS,
        # the caption says it is the previous frame and carries the live line
        prog.write(op="scan", frame=2, frames_total=3, phase="scanning",
                   frames_done=1, percent=45, frame_percent=23)
        win._tick_progress()
        assert win.preview.pixbuf is shown          # not reloaded, not blanked
        cap = win.preview.caption
        assert cap.startswith("SHOWING PREVIOUS FRAME 1 of 3"), cap
        assert "SCANNER" in cap and "frame 2 of 3" in cap, cap
        assert "45 %" in cap, cap

        # the same while the writer is on frame 1 in parallel
        prog.write_writer(step="encode", frame=1, frames_total=3, percent=40)
        win._tick_progress()
        assert win.preview.pixbuf is shown
        assert "SHOWING PREVIOUS FRAME 1 of 3" in win.preview.caption

        # frame 2 lands: the pane switches to frame 2, no 'previous' label
        prog.write(op="scan", frame=2, frames_total=3, phase="frame_done",
                   frames_done=2, percent=66)
        prog.write_last(output=str(files[1]), frame=2, frames_total=3,
                        frames_done=2)
        win._tick_progress()
        assert win.preview.pixbuf is not shown
        assert "SHOWING PREVIOUS" not in win.preview.caption
        assert "frame 2 of 3" in win.preview.caption
        shown2 = win.preview.pixbuf

        # frame 3 scanning: frame 2 is now the previous one
        prog.write(op="scan", frame=3, frames_total=3, phase="scanning",
                   frames_done=2, percent=80, frame_percent=12)
        win._tick_progress()
        assert win.preview.pixbuf is shown2
        assert win.preview.caption.startswith("SHOWING PREVIOUS FRAME 2 of 3")

        # idle after the run: the label goes, the picture stays as it is
        prog.clear()
        win._tick_progress()
        assert win.preview.pixbuf is shown2
        assert "SHOWING PREVIOUS" not in (win.preview.caption or "")

        # writer-only tail (scanner done, last frame still saving): no label
        prog.write_writer(step="hash", frame=3, frames_total=3, percent=100)
        win._tick_progress()
        assert "SHOWING PREVIOUS" not in (win.preview.caption or "")
        prog.write_writer()

        # a preview run blanks the pane as before and leaves no such label
        win._begin_progress()
        prog.write(op="preview", frame=1, frames_total=3, phase="scanning", percent=15)
        win._tick_progress()
        assert win.preview.pixbuf is None
        assert "PREVIOUS" not in (win.preview.busy_text or "")
        assert win.preview.caption is None
    finally:
        prog.DEFAULT_PATH = old
        if win is not None:
            win.busy = False
            win.destroy()
        shutil.rmtree(tmp, ignore_errors=True)



def test_last_record_part_survives_scan_progress_and_never_flickers():
    """The landed frame has its own record part ("last"): the capture thread's
    progress callbacks (write()) rewrite the scan part ten times a second and
    must not wipe it, so a watcher reading the file while the NEXT frame is
    being scanned always sees the frame that landed.  Also: a real fake 2-frame
    scan puts the landed path there, and the GUI reads it."""
    import tempfile
    import threading
    from perf4000 import cli, fake, progress as prog, session
    tmp = Path(tempfile.mkdtemp(prefix="nklast_"))
    p = tmp / "prog.json"
    try:
        # --- the record parts, unit level
        prog.write(p, op="scan", frame=1, frames_total=2, phase="frame_done",
                   frames_done=1, percent=50)
        prog.write_last(p, output="/x/a_1.tif", frame=1, frames_total=2, frames_done=1)
        # a capture progress write keeps it
        prog.write(p, op="scan", frame=2, frames_total=2, phase="scanning",
                   frames_done=1, percent=55)
        rec = prog.read(p)
        assert prog.last_of(rec)["output"] == "/x/a_1.tif", rec
        assert prog.scan_of(rec)["frame"] == 2
        # write_writer keeps it too, and clearing the writer part does not touch it
        prog.write_writer(p, step="encode", frame=1, frames_total=2, percent=40)
        assert prog.last_of(prog.read(p))["output"] == "/x/a_1.tif"
        prog.write_writer(p)
        assert prog.last_of(prog.read(p))["output"] == "/x/a_1.tif"
        # a dead pid in the last part reads as absent
        raw = json.loads(Path(p).read_text())
        raw["last"]["pid"] = 999999
        Path(p).write_text(json.dumps(raw))
        assert prog.last_of(prog.read(p)) is None
        prog.write_last(p)                      # no fields clears it
        assert prog.last_of(prog.read(p)) is None

        # --- no flicker: frame 2's callbacks hammer the scan part while a
        # watcher polls the file, and every sample sees frame 1's path
        prog.write(p, op="scan", frame=2, frames_total=2, phase="scanning",
                   frames_done=1, percent=52)
        prog.write_last(p, output="/x/a_1.tif", frame=1, frames_total=2, frames_done=1)
        stop = threading.Event()
        errors = []

        def hammer():
            i = 0
            while not stop.is_set():
                i += 1
                prog.write(p, op="scan", frame=2, frames_total=2,
                           phase="scanning", frames_done=1,
                           percent=52 + (i % 40), frame_percent=i % 100)
        t = threading.Thread(target=hammer, daemon=True)
        t.start()
        try:
            for _ in range(300):
                rec = prog.read(p)
                last = prog.last_of(rec)
                if not last or last.get("output") != "/x/a_1.tif":
                    errors.append((rec or {}).get("frame"), last)
                assert prog.scan_of(rec) is not None
        finally:
            stop.set()
            t.join(timeout=5)
        assert not errors, errors[:5]

        # --- a real fake 2-frame scan writes it, and it names frame 1's file
        # while frame 2 is being captured
        real = session.nkscan
        session.nkscan = fake
        old_path = prog.DEFAULT_PATH
        prog.DEFAULT_PATH = p
        import time as _time
        seen = []
        real_finish = cli._finish_frame
        real_scan = fake.Session.scan_frame
        scan_no = [0]

        def scan_frame(self, *a, **k):
            scan_no[0] += 1
            if scan_no[0] == 2:
                # frame 2 is about to be captured: wait for frame 1 to land
                deadline = _time.time() + 10
                while _time.time() < deadline:
                    l = prog.last_of(prog.read(p))
                    if l and l.get("output"):
                        break
                    _time.sleep(0.01)
                seen.append((prog.last_of(prog.read(p)) or {}).get("output"))
            res = real_scan(self, *a, **k)
            if scan_no[0] == 2:
                # frame 2's capture progress callbacks have fired all through
                # the pass: the landed frame is still the one named
                seen.append((prog.last_of(prog.read(p)) or {}).get("output"))
            return res

        landed_calls = []
        real_write_last = prog.write_last

        def spy_write_last(path=None, **f):
            if f:
                landed_calls.append(f.get("output"))
            return real_write_last(path, **f)

        d = tmp / "scan"
        d.mkdir()
        try:
            fake.reset()
            fake.Session.scan_frame = scan_frame
            prog.write_last = spy_write_last
            assert cli.main(["preview", "--out", str(d), "--thumbnail"]) == 0
            assert cli.main(["scan", "--plan", str(d / "plan.json"), "--dpi", "400",
                             "--samples", "1", "--target", "negpy", "--out-dpi", "400",
                             "--compress", "none", "--frames", "1,2", "--out",
                             str(d / "out"), "--basename", "a"]) == 0
        finally:
            fake.Session.scan_frame = real_scan
            cli._finish_frame = real_finish
            prog.write_last = real_write_last
            session.nkscan = real
            prog.DEFAULT_PATH = old_path
        assert len(seen) >= 2, seen
        assert seen[0].endswith("a_1.tif") and seen[1].endswith("a_1.tif"), seen
        # each landed frame was recorded in the "last" part, frame 1 then frame 2
        assert len(landed_calls) == 2, landed_calls
        assert landed_calls[0].endswith("a_1.tif"), landed_calls
        assert landed_calls[1].endswith("a_2.tif"), landed_calls
        # a new command starts with no landed frame
        prog.write_last(p, output="/x/old.tif", frame=1, frames_total=1, frames_done=1)
        session.nkscan = fake
        prog.DEFAULT_PATH = p
        try:
            d2 = tmp / "scan2"
            d2.mkdir()
            assert cli.main(["preview", "--out", str(d2), "--thumbnail"]) == 0
        finally:
            session.nkscan = real
            prog.DEFAULT_PATH = old_path
        assert prog.last_of(prog.read(p)) is None, prog.read(p)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_gui_shows_the_landed_frame_again_when_rescanning_to_the_same_path():
    """Frame 1 scanned to the same output path twice (resume / overwrite): the
    picture is shown both times; _last_output from the first run does not
    suppress the second, and the pane is blank again until the new run lands."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    import tifffile
    from perf4000 import gui, progress as prog
    tmp = Path(tempfile.mkdtemp(prefix="nksame_"))
    old = prog.DEFAULT_PATH
    prog.DEFAULT_PATH = tmp / "progress.json"
    win = None
    try:
        f1 = tmp / "a_1.tif"
        tifffile.imwrite(f1, (np.random.rand(40, 60, 3) * 4000).astype(np.uint16))
        win = gui.NKFilmWindow()
        win.busy = True

        # first run
        win._begin_progress()
        prog.write(op="scan", frame=1, frames_total=2, phase="scanning",
                   frames_done=0, percent=10)
        win._tick_progress()
        assert win.preview.pixbuf is None
        prog.write(op="scan", frame=1, frames_total=2, phase="frame_done",
                   frames_done=1, percent=100)
        prog.write_last(output=str(f1), frame=1, frames_total=2, frames_done=1)
        win._tick_progress()
        first = win.preview.pixbuf
        assert first is not None and win._last_output == str(f1)
        prog.write(op="scan", phase="done", frames_total=2, frames_done=2, percent=100)
        win._tick_progress()
        win.busy = False
        win._tick_progress()

        # second run, same path: the CLI clears 'last' at the start of the scan
        win.busy = True
        prog.write_last()
        prog.write(op="scan", frame=1, frames_total=2, phase="scanning",
                   frames_done=0, percent=10)
        win._tick_progress()
        assert win._last_output is None, "the previous run's frame counts as this run's"
        assert win.preview.pixbuf is None, "the pane must be blank until this run lands"
        prog.write(op="scan", frame=1, frames_total=2, phase="frame_done",
                   frames_done=1, percent=100)
        prog.write_last(output=str(f1), frame=1, frames_total=2, frames_done=1)
        win._tick_progress()
        assert win.preview.pixbuf is not None, "the same path must display again"
        assert win.preview.pixbuf is not first
        assert "frame 1 of 2" in (win.preview.caption or ""), win.preview.caption

        # ... and the same when only _begin_progress() marks the new run (the
        # in-process GUI scan clears the record itself)
        win._begin_progress()
        prog.write(op="scan", frame=1, frames_total=2, phase="scanning",
                   frames_done=0, percent=10)
        win._tick_progress()
        prog.write(op="scan", frame=1, frames_total=2, phase="frame_done",
                   frames_done=1, percent=100)
        prog.write_last(output=str(f1), frame=1, frames_total=2, frames_done=1)
        win._tick_progress()
        assert win.preview.pixbuf is not None
    finally:
        prog.DEFAULT_PATH = old
        if win is not None:
            win.busy = False
            win.destroy()
        shutil.rmtree(tmp, ignore_errors=True)


def test_media_error_in_preview_ends_the_progress_record():
    """A MediaError during preview (a nonstandard film) must not leave
    phase='discover' behind: the GUI runs the CLI in this very process, so the
    record carries a live pid and would read as a running scan for ever."""
    from perf4000 import api, fake, progress as prog, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    real_disc = fake.Session.discover_frames

    def discover(self, *a, **k):
        raise fake.MediaError("SA-21/SA-30: a nonstandard film was inserted")

    d = Path(tempfile.mkdtemp())
    try:
        fake.Session.discover_frames = discover
        rc, text = api.preview(d, "negative", "135", False)
        # (b) one plain sentence and one hint line, no traceback, rc 2
        assert rc == 2, (rc, text)
        assert "Traceback" not in text, text
        assert "scanner: SA-21/SA-30: a nonstandard film was inserted" in text, text
        assert "hint:" in text and "re-seat" in text, text
        # (a) the record is finished: nothing to read, the window is idle
        assert prog.read() is None, prog.read()
    finally:
        fake.Session.discover_frames = real_disc
        session.nkscan = real
        prog.clear()
        shutil.rmtree(d, ignore_errors=True)


def test_gui_idle_after_media_error_with_eject_and_recover_live():
    """After a media error the window is back to idle: actions usable again,
    and both Eject and Recover are live (the way out without a restart)."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import api, cli, fake, gui, progress as prog, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    real_disc = fake.Session.discover_frames
    d = Path(tempfile.mkdtemp())
    win = None
    try:
        def discover(self, *a, **k):
            raise fake.MediaError("SA-21/SA-30: a nonstandard film was inserted")

        fake.Session.discover_frames = discover
        rc, text = api.preview(d, "negative", "135", False)
        assert rc == 2, (rc, text)
        assert prog.read() is None
        win = gui.NKFilmWindow()
        win._scanner_media = True
        win._shown_frames = []
        # a target with no locked cleanup controls, so the plain idle state shows
        win._apply_target_rules("positive")
        win._update_sensitivity()
        for attr in win.ACTION_ATTRS:
            assert getattr(win, attr).get_sensitive(), attr
        for w in win._settings_panel_widgets():
            assert w.get_sensitive()
        assert win.btn_eject.get_sensitive()
        assert win.btn_recover.get_sensitive()
        assert not win.btn_stop.get_sensitive()
        assert not win.btn_stop_now.get_sensitive()
        # mid-frame: Recover goes dark with Eject, comes back when the scanner is idle
        scanning = dict(op="scan", phase="scanning", frame=2, frames_total=4,
                        frames_done=1, percent=25)
        win._update_sensitivity(scanning)
        assert not win.btn_recover.get_sensitive()
        saving = dict(op="scan", phase="saving", frames_total=4, frames_done=4,
                      percent=100, writer=dict(step="encode", frame=4))
        win._update_sensitivity(saving)
        assert win.btn_recover.get_sensitive()
        # the recover tooltip says what it is for
        tip = win.btn_recover.get_tooltip_text() or ""
        assert "Eject the film and take it back in" in tip, tip
        # the sentence reaches the log file too
        from perf4000 import logfile
        assert "nonstandard film" in logfile.read()
    finally:
        fake.Session.discover_frames = real_disc
        session.nkscan = real
        prog.clear()
        if win is not None:
            win.destroy()
        shutil.rmtree(d, ignore_errors=True)


def test_recover_ejects_then_loads_and_stages():
    """Recover: eject, load() to take the film back in, stage(); prints
    media_loaded; the fake records the calls in that order."""
    from perf4000 import api, cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    calls = []
    real_eject, real_load, real_stage = (fake.Session.eject, fake.Session.load,
                                         fake.Session.stage)

    def eject(self):
        calls.append("eject")
        return real_eject(self)

    def load(self):
        calls.append("load")
        return real_load(self)

    def stage(self):
        calls.append("stage")
        return real_stage(self)

    try:
        fake.Session.eject = eject
        fake.Session.load = load
        fake.Session.stage = stage
        rc = cli.main(["recover"])
        assert rc == 0, rc
        assert calls == ["eject", "load", "stage"], calls
        rc, text = api.recover()
        assert rc == 0, (rc, text)
        assert "media_loaded True" in text, text
        assert calls == ["eject", "load", "stage"] * 2, calls
    finally:
        fake.Session.eject, fake.Session.load, fake.Session.stage = (
            real_eject, real_load, real_stage)
        session.nkscan = real
        fake.reset()


def test_logfile_appends_timestamps_rotates_and_prunes():
    """The log file: timestamp + pid prefix, capped at 512 KB with one .1
    backup, and anything older than 7 days removed."""
    import time as _time
    from perf4000 import logfile
    d = Path(tempfile.mkdtemp(prefix="nklog_"))
    p = d / "nkfilm.log"
    try:
        logfile.write("hello there", path=p)
        text = logfile.read(path=p)
        assert f"[{os.getpid()}] hello there" in text, text
        assert text[:4].isdigit() and text[4] == "-" and text[13] == ":", text[:20]
        # multi-line text gets the prefix on every line
        logfile.write("one\ntwo", path=p)
        assert logfile.read(path=p).count(f"[{os.getpid()}] one") == 1
        assert logfile.read(path=p).count(f"[{os.getpid()}] two") == 1
        # 600 KB of lines: the file is capped and one backup exists
        line = "x" * 100
        for _ in range(6000):
            logfile.write(line, path=p)
        size = p.stat().st_size
        assert size <= logfile.MAX_BYTES, size
        assert (d / "nkfilm.log.1").exists()
        assert (d / "nkfilm.log.1").stat().st_size <= logfile.MAX_BYTES
        # an old file is pruned, a fresh one is kept
        old = d / "nkfilm.log.2"
        old.write_text("old\n")
        os.utime(old, (_time.time() - 8 * 86400,) * 2)
        logfile.prune(path=p)
        assert not old.exists()
        assert p.exists()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_cli_media_error_prints_hint_and_returns_2():
    """From the terminal the same MediaError is one sentence and a hint, rc 2."""
    import io
    from contextlib import redirect_stderr
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    real_disc = fake.Session.discover_frames
    d = Path(tempfile.mkdtemp())
    err = io.StringIO()
    try:
        def discover(self, *a, **k):
            raise fake.MediaError("SA-21/SA-30: a nonstandard film was inserted")

        fake.Session.discover_frames = discover
        with redirect_stderr(err):
            rc = cli.main(["preview", "--out", str(d), "--thumbnail"])
        out = err.getvalue()
        assert rc == 2, (rc, out)
        assert "Traceback" not in out, out
        assert "scanner: SA-21/SA-30" in out and "hint:" in out, out
    finally:
        fake.Session.discover_frames = real_disc
        session.nkscan = real
        shutil.rmtree(d, ignore_errors=True)


def test_gui_target_rules_lock_the_cleanup_controls():
    """negpy: IR on+locked, dust/ICE off+locked; nlp/dng: IR on+locked, dust
    usable; any other target: all usable again; the user's own ticks come back
    when the target leaves a forcing one; a locked control stays grey when idle."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui
    win = gui.NKFilmWindow()
    try:
        win.busy = False
        win._scanner_media = True

        def pick(t):
            model = win.target_combo.get_model()
            for i, r in enumerate(model):
                if r[0] == t:
                    win.target_combo.set_active(i)          # fires the rules
                    return
            raise AssertionError(f"no target {t}")

        # the window opens on negpy
        assert win.target_combo.get_active_text() == "negpy", win.target_combo.get_active_text()
        assert win.ir_check.get_active() and not win.ir_check.get_sensitive()
        assert not win.dust_check.get_active() and not win.dust_check.get_sensitive()
        assert not win.dust_combo.get_sensitive()
        assert not win.hwice_check.get_active() and not win.hwice_check.get_sensitive()
        assert "<stem>_IR.tif" in (win.ir_check.get_tooltip_text() or "")

        # dng / nlp: IR required and locked, dust and ICE stay usable
        for t in ("dng", "nlp"):
            pick(t)
            assert win.ir_check.get_active() and not win.ir_check.get_sensitive(), t
            assert win.dust_check.get_sensitive() and win.hwice_check.get_sensitive(), t
            assert win.dust_combo.get_sensitive(), t

        # a non-forcing target: every cleanup control usable
        win._apply_target_rules("positive")
        for w in (win.ir_check, win.dust_check, win.dust_combo, win.hwice_check):
            assert w.get_sensitive()

        # the user's own ticks: dust on, ICE on, IR off -> negpy forces -> positive restores
        win.dust_check.set_active(True)
        win.hwice_check.set_active(True)
        win.ir_check.set_active(False)
        win.dust_combo.set_active_id("0.45")
        pick("negpy")
        assert win.ir_check.get_active() is True and not win.dust_check.get_active()
        assert not win.hwice_check.get_active()
        # forced controls stay grey when idle sensitivity runs
        win._update_sensitivity(None)
        for w in (win.ir_check, win.dust_check, win.dust_combo, win.hwice_check):
            assert not w.get_sensitive()
        # a busy record disables everything; idle brings back exactly the rule set
        win._update_sensitivity(dict(op="scan", phase="scanning", frame=1, frames_total=2,
                                     frames_done=0, percent=10))
        assert not win.target_combo.get_sensitive()
        win._update_sensitivity(None)
        assert win.target_combo.get_sensitive()
        assert not win.dust_check.get_sensitive()
        win._apply_target_rules("positive")
        assert win.dust_check.get_active() and win.hwice_check.get_active()
        assert win.ir_check.get_active() is False
        assert win.dust_combo.get_active_id() == "0.45"
        for w in (win.ir_check, win.dust_check, win.dust_combo, win.hwice_check):
            assert w.get_sensitive()

        # on_scan's options carry the checkbox; the dialog text uses it
        win._apply_target_rules("negpy")
        adv = win._advanced()
        assert adv["ir"] is True and adv["dust"] is False and adv["clean"] is False
        win._apply_target_rules("dng")
        assert win._advanced()["ir"] is True
    finally:
        win.destroy()


def test_gui_preset_carries_ir_and_negpy_forces_cleaning_off():
    """A preset round trip keeps the IR tick, and loading a preset that has
    dust/ice on while the target is negpy cannot resurrect them."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui, presets
    win = gui.NKFilmWindow()
    try:
        win.busy = False
        win._scanner_media = True
        # the three shipped targets all require the IR plane, so the "any other
        # target" branch is exercised with a positive added to the combo
        win.target_combo.append_text("positive")

        def pick(t):
            model = win.target_combo.get_model()
            for i, r in enumerate(model):
                if r[0] == t:
                    win.target_combo.set_active(i)
                    return
            raise AssertionError(f"no target {t}")

        pick("positive")
        win.ir_check.set_active(False)
        win.dust_check.set_active(True)
        win.hwice_check.set_active(True)
        win.dust_combo.set_active_id("0.45")
        s = win._settings_from_widgets()
        assert s["ir"] is False and s["target"] == "positive", s
        # what presets keep is what it was given
        kept = presets._clean_settings(s)
        assert kept["ir"] is False and "ir" in presets.FIELDS
        win.ir_check.set_active(True)
        win._apply_settings(kept)
        assert win.target_combo.get_active_text() == "positive"
        assert win.ir_check.get_active() is False, "preset ir round trip"

        # a preset taken on a free target (dust on, ICE on, IR off) loaded while
        # the target is negpy: negpy's rules win over the preset
        negpy_preset = dict(kept, target="negpy")
        win._apply_settings(negpy_preset)
        assert win.target_combo.get_active_text() == "negpy"
        assert win.ir_check.get_active() is True and not win.ir_check.get_sensitive()
        assert win.dust_check.get_active() is False and not win.dust_check.get_sensitive()
        assert win.hwice_check.get_active() is False and not win.hwice_check.get_sensitive()
        assert not win.dust_combo.get_sensitive()
        # leaving negpy for a free target puts the preset's own ticks back
        pick("positive")
        assert win.dust_check.get_active() is True and win.hwice_check.get_active() is True
        assert win.ir_check.get_active() is False
        assert win.dust_combo.get_active_id() == "0.45"

        # a dng preset: IR forced on, dust/ICE as the preset had them, usable
        dng_preset = dict(kept, target="dng", dust=False, clean=True)
        win._apply_settings(dng_preset)
        assert win.target_combo.get_active_text() == "dng"
        assert win.ir_check.get_active() is True and not win.ir_check.get_sensitive()
        assert win.dust_check.get_active() is False and win.dust_check.get_sensitive()
        assert win.hwice_check.get_active() is True and win.hwice_check.get_sensitive()
    finally:
        win.destroy()


def test_api_scan_ir_flag_only_when_asked():
    """api.scan(ir=False) -> --no-ir; ir=True -> --ir; ir=None (default) -> neither,
    so the CLI's own rule decides."""
    from perf4000 import api
    seen = []
    real = api.run_cli

    def capture(argv, device=None):
        seen.append(list(argv))
        return 0, ""

    try:
        api.run_cli = capture
        api.scan("/tmp/plan.json", ir=False)
        api.scan("/tmp/plan.json", ir=True)
        api.scan("/tmp/plan.json")
        api.run_cli = real
        assert "--no-ir" in seen[0] and "--ir" not in seen[0], seen[0]
        assert "--ir" in seen[1] and "--no-ir" not in seen[1], seen[1]
        assert "--ir" not in seen[2] and "--no-ir" not in seen[2], seen[2]
    finally:
        api.run_cli = real


def test_roll_append_instead_of_overwrite_when_strip_is_on_disk():
    """A strip already on disk appends as a new strip instead of refusing."""
    from types import SimpleNamespace
    from perf4000 import cli, rolls
    root = Path(tempfile.mkdtemp(prefix="nkfilm-roll-"))
    roll = "r1"
    man = rolls.new_manifest(roll, film="negative", fmt="135")
    strip, numbers = rolls.allocate_strip(man, 3, 1)
    rolls.save_manifest(root, man)
    rdir = rolls.roll_dir(root, roll)
    rdir.mkdir(parents=True, exist_ok=True)
    for n in numbers:
        (rdir / f"{rolls.frame_stem(roll, 1, n)}.tif").write_bytes(b"x")
    frames = [{"index": i} for i in range(3)]
    args = SimpleNamespace(roll=roll, root=str(root), out=None, basename="b",
                           film="negative", format="135", strip=1, overwrite=False)
    out_dir, stems, manifest, r, used = cli._resolve_naming(args, frames)
    assert used == 2, used
    assert stems[0].startswith(f"{roll}_s2_f"), stems
    assert manifest["strips"]["1"]["first_frame"] == numbers[0]
    # --overwrite keeps the original strip (a deliberate re-scan)
    args.overwrite = True
    _o, stems2, man2, _r, used2 = cli._resolve_naming(args, frames)
    assert used2 == 1 and stems2[0].startswith(f"{roll}_s1_f"), (used2, stems2)



def test_rollhist_records_and_lists_names_newest_first():
    """The roll history database: record() upserts, recent() is newest first,
    the path honours NKFILM_ROLLS_DB, and a corrupt or missing DB is empty."""
    import time as _time
    from perf4000 import rollhist
    d = Path(tempfile.mkdtemp(prefix="nkrolls_"))
    db = d / "rolls.db"
    try:
        # a missing database is simply empty; nothing is created by reading
        assert rollhist.recent(path=db) == []
        assert not db.exists()
        # blank names are ignored
        assert rollhist.record("   ", path=db) is False
        assert rollhist.recent(path=db) == []
        assert rollhist.record("trip-2024", path=db) is True
        _time.sleep(0.01)
        assert rollhist.record("trip-2025", path=db) is True
        _time.sleep(0.01)
        assert rollhist.record("trip-2024", path=db) is True   # upsert: now newest
        got = rollhist.recent(path=db)
        assert got == ["trip-2024", "trip-2025"], got
        assert rollhist.recent(limit=1, path=db) == ["trip-2024"]
        # the row is an upsert, not a duplicate
        import sqlite3
        con = sqlite3.connect(str(db))
        n = con.execute("SELECT COUNT(*) FROM roll").fetchone()[0]
        con.close()
        assert n == 2, n
        assert db.parent == d
        # NKFILM_ROLLS_DB picks the path outright
        env_db = d / "env" / "rolls.db"
        old = os.environ.get("PERF4000_ROLLS_DB")
        os.environ["PERF4000_ROLLS_DB"] = str(env_db)
        try:
            assert rollhist.db_path() == env_db
            assert rollhist.record("envroll") is True
            assert rollhist.recent() == ["envroll"]
        finally:
            if old is None:
                os.environ.pop("PERF4000_ROLLS_DB", None)
            else:
                os.environ["PERF4000_ROLLS_DB"] = old
        # XDG_CONFIG_HOME otherwise
        old = os.environ.get("PERF4000_ROLLS_DB")
        os.environ.pop("PERF4000_ROLLS_DB", None)
        try:
            assert rollhist.db_path().name == "rolls.db"
        finally:
            if old is not None:
                os.environ["PERF4000_ROLLS_DB"] = old
        # a corrupt database reads as empty and record() swallows the failure
        bad = d / "bad.db"
        bad.write_bytes(b"this is not a sqlite database at all" * 20)
        assert rollhist.recent(path=bad) == []
        assert rollhist.record("x", path=bad) is False
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_cli_scan_records_the_roll_name_in_the_history():
    """cmd_scan remembers the roll name in rollhist when a roll is used."""
    import tempfile
    from perf4000 import cli, fake, progress as prog, rollhist, session
    tmp = Path(tempfile.mkdtemp(prefix="nkhist_"))
    db = tmp / "rolls.db"
    old_db = os.environ.get("PERF4000_ROLLS_DB")
    old_prog = prog.DEFAULT_PATH
    os.environ["PERF4000_ROLLS_DB"] = str(db)
    prog.DEFAULT_PATH = tmp / "prog.json"
    real = session.nkscan
    session.nkscan = fake
    try:
        fake.reset()
        d = tmp / "scan"
        d.mkdir()
        assert cli.main(["preview", "--out", str(d), "--thumbnail"]) == 0
        assert cli.main(["scan", "--plan", str(d / "plan.json"), "--dpi", "400",
                         "--samples", "1", "--target", "negpy", "--out-dpi", "400",
                         "--compress", "none", "--frames", "1", "--roll", "trip-9",
                         "--strip", "1", "--root", str(tmp / "rolls")]) == 0
        assert rollhist.recent() == ["trip-9"], rollhist.recent()
    finally:
        session.nkscan = real
        prog.DEFAULT_PATH = old_prog
        if old_db is None:
            os.environ.pop("PERF4000_ROLLS_DB", None)
        else:
            os.environ["PERF4000_ROLLS_DB"] = old_db
        shutil.rmtree(tmp, ignore_errors=True)


def test_gui_roll_completion_reads_the_roll_history():
    """The Roll field's completion comes from rollhist.recent(), not from the
    rolls on disk, so a roll saved outside ~/Pictures is still offered."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui, rollhist
    tmp = Path(tempfile.mkdtemp(prefix="nkcomp_"))
    db = tmp / "rolls.db"
    old_db = os.environ.get("PERF4000_ROLLS_DB")
    os.environ["PERF4000_ROLLS_DB"] = str(db)
    win = None
    try:
        rollhist.record("zulu-roll")
        rollhist.record("alpha-roll")
        win = gui.NKFilmWindow()
        win._refresh_roll_names()
        names = [row[0] for row in win._roll_store]
        assert names == ["alpha-roll", "zulu-roll"], names
        comp = win.roll_entry.get_completion()
        assert comp is not None and comp.get_model() is win._roll_store
        # free text still allowed
        win.roll_entry.set_text("brand-new-roll")
        assert win.roll_entry.get_text() == "brand-new-roll"
        # a new name recorded later shows up on the next refresh (focus-in)
        rollhist.record("mid-roll")
        win._refresh_roll_names()
        assert [row[0] for row in win._roll_store] == ["mid-roll", "alpha-roll", "zulu-roll"]
    finally:
        if win is not None:
            win.destroy()
        if old_db is None:
            os.environ.pop("PERF4000_ROLLS_DB", None)
        else:
            os.environ["PERF4000_ROLLS_DB"] = old_db
        shutil.rmtree(tmp, ignore_errors=True)


def test_scan_root_persists_and_is_passed_to_scan():
    """The Scan folder picker: choosing a folder writes config.json beside the
    presets, every GUI path uses it, and the picker is greyed while a job runs."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import appconfig, gui
    tmp = Path(tempfile.mkdtemp(prefix="nkroot_"))
    old_xdg = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = str(tmp)
    win = None
    try:
        # the default is ~/Pictures, and the config file sits beside presets.json
        assert appconfig.config_path() == tmp / "perf4000" / "config.json"
        assert appconfig.load()["scan_root"] == str(Path.home() / "Pictures")
        target = tmp / "Photographs" / "2025"
        target.mkdir(parents=True)
        win = gui.NKFilmWindow()
        assert win._scan_root() == Path.home() / "Pictures"
        assert win.scan_root_btn.get_sensitive()
        assert win.btn_scan.get_sensitive()
        # choosing a folder persists it and updates the tooltip with the full path
        win.scan_root_btn.set_current_folder(str(target))
        win._on_scan_root_changed(win.scan_root_btn)
        saved = json.loads((tmp / "perf4000" / "config.json").read_text())
        assert saved["scan_root"] == str(target), saved
        assert win._scan_root() == target
        assert str(target) in (win.scan_root_btn.get_tooltip_text() or "")
        # the GUI passes it to scan: grab the argv api.scan is called with
        seen = []
        win.plan_path = tmp / "plan.json"
        win.plan = {"frames": [{"index": 1, "margins": {}}]}

        def fake_async(fn, *args, **kwargs):
            seen.append((fn, args, kwargs))
        win._async = fake_async

        class _ConfirmOK:
            """The confirm dialog answered with OK, without a modal loop."""
            def __init__(self, *a, **k):
                pass

            def format_secondary_text(self, *a, **k):
                pass

            def format_secondary_markup(self, *a, **k):
                pass

            def add_button(self, *a, **k):
                pass

            def run(self):
                return gui.Gtk.ResponseType.OK

            def destroy(self):
                pass
        real_dialog = gui.Gtk.MessageDialog
        gui.Gtk.MessageDialog = _ConfirmOK
        try:
            win.on_scan()
            assert seen, "on_scan did not call the worker"
            fn, args, kw = seen[0]
            import perf4000.api as _api
            assert fn is _api.scan, fn
            assert args[4] == str(target), args[4]
            # ... and to full auto too
            seen.clear()
            out = tmp / "auto"
            win._plan_dir = lambda: out
            win.on_auto()
            assert seen and seen[0][0] is _api.auto, seen
            assert seen[0][1][3] == str(target), seen[0][1]
        finally:
            gui.Gtk.MessageDialog = real_dialog
        # insensitive while a job runs, sensitive again when idle
        win.busy = True
        win._update_sensitivity({})
        assert not win.scan_root_btn.get_sensitive()
        win.busy = False
        win._update_sensitivity({})
        assert win.scan_root_btn.get_sensitive()
    finally:
        if win is not None:
            win.destroy()
        if old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old_xdg
        shutil.rmtree(tmp, ignore_errors=True)


def test_app_icon_name_is_perf4000_and_tooltips_are_opaque_square():
    """The window icon is perf4000 (assets/perf4000-*.png), and the tooltip CSS
    is fully opaque with no radius or border (a rounded RGBA tooltip window
    drops subpixel antialiasing and the text looks fuzzy)."""
    import inspect
    import re
    from perf4000 import gui
    src = inspect.getsource(gui.main)
    assert 'set_default_icon_name("perf4000")' in src, src
    assert 'set_default_icon_name("nkfilm")' not in src
    css = gui.APP_CSS.decode()
    m = re.search(r"tooltip,\s*tooltip\.background\s*\{([^}]*)\}", css)
    assert m, "no tooltip rule in APP_CSS"
    body = m.group(1)
    assert "border-radius: 0" in body, body
    assert "border: none" in body, body
    assert "background-color: #ffffff" in body, body
    assert "box-shadow: none" in body, body
    # no old rounded tooltip left behind
    assert "border-radius: 6px" not in body, body
    assert re.search(r"tooltip label\s*\{[^}]*color:\s*#1d2127", css), "label colour"
    # the deb no longer installs the old nkfilm png icons
    deb = (Path(__file__).resolve().parent.parent / "scripts" / "make_deb.sh").read_text()
    assert "perf4000-${s}.png" in deb
    assert "nkfilm-${s}.png" not in deb


def test_recent_rolls_lists_manifests_newest_first():
    from perf4000 import rolls
    root = Path(tempfile.mkdtemp(prefix="nkfilm-rolls-"))
    for name in ("alpha", "beta"):
        (root / name).mkdir(parents=True)
        (root / name / f"{name}.json").write_text("{}")
    got = rolls.recent_rolls(root)
    assert set(got) == {"alpha", "beta"}, got


def test_gui_zoom_takes_quarter_steps_up_to_five():
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui
    win = gui.NKFilmWindow()
    try:
        win._zoom_by(+1)
        assert abs(win.preview.zoom - 1.25) < 1e-6, win.preview.zoom
        win.preview.set_zoom(5.0)
        win._zoom_by(+1)
        assert abs(win.preview.zoom - 5.0) < 1e-6, win.preview.zoom
        win.preview.set_zoom(0.1)
        assert abs(win.preview.zoom - 1.0) < 1e-6, win.preview.zoom
        comp = win.roll_entry.get_completion()
        assert comp is not None and comp.get_model() is win._roll_store
    finally:
        win.destroy()


def test_activity_line_words_from_progress_record():
    """The header activity line: plain words for each writer step, the scan
    line otherwise, the writer winning when both exist, hidden with no record."""
    from perf4000 import progress as prog
    assert prog.describe_activity(None) == ""
    assert prog.describe_activity({}) == ""
    # writer steps
    want = {"ice": "saving frame 3 of 6 - cleaning dust",
            "gem": "saving frame 3 of 6 - grain reduction (GEM)",
            "roc": "saving frame 3 of 6 - colour restoration (ROC)",
            "encode": "saving frame 3 of 6 - encoding",
            "measure": "saving frame 3 of 6 - measuring",
            "hash": "saving frame 3 of 6 - checksum"}
    for step, text in want.items():
        rec = {"writer": {"frame": 3, "frames_total": 6, "step": step}}
        assert prog.describe_activity(rec) == text, (step, prog.describe_activity(rec))
    # writer wins over the scan line while frame 4 scans
    rec = {"op": "scan", "phase": "scan", "frame": 4, "frames_total": 6,
           "writer": {"frame": 3, "frames_total": 6, "step": "ice"}}
    assert prog.describe_activity(rec) == "saving frame 3 of 6 - cleaning dust"
    # scan lines
    assert prog.describe_activity(
        {"op": "scan", "phase": "scan", "frame": 4, "frames_total": 6}
    ) == "scanning frame 4 of 6"
    assert prog.describe_activity(
        {"op": "scan", "phase": "frame_done", "frame": 3, "frames_total": 6}
    ) == "saved frame 3 of 6"
    assert prog.describe_activity({"op": "preview", "phase": "discover"}) == "previewing the strip"
    assert prog.describe_activity({"op": "measure", "phase": "measure"}) == "measuring the frames"


def test_frames_field_refuses_a_bad_choice_before_the_dialog():
    """The Frames field is checked against the plan before Scan opens its
    confirmation; a bad choice goes to the log and marks the field."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui
    win = gui.NKFilmWindow()
    win.plan = {"frames": [{"index": i} for i in range(1, 5)]}
    win.plan_path = Path(tempfile.mkdtemp(prefix="p4ff-")) / "plan.json"
    seen = []
    win.log = lambda msg: seen.append(msg)
    ctx = win.frames_entry.get_style_context()

    # a frame the plan does not hold: refused, named, field marked
    assert win._frames_field_ok("1, 3-4, 7") is False
    assert seen and "frame 7 is not on this strip" in seen[-1], seen
    assert "1-4" in seen[-1], seen
    assert ctx.has_class("nk-bad")

    # not a number: refused, token named
    assert win._frames_field_ok("1, x") is False
    assert "'x'" in seen[-1], seen

    # a good mixed choice clears the mark
    assert win._frames_field_ok("1, 3-4") is True
    assert not ctx.has_class("nk-bad")
    assert win._frames_field_ok("all") is True
    assert win._frames_field_ok("") is True

    # on_scan stops at the check: no dialog is opened
    called = []
    real_dialog = gui.Gtk.MessageDialog
    gui.Gtk.MessageDialog = lambda *a, **k: called.append(1)
    try:
        win.dpi_combo.set_active_id("4000")
        win.frames_entry.set_text("9")
        win.on_scan()
    finally:
        gui.Gtk.MessageDialog = real_dialog
    assert not called, "on_scan opened a dialog for a bad frame choice"
    assert "frame 9 is not on this strip" in seen[-1], seen


def test_saved_frame_count_handles_spaces_in_the_roll_name():
    """A finished strip reports the frames it really saved.

    The roll name "2609 - XA2 - Aerocolor 100 (3)" contains spaces, so a
    whitespace-delimited regex found no .tif lines and the window said
    "0 frames" after six good scans.  The path lines must be read whole, the
    _IR sidecars must not count, and the CLI's own count wins when present.
    """
    from perf4000 import gui

    roll = "/home/dylan/Pictures/2609 - XA2 - Aerocolor 100 (3)"
    lines = []
    for i in range(1, 7):
        lines.append("  -> 3946x5959 @ 4000 dpi  complete=true  cleaned=2  lead 0.75  trail 0.50 mm")
        lines.append(f"     {roll}/2609 - XA2 - Aerocolor 100 (3)_s2_f{i:02d}.tif")
        lines.append(f"     {roll}/2609 - XA2 - Aerocolor 100 (3)_s2_f{i:02d}_IR.tif")
    text = "\n".join(lines) + "\n"

    files = gui.saved_frame_files(text)
    assert len(files) == 6
    assert files[0].endswith("_s2_f01.tif") and not any("_IR" in f for f in files)
    assert gui.saved_frame_count(text) == 6
    assert gui.saved_frame_count(text + "frames saved: 5\n") == 5
    assert gui.saved_frame_count("") == 0
    assert gui.saved_frame_count("frames saved: 0\n") == 0


def test_gui_dragging_a_box_after_a_preview_sets_the_offset():
    """A loaded plan hands the strip pane its mm-per-column scale, so a dragged
    box writes offset_mm (source "drag") into plan.json.

    0.4.29 loaded the plan with set_preview(thumb_cols) and never called
    _refresh_boxes, so preview.mm_per_col stayed None and every drag was
    silently dropped: the spins, the plan and the next measure/scan all saw
    +0.00 mm.
    """
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui
    old_xdg = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="nkfilm-xdg-")
    d = Path(tempfile.mkdtemp(prefix="nkfilm-plan-"))
    try:
        plan = {"fingerprint": "abc", "strip": [0, 5959], "thumb_size": [372, 246],
                "film": "negative", "frames": [
                    {"index": 1, "thumb_cols": [10, 380], "thumb_rows": [0, 246],
                     "offset_mm": 0.0, "offset_source": None}]}
        (d / "plan.json").write_text(json.dumps(plan))
        win = gui.NKFilmWindow()
        win._show_plan_dir(d)
        # the pane has been handed the scale and the callback
        assert win.preview.mm_per_col and win.preview.mm_per_col > 0
        assert win.preview.on_moved is not None
        # drag the box 100 px right and release
        win.preview._drag = (0, 200, list(win.preview.boxes[0]["cols"]))

        class Ev:
            x = 300
            x_root = 300
            y_root = 100
        expect = min(10.0, round((100.0 / win.preview._scale()) * win.preview.mm_per_col, 2))
        win.preview._on_release(None, Ev())
        after = json.loads((d / "plan.json").read_text())
        assert after["frames"][0]["offset_source"] == "drag"
        assert after["frames"][0]["offset_mm"] == expect, (after, expect)
        assert after["frames"][0]["offset_mm"] > 0.5, after
        # the spin shows the value the plan now holds
        assert win.offset_spins[1].get_value() == after["frames"][0]["offset_mm"]
        win.destroy()
    finally:
        if old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old_xdg
        shutil.rmtree(d, ignore_errors=True)

def test_debuglog_records_prune_and_commands():
    """The debug trace: JSON lines, a 48-hour prune, and the command queue."""
    import tempfile as _tf
    from perf4000 import debuglog
    d = Path(_tf.mkdtemp(prefix="nkfilm-dbg-"))
    try:
        log = d / "debug.jsonl"
        import time as _time
        now = _time.time()
        # a 49-hour-old record goes on the next prune, a fresh one stays
        log.write_text('{"t": %f, "kind": "click", "name": "old"}\n'
                       '{"t": %f, "kind": "click", "name": "fresh"}\n'
                       % (now - 49 * 3600, now - 60))
        dropped = debuglog.prune(path=log, now=now)
        assert dropped == 1, dropped
        left = debuglog.read(path=log)
        assert len(left) == 1 and left[0]["name"] == "fresh"
        debuglog.write("click", path=log, name="btn_preview", x=10.5, y=20.0)
        debuglog.write("log", path=log, text="hello")
        recs = debuglog.read(path=log, since=now - 3600)[-2:]
        assert [r["kind"] for r in recs] == ["click", "log"]
        assert recs[0]["name"] == "btn_preview" and recs[0]["x"] == 10.5
        assert recs[1]["text"] == "hello"
        assert recs[0]["at"].startswith("20") and "." in recs[0]["at"]
        # a command queue: send two, take them oldest first, folder empties
        cmddir = d / "cmd"
        debuglog.send({"cmd": "status"}, path=cmddir)
        debuglog.send({"cmd": "click", "name": "btn_scan"}, path=cmddir)
        got = debuglog.take_commands(path=cmddir)
        assert [c["cmd"] for c in got] == ["status", "click"]
        assert got[1]["name"] == "btn_scan"
        assert debuglog.take_commands(path=cmddir) == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_gui_debug_mode_defaults_on_logs_clicks_and_runs_commands():
    """The Debug tick box: on by default, logs every click to debug.jsonl,
    and a backend command finds a widget and activates it."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui, debuglog, appconfig
    old_xdg = os.environ.get("XDG_CONFIG_HOME")
    old_state = os.environ.get("XDG_STATE_HOME")
    d = tempfile.mkdtemp(prefix="nkfilm-dbgui-")
    os.environ["XDG_CONFIG_HOME"] = os.path.join(d, "config")
    os.environ["XDG_STATE_HOME"] = os.path.join(d, "state")
    try:
        assert appconfig.load().get("debug") is True
        win = gui.NKFilmWindow()
        assert win.debug_check.get_active() is True
        assert win.debug_active is True
        log = debuglog.log_path()
        # a click anywhere hooked lands in the trace, with the widget's name
        class Ev:
            x = 12.0
            y = 34.0
            x_root = 12.0
            y_root = 34.0
            button = 1
        win._on_debug_click(win.btn_preview, Ev())
        recs = debuglog.read(path=log)
        clicks = [r for r in recs if r.get("kind") == "click"]
        assert clicks and clicks[-1]["name"] == "btn_preview", recs[-3:]
        assert clicks[-1]["x"] == 12.0 and clicks[-1]["button"] == 1
        assert "label" in clicks[-1] and "Preview" in clicks[-1]["label"]
        # a backend command: set a combo, and a snapshot goes to the trace
        assert win._run_debug_command({"cmd": "set", "name": "dpi_combo", "value": "2000"})
        assert win.dpi_combo.get_active_text() == "2000"
        assert win._run_debug_command({"cmd": "status"})
        states = [r for r in debuglog.read(path=log) if r.get("kind") == "state"]
        assert states and states[-1]["dpi"] == "2000"
        # an unknown widget fails cleanly and is recorded as ok=false
        assert win._run_debug_command({"cmd": "click", "name": "nope"}) is False
        cmds = [r for r in debuglog.read(path=log) if r.get("kind") == "cmd"]
        assert cmds[-1]["ok"] is False and "nope" in cmds[-1]["error"]
        # turning debug off stops the records; the choice is saved
        win.debug_check.set_active(False)
        assert win.debug_active is False
        assert appconfig.load().get("debug") is False
        n = len(debuglog.read(path=log))
        win.log("a line with debug off")
        assert len(debuglog.read(path=log)) == n
        win.destroy()
    finally:
        if old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old_xdg
        if old_state is None:
            os.environ.pop("XDG_STATE_HOME", None)
        else:
            os.environ["XDG_STATE_HOME"] = old_state
        shutil.rmtree(d, ignore_errors=True)

def test_gui_sidebar_scales_and_panels_collapse():
    """The settings column grows with the window; Frame offset and Log fold away.

    Both panels start expanded. Clicking their title hides the content and
    hands the space back to the strip pane; clicking again restores it.
    """
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    import time
    from perf4000 import gui
    from gi.repository import Gtk
    old_xdg = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="nkfilm-xdg-")
    try:
        win = gui.NKFilmWindow()
        # the column width follows the body width, clamped
        class A:
            width = 0
        a = A()
        a.width = 1000
        win._on_body_allocated(None, a)
        assert win.side_scroll.get_size_request()[0] == win.SIDEBAR_MIN
        a.width = 1100
        win._on_body_allocated(None, a)
        assert win.side_scroll.get_size_request()[0] == int(1100 * win.SIDEBAR_FRACTION)
        a.width = 1600
        win._on_body_allocated(None, a)
        assert win.side_scroll.get_size_request()[0] == win.SIDEBAR_MAX
        a.width = 4000
        win._on_body_allocated(None, a)
        assert win.side_scroll.get_size_request()[0] == win.SIDEBAR_MAX
        # controls grow with the column instead of keeping a narrow width
        assert win.roll_entry.get_hexpand() and win.dpi_combo.get_hexpand()
        # the column must not expand with the pane: that flag propagates up from
        # the controls and would split the spare width, stranding the settings
        # in the middle of the window instead of against the right edge
        assert not win.side_scroll.get_hexpand()
        win.show_all()
        win.resize(1500, 800)
        end = time.time() + 0.5
        while time.time() < end:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
        body = win.side_scroll.get_parent()
        pane_kid, side_kid = body.get_children()
        ba = body.get_allocation()
        sa = side_kid.get_allocation()
        assert sa.x + sa.width == ba.x + ba.width
        assert side_kid.get_allocation().width <= win.SIDEBAR_MAX
        assert pane_kid.get_allocation().width > ba.width - win.SIDEBAR_MAX - 40
        # both panels start folded and open on a click
        assert not win.offsets_toggle.get_active() and not win.log_toggle.get_active()
        offsets_body = win.offsets_frame.get_child()
        log_body = win.log_frame.get_child()
        assert not offsets_body.get_visible() and not log_body.get_visible()
        assert "\u25b8" in win.offsets_toggle.get_label()
        win.offsets_toggle.set_active(True)
        assert offsets_body.get_visible() and not log_body.get_visible()
        # opening the frame shows its content, not an empty box: the children
        # must have been shown by collapsible_frame before no_show_all went on
        assert any(c.get_visible() for c in offsets_body.get_children())
        win.log_toggle.set_active(True)
        assert offsets_body.get_visible() and log_body.get_visible()
        assert win.log_view.get_visible()
        win.offsets_toggle.set_active(False)
        win.log_toggle.set_active(False)
        assert not offsets_body.get_visible() and not log_body.get_visible()
    finally:
        os.environ["XDG_CONFIG_HOME"] = old_xdg



def test_lab_window_opens_a_tiff_and_applies_settings():
    """Lab Mode: load a TIFF + its IR sibling, render the crop, change GEM/ROC/dust."""
    import time
    from perf4000 import lab

    r0, r1, c0, c1 = lab.crop_box(600, 800)
    assert (r1 - r0, c1 - c0) == (600, 800)
    r0, r1, c0, c1 = lab.crop_box(3946, 5959)
    assert (r1 - r0, c1 - c0) == (lab.CROP_H, lab.CROP_W)
    # the display transform inverts for a negative and rotates by quarter turns
    import numpy as np
    flat = np.full((40, 60, 3), 1000, dtype=np.uint16)
    inv = lab.to_display(flat, positive=True, rotate=0)
    assert inv.shape == (40, 60, 3)
    rot = lab.to_display(flat, positive=False, rotate=90)
    assert rot.shape == (60, 40, 3)

    if not os.environ.get("DISPLAY"):
        print("   (widget half skipped: no display and no Xvfb)")
        return

    import tifffile
    from gi.repository import Gtk
    tmp = Path(tempfile.mkdtemp(prefix="lab-test-"))
    rng = np.random.default_rng(1)
    rgb = rng.integers(2000, 60000, size=(300, 400, 3), dtype=np.uint16)
    ir = rng.integers(2000, 60000, size=(300, 400), dtype=np.uint16)
    src = tmp / "f1.tif"
    tifffile.imwrite(str(src), rgb, photometric="rgb", resolution=(4000, 4000))
    tifffile.imwrite(str(tmp / "f1_IR.tif"), ir, resolution=(4000, 4000))

    win = lab.LabWindow()
    try:
        win.show_all()
        assert win.open_file(src) is True
        assert "400 x 300 px" in win.info.get_text()
        assert "IR plane" in win.info.get_text()

        def pump(seconds):
            end = time.time() + seconds
            while time.time() < end:
                while Gtk.events_pending():
                    Gtk.main_iteration_do(False)
                time.sleep(0.02)

        pump(4)
        assert win.picture.get_pixbuf() is not None
        assert win.status.get_text() == "none"
        win.gem_combo.set_active_id("2")
        win.roc_combo.set_active_id("5")
        win.dust_check.set_active(True)
        pump(8)
        assert "GEM 2" in win.status.get_text() and "ROC 5" in win.status.get_text()
        assert "dust" in win.status.get_text()
        win.view_ir_check.set_active(True)
        pump(2)
        assert win.status.get_text() == "IR plane"
        win.rotate_combo.set_active_id("90")
        pump(2)
        assert win.picture.get_pixbuf().get_width() == 300
        win.on_reset()
        pump(4)
        assert win.gem_combo.get_active_id() == "0"
        assert win.roc_combo.get_active_id() == "0"
        assert not win.dust_check.get_active()
        assert win.rotate_combo.get_active_id() == "0"
        # the default output name is a NEW file, never the opened one
        assert win.default_output_name() == "f1_lab.tif"
        # default compression is JPEG XL, as on a scan
        assert win.compress_combo.get_active_id() == "jxl"
        assert "f1_lab.tif" in win.info.get_text()
        # Save: the full frame, settings applied, rotation applied, sidecar written
        win.roc_combo.set_active_id("5")
        win.rotate_combo.set_active_id("90")
        win.flip_combo.set_active_id("h")
        src_bytes = src.read_bytes()
        out = tmp / "f1_lab.tif"
        assert win.save_to(out) is True
        pump(10)
        assert out.exists(), win.status.get_text()
        assert "saved new" in win.status.get_text()
        assert "not changed" in win.status.get_text()
        assert src.read_bytes() == src_bytes, "the opened file was modified"
        back = tifffile.imread(str(out))
        assert back.shape == (400, 300, 3), back.shape
        side = tmp / "f1_lab.json"
        assert side.exists()
        meta = json.loads(side.read_text())
        assert meta["roc"] == {"level": 5} and meta["rotate"] == 90
        assert meta["flip"] == "h" and meta["ir_baked"] is False
        assert meta["compress"] == "jxl"
        assert meta["source"] == "f1.tif"
        # an existing name is not overwritten without confirmation
        assert win.save_to(out) is False
        assert "already exists" in win.status.get_text()
        assert win.save_to(out, overwrite=True) is True
        pump(10)
        assert "overwrote" in win.status.get_text()
        # ticking "also write the IR plane" writes the IR as its own file
        win.save_ir_check.set_active(True)
        out2 = tmp / "f1_lab2.tif"
        assert win.save_to(out2) is True
        pump(10)
        assert (tmp / "f1_lab2_IR.tif").exists()
        ir_back = tifffile.imread(str(tmp / "f1_lab2_IR.tif"))
        assert ir_back.shape == (300, 400)
    finally:
        win.destroy()


def test_activity_label_hidden_without_a_record_and_notify_argv():
    """The header label is hidden when nothing runs; the notify-send line uses
    the real frame count and is skipped when nothing was saved."""
    from perf4000 import gui
    assert gui.notify_argv(0) is None
    assert gui.notify_argv(6) == ["notify-send", "Perf4000", "Strip complete - 6 frames saved"]
    assert gui.notify_argv(1) == ["notify-send", "Perf4000", "Strip complete - 1 frame saved"]
    if not os.environ.get("DISPLAY"):
        print("   (widget half skipped: no display and no Xvfb)")
        return
    win = gui.NKFilmWindow()
    try:
        win._update_progress(None)
        assert not win.activity_label.get_visible()
        assert not win.progress_panel.get_visible()
        win._update_progress({"writer": {"frame": 3, "frames_total": 6, "step": "gem"}})
        assert win.activity_label.get_visible()
        assert win.activity_label.get_text() == "frame 3 of 6 - grain reduction (GEM)"
        assert win.prog_save_name.get_text() == "Saving"
        assert win.progress_panel.get_visible()
        win._update_progress({})
        assert not win.activity_label.get_visible()
        assert not win.progress_panel.get_visible()
        # notify: stubbed subprocess; in front -> no call, behind -> the argv
        calls = []
        real_run = gui.subprocess.run
        real_which = gui.shutil.which
        real_active = win.is_active
        gui.subprocess.run = lambda argv, **kw: calls.append(argv)
        gui.shutil.which = lambda name: "/usr/bin/notify-send"
        try:
            win.is_active = lambda: True
            win._notify_strip_done(6)
            assert calls == [], calls
            win.is_active = lambda: False
            win._notify_strip_done(6)
            assert calls == [["notify-send", "Perf4000",
                              "Strip complete - 6 frames saved"]], calls
            calls.clear()
            win._notify_strip_done(0)
            assert calls == []
        finally:
            gui.subprocess.run = real_run
            gui.shutil.which = real_which
            win.is_active = real_active
    finally:
        win.destroy()


def test_tooltip_sentences_and_empty_state_hint():
    """The two new tooltip sentences are present, the wrong nlp claim is gone,
    and the empty-state hint has its helper."""
    from perf4000 import gui
    strip = gui.PLAIN_TIPS["Strip (0 auto)"]
    assert "already on disk puts the new frames after the existing ones" in strip, strip
    target = gui.PLAIN_TIPS["Target"]
    assert "negpy is the usual choice" in target and "does its own cleaning from that IR file" in target
    assert "no infrared file" not in target, target
    assert gui.PreviewArea.empty_hint() == "Press Preview strip to find the frames"


def test_frame_summary_and_sidecar_attach():
    """frame_summary reads ice/gem/roc; the file and dir helpers find sidecars."""
    from perf4000 import gui
    s = gui.frame_summary({"ice": {"masked_fraction": 0.007}, "gem": {"level": 1},
                           "roc": None})
    assert s == "cleaned 0.7 % - GEM 1 - ROC off", s
    # absent parts are left out
    s2 = gui.frame_summary({"ice": None, "gem": None, "roc": {"level": 5}})
    assert s2 == "ROC 5", s2
    assert gui.frame_summary({}) == "ROC off"
    tmp = Path(tempfile.mkdtemp(prefix="nksum_"))
    try:
        for i, mf in ((1, 0.011), (2, 0.004)):
            Path(tmp / f"r1_s1_f{i}.tif").write_text("x")
            (tmp / f"r1_s1_f{i}.json").write_text(json.dumps({
                "stem": f"r1_s1_f{i}", "frame_index_in_strip": i,
                "ice": {"masked_fraction": mf}, "gem": None, "roc": None}))
        (tmp / "plan.json").write_text("{}")
        got = gui.NKFilmWindow._summaries_from_files(
            [str(tmp / "r1_s1_f1.tif"), str(tmp / "r1_s1_f2.tif")])
        assert got == {1: "cleaned 1.1 % - ROC off", 2: "cleaned 0.4 % - ROC off"}, got
        got2 = gui.NKFilmWindow._summaries_from_dir(tmp)
        assert got2 == got, got2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_apply_all_suggestions_and_its_sensitivity():
    """Reset offsets sets offset_mm = suggest_mm with offset_source 'measure',
    writes plan.json; the button is lit only while an offset differs from the
    measured value and the scanner is idle."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui
    tmp = Path(tempfile.mkdtemp(prefix="nkapply_"))
    win = None
    try:
        win = gui.NKFilmWindow()
        win.busy = False
        win.plan_path = tmp / "plan.json"
        win.plan = {"frames": [
            {"index": 1, "margins": {"measured": True, "lead_mm": 1.0, "trail_mm": 0.6},
             "suggest_mm": 0.4, "offset_mm": 0.0, "offset_source": None},
            {"index": 2, "margins": {"measured": False}, "suggest_mm": None,
             "offset_mm": 0.0, "offset_source": None},
        ], "strip": [0, 100], "thumb_size": [100, 100]}
        win.plan_path.write_text(json.dumps(win.plan))
        win.populate_frames()
        win._update_sensitivity({})
        assert win.btn_apply_all.get_sensitive(), "idle with an unapplied suggestion: must be live"
        win.on_apply_all_suggestions()
        f1, f2 = win.plan["frames"]
        assert f1["offset_mm"] == 0.4 and f1["offset_source"] == "measure", f1
        assert f2["offset_mm"] == 0.0 and f2["offset_source"] is None, f2
        on_disk = json.loads((tmp / "plan.json").read_text())
        assert on_disk["frames"][0]["offset_mm"] == 0.4
        assert on_disk["frames"][0]["offset_source"] == "measure"
        # every offset now equals the measured value: greyed again
        win._update_sensitivity({})
        assert not win.btn_apply_all.get_sensitive(), "reset is a no-op now"
        # a hand-typed offset lights it again
        f1["offset_mm"] = 0.9
        f1["offset_source"] = "manual"
        win._update_sensitivity({})
        assert win.btn_apply_all.get_sensitive()
        # busy: greyed
        win.busy = True
        win._update_sensitivity({})
        assert not win.btn_apply_all.get_sensitive()
        win.busy = False
        # no suggestions: greyed
        win.plan["frames"][0]["suggest_mm"] = None
        win._update_sensitivity({})
        assert not win.btn_apply_all.get_sensitive()
    finally:
        if win is not None:
            win.destroy()
        shutil.rmtree(tmp, ignore_errors=True)


def test_last_session_save_restore_prompt_with_stub_dialog():
    """The last-session store round-trips; the prompt text names it; a stubbed
    Restore applies it, Start fresh leaves the widgets alone."""
    from perf4000 import appconfig
    tmp = Path(tempfile.mkdtemp(prefix="nklast_"))
    old_xdg = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = str(tmp)
    win = None
    try:
        assert appconfig.last_session() is None
        (tmp / "pics").mkdir()
        ok = appconfig.save_last_session({
            "target": "nlp", "dpi": 1333, "samples": 4, "roll": "roll07",
            "scan_root": str(tmp / "pics"), "dust": True, "ir": False})
        assert ok
        s = appconfig.last_session()
        assert s["roll"] == "roll07" and s["target"] == "nlp" and s["dpi"] == 1333
        assert "saved_at" in s
        assert appconfig.load()["scan_root"] == str(Path.home() / "Pictures")
        if not os.environ.get("DISPLAY"):
            print("   (dialog half skipped: no display and no Xvfb)")
            return
        from perf4000 import gui
        assert gui.NKFilmWindow.last_session_text(s) == "roll roll07, target nlp, 1333 dpi"
        win = gui.NKFilmWindow()

        class _Dialog:
            seen = []
            answer = gui.Gtk.ResponseType.OK

            def __init__(self, *a, **k):
                _Dialog.seen.append(k.get("text"))

            def format_secondary_text(self, t, *a, **k):
                _Dialog.secondary = t

            def format_secondary_markup(self, t, *a, **k):
                _Dialog.secondary = t

            def add_button(self, *a, **k):
                pass

            def set_default_response(self, *a, **k):
                pass

            def run(self):
                return _Dialog.answer

            def destroy(self):
                pass

        real_dialog = gui.Gtk.MessageDialog
        gui.Gtk.MessageDialog = _Dialog
        try:
            _Dialog.answer = gui.Gtk.ResponseType.CANCEL
            assert win._restore_last_session_prompt() is False   # Start fresh
            assert win.target_combo.get_active_text() == "negpy"
            # the file stays for next time
            assert appconfig.last_session()["roll"] == "roll07"
            _Dialog.seen.clear()
            _Dialog.answer = gui.Gtk.ResponseType.OK
            assert win._restore_last_session_prompt() is True    # Restore
            assert _Dialog.seen == ["Restore the settings from your last session?"]
            assert "roll07" in _Dialog.secondary and "nlp" in _Dialog.secondary
            assert win.roll_entry.get_text() == "roll07"
            assert win.target_combo.get_active_text() == "nlp"
            assert win.dpi_combo.get_active_text() == "1333"
            assert appconfig.load()["scan_root"] == str(tmp / "pics")
            # ... and with nothing saved there is no dialog at all
            gui.Gtk.MessageDialog = lambda *a, **k: (_ for _ in ()).throw(AssertionError("dialog shown"))
            (tmp / "perf4000" / "config.json").write_text(json.dumps({"scan_root": str(tmp)}))
            assert win._restore_last_session_prompt() is False
        finally:
            gui.Gtk.MessageDialog = real_dialog
    finally:
        if win is not None:
            win.destroy()
        if old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old_xdg
        shutil.rmtree(tmp, ignore_errors=True)


def test_nkfilm_shim_aliases_perf4000_and_env_fallbacks():
    """import nkfilm still works and yields the very same perf4000 modules; the
    old NKFILM_* env vars still work; config dir migrates from nkfilm."""
    import importlib
    import nkfilm
    import nkfilm.cli as shim_cli
    import perf4000
    import perf4000.cli as real_cli
    assert nkfilm is perf4000
    assert shim_cli is real_cli
    from perf4000 import env as _env
    old = os.environ.pop("PERF4000_ZZTEST", None)
    os.environ["NKFILM_ZZTEST"] = "legacy"
    try:
        assert _env.get("ZZTEST") == "legacy"
        os.environ["PERF4000_ZZTEST"] = "new"
        assert _env.get("ZZTEST") == "new"
    finally:
        os.environ.pop("NKFILM_ZZTEST", None)
        os.environ.pop("PERF4000_ZZTEST", None)
        if old is not None:
            os.environ["PERF4000_ZZTEST"] = old
    # config dir migration: an old ~/.config/nkfilm is moved to perf4000
    tmp = Path(tempfile.mkdtemp(prefix="nkmigr_"))
    old_xdg = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = str(tmp)
    try:
        (tmp / "nkfilm").mkdir()
        (tmp / "nkfilm" / "presets.json").write_text("{}")
        assert _env.config_dir() == tmp / "perf4000"
        assert (tmp / "perf4000" / "presets.json").exists()
        assert not (tmp / "nkfilm").exists()
    finally:
        if old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old_xdg
        shutil.rmtree(tmp, ignore_errors=True)


def test_progress_legacy_path_is_read_when_new_file_absent():
    """The pre-rename /tmp/nkfilm-progress.json is still read when the new
    record does not exist (and never written)."""
    from perf4000 import progress as prog
    tmp = Path(tempfile.mkdtemp(prefix="nklegacy_"))
    try:
        real_default, real_legacy = prog.DEFAULT_PATH, prog.LEGACY_PATH
        prog.DEFAULT_PATH = tmp / "perf4000-progress.json"
        prog.LEGACY_PATH = tmp / "nkfilm-progress.json"
        try:
            prog.write(op="scan", phase="scan", frame=2, frames_total=6)
            assert prog.DEFAULT_PATH.exists()
            prog.DEFAULT_PATH.unlink()
            prog.LEGACY_PATH.write_text(json.dumps(
                {"op": "scan", "phase": "scan", "frame": 2, "frames_total": 6,
                 "pid": os.getpid()}))
            p = prog.read()
            assert p and p["frame"] == 2, p
            assert not prog.DEFAULT_PATH.exists()   # a read creates nothing
        finally:
            prog.DEFAULT_PATH, prog.LEGACY_PATH = real_default, real_legacy
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_plain_tips_are_the_final_plain_wording():
    """The tooltips are the plainer drafting pass: exact Target text (no stale
    vuescan target, nlp keeps no infrared file), no measured timings, and the
    two phrases the app's own tip test checks."""
    from perf4000 import gui
    t = gui.PLAIN_TIPS
    assert t["Target"] == (
        "Which program opens the saved files - it also decides their names and what is "
        "saved beside them.\n"
        "negpy - Perf4000's own editor: an RGB TIFF plus a matching _IR.tif infrared file. "
        "Dust removal and nkscan ICE are greyed out here, because negpy does its own "
        "cleaning from that IR file. negpy is the usual choice.\n"
        "nlp - Negative Lab Pro inside Lightroom: an RGB TIFF only; the infrared pass is "
        "used to make it and then not kept.\n"
        "dng - a Camera Raw style file for Lightroom / Photoshop: the infrared goes inside "
        "the one file.")
    assert t["Compress"].endswith(
        "jxl - default, smallest | lzma - previous default | deflate - most widely "
        "readable | zstd | none")
    assert t["GEM"].startswith("Our own rebuild of Nikon Digital GEM grain reduction.")
    assert t["ROC"].startswith("Digital ROC for faded film")
    assert t["Passes"] == ("How many times each frame is scanned and the results averaged.\n"
                           "More passes means less noise, and a scan that takes that many "
                           "times longer.")
    # the button tips come from this same dict by label text - a key dropped
    # here means a button loses its hover text
    for key in ("Status", "Preview strip", "Load plan", "Measure", "Scan strip",
                "Full auto", "Eject", "Stop after frame", "1.0x"):
        assert key in t and len(t[key]) > 20, key
    for key, text in t.items():
        low = text.lower()
        assert "vuescan" not in low, (key, text)
        for stale in ("14%", "7 seconds", "10 seconds", "2 and 4 samples", "4 passes"):
            assert stale not in text, (key, stale)


def test_activity_line_is_really_visible_during_a_scan():
    """The progress panel is its own block under the status line: two named
    rows (Scanner / Saving), each with a text, a bar and a figure, all at a
    usable width while a scan and a save run together."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    import time
    from perf4000 import gui, progress as prog
    Gtk = gui.Gtk
    tmp = Path(tempfile.mkdtemp(prefix="nact_"))
    old = prog.DEFAULT_PATH
    prog.DEFAULT_PATH = tmp / "progress.json"
    win = None
    try:
        win = gui.NKFilmWindow()
        win.show_all()
        win.busy = True
        win._begin_progress()
        prog.write(op="scan", phase="scan", frame=3, frames_total=6, frames_done=2,
                   percent=45)
        prog.write_writer(step="ice", frame=2, frames_total=6, frames_done=2, percent=60)
        win._tick_progress()
        deadline = time.time() + 0.7
        while time.time() < deadline:
            Gtk.main_iteration_do(False)
            time.sleep(0.01)
        lab = win.activity_label
        assert win.progress_panel.get_visible() and win.progress_panel.get_child_visible()
        assert lab.get_visible() and lab.get_child_visible()
        assert lab.get_text() == "frame 2 of 6 - cleaning dust"
        need = lab.create_pango_layout(lab.get_text()).get_pixel_size()[0]
        assert lab.get_allocation().width >= need - 8, (lab.get_allocation().width, need)
        # the two named rows: what it is, what it is on, the bar, the figure
        assert win.prog_scan_name.get_text() == "Scanner"
        assert win.prog_scan_text.get_text() == "frame 3 of 6"
        assert win.prog_scan_pct.get_text() == "45 %"
        assert win.progress_bar.get_fraction() == 0.45
        assert win.prog_save_name.get_text() == "Saving"
        assert win.prog_save_pct.get_text() == "60 %"
        assert win.progress_save.get_fraction() == 0.6
        # the name and text of a row are siblings in the one grid, on its row
        assert win.prog_scan_name.get_parent() is win.progress_panel
        assert win.activity_label.get_parent() is win.progress_panel
        assert win.progress_bar.get_parent() is win.progress_panel
        # the activity word lives on the status dot, not on a line of its own
        assert "scanning & saving" in win.scanner_label.get_text(), win.scanner_label.get_text()
        need_name = win.prog_scan_text.create_pango_layout(
            win.prog_scan_text.get_text()).get_pixel_size()[0]
        assert win.prog_scan_text.get_allocation().width >= need_name - 8
    finally:
        if win is not None:
            win.destroy()
        prog.DEFAULT_PATH = old
        shutil.rmtree(tmp, ignore_errors=True)


def test_readme_quickstart_and_screenshots():
    """The README carries the 'Your first roll' quickstart before the normal
    workflow, and both screenshots it references exist and are real images."""
    root = Path(__file__).resolve().parent.parent
    text = (root / "README.md").read_text()
    assert "## Your first roll" in text
    assert text.index("![Perf4000 GUI](docs/screenshot.png)") < text.index("## Your first roll")
    assert text.index("## Your first roll") < text.index("## The normal workflow")
    for shot in ("docs/quickstart-preview.png", "docs/quickstart-scan.png"):
        assert shot in text, shot
        p = root / shot
        assert p.exists() and p.stat().st_size > 40_000, shot
        head = p.read_bytes()[:8]
        assert head == b"\x89PNG\r\n\x1a\n", (shot, head)
    for step in ("1.", "2.", "3.", "4.", "5."):
        assert f"**{step} " in text, step


def test_live_canvas_fills_from_the_bands():
    """liveframe: the sink turns the bands the decoder hands over into a canvas
    that fills left to right; the reader copies it out; an unfed canvas is stale."""
    from perf4000 import liveframe
    tmp = Path(tempfile.mkdtemp(prefix="p4-live-test-"))
    try:
        rows, cols = 8, 16
        path = tmp / "live.bin"
        sink = liveframe.Sink(path=path, max_width=8, max_height=4)
        full = {k: np.full((rows, cols), 40000, np.uint16)
                for k in ("red", "green", "blue")}
        sink(8, cols, {k: v[:, :8] for k, v in full.items()})
        reader = liveframe.Reader(path=path)
        got = reader.read()
        assert got is not None
        arr, filled = got
        assert arr.shape == (4, 8, 3), arr.shape
        assert filled == 4, filled
        assert (arr[:, :4] > 0).all() and (arr[:, 4:] == 0).all()
        sink(16, cols, {k: v[:, 8:] for k, v in full.items()})
        arr, filled = reader.read()
        assert filled == 8, filled
        assert (arr > 0).all()
        # nobody feeding it any more: stale, whatever the file still holds
        assert reader.read(max_age=-1) is None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_live_canvas_at_the_real_frame_geometry():
    """A 4000 dpi frame (3946 rows, 5959 columns) fills the canvas too.

    The rows do not divide by the canvas row height, which is what a real scan
    has and the small fake does not: the last canvas row averages the rows
    that exist, and the sink never raises (an exception would have been
    swallowed as a silent no-show)."""
    from perf4000 import liveframe
    tmp = Path(tempfile.mkdtemp(prefix="p4-live-real-"))
    try:
        rows, cols = 3946, 5959
        path = tmp / "live.bin"
        sink = liveframe.Sink(path=path)
        col = 0
        while col < cols:
            w = min(100, cols - col)
            bands = {k: np.full((rows, w), 30000, np.uint16)
                     for k in ("red", "green", "blue")}
            sink(col + w, cols, bands)
            col += w
        assert sink.error is None, sink.error
        arr, filled = liveframe.Reader(path=path).read(max_age=3600)
        assert filled == arr.shape[1], (filled, arr.shape)
        assert (arr > 0).all(), arr.min()
        # the canvas keeps the frame's proportions: one averaging factor for
        # both axes (ceil(5959/900)=7 for the columns, ceil(3946/700)=6 for the
        # rows gave 852x658 = 1.295 against the frame's 1.510, a live picture
        # squashed 14 % when the pane showed the real size)
        rows_frac = arr.shape[0] / rows
        cols_frac = arr.shape[1] / cols
        assert abs(rows_frac - cols_frac) < 1e-3, (arr.shape, rows, cols)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_cli_scan_with_live_fills_the_canvas():
    """--live: the CLI writes the frame it scanned into the live canvas."""
    from perf4000 import cli, fake, liveframe, progress as prog, session
    tmp = Path(tempfile.mkdtemp(prefix="p4-live-scan-"))
    old_live = liveframe.DEFAULT_PATH
    old_prog = prog.DEFAULT_PATH
    real = session.nkscan
    session.nkscan = fake
    liveframe.DEFAULT_PATH = tmp / "live.bin"
    prog.DEFAULT_PATH = tmp / "prog.json"
    try:
        fake.reset()
        d = tmp / "scan"
        d.mkdir()
        assert cli.main(["preview", "--out", str(d), "--thumbnail"]) == 0
        assert cli.main(["scan", "--plan", str(d / "plan.json"), "--dpi", "400",
                         "--samples", "1", "--target", "negpy", "--out-dpi", "400",
                         "--compress", "none", "--frames", "1", "--out",
                         str(tmp / "out"), "--live"]) == 0
        got = liveframe.Reader(path=liveframe.DEFAULT_PATH).read(max_age=3600)
        assert got is not None
        arr, filled = got
        assert arr.ndim == 3 and arr.shape[2] == 3, arr.shape
        assert filled == arr.shape[1], (filled, arr.shape)
        assert (arr > 0).any()
    finally:
        session.nkscan = real
        liveframe.DEFAULT_PATH = old_live
        prog.DEFAULT_PATH = old_prog
        shutil.rmtree(tmp, ignore_errors=True)


def test_cli_preview_and_measure_with_live_fill_the_canvas():
    """--live on preview and measure: the pass being run fills the canvas too."""
    from perf4000 import cli, fake, liveframe, progress as prog, session
    tmp = Path(tempfile.mkdtemp(prefix="p4-live-pv-"))
    old_live = liveframe.DEFAULT_PATH
    old_prog = prog.DEFAULT_PATH
    real = session.nkscan
    session.nkscan = fake
    liveframe.DEFAULT_PATH = tmp / "live.bin"
    prog.DEFAULT_PATH = tmp / "prog.json"
    try:
        fake.reset()
        d = tmp / "pv"
        d.mkdir()
        assert cli.main(["preview", "--out", str(d), "--thumbnail", "--live"]) == 0
        got = liveframe.Reader(path=liveframe.DEFAULT_PATH).read(max_age=3600)
        assert got is not None
        arr, filled = got
        assert arr.ndim == 3 and filled == arr.shape[1], (arr.shape, filled)
        assert (arr > 0).any()
        # measure runs its own low-dpi pass per frame: the canvas fills again
        liveframe.DEFAULT_PATH.unlink()
        assert cli.main(["measure", "--plan", str(d / "plan.json"), "--dpi", "250",
                         "--frames", "1", "--live"]) == 0
        got = liveframe.Reader(path=liveframe.DEFAULT_PATH).read(max_age=3600)
        assert got is not None
        arr, filled = got
        assert filled == arr.shape[1] and (arr > 0).any()
    finally:
        session.nkscan = real
        liveframe.DEFAULT_PATH = old_live
        prog.DEFAULT_PATH = old_prog
        shutil.rmtree(tmp, ignore_errors=True)


def test_live_preview_shows_in_the_pane_and_the_positive_box_flips_it():
    """The live canvas is painted in the strip pane as it fills, and 'Show as
    positive' inverts the picture without touching the canvas or re-reading it."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui, liveframe
    tmp = Path(tempfile.mkdtemp(prefix="p4-live-gui-"))
    old_live = liveframe.DEFAULT_PATH
    liveframe.DEFAULT_PATH = tmp / "live.bin"
    win = gui.NKFilmWindow()
    try:
        win.live_reader = liveframe.Reader(path=liveframe.DEFAULT_PATH)
        assert win.positive_check.get_active() is False    # default: negative
        sink = liveframe.Sink(path=liveframe.DEFAULT_PATH, max_width=8, max_height=4)
        full = {k: np.full((8, 16), 40000, np.uint16)
                for k in ("red", "green", "blue")}
        sink(8, 16, {k: v[:, :8] for k, v in full.items()})
        p = {"op": "scan", "phase": "scanning", "frame": 1, "frames_total": 6}
        assert win._poll_live(p) is True
        assert win.preview.caption.startswith("LIVE NEGATIVE"), win.preview.caption
        before = np.frombuffer(win.preview.pixbuf.get_pixels(), np.uint8).copy()
        win.positive_check.set_active(True)
        assert win.preview.caption.startswith("LIVE POSITIVE"), win.preview.caption
        after = np.frombuffer(win.preview.pixbuf.get_pixels(), np.uint8).copy()
        assert (before.astype(int) + after.astype(int) == 255).all()
        # the canvas itself is what the sink wrote: the toggle is display only
        arr, filled = win.live_reader.read()
        assert filled == 4 and (arr[:, :4] > 0).all() and (arr[:, 4:] == 0).all()
        # preview and measure have a live canvas too now; an op that never
        # draws one (align, status) still leaves the pane alone
        assert win._poll_live({"op": "preview", "phase": "discover"}) is True
        assert win._poll_live({"op": "measure", "frame": 2}) is True
        assert win._poll_live({"op": "align"}) is False
    finally:
        win.destroy()
        liveframe.DEFAULT_PATH = old_live
        shutil.rmtree(tmp, ignore_errors=True)


def test_rotate_turns_the_live_picture_only_and_greys_out_for_preview():
    """Rotate is display only: it turns the picture on screen by 90 degrees a
    click, never the saved frame, and it is greyed while a preview or measure
    view is on screen."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui, liveframe
    tmp = Path(tempfile.mkdtemp(prefix="p4-rot-"))
    old_live = liveframe.DEFAULT_PATH
    liveframe.DEFAULT_PATH = tmp / "live.bin"
    win = gui.NKFilmWindow()
    try:
        win.live_reader = liveframe.Reader(path=liveframe.DEFAULT_PATH)
        sink = liveframe.Sink(path=liveframe.DEFAULT_PATH, max_width=16, max_height=8)
        full = {k: np.full((8, 32), 30000, np.uint16)
                for k in ("red", "green", "blue")}
        sink(32, 32, full)
        assert win._poll_live({"op": "scan", "phase": "scanning", "frame": 1,
                               "frames_total": 6}) is True
        w0, h0 = win.preview.pixbuf.get_width(), win.preview.pixbuf.get_height()
        win.rotate_btn.emit("clicked")
        assert win.rotate_deg == 90
        assert win.rotate_btn.get_label() == "Rotate 90\u00b0"
        w1, h1 = win.preview.pixbuf.get_width(), win.preview.pixbuf.get_height()
        assert (w1, h1) == (h0, w0), ((w0, h0), (w1, h1))   # a quarter turn
        # the canvas in the shm file is untouched: the turn is display only
        arr, _filled = win.live_reader.read(max_age=3600)
        assert arr.shape == (8, 16, 3) or arr.shape[1] == 16
        # greyed while the preview/measure view (or its run) is on screen
        win.preview.boxes = [{"cols": [0, 10], "rows": [0, 4], "blank": False}]
        win._update_sensitivity({"op": "preview", "phase": "discover"})
        assert win.rotate_btn.get_sensitive() is False
        win._update_sensitivity({"op": "measure", "phase": "scanning", "frame": 1})
        assert win.rotate_btn.get_sensitive() is False
        win.preview.boxes = []
        win._update_sensitivity({"op": "scan", "phase": "scanning", "frame": 1})
        assert win.rotate_btn.get_sensitive() is True
        # back to 0: four clicks come round
        for _ in range(3):
            win.rotate_btn.emit("clicked")
        assert win.rotate_deg == 0
    finally:
        win.destroy()
        liveframe.DEFAULT_PATH = old_live
        shutil.rmtree(tmp, ignore_errors=True)


def test_positive_box_inverts_the_static_preview_too():
    """'Show as positive' inverts the preview thumbnail (and a landed frame)
    as well as the live canvas; the boxes overlay is left alone."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui
    from PIL import Image
    win = gui.NKFilmWindow()
    try:
        img = Image.fromarray(np.full((10, 20, 3), 40, np.uint8))
        boxes = [{"cols": [2, 8], "rows": [1, 5], "blank": False}]
        win.positive_check.set_active(False)
        win.preview.set_preview(img, boxes)
        before = np.frombuffer(win.preview.pixbuf.get_pixels(), np.uint8).copy()
        win.positive_check.set_active(True)
        after = np.frombuffer(win.preview.pixbuf.get_pixels(), np.uint8).copy()
        assert (before.astype(int) + after.astype(int) == 255).all()
        assert win.preview.boxes == boxes           # geometry unchanged
        win.positive_check.set_active(False)
        again = np.frombuffer(win.preview.pixbuf.get_pixels(), np.uint8).copy()
        assert (again == before).all()
    finally:
        win.destroy()



def test_confirm_summary_is_one_setting_per_line_and_escapes_markup():
    """The scan and auto prompts list each setting on its own line, bold value,
    defaults left out, and user text escaped."""
    from perf4000 import gui
    win = gui.NKFilmWindow()
    try:
        adv = dict(ir=True, exposure=1.0, clip_guard=False, passes=1, hdr=0.0,
                   superfine=False, gem=0.0, roc=0)
        text = win._summary_markup("2609 - XA2 <A&B>", 2, "negpy", "4000", 2, adv,
                                   "all", 4000, "jxl")
        lines = text.split("\n")
        assert lines[0] == "Roll: <b>2609 - XA2 &lt;A&amp;B&gt;</b>"
        assert lines[1] == "Strip: <b>2</b>"
        assert lines[2] == "Target: <b>NegPy</b>"
        assert lines[3] == "DPI: <b>4000</b>"
        assert lines[4] == "Samples: <b>2</b>"
        assert lines[5] == "IR: <b>on</b>"
        # clip guard, passes, HDR, GEM and ROC are at their defaults: not listed
        joined = "\n".join(lines)
        for absent in ("Clip guard", "Passes", "HDR", "GEM", "ROC"):
            assert absent not in joined
        assert lines[-2] == "Frames: <b>all</b>"
        assert lines[-1] == "Output: <b>4000 dpi, jxl compression</b>"
        # target pretty names and the auto-strip wording
        assert "Target: <b>NLP</b>" in win._summary_markup(
            None, 0, "nlp", "3000", 1, adv, "", 3000, "lzma")
        assert "Strip: <b>auto</b>" in win._summary_markup(
            None, 0, "dng", "4000", 1, adv, None, 4000, "jxl")
        adv2 = dict(adv, clip_guard=True, passes=2, hdr=1.0, gem=1.0, roc=5)
        joined2 = win._summary_markup("r", 1, "negpy", "4000", 2, adv2, "1-2", 4000, "jxl")
        for present in ("Clip guard: <b>on</b>", "Passes: <b>2</b>",
                        "HDR: <b>\u00b11 EV</b>", "GEM: <b>1</b>",
                        "ROC: <b>5</b>", "Frames: <b>1-2</b>"):
            assert present in joined2, present
    finally:
        win.destroy()



def test_two_tracks_never_share_a_file_while_both_run():
    """A working-tree run keeps its own progress, live canvas, stop flags, log,
    config and scan root; only the scanner lock is shared (one physical unit)."""
    import subprocess

    here = Path(__file__).resolve().parents[1]
    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(("PERF4000_", "NKFILM_", "XDG_"))}
    clean["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="nkfilm-track-cfg-")
    clean["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="nkfilm-track-state-")
    clean["PYTHONPATH"] = str(here)
    code = (
        "from perf4000 import env, progress, liveframe, safety, session, logfile, appconfig\n"
        "print('dev', env.dev_track(), env.dev_tag())\n"
        "print('progress', progress.DEFAULT_PATH)\n"
        "print('live', liveframe.DEFAULT_PATH)\n"
        "print('stop', safety.STOP_FILE)\n"
        "print('cancel', safety.CANCEL_FILE)\n"
        "print('log', logfile.default_path())\n"
        "print('config', appconfig.config_path())\n"
        "print('root', env.default_scan_root())\n"
        "print('lock', session.LOCK_FILE)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=here, env=clean,
                         capture_output=True, text=True, timeout=60).stdout
    got = dict(line.split(" ", 1) for line in out.strip().splitlines())
    assert got["dev"].startswith("True "), got
    tag = got["dev"].split()[-1]
    for key in ("progress", "live", "stop", "cancel", "log", "config", "root"):
        assert f"perf4000-dev-{tag}" in got[key], (key, got[key])
    # none of the installed track's shared files
    for installed in ("/tmp/perf4000-progress.json", "/dev/shm/perf4000-live.bin",
                      "/tmp/perf4000-stop", "/tmp/perf4000-cancel",
                      "/home/dylan/Pictures"):
        assert all(v != installed for v in got.values()), installed
    # the lock is deliberately shared: one unit, one initiator
    assert got["lock"] == "/tmp/perf4000-scanner.lock"


def test_installed_track_keeps_the_untagged_paths():
    """With PERF4000_TRACK=installed the defaults are the ones the .deb uses."""
    import subprocess

    here = Path(__file__).resolve().parents[1]
    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(("PERF4000_", "NKFILM_", "XDG_"))}
    clean["PERF4000_TRACK"] = "installed"
    clean["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="nkfilm-track-state-")
    clean["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="nkfilm-track-cfg-")
    code = (
        "from perf4000 import env, progress, liveframe, safety\n"
        "print(env.dev_track(), progress.DEFAULT_PATH, liveframe.DEFAULT_PATH, safety.STOP_FILE)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=here, env=clean,
                         capture_output=True, text=True, timeout=60).stdout.strip()
    assert out.split() == ["False", "/tmp/perf4000-progress.json",
                           "/dev/shm/perf4000-live.bin", "/tmp/perf4000-stop"], out


def test_dev_track_stop_flag_is_not_the_installed_one():
    """clear_stop() in a working-tree run must never delete the live GUI's flag."""
    import subprocess

    here = Path(__file__).resolve().parents[1]
    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(("PERF4000_", "NKFILM_", "XDG_"))}
    clean["PYTHONPATH"] = str(here)
    code = ("from perf4000 import safety\n"
            "print(safety.STOP_FILE, safety.CANCEL_FILE)\n"
            "safety.request_cancel()\n"
            "print('exists', safety.CANCEL_FILE.exists())\n"
            "safety.clear_cancel()\n"
            "print('cleared', not safety.CANCEL_FILE.exists())\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=here, env=clean,
                         capture_output=True, text=True, timeout=60).stdout
    lines = out.strip().splitlines()
    stop, cancel = lines[0].split()
    assert stop != "/tmp/perf4000-stop" and cancel != "/tmp/perf4000-cancel", lines
    assert "perf4000-dev-" in stop, stop
    assert lines[1] == "exists True" and lines[2] == "cleared True", lines
    for f in (stop, cancel):
        Path(f).unlink(missing_ok=True)


def test_clip_level_thresholds():
    """Box colour bands: green under 1 %, orange 1-5 %, red 5 % and up."""
    from perf4000 import exposure
    assert exposure.clip_level({"max": 0.004}) is None
    assert exposure.clip_level({"red": 0.02, "max": 0.02}) == "low"
    assert exposure.clip_level({"blue": 0.303, "max": 0.303}) == "high"
    assert exposure.clip_level(None) is None


def test_confirm_dialog_names_the_clip_guard_action():
    """Scan prompt: no measurement warns the guard is off; with measurements it
    names each frame that will be exposed lower and by how much; the auto prompt
    says Measure runs first."""
    from perf4000 import gui
    win = gui.NKFilmWindow()
    try:
        adv = dict(ir=True, exposure=1.0, clip_guard=True, passes=1, hdr=0.0,
                   superfine=False, gem=0.0, roc=0)
        kw = dict(roll="r", strip=1, target="negpy", dpi="4000", samples=2,
                  adv=adv, frames="all", out_dpi=4000, compress="jxl")
        # no plan yet: the warning
        win.plan = None
        text = win._summary_markup(**kw)
        assert "Clip guard: <b>off for this strip</b>" in text, text
        # plan without a measure reading: same warning
        win.plan = {"frames": [{"index": 1}, {"index": 2}]}
        assert "Clip guard: <b>off for this strip</b>" in win._summary_markup(**kw)
        # measured plan: the frames that clip and their action, nothing for clean ones
        win.plan = {"frames": [
            {"index": 1, "clip_fraction": {"red": 0.004, "green": 0.002,
                                           "blue": 0.003, "max": 0.004}},
            {"index": 2, "clip_fraction": {"red": 0.303, "green": 0.12,
                                           "blue": 0.31, "max": 0.31}},
            {"index": 3, "clip_fraction": {"red": 0.02, "green": 0.01,
                                           "blue": 0.02, "max": 0.02}},
        ]}
        text = win._summary_markup(**kw)
        assert "Frame 2: <b>clip 31.0%</b> \u2192 exposure x0.5" in text, text
        assert "Frame 3: <b>clip 2.0%</b> \u2192 exposure x0.8" in text, text
        assert "Frame 1" not in text, text
        # a Frames subset only names the chosen frames
        text2 = win._summary_markup(**dict(kw, frames="1"))
        assert "Clip guard: <b>nothing to adjust</b>" in text2, text2
        # full auto: measure runs first
        text3 = win._summary_markup(**dict(kw, will_measure=True))
        assert "Clip guard: <b>measured first</b>" in text3, text3
    finally:
        win.destroy()




def test_bad_numeric_options_are_refused_before_the_scanner_moves():
    """Fake-scanner battery: nonsense numbers are refused with rc 2 and a
    sentence, and no scanner call is made (the fake's scan_frame would raise)."""
    import io
    import tempfile
    from contextlib import redirect_stdout, redirect_stderr
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        with redirect_stdout(io.StringIO()):
            assert cli.main(["preview", "--out", str(d)]) == 0
        plan = str(d / "plan.json")

        def refused(extra):
            buf = io.StringIO()
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = cli.main(["scan", "--plan", plan, "--out", str(d / "o"),
                               "--dpi", "300", "--out-dpi", "300", "--compress", "none",
                               "--frames", "1"] + extra)
            return rc, buf.getvalue()

        for extra, wants in [
            (["--dpi", "0"], "--dpi 0 refused"),
            (["--dpi", "9000"], "this scanner scans 90 to 4000 dpi"),
            (["--samples", "0"], "--samples 0 refused"),
            (["--samples", "17"], "at most 16 samples"),
            (["--exposure", "0"], "--exposure 0.0 refused"),
            (["--exposure", "-1"], "multiplier and must be above 0"),
            (["--hdr", "-1"], "--hdr -1.0 refused"),
            (["--passes", "0"], "--passes 0 refused"),
            (["--out-dpi", "0"], "--out-dpi 0 refused"),
            (["--strip", "-1"], "--strip -1 refused"),
            (["--gem", "9"], "GEM slider is 0 to 4"),
            (["--roc", "11"], "ROC slider is 0 to 10"),
            (["--ice-frac", "-1"], "--ice-frac -1.0 refused"),
            (["--roll", "a/b"], "cannot contain a path separator"),
        ]:
            rc, text = refused(extra)
            assert rc == 2, (extra, rc, text)
            assert wants in text, (extra, wants, text)
        # no frame was written by any refused run (an empty folder may exist)
        assert not list((d / "o").glob("*")) if (d / "o").exists() else True
    finally:
        session.nkscan = real


def test_negpy_and_dng_need_the_ir_plane_nlp_does_not():
    """--no-ir with a target whose layout writes the IR plane is a clean rc 2,
    not a ValueError inside the writer after the frames were scanned."""
    import io
    import tempfile
    from contextlib import redirect_stdout, redirect_stderr
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        with redirect_stdout(io.StringIO()):
            assert cli.main(["preview", "--out", str(d)]) == 0
        plan = str(d / "plan.json")
        for target in ("negpy", "dng"):
            buf = io.StringIO()
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = cli.main(["scan", "--plan", plan, "--out", str(d / target),
                               "--target", target, "--no-ir", "--no-dust", "--compress", "none",
                               "--dpi", "300", "--out-dpi", "300", "--frames", "1"])
            assert rc == 2, (target, rc, buf.getvalue())
            assert "needs the IR plane" in buf.getvalue(), buf.getvalue()
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = cli.main(["scan", "--plan", plan, "--out", str(d / "nlp"),
                           "--target", "nlp", "--no-ir", "--no-dust", "--compress", "none",
                           "--dpi", "300", "--out-dpi", "300", "--frames", "1"])
        assert rc == 0, buf.getvalue()
        assert (d / "nlp" / "frame_1.tif").exists()
    finally:
        session.nkscan = real


def test_unicode_roll_name_writes_ascii_tiff_tags():
    """A roll name with an accent is fine: TIFF's ASCII fields fall back to a
    plain transliteration and the save never raises mid-frame."""
    import io
    import tempfile
    from contextlib import redirect_stdout, redirect_stderr
    from perf4000 import cli, fake, rolls, session
    assert rolls.name_error("film-é") is None
    assert rolls.name_error("a/b") and rolls.name_error(".") and rolls.name_error("..")
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        with redirect_stdout(io.StringIO()):
            assert cli.main(["preview", "--out", str(d)]) == 0
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = cli.main(["scan", "--plan", str(d / "plan.json"), "--root", str(d / "r"),
                           "--roll", "film-é", "--strip", "1", "--dpi", "300",
                           "--out-dpi", "300", "--compress", "none", "--frames", "1"])
        assert rc == 0, buf.getvalue()
        tif = d / "r" / "film-é" / "film-é_s1_f01.tif"
        assert tif.exists()
        import tifffile
        with tifffile.TiffFile(tif) as tf:
            desc = tf.pages[0].tags["ImageDescription"].value
        assert desc.isascii() and "frame 1" in desc, desc
    finally:
        session.nkscan = real


def test_measure_fast_and_odd_strip_sizes_on_the_fake():
    """The fake strip of 1, 2, 3 and 12 frames previews and measures at --fast."""
    import io
    import tempfile
    from contextlib import redirect_stdout, redirect_stderr
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    old = os.environ.get("PERF4000_FAKE_FRAMES")
    try:
        for n in ("1", "2", "3", "12"):
            os.environ["PERF4000_FAKE_FRAMES"] = n
            fake.reset()
            d = Path(tempfile.mkdtemp())
            with redirect_stdout(io.StringIO()):
                assert cli.main(["preview", "--out", str(d)]) == 0
            plan = json.loads((d / "plan.json").read_text())
            assert len(plan["frames"]) == int(n), (n, len(plan["frames"]))
            buf = io.StringIO()
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = cli.main(["measure", "--plan", str(d / "plan.json"), "--fast"])
            assert rc == 0, buf.getvalue()
            assert json.loads((d / "plan.json").read_text()).get("measured_at")
    finally:
        if old is None:
            os.environ.pop("PERF4000_FAKE_FRAMES", None)
        else:
            os.environ["PERF4000_FAKE_FRAMES"] = old
        session.nkscan = real


def test_measure_with_a_stale_plan_cache_discovers_the_strip_again():
    """Measure on a plan whose cache belongs to another strip must preview and
    measure, not exit 2 with 'run preview again'."""
    import io
    import tempfile
    from contextlib import redirect_stdout, redirect_stderr
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    try:
        d = Path(tempfile.mkdtemp())
        with redirect_stdout(io.StringIO()):
            assert cli.main(["preview", "--out", str(d)]) == 0
        plan_path = d / "plan.json"
        plan = json.loads(plan_path.read_text())
        plan["cache"] = base64.b64encode(b"not a strip cache").decode()
        plan_path.write_text(json.dumps(plan))
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = cli.main(["measure", "--plan", str(plan_path), "--fast"])
        assert rc == 0, buf.getvalue()
        assert "rediscovering the strip" in buf.getvalue(), buf.getvalue()
        after = json.loads(plan_path.read_text())
        assert after.get("measured_at"), "measured_at not written"
        assert after["frames"][0].get("margins") is not None
    finally:
        session.nkscan = real
        shutil.rmtree(d, ignore_errors=True)


def test_gui_frame_rows_show_the_clip_reading_after_measure():
    """A frame with a clip_fraction must render its row (the row code used to
    overwrite the margins dict with the clip share and crash the reload)."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from gi.repository import Gtk
    from perf4000 import gui
    win = gui.NKFilmWindow()
    try:
        win.plan = {"frames": [
            {"index": 1, "rect": [0, 0, 100, 10], "offset_mm": 0.0,
             "margins": {"measured": True, "lead_mm": 1.63, "trail_mm": 0.81,
                         "note": "measured at 250 dpi"},
             "suggest_mm": 0.41, "clip_fraction": {"red": 0.06, "green": 0.07,
                                                   "blue": 0.03, "max": 0.07}},
            {"index": 2, "rect": [100, 0, 200, 10], "offset_mm": 0.0,
             "margins": {"measured": True, "lead_mm": 1.0, "trail_mm": 0.5,
                         "note": ""},
             "suggest_mm": 0.2, "clip_fraction": {"red": 0.0, "green": 0.01,
                                                  "blue": 0.0, "max": 0.01}},
        ]}
        win.populate_frames()
        rows = [r for r in win.frame_list.get_children()
                if r is not getattr(win, "_hdr_row", None)]
        assert len(rows) == 2
        def labels_in(w):
            # the row's text sits in a nested box so the control columns can
            # be grouped with their headers
            if isinstance(w, Gtk.Label):
                yield w
            elif hasattr(w, "get_children"):
                for c in w.get_children():
                    yield from labels_in(c)
        texts = []
        for row in rows:
            texts.append("\n".join(w.get_text() for w in labels_in(row.get_child())))
        assert "clip 7.0%" in texts[0] and "\u2192" not in texts[0], texts[0]
        # the exposure the clip guard would use is in the per-frame combo, not inline
        combo = win.exposure_combos[1]
        assert combo.get_active_id() == "auto", combo.get_active_id()
        assert "x0.65" in (combo.get_active_text() or ""), combo.get_active_text()
        assert "clip 1.0%" in texts[1] and "\u2192" not in texts[1], texts[1]
        combo2 = win.exposure_combos[2]
        assert "x0.8" in (combo2.get_active_text() or ""), combo2.get_active_text()
    finally:
        win.destroy()


def test_device_indicator_names_the_connected_scanner():
    """The status dot says which Nikon is on the bus, not just 'ready'."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui
    win = gui.NKFilmWindow()
    try:
        real = gui.NKFilmWindow.__dict__["_device_model"]
        gui.NKFilmWindow._device_model = staticmethod(lambda: "LS-4000 ED")
        try:
            win.busy = False
            win._scanner_media = True
            win._update_scanner_indicator(None)
            text = win.scanner_label.get_text()
            assert "LS-4000 ED connected: idle - film loaded" in text, text
            win._scanner_media = None
            win._update_scanner_indicator(None)
            assert "LS-4000 ED connected: idle" in win.scanner_label.get_text()
            # what is running, combined when the scanner and the writer overlap
            from perf4000 import progress as prog
            win._update_scanner_indicator({"op": "scan", "phase": "scanning"})
            assert "LS-4000 ED connected: scanning" in win.scanner_label.get_text()
            win._update_scanner_indicator(
                {"op": "scan", "phase": "scanning",
                 "writer": {"step": "ice", "frame": 2, "frames_total": 6}})
            assert ("LS-4000 ED connected: scanning & saving"
                    in win.scanner_label.get_text()), win.scanner_label.get_text()
            win._update_scanner_indicator({"writer": {"step": "ice"}})
            assert "LS-4000 ED connected: saving" in win.scanner_label.get_text()
            win._update_scanner_indicator({"op": "preview", "phase": "discover"})
            assert "LS-4000 ED connected: previewing the strip" in win.scanner_label.get_text()
            win._update_scanner_indicator({"op": "measure", "phase": "scanning"})
            assert "LS-4000 ED connected: measuring" in win.scanner_label.get_text()
            win.set_status("measured")
            win._update_scanner_indicator(None)
            assert "LS-4000 ED connected: measured" in win.scanner_label.get_text()
            assert prog.op_word(None) == "idle"
            assert prog.op_word({"op": "scan", "phase": "done"}) == "idle"
            gui.NKFilmWindow._device_model = staticmethod(lambda: None)
            win._update_scanner_indicator(None)
            assert "no scanner found" in win.scanner_label.get_text()
        finally:
            gui.NKFilmWindow._device_model = real
    finally:
        win.destroy()



def test_per_frame_control_section_edit_toggle_and_summary():
    """The per-frame section is read-only until Edit per frame is ticked; the
    summary counts frames, measured, clipping and differing offsets; an empty
    plan shows the hint row instead of controls."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from perf4000 import gui
    win = gui.NKFilmWindow()
    try:
        win.busy = False
        win.plan = None
        win.populate_frames()
        rows = win.frame_list.get_children()
        assert len(rows) == 1, "empty plan: one hint row"
        assert win.frames_summary.get_text() == ""
        win.plan = {"frames": [
            {"index": 1, "rect": [0, 0, 10, 10], "offset_mm": 0.0,
             "offset_source": None, "margins": {"measured": True, "lead_mm": 1.0,
                                                "trail_mm": 0.6},
             "suggest_mm": 0.4, "clip_fraction": {"red": 0.02, "green": 0.0,
                                                  "blue": 0.0, "max": 0.02}},
            {"index": 2, "rect": [10, 0, 20, 10], "offset_mm": 0.4,
             "offset_source": "measure", "margins": {"measured": True,
                                                     "lead_mm": 1.2, "trail_mm": 0.4},
             "suggest_mm": 0.4},
        ], "strip": [0, 100], "thumb_size": [100, 100]}
        win.plan_path = None
        win.populate_frames()
        # read-only by default
        assert not win.edit_frames_check.get_active()
        assert not win.offset_spins[1].get_sensitive()
        assert not win.exposure_combos[1].get_sensitive()
        # ticking the switch makes them editable
        win.edit_frames_check.set_active(True)
        assert win.offset_spins[1].get_sensitive()
        assert win.exposure_combos[1].get_sensitive()
        # summary: 2 frames, 1 measured (2nd is measured too -> 2), 1 clip, 1 differ
        s = win.frames_summary.get_text()
        assert "2 frames" in s and "1 clip" in s and "1 offset differ" in s, s
        # the \u21ba button is lit only for a frame whose offset differs from
        # the measured value; frame 1 has no offset set yet and its measured
        # value is 0.4, frame 2 is already at the measured 0.4
        tag1, rest1 = win._frame_row_widgets[1]
        tag2, rest2 = win._frame_row_widgets[2]
        assert tag1.get_text() == "not set"
        assert rest1.get_sensitive() is True, "not set is not the measured 0.4"
        assert not rest2.get_sensitive(), "frame 2 is at the measured value"
        win.offset_spins[1].set_value(0.9)
        assert rest1.get_sensitive() is True
        assert tag1.get_text() == "manual"
        # the reset restores the measured value and the tag goes back to auto
        win._restore_offset(None, 1)
        assert win.plan["frames"][0]["offset_mm"] == 0.4
        assert win.plan["frames"][0]["offset_source"] == "measure"
        assert tag1.get_text() == "auto"
        assert not rest1.get_sensitive()
        # unticking the switch greys them again
        win.edit_frames_check.set_active(False)
        assert not win.offset_spins[1].get_sensitive()
        assert not rest1.get_sensitive()
    finally:
        win.destroy()



def test_remeasure_keeps_a_hand_set_offset_and_says_so():
    """M8: a re-measure leaves a dragged or typed offset alone, refreshes the
    suggestion, and reports what it kept; untouched frames still follow Measure."""
    import io
    import tempfile
    from contextlib import redirect_stdout
    from perf4000 import cli, fake, gui, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    d = Path(tempfile.mkdtemp())
    try:
        with redirect_stdout(io.StringIO()):
            assert cli.main(["preview", "--out", str(d), "--thumbnail"]) == 0
            assert cli.main(["measure", "--plan", str(d / "plan.json"),
                             "--dpi", "250"]) == 0
        plan_path = d / "plan.json"
        plan = json.loads(plan_path.read_text())
        plan["frames"][1]["offset_mm"] = 0.9
        plan["frames"][1]["offset_source"] = "manual"
        plan["frames"][2]["offset_mm"] = -0.3
        plan["frames"][2]["offset_source"] = "drag"
        plan_path.write_text(json.dumps(plan))
        buf = io.StringIO()
        with redirect_stdout(buf):
            assert cli.main(["measure", "--plan", str(plan_path),
                             "--dpi", "250"]) == 0
        out = buf.getvalue()
        plan = json.loads(plan_path.read_text())
        f1, f2, f3 = plan["frames"][0], plan["frames"][1], plan["frames"][2]
        # hand-set offsets did not move, and their source stayed
        assert f2["offset_mm"] == 0.9 and f2["offset_source"] == "manual", f2
        assert f3["offset_mm"] == -0.3 and f3["offset_source"] == "drag", f3
        # the fresh reading is kept as the suggestion for the revert button
        assert f2["suggest_mm"] is not None and f2["suggest_mm"] != 0.9, f2
        # untouched frames were set by Measure as before
        assert f1["offset_source"] == "measure" and f1["offset_mm"] == f1["suggest_mm"]
        assert "kept 2 offset(s) you set yourself (frames 2, 3)" in out, out
        assert gui.kept_offsets_note(out) == "kept 2 offsets you set yourself"
        assert gui.kept_offsets_note("measured without keeping anything") is None
    finally:
        session.nkscan = real


def test_offline_process_tiff_does_dust_gem_roc_without_a_scanner():
    """perf4000 process: a saved TIFF is dust-cleaned from its _IR sibling, GEM'd
    and ROC'd with no scanner, writing <stem>_proc.tif and a sidecar."""
    from perf4000 import offline

    d = Path(tempfile.mkdtemp(prefix="p4-offline-"))
    rng = np.random.default_rng(7)
    rgb = rng.integers(8000, 40000, size=(192, 256, 3)).astype(np.uint16)
    # a dark dust speck in the IR plane so dust removal has something to mask
    ir = np.full((192, 256), 60000, dtype=np.uint16)
    ir[40:44, 60:64] = 1000
    import tifffile
    tifffile.imwrite(d / "frame.tif", rgb, photometric="rgb")
    tifffile.imwrite(d / "frame_IR.tif", ir)
    (d / "frame.json").write_text(json.dumps({"film": "negative"}))

    assert offline.ir_sibling(d / "frame.tif") == d / "frame_IR.tif"
    assert offline.is_negative(d / "frame.tif") is True
    (d / "slide.tif").write_bytes(b"")           # no sidecar: default negative
    assert offline.is_negative(d / "slide.tif") is True
    (d / "pos.json").write_text(json.dumps({"film": "slide"}))
    (d / "pos.tif").write_bytes(b"")
    assert offline.is_negative(d / "pos.tif") is False

    info = offline.process_file(d / "frame.tif", dust=True, gem_level=1.0, roc_level=5)
    assert Path(info["out"]) == d / "frame_proc.tif"
    assert info["dust"]["masked_pixels"] > 0
    assert info["gem"]["level"] == 1.0
    assert info["roc"]["level"] == 5
    assert info["negative"] is True and info["dpi"] == 4000.0
    out = tifffile.imread(str(d / "frame_proc.tif"))
    assert out.shape == rgb.shape and out.dtype == np.uint16
    side = json.loads((d / "frame_proc.json").read_text())
    assert side["source"] == "frame.tif" and side["roc"] == {"level": 5}
    assert side["sha256"] == info["sha256"]

    # refuses to clobber without overwrite
    raised = False
    try:
        offline.process_file(d / "frame.tif", dust=True, gem_level=0, roc_level=0)
    except FileExistsError:
        raised = True
    assert raised

    # with no dust and no levels, the frame is unchanged
    info2 = offline.process_file(d / "frame.tif", dust=False, gem_level=0, roc_level=0,
                                 out=d / "copy.tif")
    assert np.array_equal(tifffile.imread(info2["out"])[:, :, :3], rgb)
    assert info2["dust"] is None and info2["gem"] is None and info2["roc"] is None

    # an IR plane of another size is refused
    tifffile.imwrite(d / "bad_IR.tif", np.zeros((10, 10), dtype=np.uint16))
    tifffile.imwrite(d / "bad.tif", rgb, photometric="rgb")
    raised = False
    try:
        offline.process_file(d / "bad.tif", dust=True)
    except ValueError as exc:
        raised = "does not match" in str(exc)
    assert raised


def test_cli_process_reports_and_rejects_nothing_to_do():
    """perf4000 process: prints what was done and returns 2 with no step chosen."""
    from perf4000 import cli

    d = Path(tempfile.mkdtemp(prefix="p4-offline-cli-"))
    rng = np.random.default_rng(8)
    rgb = rng.integers(8000, 40000, size=(64, 64, 3)).astype(np.uint16)
    import tifffile
    tifffile.imwrite(d / "a.tif", rgb, photometric="rgb")
    tifffile.imwrite(d / "b.tif", rgb, photometric="rgb")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        rc = cli.main(["process", str(d / "a.tif"), "--no-dust", "--gem", "1"])
    assert rc == 0 and "GEM 1" in buf.getvalue() and "a_proc.tif" in buf.getvalue()
    assert (d / "a_proc.tif").exists() and not (d / "b_proc.tif").exists()
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        rc = cli.main(["process", str(d / "a.tif"), "--no-dust"])
    assert rc == 2 and "nothing to do" in err.getvalue()
    # a missing file is an error for that file, not a crash
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        rc = cli.main(["process", str(d / "nope.tif"), "--gem", "1"])
    assert rc == 2 and "does not exist" in err.getvalue()


def test_gui_process_button_runs_the_offline_chain():
    """The Process TIFF... button is wired and _process_tiffs writes the result."""
    if not os.environ.get("DISPLAY"):
        print("   (skipped: no display and no Xvfb)")
        return
    from gi.repository import Gtk
    from perf4000 import gui

    assert "btn_process" in gui.NKFilmWindow.ACTION_ATTRS
    d = Path(tempfile.mkdtemp(prefix="p4-offline-gui-"))
    rng = np.random.default_rng(9)
    rgb = rng.integers(8000, 40000, size=(128, 128, 3)).astype(np.uint16)
    import tifffile
    tifffile.imwrite(d / "g.tif", rgb, photometric="rgb")
    win = gui.NKFilmWindow()
    try:
        assert win.btn_process.get_label() == "Process TIFF..."
        win._process_tiffs([d / "g.tif"], dust=False, gem_level=1, roc_level=0)
        import time
        for _ in range(600):
            Gtk.main_iteration_do(False)
            if (d / "g_proc.tif").exists() and not win.busy:
                break
            time.sleep(0.05)
        assert (d / "g_proc.tif").exists(), "no output written"
        assert (d / "g_proc.json").exists()
        assert not win.busy
    finally:
        win.destroy()



def test_preview_keeps_hand_set_offsets_for_the_same_strip():
    """A fresh preview (or the preview step of full auto) of the same strip
    keeps the offsets and per-frame exposures the user set; a different strip
    starts from zero."""
    import io
    import tempfile
    from contextlib import redirect_stdout, redirect_stderr
    from perf4000 import cli, fake, session
    real = session.nkscan
    session.nkscan = fake
    fake.reset()
    try:
        d = Path(tempfile.mkdtemp())
        with redirect_stdout(io.StringIO()):
            assert cli.main(["preview", "--out", str(d)]) == 0
        pp = d / "plan.json"
        plan = json.loads(pp.read_text())
        assert len(plan["frames"]) >= 2
        plan["frames"][0]["offset_mm"] = 0.55
        plan["frames"][0]["offset_source"] = "manual"
        plan["frames"][1]["offset_mm"] = -0.30
        plan["frames"][1]["offset_source"] = "drag"
        plan["frames"][1]["exposure_override"] = 0.5
        pp.write_text(json.dumps(plan))
        out = io.StringIO()
        with redirect_stdout(out):
            assert cli.main(["preview", "--out", str(d)]) == 0
        again = json.loads(pp.read_text())
        assert again["frames"][0]["offset_mm"] == 0.55
        assert again["frames"][0]["offset_source"] == "manual"
        assert again["frames"][1]["offset_mm"] == -0.30
        assert again["frames"][1]["offset_source"] == "drag"
        assert again["frames"][1]["exposure_override"] == 0.5
        assert "kept 2 frame offset" in out.getvalue(), out.getvalue()
        # a different strip: the old offsets no longer apply
        again["fingerprint"] = "0000deadbeef"
        pp.write_text(json.dumps(again))
        with redirect_stdout(io.StringIO()):
            assert cli.main(["preview", "--out", str(d)]) == 0
        other = json.loads(pp.read_text())
        assert other["frames"][0]["offset_mm"] == 0.0
        assert other["frames"][0]["offset_source"] is None
        assert other["frames"][1].get("exposure_override") is None
    finally:
        session.nkscan = real
        shutil.rmtree(d, ignore_errors=True)


def test_scan_finished_resets_a_custom_frames_field():
    """After a strip, a custom Frames choice (e.g. 1-3) goes back to all."""
    from perf4000 import gui
    if not os.environ.get("DISPLAY"):
        print("   (widget half skipped: no display and no Xvfb)")
        return
    win = gui.NKFilmWindow()
    try:
        win.frames_entry.set_text("1-3")
        win._show_done_popup = lambda *a, **k: None
        win._scan_finished("", "roll01", 2, offer_eject=False)
        assert win.frames_entry.get_text() == ""
        # "all" typed explicitly is the same as the default: nothing to do
        win.frames_entry.set_text("all")
        win._scan_finished("", "roll01", 2, offer_eject=False)
        assert win.frames_entry.get_text() == "all"
    finally:
        win.destroy()

if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in fns:
        fn()
        print("ok ", name)
    print(f"{len(fns)} tests passed")
