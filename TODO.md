# Deferred work

Short list of things agreed but not done yet.  Remove a line when it is done.

- **HDR dark pass clamp (D1).** `exposure.CLIP_GUARD_MIN = 0.4` also limits the
  HDR dark pass, so `--hdr` above about 1.3 EV is asymmetric.  Allow the dark
  pass further down (e.g. 0.25) when HDR is on, with a test on real film.
  Deferred 2026-12-31: the documented guidance (lower Exposure, keep the
  bracket) covers the need for now; see README "Clipping, exposure and HDR".

- **Real Digital ROC port.** The portability question is settled (ROC.md,
  CONFIRMED 2027-01-01: opcode 6 builds the reference, unmix is bit-exact).
  Remaining: a numpy transcription of FUN_10016230 with its helpers
  (FUN_10015160, 10021b90, 10015300, 10020690, 10015430, 10015cc0) and of
  FUN_100192f0 (six k from the stat, plus the DAT_10328460/10328560 tables and
  the 0x10069aa8.. constants), validated against the p120/p121 LUT dumps; then
  wire it into perf4000/roc.py beside the existing dllmeasure inlut.
