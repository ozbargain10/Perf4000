# Other people's work on the Coolscan problem

Survey run 2026-12-20 21:28 AEDT via the GitHub API. Sorted by what it is
worth to this project, not by stars. Every claim below is the upstream
project's own; nothing here has been tested on M90q.

## Direct reads on the LS-4000

**presstheshutter/scan-studio-for-coolscan** - GPL-3.0, Python/PyQt5, pushed
2026-12-20. Claims hardware-verified **Coolscan 4000 ED (LS-4000, FireWire)**
plus LS-50/LS-5000/LS-9000, SA-21 and MA-21. Windows (`scsiscan.sys` SBP-2 raw
SCSI) and macOS (libusb, USB only), **no Linux path**. It is a GUI app, not a
CLI. But the source is the deepest written account of the LS-4000 protocol
found anywhere:

- `SET BOUNDARY (0x2A/0x88)` 6-slot layout in `6000 MUD` units, plus the
  `0x8F` frame feed table, unified across LS-50/LS-4000/LS-5000. This is the
  per-frame offset mechanism Ultron's briefing asks for, already reverse
  engineered.
- Auto Y-offset calibration by cross-correlation: 200 DPI probe on LS-4000
  (400 on LS-5000) after strip preview, then compensate the insertion offset.
  Reports real numbers: 35mm 6-frame pitch 38.0 mm, LS-5000 end-roller drift
  -0.52 mm, SA-21 slot-6 cap `LS5000_MAX_BASE_MUD = 854`.
- IR captured as Window ID 9; dust removal is directional ridge detection +
  dual-path hysteresis + C-41 crosstalk correction + 64x64 Telea inpainting +
  correlated grain synthesis. Byte-identical non-dust pixels on linear export.
- LS-4000 is 14-bit output (LS-5000/LS-9000 are 16-bit).
- Also does 1x-16x multisampling on the LS-4000, IT8.7/1 calibration, and a
  `_linear.tif` 16-bit gamma 1.0 export for Negative Lab Pro / darktable.

GPL-3.0 means its code cannot be folded into MIT nkscan; read it for the
protocol constants only.

**activexray/nkscan** - MIT, Rust, the one already installed. Open issues that
matter: #71 "Firewire driver crashing on windows 10 with a 4000", #83 LS-40 +
SA-30 preview fails with a hardware error, #70 wrong frame count on preview.
Fork `wtouchstone/nkscan` was pushed 2026-12-15.

**petard/backends** - fork of the SANE backends, C, last push 2026-06-18.
Commit `11220e6` "coolscan3: enable IR scanning, report adapter/film in -L,
abort <1000 dpi" - a backport from an LS-50 fork.

- It delivers IR as a **second SANE_FRAME_GRAY frame after the RGB frame**,
  which sidesteps the `SANE_FRAME_RGBI` problem the briefing described. Usage
  is `scanimage --infrared=yes --batch=out_%d.tiff --batch-count=2`.
  So "SANE cannot do IR" is true of upstream releases, not of this fork.
- `scanimage -L` reports the mounted adapter and film status from INQUIRY
  vendor page `0xc1`, byte 74 = adapter frame capacity, byte 75 = frames loaded.
- **Caution:** the commit says scanning below 1000 dpi crashes the scanner
  (hangs mid-transfer, needs a power cycle) and only `--preview` is exempt.
  That is the LS-50 fork's finding. Our own 100 dpi SANE scan on the LS-4000
  succeeded on 2026-12-20, so it is not universal, but it is a real warning
  before any low-dpi probe on a new path. Add it to the risk list, do not
  treat it as a thing to re-test casually.

**rohanpandula/coolscanpy** - Python, direct USB, LS-5000 only, real rollout
validated 2026-07-18. Roll engine exposes 40 addressable slots with per-frame
transport spacing. Another per-frame spacing implementation to read. It is
USB, so no use on the LS-4000 without the FireWire transport swapped in.

**rohanpandula/ScanStudio** - macOS arm64 GUI app, LS-5000, ships a hardware
bridge. **kevihiiin/Nikon-Coolscan-RE** - H8/3003 firmware emulator for the
LS-50 with a protocol knowledge base in `docs/kb/` meant to be readable enough
to write a driver from. **azilliax/FrameForty** - LS-40 direct driver, macOS
and Windows, ported from SANE coolscan3, has IR dust removal.

**larstobi/ls5000** - 2010, LS-5000 SANE backend, stale.
**kosma/coolscan-mods** - firmware mods for LS-40/LS-50. Its table marks the
LS-4000 as already supporting SA-21/SA-30/multisampling natively ("firmware-
based SA-30 upgrade coming soon" for LS-4000/LS-5000). Nothing needed here,
and it is a **firmware flash** - the house rule says do not flash firmware.
**petard/coolirr** - MIT, measures optical irregularity on Coolscan over USB.

## Digital ICE and the IR plane

**a6o/openICE** - GPL-3.0, C#, Windows x64 GUI + CLI, the project nkscan's
`--clean` follows. Takes an **RGBI DNG** in, writes a clean RGB DNG out. Tuned
for the LS-5000/9000 profile in Nikon Scan 4. Worth knowing as an independent
reference implementation to compare nkscan's Rust port against; being C# it
would in principle run under dotnet on Linux, untested here.

**Daedaluz/insane** (Rust, pushed 2026-12-12) and **Bardia323/filmscan**
(Python) do colour + infrared on the Plustek OpticFilm 8200i. Different
transport, but their IR dust-detection code is the closest thing to a
peer-reviewed second opinion on the ridge/threshold approach.

## Negative conversion

**Toshihiko-Lin/Open-Revelare** - C#, 50 stars, pushed 2026-12-17. Open digital
darkroom for film negatives, RAW and scanner TIFF to positive, roll
calibration. Ships Windows, Linux AppImage and macOS. A candidate replacement
for NegPy if NegPy's conversion is the weaker half.

**marcinz606/NegPy** - already cloned in `src/`. nkscan's Python bindings
came out of a NegPy integration branch, so the two are the intended pair.

(mrinabh/film_conv and kilianvivien/DarkSlideCLI are Rust/TS CLIs doing only
negative-to-positive maths - small, no scanner involvement.)

## What this changes for us

1. The per-frame offset design is not a guess: the SANE/coolscan3 protocol
   uses `SET BOUNDARY (0x2A/0x88)` in 6000 MUD units plus the `0x8F` feed
   table, and Scan Studio's source has working, hardware-tested values for the
   LS-4000. Read that before writing our own offset maths.
2. IR via SANE is available through that backend fork, so a fallback exists if
   nkscan's IR path misbehaves on the LS-4000.
3. Both the SANE fork and Scan Studio agree on one hazard: a non-preview scan
   below 1000 dpi can hang the scanner and need a power cycle. Our one 100 dpi
   SANE scan worked, so this is model- or transport-dependent, but any future
   low-dpi probe should be treated as a risk, not a routine step.

## Reddit and forum survey, 2026-12-20 21:34 AEDT

Method: reddit_json (.json endpoint) returned 403 even after reddit_login
reported a live session (probe 200); reddit_page works and is the route used.
Search URLs are rendered by reddit_page; permalinks were recovered via
search_ladder.

**r/NikonCoolscan** exists (small, ~120 weekly visitors) and is the most
on-topic sub. Half its recent traffic is 5000/8000/9000 hardware faults.

**nkscan announcement thread** - u/activeXray (author), r/AnalogCommunity,
5 months ago, 64 votes, 57 comments. Facts from the author:
- no colour science by design; output is raw plus IR, inversion is left to
  NegPy or NLP. --clean is the reimplemented Nikon ICE and is claimed to match
  or beat Nikon's own.
- AE: meters the first pass, sets gains in one step (gain response is linear),
  puts the 99.9th percentile at ADC max 65535. LS-50 does AE in hardware; the
  9000 path mirrors Nikon Scan's non-square first pass.
- --lock-ae holds the first frame's gains so roll analysis works downstream.
- frame detection is software-side; the scanner itself may never detect frames
  (author's reply re the 869G masks). So auto-alignment is our problem, which
  is what the per-frame rectangle in the Python API is for.
- users report Nikon Scan's positive-mode framing falls apart after ~frame 5
  on a strip, and that Nikon Scan full-roll preview does something nkscan does
  not reproduce. Consistent with the drift we measured.

**Negative Lab Pro forum thread** (forums.negativelabpro.com/t/.../10349):
- author confirms nkscan is MIT, cross-platform, and deliberately GUI-less.
- poster adrian1 (Dec 10) says he added a full ICE implementation plus a GUI
  and is scanning a real roll, saving DNG with the IR channel and an
  ICE-processed TIFF; PR pending. Not merged, so do not count on it.
- fsegouin (Aug 23) reports the same framing drift on 6-frame strips when
  scanning as positives, fixed only by previewing and hand-adjusting offsets.

**Colour caution**, r/NikonCoolscan, 9 days ago, "Negpy color output vs Nikon
Scan output": a Coolscan 5000 user ran NegPy + nkscan, then the same negative
through Nikon Scan + NLP, and got markedly different colour, Nikon Scan better
on Aerocolor. So the nkscan/NegPy pipeline is a different colour pipeline, not
a drop-in for Nikon Scan. Expect to tune, and keep the raw TIFFs.

**Digital ICE caveats** (several r/AnalogCommunity threads):
- never on B&W: silver grain reads as dust. Not our case (colour negatives).
- reports of ICE smearing or darkening scans exist; the recurring cause is a
  dirty internal mirror or a bad ICE calibration, not the algorithm.
- the recurring advice is that Nikon Scan's ICE is the reference quality.

**SA-21 to SA-30 mod**: multiple threads say bridging a couple of pins on the
SA-21 circuit board makes the scanner treat it as the 40-frame SA-30 roll
feeder. Reports vary: motor runs faster, some units reject the film on first
sensor. Hardware modification, outside this project for now, noted only.

**Hardware notes**:
- shtengel.com/gleb/Nikon_ls4000_ed_Firewire_repair.htm - documented LS-4000
  FireWire controller failure on the main PCB. Relevant if the link resets
  stop being recoverable by a module reload.
- r/linuxaudio PSA: Startech PEX1393B3 with LSI L-FW643E2 is unsupported in
  Linux. Our VIA VT6306 works.
- macOS 26 removed FireWire entirely; Linux is the better host for this.

**Inversion software list** - r/AnalogCommunity, "A List of All(?) Film
Inversion Software", 244 votes, 132 comments, still being added to. NegPy is
listed. Other Linux-capable options: darktable (Negadoctor), RawTherapee (Film
Negative), Open-Revelare AppImage, FilmDarkroom, RapidRaw, Negative Plus,
Filmeon. Useful if NegPy's conversion disappoints.

**Not read**: the r/AnalogCommunity thread "Inversion Software Comparison
(Nikon CoolScan 4000)", 396 votes, 106 comments, ~21 days old. It showed in
the rendered search but no permalink was recovered in this pass. It is the
most-voted recent LS-4000 thread and worth reading before we commit to a
conversion tool.

## The VueScan reference frames, scan0015-0020 (from the VueScan chat, 2026-12-20 22:03 AEDT)

Verified there from TIFF tags, ~/.vuescan/vuescan.ini and the VueScan log.

- 3000 dpi, 4 samples, 2960 x 4469 px = 25.06 x 37.8 mm window. The 767 dpi tag
  in the file is the A6 printed-size mapping, not the scan resolution.
- Digital ICE = Light, active on all six frames, VueScan's own IR-driven clean
  (it drives the Nikon itself, does not use Nikon's ICE DLL).
- IR is NOT stored: single-page 48-bit RGB TIFF, LZW, IR used in-process and
  discarded. No _IR file, no 4th channel. So there is no VueScan IR plane to
  compare nkscan's IR against.
- Film type = Image (flat capture), frame alignment Negative film, colour
  balance None: the files are orange negatives, not inverted.
- Crop = Maximum, no auto crop, border 0%, buffer 8%, auto offset off.
- Per-frame offsets actually used: frames 1,2,3,5,6 at -1.383 mm; frame 4 at
  -0.024 mm. That 1.36 mm step on frame 4 is the drift the offset control exists
  for.
- scan0015 = frame 1, 0016 = 2, 0017 = 3, 0018 = 5, 0019 = 6, 0020 = 4.
  scan0014 is the 508 dpi strip preview, not a frame.
- About 4.5-5 min per frame.
- Settings live in note 8f46ac82-b3b2-43b4-8aaf-9dd19733fab5 (VueScan and the
  CoolScan 4000 ED - operating reference).

## First hardware runs, 2026-12-20 21:57-22:20 AEDT

Device: /dev/sg0, LS-4000 ED + SA-21 with a strip loaded (INQUIRY page 01h reports 6Strip).
VueScan was told to exit by the user; `kill -TERM 425247` released it.

Runs made (all `./bin/nkscan scan`, no eject):

| file | settings | notes |
|---|---|---|
| test/probe_1.tiff | 100 dpi, 1 sample, 1 frame | 148x98, 30 s |
| test/ir300_1.tiff + _IR | 300 dpi, 1 sample, --ir --clean | cleaner rebuilt 54,719 px |
| test/raw300_1.tiff + _IR | 300 dpi, --ir, no clean | control |
| test/nk3000_1.tiff + _IR | asked 3000 dpi, 4 samples, --ir --clean | came out **4000 dpi**, 5959x3946, 4 min |
| test/raw4000_1.tiff + _IR | 4000 dpi, 4 samples, --ir, no clean | control, 4 min |

Findings

1. **nkscan drives the scanner correctly.** Connect, film load, 6 frames detected,
   autofocus (position 227), metering, 4-sample scan, IR plane, clean, both TIFFs
   written. 4 min a frame at 4000 dpi, 4 samples. No FireWire reset in ~25 min of
   use; earlier resets seen today were under VueScan.
2. **`--dpi 3000` does not give 3000.** `src/protocol/image.rs` sets pitch as
   `dpi_optical / asked` in integer division, so 3000 on a 4000 dpi sensor gives
   pitch 1 = 4000 dpi. Native steps are 4000/n: 4000, 2000, 1333, 1000, 800...
   A 3000 dpi output has to be made by scanning 4000 and resampling.
3. **Geometry against VueScan matches.** nkscan is landscape 5959x3946; VueScan
   scan0015 is portrait 4469x2960, which is nkscan rotated 90 CW and scaled 0.75.
   After that the correlation is 0.916 with a feed offset of 0.30 mm and 0.03 mm
   across (VueScan had its own -1.383 mm frame offset on this frame).
   Tone does not match: mean level 23,628 (nkscan) against 38,405 (VueScan).
4. **The IR plane is almost clean on this frame.** Below the clear-film threshold
   (8847) is 6.7% of the plane, but 62% of that is inside the top and bottom 3% of
   rows - the film rebate, not picture. Inside the picture 0.004% of pixels are
   below it. The dark specks visible in the RGB (and not removed by VueScan's ICE
   Light either) are not IR-opaque, so no ICE can see them.
5. **`--clean` over-cleans on this unit at defaults, and this is the blocker.**
   The run reported 14,458,357 pixels rebuilt out of 23.5M (61%). Comparing the
   cleaned run with the raw control from the same strip, block by block:
   RGB high-frequency detail falls to 0.58-0.64 of raw across about 80% of the
   frame, while the IR planes of the two runs (never touched by the cleaner)
   match at 0.991. So the loss is the cleaner, not the capture. Its mask is
   `g = LUT[ir] - c*LUT[red]` against `phi` (dust.rs:586, 673), with `c` and the
   thresholds taken from a profile nkscan itself marks as guessed for the
   LS-5000 and not verified for the LS-4000. Both runs used the default film
   type `negative`.
   Status: **do not enable --clean for production until this is understood.**
   The raw RGB + IR pair is good and is what a converter should get.
   The cleaner does remove real defects: taking the 4,055 pixels that are 6 sigma
   dark in the raw frame, 99.5% of them are back to normal after cleaning.
   But it pays for that with grain: mean |dx| falls to 0.60 of raw and both
   tails of the high-pass distribution compress (p1 -5415 -> -2655, p99 4816 ->
   3659) over a clean interior window. Loss of fine detail is global, not local
   to the mask, which is what rebuilding 61% of the frame looks like.

Open: whether a different dust quality setting or a corrected leakage constant
fixes it; whether to instead do the ICE ourselves on the saved IR plane (openICE
algorithm, same as nkscan follows) where the threshold can be tuned per roll.

## Second strip and the dpi question, 2026-12-20 22:17-22:25 AEDT

- **Why VueScan shows 3000 dpi and nkscan cannot.** ~/.vuescan/vuescan.log records
  the device ladder exactly as nkscan's INQUIRY dump does: 4000, 2000, 1333,
  1000, 800, 667, 571, 500. Device dpi 4000, device width 3946, height 5959.
  VueScan's 4469x2960 output is exactly 0.75 of those dimensions: it scans at
  4000 and downscales. So the agreed 3000 dpi default is not a native setting
  on this scanner; 4000 it is, every time, 4 samples.
- **Thumbnail planes are 14-bit, not 16.** The preview thumbnail comes back
  with max 16383; grey_of() divided by 65535 so a bright rebate sat at 63 of
  255 and the bright-band margin rule never fired (every margin read 0.00 mm).
  Scaled by the range the data uses now. After that the rebate bands read ~175
  of 255, still under the 200 threshold; the band-column profile with the
  discovery column addresses is the reliable measure.
- **Second strip, preview 22:19 AEDT.** 6 frames discovered, rects 5959 long.
  Rebate bands at column addresses 168-294 (start), 6146-6272, 12068-12320,
  18088-18382, 24038-24430, 30240-30632, 36400 (end). Picture is centred in
  each discovered rect to within 0.8 mm; offsets written to roll2/plan.json:
  f1 +0.18, f2 +0.02, f3 +0.02, f4 -0.24, f5 +0.14, f6 +0.77 mm.
- **Smoke test of filmcli scan**, frame 1 at 1000 dpi 1 sample: 986x1489 +
  _IR, 2 min; check on it reads lead 0.94 mm, trail 0.71 mm.

## Roll 2, full strip at 4000 dpi, 22:23-22:47 AEDT

Command: `filmcli.py scan --plan roll2/plan.json --out /home/dylan/Pictures --basename nk4000 --dpi 4000 --samples 4`
at the time's defaults (4000 dpi, 4 samples, lock-ae, IR on, no clean, both outputs written).

- 6 of 6 frames `complete=True`, 3946x5959 uint16 RGB + 3946x5959 Gray16 `_IR.tif`
  siblings; 24 min 8 s for the strip (4 min a frame, same as VueScan's pace).
- Plan cache was stale on resume ("film or holder changed"), rediscovered 6 frames
  cleanly. The cache is keyed to the loaded film, so a new strip always rediscovers.
- Margins, measured with `filmcli check` on the saved frames (lead / trail mm):
  1: 0.98 / 0.69, 2: 1.03 / 0.58, 3: 1.23 / 0.37, 4: 1.54 / 0.23, 5: 1.17 / 0.56,
  6: 0.78 / 0.72. All positive (nothing clipped), total slack 1.5-1.8 mm a frame,
  frame 4 the least balanced - the thumbnail-derived offsets are good to about
  0.5 mm, not better. A refine pass (check -> shift -> rescan) would centre them
  properly; the content is already complete, so it is optional.
- `--target` became live (22:34) after this run started: this roll has both layouts
  written. From the next strip `--target nlp` drops the IR plane and `--target negpy`
  keeps it.

## Roll 3, strip scan at 4000 dpi, 23:01-23:25 AEDT

Preview at 23:00 rediscovered 6 frames after the previous strip was ejected and the
scanner was power cycled (new /dev/sg0, still fw1). Discovery rects were used
unmodified (offsets 0.00 mm); the thumbnail band profile was too noisy to overrule
them and was not needed.

Command: `filmcli.py scan --plan roll3/plan.json --out /home/dylan/Pictures
--basename nk4000r3 --target negpy --dpi 4000 --samples 4`. Six frames, 22 min 47 s
(4 min 6 s/frame), all complete=True. Wrote nk4000r3_1..6.tif (3946x5959 uint16 RGB)
and nk4000r3_1..6_IR.tif (grayscale).

Margins after the fix below, lead/trail in mm: f1 0.88/0.59, f2 1.43/0.39,
f3 1.17/0.58, f4 1.08/0.70, f5 1.12/0.53, f6 1.01/0.69. Nothing clipped.

`filmcli check` bug found and fixed: it used a fixed 200/255 bright threshold, and
this roll's rebate sits at ~200 (of 255) on the dark frames 4-6, so they reported
0.00 mm margins. A relative threshold alone then missed frame 1's trailing band
(202) because its leading band is 240. Now the default is
min(200, 0.9 * the frame's own 99.5th percentile), overridable with --bright.

## Packaging and ICE, 2026-12-20 23:30-23:45 AEDT

- Project split into the `nkfilm` package (session, measure, outputs, rolls,
  ice, cli, api, gui, daemon) with 12 unit tests; `filmcli.py` kept as a shim.
- `scripts/make_deb.sh` builds `build/nkfilm_0.2.0_amd64.deb` (2.8 MB):
  /usr/lib/nkfilm (package + the nkscan 0.21.1 abi3 extension),
  /usr/bin/nkfilm, /usr/bin/nkfilm-gui, a .desktop entry.
  Depends on python3-gi, gir1.2-gtk-3.0, python3-numpy, python3-pil,
  python3-tifffile (installed from Debian 13 with --no-install-recommends).
  Installed and the GUI window opened on display :2 (screenshot checked).
- Our ICE (nkfilm/ice.py): mask = (IR - 0.17*red) < 0.25 * clear level
  (99.5th percentile), grown 1 px, rebate rows trimmed, then iterative
  4-neighbour inpaint (8 passes). On nk4000r3_1: 28,654 px masked (0.122%),
  unfilled 0, ~8 s. The rebate (top/bottom bands) is ~97% of the raw mask
  and is trimmed, not filled.
- FireWire recovery: session.call_with_recovery reloads firewire_ohci once
  and retries on the known link-drop messages; unit-tested with a fake
  scanner. (No real drop in tonight's 3 hours of use.)

## Roll 01 adopted, 2026-12-20 23:49-23:53 AEDT

- Three strips of one roll renamed into ~/Pictures/roll01: s1 = f01-f06
  (nk4000), s2 = f07-f12 (nk4000r3), s3 = f13-f16 (nk4000r4); 16 frames,
  16 RGB + 16 IR = 32 files, roll01.json manifest written.
- f15 (s3 frame 3) is the blank frame; blank detection fixed to run over the
  interior rows only (the dark rebate rows swamped the std test: whole-frame
  std 63 vs interior 5.6 in 8-bit units; BLANK_STD 8).
- Margins are a bright-band heuristic and overstate the lead when the picture
  has bright content at the edge (f14 5.36 mm, f16 3.84 mm; impossible, the
  window is 37.8 mm and the picture 36). A flatness test (column std < 8% of
  mean) fixed those but broke strip 2, whose rebate is grainy (ratio 0.098 vs
  picture 0.107): reverted, kept as a documented limit.
- Deleted VueScan partials: scan0001.tif (625 of 4469 rows, truncated) and
  scan0014.tif (744x493, 508 dpi preview). scan0002-0020 remain (18 frames,
  full 4469x2960).
- The scanner detached from FireWire at 23:49:31 (sbp2 released target), so
  the final eject was a no-op: device already powered off with the strip out.

## Mac client live, roll02 preview, 2026-12-21 09:00-09:06 AEDT

- Mac app (SwiftUI, ~/AIWorkspace/nkfilm-mac on the Mac, built by the World
  Acknowledged chat) selftest ALL PASS against the live daemon at 09:01. It
  needed the macOS Local network TCC grant for the bundle (curl works without
  it, URLSession does not).
- Daemon now adds thumb_size from the thumbnail file itself when a plan
  predates the field, and accepts /plan?roll= and /preview/image?roll=.
- First Mac preview (roll02, 09:03): 4 frames. It is the SAME STRIP as roll01
  strip 3 (f13-16) re-inserted - frame 3 is the blank one.
- Bug fixed: the thumbnail blank test used the whole slice including the dark
  rebate rows (std 44 for a blank frame, so blank=False). Now interior only
  (rows 10-90%, cols 5-95%): blank std 5.3 vs 33-66 for pictures. suggest_mm
  is null for blank frames, so the bogus -17.55 is gone.
- 'no trailing bright band' note reworded: the band between frames straddles
  the discovery rect boundary at thumbnail resolution, so the thumbnail margin
  reads 0.00 on this strip. Full-res TIFF margins (measure_tiff) are correct:
  same strip measured 1.11/0.63, 5.36/0.68, blank, 3.84/0.74 mm.

## suggest_mm is measured-or-null, 2026-12-21 09:26 AEDT

- Mac client pre-fills per-frame offsets from `suggest_mm` (offsets drift frame to
  frame, so measure once at the start rather than rescan). Its ask: keep it
  measured, and null where we will not guess.
- `margins` now carries `measured`: true only when the trailing bright band was
  found inside the frame slice. `suggest_mm` is a number only when measured and
  not blank; null otherwise. Same rule in `align` and `check`.
- roll02 (thumbnail, 579x96, ~0.26 mm/col): f1/f2/f4 margins were NOT measured
  (band sits at the slice boundary), only f3 had a band and it is blank - so
  all four read suggest_mm null. The old 0.00 was a default, not a measurement.
- At 4000 dpi the same strip measured fine (1.11/0.63, 5.36/0.68, blank,
  3.84/0.74 mm). A real suggestion therefore needs a measurement pass, not the
  thumbnail.

## Motor protection (grinding), 2026-12-21 09:36 AEDT

The user hears grinding on the 4-frame strip as the film is drawn in. What the
nkscan source says about grinding, and what nkfilm now guards against:

- `src/scan/framing.rs` (`reachable`): a stage target past the Y boundary comes
  out behind the home stop and "the mechanism grinds there until a power cycle".
  A frame length > Y boundary is refused (error message says it "would stall the
  stage").
- `src/bin/nkscan/cancel.rs`: "Aborting a stage move in flight grinds the
  mechanism until a power cycle". nkscan installs a Ctrl-C handler that only
  sets a flag, so the move finishes.
- `src/session/scan.rs` (`Timing.starved`): if the host stops draining the read
  buffer the unit stalls the mechanism.
- GitHub issue #63: since 0.13.0 nkscan complements short strips up to
  max_frames (6 for SA-21); on strips < 6 frames it can place a frame beyond the
  film end, and the unit then refuses with `02h-3Ah-00h-04h frame beyond the
  number of frames in the film`.
- Field repair notes (shtengel): SA-21 "grinders" are often a failed driver IC
  on the motherboard (U120 / A1603C), i.e. a hardware symptom independent of our
  software.

Guards added (nkfilm/safety.py):
- `install()`: SIGTERM/SIGINT are deferred to between frames; a signal arriving
  while a scan call is in flight is ignored loudly (a stage move must finish).
- `in_flight()` wraps every `scan_frame` call.
- `clamp_rect(rect, strip_range)`: rects are clamped to the strip's own address
  range (from discovery.column_addresses, now saved in the plan as `strip`);
  a rect mostly off the film is refused.
- measure no longer re-runs discovery when the plan cache is stale: a fresh
  discovery is a whole-strip thumbnail pass that draws the film through the
  adapter; it stops and asks for a preview instead.
- Fixed measure_array: 16-bit scans were compared against the 8-bit thresholds,
  giving lead 37.8 mm; it now scales by its own 99.5 percentile first.

## Preview-time measuring, 2026-12-21 09:44-09:50 AEDT

- preview now folds in the low-dpi measuring pass (default 250 dpi, `--measure-dpi`,
  `--no-measure` to skip). 4 frames, preview + measure = 2 min 08 s.
- 100 dpi ("fast") is too coarse: a blank frame was not flagged and read -18.6 mm.
  Default raised to 250 dpi; 250 dpi readings match 4000 dpi (f13 1.12/0.61 vs 1.11/0.63).
- Two sanity rules added to measure_array: blank = flat column profile (pstd < blank_std),
  and a margin sum outside 0.2..2.7 mm (1.5x the 1.8 mm budget of a 36 mm picture in the
  37.8 mm window) is refused as "not measured" - overexposed negatives read a lead of
  4-6 mm because rebate and picture are both ~235 of 255.
- IR planes are not a better basis: the blank frame's IR is not uniform (std 22) and
  f14/f16 read 5-13 mm on IR too.
- roll02 plan now: f1 measured 0.62/0.62 suggest 0.00, f2 not measured, f3 BLANK,
  f4 not measured.
- nkfilm-gui accepts a plan.json argument; desktop link ~/Desktop/nkfilm.desktop;
  app launched on :2 with roll02.

## margin_reason field, 2026-12-21 09:51 AEDT

- margins now carry a machine-readable `margin_reason`: null when measured, else
  'blank' | 'band_not_found' | 'sum_out_of_range'. Added in measure.margin_reason,
  written by the measure loop and frame_margins; the daemon passes margins verbatim.
- roll02 plan backfilled offline (no motor pass): f1 null / f2 sum_out_of_range /
  f3 blank / f4 sum_out_of_range.

## Target semantics and focus, 2026-12-21 10:05 AEDT

- **nlp** now means "IR cleaning already applied": the scan takes the IR plane,
  runs our own ice.clean on it, and writes the single cleaned RGB TIFF. **negpy**
  keeps the raw capture: RGB plus the grayscale _IR.tif sibling (negpy does the
  cleaning). want_ir defaults on for both targets; explicit --ir/--no-ir still wins.
- The sidecar records `ice` (masked_pixels, masked_fraction, clear_level) for nlp.
- Preview + measure re-verified live at 10:02-10:05 on the loaded strip
  (roll02): 4 frames, f3 BLANK, f1 measured lead 0.72 / trail 0.51 -> suggest
  +0.10 mm, f2 lead 6.00 (overexposed, refused), f4 lead 3.86 (refused).
- **Focus: per frame**, nkscan's default (autofocus at the frame centre on
  grain) and Nikon Scan's (Focus::default is the middle of the window). Costs
  ~5 s a frame, absorbs film flatness along the strip; "hold" exists but is
  not used by default.

## Blank frame measured flag, 2026-12-21 10:07 AEDT

- Mac client caught `measured=true` with `margin_reason='blank'` on the blank
  frame: the band rule finds the strip edge and counts it. Convention is now
  strict: blank frames report measured=false, margin_reason='blank',
  suggest_mm=null, i.e. reason null <=> measured true. roll02 plan backfilled.
- `nkfilm status` now prints `cannot open: ...` and returns 1 when the device
  enumerates but cannot be opened (a scan holding the initiator slot); rc=0
  means opened and media_loaded is meaningful.

## Failed scan 10:05 and the scanner lock, 2026-12-21 10:13 AEDT

- The 10:05:13 scan of roll02 with `--target negpy` came back broken: frame 1 all zeros, frame 2 mean 849, frame 4 only a sliver, all `complete=False`, 57 s a frame instead of ~4 min. Files deleted.
- Cause: a second session opened the unit mid-pass. During 10:05-10:08 the Mac chat ran its selftest twice and `GET /status` calls `cmd_status` -> `open_session` (opens the scanner to read capabilities). A 250 dpi probe right after returned complete=True and mean 23,859, so the hardware is fine.
- Fix: `nkfilm/session.py` takes an exclusive `flock` on `/tmp/nkfilm-scanner.lock` in `open_session` (ScannerBusy if held; released on close; kernel drops it on exit) and exposes `is_busy()`. `cmd_status` returns "busy: another nkfilm process holds the scanner" without touching the device when the lock is held. Also means the daemon's own /status can no longer open the scanner under a daemon-run scan.
- 15 tests pass; .deb rebuilt/reinstalled; daemon restarted (pid 2267943). The scan was re-run at 10:14:03 as `nk4000r4c`.

## Live progress in the GUI, 2026-12-21 10:17-10:20 AEDT

- nkscan's bindings expose a `progress` callback on discover_frames / scan_frame /
  meter_frame: cb(phase, pass, bytes_done, bytes_total), throttled ~10/s, return
  False to cancel; no pixel data, only bytes, so a VueScan-style row-by-row image
  is not possible through the Python API.
- nkfilm/progress.py: atomic JSON at /tmp/nkfilm-progress.json (op, frame,
  frames_total, phase, percent, output, t). cli.py writes it from _measure_frames,
  cmd_scan (scanning / per-callback scan / frame_done with the saved RGB path)
  and cmd_preview (discover). nkfilm progress [--json] prints it.
- daemon: GET /progress returns the same JSON (token-protected).
- GUI: progress bar in the toolbar, a permanent 500 ms GLib timer (so a CLI-launched
  scan shows in the window too), status text from progress.describe(), and the
  finished frame drawn in the strip pane via _load_frame_view (subsampled 16-bit,
  no tone curve).
- The scan already running at 10:14 was started before this code, so it writes no
  progress file; the next run shows it.

## Roll 02 final scan (nk4000r4c), 2026-12-21 10:14-10:26 AEDT

Command: `nkfilm scan --plan /home/dylan/Pictures/roll02/plan.json --out /home/dylan/Pictures --basename nk4000r4c --target negpy --dpi 4000 --samples 4`

- 4 frames on the strip, frame 3 blank and skipped; 3 written, all `complete=True`.
- nk4000r4c_1.tif  3946x5875 (rect clamped to the film range 126..24304, 84 units lost), margins 0.59/0.64 mm
- nk4000r4c_2.tif  3946x5959, margins 5.08/0.81 mm (overexposed frame, lead is picture not rebate)
- nk4000r4c_4.tif  3946x5959, margins 3.56/0.86 mm (same)
- Each with a `_IR.tif` sibling (grayscale, 16 bit) and a `.json` sidecar: target negpy, dpi 4000, samples 4, ir true, complete true.
- 12 min 13 s for 3 frames (4 min 4 s a frame).
- Earlier 10:05 run (nk4000r4b) was destroyed by a second opener (a /status call mid-scan) and deleted;
  the flock added at 10:13 in session.py is the guard.
- Strip ejected 10:26 (media_loaded False).

## Manual offsets: zoom and drag in the GUI, 2026-12-21 10:37-10:39 AEDT

- Frame 3 of roll03 is refused by the margin rule: lead 3.56 + trail 2.44 = 6.00 mm,
  `margin_reason=sum_out_of_range`, `suggest_mm=null`. That is the rule working, not
  a gap: at 250 dpi the rebate and the picture are not separable on that frame, so
  it declines to guess. It needs a human eye (or a value typed in).
- PreviewArea is now zoomable (1x 1.5x 2x 3x 4x 6x, buttons in the Strip frame)
  inside a ScrolledWindow, and a frame box can be dragged along the feed axis.
  Release converts pixels to mm using the plan's own geometry: mm per thumbnail
  column = (strip[1]-strip[0]) / thumb width * 25.4 / 4000 = 0.266 mm/col on this
  strip. The drag updates the frame's offset_mm, the spin button, the plan file and
  the drawn box (boxes now include the offset shift, so the picture on screen is
  where the capture will land).
- Verified under xdotool on :20: two clicks of "+" -> 2.0x; a 40 px drag of frame 3
  at 2x -> offset 0.00 -> 5.32 mm in plan.json (20 cols x 0.2662). Reset to 0.00
  afterwards, which is what the running scan is using.
- The scan in progress (10:36:19, nk4000r03) started before this: frame 3 will be
  captured at offset 0.00 and can be re-scanned alone with --frames 3 once a value
  is chosen.

## GUI zoom fix and drag lock, 2026-12-21 10:43 AEDT

- Zoom bug: at 1.0x the view used fit-to-widget scale (often > 1.5 on a wide
  pane), so the 1.5x step shrank the picture. Now 1.0x is defined as
  fit to the 760x190 base box and every step multiplies it
  (`_fit_scale()`), verified: 1.5x shows ~4 frames instead of 6.
- Dragging is locked while any progress record is live (`progress.read()`
  returning a record with a live pid) or the GUI's own job runs: press is
  ignored, the cursor stays default, the hint reads "(dragging locked while
  the scanner is busy)", and `_on_box_moved` refuses with a log line.
  Verified mid-scan: a 40 px drag on frame 3 left offset 0.0 in plan.json.

## Output dpi and compression, 2026-12-21 10:44-10:49 AEDT

Measured on nk4000r4c_2.tif (4000 dpi, 3946x5959x3 uint16, 141.31 MB):
- deflate+predictor 110.2 MB (78%), zstd 108.1 MB (77%, 0.1 s), lzw 145.4 MB (103% - worse), lzma 101.7 MB (72%, 6.7 s), IR plane deflate 41.5 of 47.0 MB (88%).
- JPEG XL in TIFF: level 90 is lossy (6.2 MB, not bit-identical); skipped, and neither negpy nor Lightroom read it.
- Downsample to 3000 dpi (Lanczos, per channel float): 4469x2960, 79.4 MB uncompressed, 66.3 MB deflate, 1.0 s.
- Scanner grain is near-incompressible, so ~22% is the ceiling for lossless.
Implemented: `--out-dpi 4000|3000` (downsample on save, RGB + IR, tag set to 3000), `--compress deflate|zstd|none` (default deflate). zstd needs imagecodecs and falls back to deflate with the system python. GUI: Out dpi + Compress combos. Daemon /scan accepts out_dpi, compress.

## Roll 03 scan (nk4000r03), 2026-12-21 10:36-11:03 AEDT

Six-frame strip, preview 10:29 + measure pass 10:31 (250 dpi), offsets applied from
suggest_mm (f1 0.56, f2 0.35, f3 0.00, f4 0.46, f5 0.41, f6 0.35 mm).  f3 was refused
(sum_out_of_range) and kept at 0.00 on the user's say-so.
Scan: 4000 dpi, 4 samples, no crop, locked AE, negpy target.  All six complete=True.
Note: the run started before out_dpi/compress existed, so it is 4000 dpi uncompressed;
lzma becomes the default for the next scan.
Frames: nk4000r03_1..6.tif + _IR.tif, margins 0.84/0.84, 0.96/0.77, 3.21/1.17 (refused),
0.97/0.73, 0.98/0.69, 0.91/0.79 mm.  Ejected 11:03.

## GUI fixes after roll03, 2026-12-21 11:13-11:18 AEDT

- Stale "dragging locked": the GUI's own preview wrote a progress record whose pid is the
  GUI's own (alive) pid, so progress.read() never returned idle and the drag lock stuck.
  progress.read() now treats a record whose `phase == "done"` as finished.
- Drag hit-test forgot the centring origin: after fit-to-pane the image is centred in the
  widget (y0 != 0), but _box_at() tested raw widget coords, so the ew-resize cursor and the
  drag landed off the boxes, worse the more you zoomed. Added PreviewArea._origin() and used
  it in _box_at(). Verified at 1x (drag at x=600 moved frame 5) and at 2x (drag at x=100
  moved frame 1 by +2.90 mm for 20 px).
- GUI Preview now writes plan.json + preview_thumbnail.tif into the directory of the loaded
  plan (roll03), not /tmp/nkfilm_preview, so dragged offsets are the ones the CLI reads.
- Frame 3 of roll03 reads lead 3.66 trail 3.05 (sum 6.71 mm) -> refused (sum_out_of_range);
  that is the fresh 250 dpi measurement, not stale data. Drag it to override.
- Test drags corrupted roll03 offsets (f2 0.8, f5 10.0) and were restored from
  /tmp/plan_backup_1114.json: f1 0.56 f2 0.35 f3 0.00 f4 0.46 f5 0.41 f6 0.35.

## Roll01 cleanup, lzma recompression, GUI status dot, 2026-12-21 11:24-11:44 AEDT

- **Duplicate analysis (roll01 after the Pictures reorg, 62 files).** Content matching on 160x108 grayscale thumbnails, upsampled gradient-structure cosine after alignment, rotation both ways, then every borderline pair checked by eye on contact sheets. Final mapping (all old copies now in roll01/removed/, kept newest):
  - nk4000r4c_{1,2,4} (nkscan, 10:18-10:26 today) supersede roll01_s3_f13, _f14, _f16 (nkscan 23:32-23:45 yesterday): 0.944 / 0.989 / 0.989.
  - nk4000r03_{1..6} (nkscan, 10:41-11:01) supersede the VueScan pass scan0002-0007 (0.88-0.93; scan0004 and 0005 are two VueScan passes of the same frame, both -> r03_3).
  - VueScan's second pass scan0015-0020 supersedes the first pass scan0008-0013 of the same six-frame strip (0.88-0.99). These six are VueScan-only: no nkscan scan of that strip exists.
  - What stays: 28 RGB frames = 27 distinct pictures + one blank (roll01_s3_f15): nk4000r03_1..6, nk4000r4c_1/2/4, roll01_s1_f01..06, roll01_s2_f07..12, and VueScan scan0015..0020. `roll01.json` updated (frames 13/14/16 now point at nk4000r4c_{1,2,4}); all 16 manifest entries resolve.
  - 18 files moved to removed/ (1.6 GB), with README.txt recording what superseded what and the match scores.
- **lzma recompression of uncompressed files**: 44 files (2 strips: nk4000r03 12, nk4000r4c 6, roll01_s1 12, roll01_s2 12, s3 2), 4.14 GB -> 3.23 GB, pixel-verified (np.array_equal) and mtime preserved. The 6 surviving VueScan files are already LZW (85 MB each) and were left alone.
- **GUI status dot** (nkfilm/gui.py): toolbar right end, coloured bullet label, updated from the 500 ms tick:
  - green "scanner ready - film loaded / no film", yellow prog.describe(p) while busy, red "scanner offline".
  - device presence from sysfs /sys/class/scsi_generic/*/device/vendor (no open). media_loaded via api.status in a thread, max once per 30 s, only while idle.
  - Tested headless for all four states; live screenshot shortly after showed red "scanner offline" (scanner powered off, /dev/sg gone).
- Note: the roll03 folder was moved into roll01 during the Pictures reorg; the GUI was relaunched on roll01/plan.json (its thumbnail is gone, so the strip pane is empty until the next preview).

## Bug-test sweep, 2026-12-21 12:00-12:10 AEDT (scanner on, empty)

Scope: CLI error paths, daemon endpoints (all routes, auth, jobs), lock, progress,
ICE/downsample/outputs, rolls, GUI headless (dot, load_plan, drag lock).

FIXED
1. api.run_cli swapped the process-global sys.stdout via contextlib.redirect_stdout:
   concurrent callers (daemon handler threads; the GUI's status probe) stole each
   other's output. Proved with an 8-thread race (only 1/8 outputs survived). Now a
   thread-routed sys.stdout/stderr (_ThreadRoutedStream + threading.local buffer).
   Note: GUI probes call api.status() in a thread, which also calls cli.main()
   -> safety.install() (already tolerant of non-main threads).
2. Missing input files gave Python tracebacks (check/align/measure/ice/scan/roll show);
   now "nkfilm: no such file: ..." rc 2. Non-image to check -> OSError message rc 2.
   Bad JSON plan -> rc 2. KeyboardInterrupt -> 130.
3. Bad --offset / --frames tokens gave ValueError tracebacks; now clean
   "--offset: expected FRAME=MM, got 'abc'" (helpers _parse_index_list / _parse_offsets).
4. rolls.adopt_strip recorded ghost frames when the source <basename>_<i>.tif did not
   exist (typo'd basename would write a manifest of missing files); now skips missing
   indices and sets last_frame to the highest adopted frame.
Tests: 15 -> 19 (added parser, missing-file, concurrent-run_cli, adopt-ghost).

VERIFIED OK (no change)
- daemon: 401 without/with wrong token; /status 200 rc0 (media_loaded False);
  /rolls,/rolls/<r>,/plan(200/404),/preview/image, /progress {}, unknown route 404;
  POST /scan {} -> 400 plan required; POST /preview sync rc2 'no holder loaded';
  POST /scan with plan -> 202 job -> done rc2 'no holder loaded'. 12 concurrent GETs
  all 200; concurrent /status: one opens, rest report busy (the flock) - expected.
- CLI with empty scanner: preview/measure/scan -> rc 2 with message, eject -> rc 0.
- lock: manual flock -> is_busy True, open_session refused; unlock -> free.
- outputs: out_dpi 3000 -> 2960x4469 uint16 LZMA; IR sibling same; ICE flat/mismatch.
- progress.describe: idle/scanning/done; stale pid treated idle.
- rolls: allocate/record/save/load/is_done/find_frame roundtrip.
- one lzma TIFF measure_tiff = 4.1 s -> 'roll remeasure' over 16 frames ~70 s.
- GUI: dot green "scanner ready - no film"; load_plan loads 4 frames; drag locked
  with a live progress record and releases on done.

## Hardware re-test with a strip loaded, 2026-12-21 12:40-12:51 AEDT

- preview + measure on the strip (into /home/dylan/Pictures/roll04, ~3 min): six frames, margins
  measured for f1/f4/f5/f6 (0.72/0.41, 1.02/0.51, 1.02/0.61, 0.91/0.81 -> suggest +0.15/+0.26/+0.21/+0.05),
  f2 and f3 refused (sum_out_of_range), no blanks. GUI showed yellow dot + progress during the run,
  released the drag lock and returned to green "scanner ready - film loaded" when done.
- first live `--target nlp --out-dpi 3000` test (frame 1, samples 1, into roll04/test):
  t_nlp_1.tif = 2960x4438 uint16 RGB, LZMA, single page (no _IR sibling, as designed), 63.9 MB;
  sidecar carries ice {masked_pixels 66346, masked_fraction 0.00284, clear_level 43962} and
  out_dpi 3000 / compress lzma. complete=True, margins 1.00/0.60 mm.
- strip ejected at 12:51, media_loaded False.

## Mac client finalise round, 2026-12-21 17:05-17:15 AEDT

- Mac chat caught up and briefed (dumb-client rule restated: every number from
  the daemon, no local measurement/geometry).
- `mm_per_column` added top-level to GET /plan (mm of film per thumbnail
  column: (strip[1]-strip[0])*25.4/4000/thumb_width, fallback to a frame's
  legacy margins.mm_per_column). roll01 0.2537, roll04 0.2658. Drag on a
  client is now one multiply: delta_mm = delta_px * mm_per_column; offsets go
  back in the POST /scan frames array, never by writing plan.json.
- roll01's legacy 09:24 plan migrated offline to the current schema (it
  predated measured/margin_reason and carried false suggests): all four
  frames measured=false, reason band_not_found (blank for f3), suggest_mm
  null. Backup ~/backups/roll01_plan_pre_migrate_1714.json.
- roll01 had no preview_thumbnail.tif (lost when roll02/roll03 were merged
  into roll01). Rebuilt from the four scanned frames of that strip
  (nk4000r4c_1/_2/_4 + roll01_s3_f15) at the plan's thumb_cols: 576x96 RGB
  uint16 14-bit. /preview/image?roll=roll01 -> 200, 81,734 bytes; the GTK GUI
  now draws the strip for roll01.
- SSH from the Mac: never worked today. journalctl shows every attempt from
  192.168.1.4 closed at [preauth] (09:30:08, 09:30:19, 10:05:39, 17:08:43,
  17:09:51). M90q's ~/.ssh/authorized_keys holds ONE key (tether-m90q,
  from="192.168.1.0/24") that is not the Mac's. Mac chat asked for the Mac's
  public key to be added.
- 19 tests pass; .deb rebuilt + reinstalled; daemon restarted; GTK GUI
  restarted on roll01/plan.json (shows the rebuilt thumbnail + 4 boxes).

## Mac client cancelled, 2026-12-21 17:29-17:40 AEDT

The Mac is always on the home network with M90q, so there is one application: the
GTK app on M90q (Chrome Remote Desktop / VNC 5902). The LAN HTTP daemon and the
native Mac client were dropped the same evening.

Removed: `nkfilm/daemon.py`, the `daemon` subcommand and its CLI doc line;
`~/.config/nkfilm/token`; the ufw 8765/tcp rule (`etckeeper` 74f8960); the Mac's
`from=` ssh key in `~/.ssh/authorized_keys`; the Mac app on the Mac side
(`~/AIWorkspace/nkfilm-mac`, keychain item, prefs); the nkfilm/roll01 backups in
`~/backups` and the scratch in `~/.AIWorkspace` (`test/`, `roll2-4`) and /tmp.

One fix fell out of the removal: `cli.main` installed the stop-at-a-safe-point
SIGTERM handler for every command, so the GTK app ignored SIGTERM. It is now
installed only for `preview`, `measure` and `scan` (the commands that move the
stage); the GUI exits on SIGTERM again.

## GUI/process changes, 2026-12-21 19:20-19:41 AEDT

- Scrollbars: the strip pane policy is ALWAYS/ALWAYS with overlay scrolling off,
  at construction and at every zoom step, so both bars show at 1.0x and above.
- measure without a preview: `nkfilm measure --plan <dir>/plan.json` discovers the
  strip first when the plan does not exist (plan + thumbnail written, then measured);
  the GUI Measure button goes through the same path and uses /tmp/nkfilm_preview when
  no plan is loaded. Live: 6 frames discovered, 5 measured, 1 refused.
- Offset panel bugs: (1) the suggestions pre-filled the spin boxes but were never
  written to plan.json, so a scan used offset_mm 0.0 while the panel showed the
  suggestion - the prefill is now written back (and logged); (2) the right panel was
  too narrow and ellipsized "suggest +0.21" and "margin refused (over-exposed)" -
  widened 330 -> 430 px.

## GUI fixes 19:44-19:52 AEDT: scan button, live pane

- **Scan button did nothing** (log only showed "scan start: ..." twice): `on_scan` passed
  `out_dpi=` and `compress=` as kwargs to `_async()`, whose signature was
  `(self, fn, *args, done=None)` -> `TypeError: _async() got an unexpected keyword
  argument 'out_dpi'` inside the GTK callback; the traceback went to the log file, the
  window stayed idle. Fixed: `_async(..., **kwargs)` forwards to `fn`, wraps the call so
  an exception logs "fn failed: ..." and resets busy (the window can no longer wedge).
- **Pane while busy**: the strip view is blanked for the duration of any operation and
  shows a live caption (op, frame n of N, phase, percent) plus a thin bar drawn on the
  same widget; when a scan frame lands it is shown labelled "last saved: <file>"; on
  finish the plan thumbnail is reloaded (`_restore_view`). No more stale strip picture
  during a run.
- Verified live: clicked Scan strip -> confirm -> SCAN frame 1 of 6 blanked caption;
  progress.json op=scan frame 1/6; scan running (roll01, strip auto, negpy, 4000/dpi,
  4 samples, lzma).

## Progress shows frame % and roll %; scan clip reported, 2026-12-21 20:00-20:16 AEDT

- Progress record (`nkfilm/progress.py` -> `/tmp/nkfilm-progress.json`) now carries
  `frame_percent` (this frame's own bytes done) next to `percent` (whole run:
  frames finished + the fraction of the current one). Written by `_progress_cb` in
  cli.py from the nkscan callback for both scan and measure.
- Shown in both places: strip-pane caption "MEASURE  frame 1 of 6  meter  frame 100%
  roll 16%" (`_live_caption`) and the toolbar/status line ("measure frame 1 of 6
  meter frame 100% · roll 16%", `progress.describe`). The bar still follows the
  overall percent so it never goes backwards. Verified live on a measure run at
  20:16 AEDT; old records without frame_percent read as before.
- Scan clip at capture: each scan now computes per-channel share of pixels at
  0.99 linear (>= 64879 of 65535 - the same level negpy's Scan clip warns on),
  writes `clip_fraction` {red, green, blue, level} into the frame sidecar and
  prints "scan clip: ..." when any channel exceeds 1%. In the installed build
  from 20:08; the 19:53 strip-4 scan predates it so its sidecars have no value.
- Measured on everything scanned before it (whole-frame / picture interior):
  ordinary frames 0-2% interior (the 2-4% whole-frame number is the rebate);
  real clipping is the over-exposed frames whose margins refused:
  r4c_4 46/22/40%, r4c_2 21/13/23%, r03_3 2/8/30%, r03_4 1/2/9%,
  s1_f05 b28%, s1_f04 b14%, s3_f15 (blank) 94/78/98%. VueScan scans of the same
  rolls: interior <= 1.8%. So it is a metering issue on bright frames, not one strip.
- No exposure/gain knob exists in nkfilm today: nkscan meters per frame as Nikon
  Scan does; --lock-ae (default on) reuses frame 1's exposures for the rest,
  --no-lock-ae meters each frame. Lowering exposure below the metered target
  would need a new option.
- tests: test_lock_waits_for_a_short_holder now uses its own temp lock file so the
  suite can run while a real scan holds /tmp/nkfilm-scanner.lock. 20 pass.

## Offset spin boxes: baseline 0.00, edit tracking, 2026-12-21 21:30-21:35 AEDT

- The spin showed -10.00 when unset: `set_text("")` on a Gtk.SpinButton leaves
  the value at the range minimum, so the first "+" would have jumped from -10.
  Now: value is 0.00 when unset (baseline), the set value when set; `set_numeric(False)`
  so partial/typed text is accepted; `_offset_changed` parses the text itself
  (get_value lags with numeric off).
- offset_source ("manual" from the spin, "drag" from a drag, "measure" from the
  measure pass, None otherwise) decides whether the spin shows a set value.
- Verified on the display: + 0.00->0.05 manual; typed 0.33; - 0.33->0.28. All
  three write plan.json immediately. Reset roll06 offsets to 0.00/None after
  the test.

## nkscan icon, 2026-12-21 21:48-21:55 AEDT

- A version of the Nikon-style orange "light rays" square, in our own name: NKSCAN.
  Rung 1 (hand-built SVG) per the graphic-design ladder; source of truth
  ~/AIWorkspace/nkfilm-icon/nkfilm-icon.svg, rebuilt by make_icon.py.
- Colours read off the reference: bg #FCAF17, left strip #EA9D13 (x 0..21),
  rays #FFE7AB, word #777777 with a #646566 shadow copy offset (5,5).
- Rays: a fan of 12 leaves converging on about (-1100, 780) off the lower left,
  tips shortening as the angle steepens; the lower two continue the fan below
  where the reference's letters cut it.
- Wordmark baked as outlines from Lato-BlackItalic (ttf_glyphs.py), fitted by
  its ink box to x 18..506, baseline 497.
- Installed via the deb (assets/nkfilm.svg + assets/nkfilm-{16..512}.png into
  hicolor as "nkfilm"); nkfilm.desktop, ~/Desktop/nkfilm.desktop and the XFCE
  panel launcher (launcher-19) all now carry Icon=nkfilm; gui.py sets
  Gtk.Window.set_default_icon_name("nkfilm").

## Scan-complete popup, 2026-12-21 22:45-22:50 AEDT

- `gui.py`: after a successful scan from the GUI, `_scan_finished` logs
  `SCAN COMPLETE  ·  roll01 strip 5  ·  6 frames` (strip read from the manifest
  when left on auto), puts the last written frame on the strip pane captioned
  `FINAL OUTPUT  <name>` (kept there: `_restore_view` skips the reload via
  `_keep_view`), and opens a non-modal `complete :)` dialog with `ok` and
  `eject` (eject closes it and ejects). The auto run shows the same popup with
  `ok` only, since it has already ejected.
- The popup closes itself as `ok` when a CLI run touches anything
  (`_cli_signature`: plan.json, its folder, scan_report.json, the roll dir and
  manifest, the progress record), checked on the 500 ms tick.
- Status area untouched. Headless tests: popup text, ok closes, eject calls
  on_eject, tick closes on signature change, final-output caption survives
  `_restore_view`. Not yet seen on a real scan (scanner is off).

## Deep research pass: the Coolscan software landscape and what we could add (2026-12-21 22:50-23:15 AEDT)

Method: 3 parallel free sub-agent legs on Qwen/Qwen3.8-27B (modelscope) covering (a) Coolscan
software projects, (b) LS-4000/5000 hardware features, (c) negative-conversion tools; two further
legs (maintenance; archival metadata) timed out on blocked fetches and were redone inline with
search_ladder/fetch_url. openICE and OpenCoolScan READMEs were read directly to verify the legs.

Projects found: nkscan (ours), SANE coolscan2/3, coolscanpy (Python LS-5000, capture receipts,
roll fingerprint, safe stop), ScanStudio (Mac), nkscan-gui, OpenCoolScan (LS-40, Rust: HDR
brackets, DNG+XMP raw, simulator, auto-frames), openICE (C#, GPL: Digital ICE reimplementation,
calibrates crosstalk / Rref / irRefRaw from a low-res pass), digital-fauxice, coolscan-mods
(firmware mod), Nikon-Coolscan-RE, NegPy.

Hardware features available in the protocol that nkfilm does not expose today:
- exposure multiplier (SANE --exposure) and per-frame metering (--no-lock-ae exists);
- white-balance lock/unlock per film type; analog gain;
- superfine single-line mode (nkscan scan_frame(superfine));
- ICE calibration inputs: dye->IR crosstalk (irCrosstalk), clear-film red (Rref) and IR (irRefRaw);
- 14-bit ADC depth (nkscan returns uint16).

Ranked ideas for nkfilm (not done, for decision):
1. Per-frame exposure control: a scalar multiplier, auto-applied when preview/measure predicts a
   clip (our data: r4c_2/4, r03_3/4, s1_f04/f05 clip 10-46% of a channel). Kills the only real
   clipping source we have measured.
2. ICE calibration from the low-dpi pass: crosstalk + clear-film reference so the dust gate does
   not react to the image (OpenCoolScan does this; openICE documents the three values).
3. A fake nkscan Session for headless GUI/CLI tests (OpenCoolScan's simulator idea).
4. DNG RGB+IR single file and/or XMP metadata (film stock, roll, frame) in the TIFF.
5. Safety rails: stop-after-frame button (safe stop exists internally), roll fingerprint to reject
   scans after the strip was refed, scan-count service reminders; SA-21 handling rules from Nikon
   (strip >= 2 frames, no tape, clean the three slot sensors with isopropanol).
Not recommended now: multi-pass frame averaging, 3-exposure HDR fusion (only helps if the
scanner clips; exposure-down is simpler and we already lock AE per roll).

## Implemented from the research pass, 2026-12-21 23:36-23:52 AEDT

All built and tested against nkfilm/fake.py (the simulated LS-4000); the real scanner is off
tonight, so nothing here has touched hardware yet. 31 tests pass, .deb rebuilt/reinstalled,
GUI restarted on the CRD display.

- exposure.py: clip_fraction / factor_for / scale_exposures - the clip guard. The measure pass
  stores clip_fraction per frame in plan.json; a scan scales that frame's metered exposure
  (>=20% -> x0.5, >=5% -> x0.65, >=1% -> x0.8, floor 0.4). --exposure F is the manual scalar.
- hdr.py: bracket(exposures, stops) + shift_estimate + fuse; --hdr STOPS in scan/auto, GUI combo.
- --passes N: multi-pass averaging of RGB and IR.
- ice.calibrate: crosstalk / Rref / irRefRaw from the frame's own clear-film pixels (a robust IR-on-
  red line); leakage=None (the default now) uses it; the nlp clean and `nkfilm ice` both use it
  and report it.
- outputs: target "dng" - a 4-sample LinearRaw DNG (RGB + IR), DNGVersion 1.4, XMP embedded,
  any of our lossless codecs. NegPy 0.71.1 AppImage rendered it headless ("1 scans, 0 failures")
  with deflate and with lzma. TIFF targets embed the same XMP + description.
- --film-stock; sidecar carries exposure_factor, exposures, passes, hdr_stops, superfine and the
  calibrated ICE block.
- safety: stop file /tmp/nkfilm-stop + GUI "Stop after frame" button; scan prints the frames
  remaining and resumes on a re-run. Strip fingerprint in plan.json; scan refuses a changed strip
  unless --force (rc 2). rolls.note_service: a reminder every 50 frames.
- knobs: --samples up to 16 (refused above capabilities.max_samples), --superfine, --wb-lock.
- GUI: second options row (Exposure, Clip guard, Passes, HDR, Superfine, WB, Film stock),
  Stop after frame button; samples spin 1..16; dng in the target combo.
- fake.py: NKFILM_FAKE=1 swaps nkscan for a simulator - six frames, real thumbnail margins, one
  over-exposed and one blank frame, exposure clipping, dust + crosstalk in the IR plane.

## What the film-stock field and superfine do, 2026-12-22 00:25 AEDT

- `--film-stock` is metadata only: it goes into the sidecar JSON and the XMP packet
  (`nkfilm:film_stock`, in TIFF tag 700 and DNG), nothing in the scan path reads it.
  NegPy does not read it (its `film_stock` is only for Imacon FFF metadata).
- `--superfine` forces single-line CCD readout (`ColorInterleaving::LINE_WITHOUT_DISTANCE`)
  instead of `MULTILINE_SIMULTANEOUS`; nkscan README: single-line, only on multiline CCD
  scanners; LS-5000 changelog: multi-line halves scan time, single-line has no row-to-row
  banding. On a unit without the mode nkscan warns it changes nothing. `nkfilm status` now
  prints `multi_line` (readable from caps) so the LS-4000's answer is visible at power-on.

## JPEG XL lossless in TIFF and a background writer, 2026-12-24 13:20 AEDT

- Compression option `--compress jxl` maps to TIFF tag 52546 (DNG 1.7 JPEG XL),
  effort 7, rowsperstrip 256, lossless (`distance=0`). Measured on
  roll01_s1_f01.tif: 109,635,804 B lzma -> 94,158,894 B jxl (85.9%), save_outputs
  RGB+IR 12.8 s vs 7.9 s. Reads back in imageio/tifffile (negpy's loader) with
  ICC, dpi, XMP intact; libtiff and Pillow cannot decode the tag.
- `validate_compress` refuses `jxl` with the `nlp` target: NLT/Negative Lab Pro
  opens the file in Lightroom, whose TIFF reader can't decode 52546. Enforced in
  cli (before scan) and in the GUI.
- `nkfilm/writer.py`: OutputWriter, one worker thread, queue depth 1. The scan
  loop submits `_finish_frame` (save_outputs, measure, sidecar, results,
  manifest, progress) and starts the next capture at once; `writer.close()`
  after the loop joins and re-raises an encode failure. Daemon thread so a crash
  in the capture loop doesn't hang the process.
- Tests: 34 pass, incl. writer order/overlap, error propagation, and a fake
  scan with `--compress jxl` writing tag 52546 + _IR.tif.

## Why --clean rebuilds 61% of a frame on the LS-4000: the gate, not the profile, 2026-12-27 20:30 AEDT

Traced the `nkscan --clean` mask on frame 1 of the new strip (raw_1.tif + raw_1_IR.tif
in ~/AIWorkspace/gem-ice-demo2/scan - deleted in the 2027-01-01 cleanup) by porting dust.rs calibrate + gate + decide to
Python (diag_clean2.py next to those files).

- Reproduction: calibrate gives c 0.1100, ir_ref 61378; gate g = (D(ir) - c D(red))/(1-c) - theta;
  w = clamp(1 + (ramp_bias - gmin) * (1/-960.42), 0.02, 1) with ramp_bias = ir_ref - 119.4;
  gmin = min of 3 horizontal gates (min3, on above 550 dpi); rebuild = clear & w < 1.
  This gives 61.64% of the frame rebuilt against the 60.9% nkscan reported (14,317,998 of
  23,514,314) - so the model is right.
- What drives it: the w < 1 test. g has IQR 60836..61630 (ir_ref 61378) - the IR density
  scatter of ordinary film grain is ~800 units wide, and the ramp anchor sits only 119
  units below clear film, so ~40% of single-pixel gates are below the anchor and 68.5%
  after the 3-pixel min. 61% rebuilt = 93% "clear" x 68.5% "w<1".
- What does NOT drive it:
  * theta (the LS-9000 0.0 vs LS-5000 1.0 difference): 68.45% vs 68.52% - 0.07 points.
    The "LS-4000 is run on the LS-5000 profile" guess is irrelevant to the mask.
  * c: 0.1100 measured -> 68.5%; c=0.17 (NEGATIVE_LEAKAGE fallback) -> 55.4%;
    c=0.0446 (our ice.py cross-talk) -> 79.4%; c=0 -> 82.9%. The calibration is not at fault.
  * the ramp width (-960.42) and B_ANCHOR (0.98) are global, not per-profile.
- What it would take to bring the mask to a dust-sized number: the anchor would have to
  sit ~1600-2000 density units below clear film (11.7% at 1600, 9.1% at 2000) - no profile
  constant in dust.rs can do that. So a "correct LS-4000 profile" would not fix --clean.
- Reading: either Nikon's ICE really is that aggressive on a grainy negative (its softening
  is well known), or the transcription of the ramp anchor in dust.rs is wrong. Distinguishing
  the two needs the Nikon Scan ICE oracle on the same frame (VM, ICE on vs off) - the one
  measurement not yet done.
- The profile tables were also checked against nkscan's own comment: only LS-9000, LS-5000
  and LS-50 are in pipeline.md; LS-4000 -> LS-5000 is a guess. It does not matter for the
  mask, as above.

## External sources mined, 2026-12-28 19:00 AEDT

Cloned 13 public repos and read what they hold for the LS-4000 and for GEM/ROC/ICE;
the clones were deleted, the facts worth keeping are here.

- **nkscan source** (activexray/nkscan, the same crate our venv runs): `src/session/image.rs`
  reads a refusal `OutOfSequence` on an image READ as *end of stream* ("the image is spent"),
  which is what "the unit gave less than the pass promised" means - the unit ended the
  pass, the host did not starve it (`starved_ms=0` in our logs). `src/session/mod.rs`
  aborts a scan the last process left unread at Session open (`stop_stale_scan`), and
  `wait_for_start` aborts when TEST UNIT READY returns OutOfSequence.
  CHANGELOG has LS-4000 fixes: 0x8E record boundary, perforation framing pitch drift on
  SA-21/SA-30 (LS-5000/LS-50), and multi-sampling with infrared's invalid byte count in
  the truncation record.
- **kosma/coolscan-mods**: LS-4000 **service manual** PDF (VRA53501, 24 MB), LS-4000
  firmware dump (MBM29F400BC, 512 KB) + sector map, reflash protocol. SA-21 vs SA-30
  hardware is one bit: pin 16 (MSW9, adapter bit 0) tied to DGND on the SA-30; the
  6-frame limit is the adapter identity, not the scanner. Its issue #4 is the
  "VueScan scans only 6 frames" thread - the rearmost perforation sensor (MSW19) sets
  roll length.
- **wtouchstone/nkcolor**: independent Nikon pipeline (no GEM - its `gem.py` is a
  17x17 box-mean with an exp(-(r/t)^2) weight, not the DLL's coring). Useful ideas:
  `setter-curves.json` comes from **Unicorn emulation** of DRAGNKL1's setter entry
  points (a different technique from our Wine harness); `capture_digital_enhancement.py`
  captures the combined ROC/GEM processor at 0x100349AE in NikonScan4.ds.
- **openICE (a6o)** and **digital-fauxice (rohanpandula)**: independent IR dust/scratch
  repair for the LS-5000 - the same idea as our `ice.py` (IR below clear-film level ->
  mask -> inpaint), with their own gate parameters; no new algorithm worth taking.
- **nikon-coolscan4-software-archaeology**: inventory of Nikon Scan 4 UI/behaviour
  (ICE4 Advanced, ROC/GEM/DEE, colour) - documentation only.
- **ScanStudio / scan-studio-for-coolscan**: IT8 calibration and HDR exposure notes,
  SCSI sense-code triage with LS-4000 entries.
- **lvzon/nikonscan-nef-to-pnm**: 112-line C that decodes Nikon Scan's "NEF" container
  (linear DNG-like) - only relevant if Nikon Scan output is ever parsed.

## Scan truncation 2026-12-28: a second initiator (the GUI status probe), not the scanner

- Every 4000 dpi pass of 28 Dec came back short (`end of stream reached` /
  Refusal::OutOfSequence, blocks 3960 / 3124 / 2024 / 44 of 5959, metering
  passes sometimes 1122 or 0, and after a unit power cycle 0 in every pass).
  Not the scanner: the **nkfilm GUI** (running since 21:45 the night before)
  polls the device every 30 s - _update_scanner_indicator -> _probe_media ->
  api.status -> cmd_status -> _open -> list_devices / capabilities /
  media_loaded - and `session.is_busy()` only checks the nkfilm flock, which a
  bare `nkscan.Session` scan never takes.  A probe opened /dev/sg0 in the
  middle of a running pass, the unit answered OutOfSequence, and the pass
  ended at whatever block it had reached.
- Proof: with the GUI killed (19:11), the identical frame-1 4000 dpi
  samples=1 pass completed first time - 5959/5959 blocks, 82.3 s
  (`gem-re/up/diag_4000_1_0.log`) - and again at 92.1 s with the nkfilm lock
  held by `locked_scan.py` (f1.tif, 3946x5959x3 uint16).
- Fix (nkfilm): `session.hold_lock()` context manager; `cmd_status` holds the
  lock across its whole body (the old is_busy() check took and released the
  lock, leaving a window before `_open`); `open_session(lock_held=True)` for
  callers that already hold it; `_probe_media` returns early while the lock
  is held.  Tests: test_status_probe_is_refused_while_the_lock_is_held,
  test_status_probe_holds_the_lock_for_its_whole_body,
  test_hold_lock_releases_on_error, test_gui_probe_skips_while_the_scanner_is_busy.
- Also: `nkscan scan_frame` at 150 dpi returns no blocks on this unit
  (complete False, blocks 0); 1000 dpi returns a complete pass.  And
  scan_frame writes its rectangle into the scanner's own frame table, so a
  cropped test scan makes the next discover_frames call return a mangled list.

## Mac Nikon Scan 4 recovered 2026-12-28 19:43

- The archive.org ISO `nikon-scan-403` (same file as `gem-re/NikonScan403.iso`)
  is a hybrid: ISO9660 Windows 4.0.3 plus a classic HFS Mac 4.0.2 volume in
  the tail at 153,372,160.  Mounted the HFS volume with the linux `hfs`
  module and unpacked its EN 'Nikon Scan Installer' (a VISE archive) with the
  python installer-vise extractor: 683 files, 69.8 MB, in
  `~/AIWorkspace/nikonscan-mac/mac_extracted/files/`.  Includes DRAGNKL1
  (PPC PEF, 707,280 B), DRAGNKL1 Classic, Nikon Scan 4 / 4 PI, ICENKNX2,
  ICENKNL1, DICE.shl, LS4000 Module; the Mac DRAGNKL1 strings show the same
  stage programs as the Windows DLL.  A PPC build of the same source read by
  Ghidra 11.3.2 (PEF) is a lever for ROC, not for GEM (the coring is already
  exact against the Windows DLL); ROC setup notes are in
  `~/AIWorkspace/roc-re/ROC.md`.

## GEM sigma clip: p50 key tried, not shipped (2026-12-28 20:30 AEDT)

- The f1 (seascape, 4000 dpi) acceptance failed because `_vst_lut` keys its
  sigma_v clip band on the histogram-weighted median, which collapses on a
  dark frame: f1 sv_med 6.24/4.82/2.05 against p50 of sigma_v 9.32/10.16/7.78
  (8-bit units, f1 reduced >>8), whereas the DLL's own table is flat 6.6-10.3.
  On g0 the two keys are the same number (sv_med 9.53/9.94/7.19, p50
  9.35/9.93/7.13), which is why the band was never challenged.
- Tested on g0 and f1 (median block |F|, mean over 3 crops g0 / 4 crops f1):
  ship 1.765/1.534/2.774 (g0) and 1.556/1.895/4.463 (f1); p50_band
  [0.75,1.10]x p50 1.803/1.536/2.809 and 1.001/0.587/0.491; p50_flat
  1.787/1.519/2.741 and 0.567/0.330/0.276; dll_flat9 (control, sigma 9.0)
  1.930/1.848/1.719 and 0.608/0.421/0.206.
- g0 GEM 3 port/Nikon ladder stays in 0.75-1.63 for p50_band (G 0.94..1.46,
  within 0.01 of shipped), but its f1 |F| is still 1.65x/1.39x/2.38x the DLL
  line; p50_flat matches f1 but its g0 ladder falls out (G 0.67..1.60, B up
  to 2.53); dll_flat9 reaches 0.74..1.72 on G.  No candidate passes both
  gates -> clip band kept as shipped, no tuning.  Script: gem-re/up/sweep_p50.py.

## LS-4000 ED service manual (VRA53501): connectors, adapter ID, no debug port (2026-12-31 19:25 AEDT)

Source: `../scanner-manuals/LS-4000_service_manual_VRA53501.pdf`
(VRA53501-R.3521.A, 78 pages, Nikon 2001 repair manual, a page scan with Paper
Capture OCR) and the `pdftotext -layout` extraction beside it. Body text reads
cleanly there; schematics and the wiring diagrams do not and must be read as
images. Page map: pp.41-42 connection and signal wiring, pp.44-57 MAIN PCB
(SE-40) schematic sheets 1-6, p.63 (manual page E14) adapter identification,
pp.29-40 the J65037A/B inspection software and the flash log. Log record and
init sequence below were re-read from the .txt; the connector pin lists and the
AD SW table come from the schematic pages as images only.

### SE-40 main board connectors

| connector | goes to | pins | signals |
|---|---|---|---|
| CN111 | IEEE 1394 socket | 6 | VP, VG, TPB-, TPB+, TPA-, TPA+ |
| CN102 | CN501 power unit (harness 1005) | 8 | +15V, -15V, +5V, GND |
| CN101 | CN201 CCD assy 101-29 | 14 | ROD, OKCD1, OKCD2, EXRS, AGND, -3V, +12V, AIN |
| CN105 | AF FPC assy 101-15-1 | 8 | - |
| CN103 | LED block assy 101-21-5 | 5 | COM, LEDR, LEDI, LEDB, LEDG |
| CN108 | scan motor 110-1 | 4 | SCAN-A/B |
| CN109 | cover open/close switch 124-2 | 2 | - |
| CN112 | rail perforation sensor assy 1016 | 3 | SA_RAIL, VCC, LED |
| CN104 | CN401 photo interrupter 1013 | 3 | VCC, SCAN, GND |

CN107 (26-pin) and CN106 (15-pin) both run to CN301 on the AD FPC assy 1009,
the adapter dock: motor phases MT3/MT4, MSM/HSM, RSTG1/2, MSIG1/2, LED1/2,
GND, +15V, -15V, +5V and NC pins. SW301 sits on that board.

### Adapter identification (p.63, manual E14)

The MCU reads the AD SW line plus ID pins 0, 1 and 2 on the AD connector. AD SW
off means no adapter. With AD SW on:

| adapter | ID2 ID1 ID0 |
|---|---|
| Inspection (MA-20/MA-21) | Lo Lo Lo |
| 36SA | Lo Hi Lo |
| 6SA | Hi Hi Lo |
| FD | Lo Lo Hi |
| IA | Hi Lo Hi |
| MA | Hi Hi Hi |

This is the same identity mechanism the SA-21 vs SA-30 difference (pin 16, MSW9
= adapter bit 0, tied to DGND on the SA-30) comes from, per the coolscan-mods
notes above: the 6-frame limit is the adapter telling the scanner what it is.

### Power-on init sequence (p.63, and p.29 ff. in the .txt)

MCU and ASIC register init; memory check of the work RAMs, coefficient memory
and buffer SRAM (on failure the LED fast-flashes and stays there, and the unit
does not answer on the interface at all); log area status; peripheral IC
settings (interface controller, micro code download); remaining memory check,
interface interrupt enabled; adapter identification; log recording starts (init
count +1, adapter type); adapter initialisation; AF and scanning home points;
WB, SD and other measurements (WB time compared against the value stored in
flash, for mirror dirt); adapters to standby.

### What is stored in the flash of the main board

From the inspection software section (pp.29-40): log numbers, number of times
scanned, number of AF operations, number of thumbnails, number of
initialisations, number of adapter changes, adapter types, sense data and error
contents. The J65037A/B software reads, saves and clears it over the interface,
and the WB time can be read and rewritten there too (used after cleaning the
optics or replacing the LED block).

### The key negative: no internal interface

There is no serial, UART, debug, monitor or service header, and no labelled
test point, anywhere in the seven schematic sheets or the two wiring diagrams.
The only service interface is IEEE 1394 plus the J65037A/B software running on
a host. So nothing can be probed inside the unit: any diagnosis - error
history, scan count, sense data, adapter identity, WB time - goes through the
1394/SCSI side, by asking the unit over the same link nkscan already uses, or
by reading the flash off the board (which means opening and unsoldering the
MBM29F400BC, not a field procedure).
