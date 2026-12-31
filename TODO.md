# Deferred work

Short list of things agreed but not done yet.  Remove a line when it is done.

- **HDR dark pass clamp (D1).** `exposure.CLIP_GUARD_MIN = 0.4` also limits the
  HDR dark pass, so `--hdr` above about 1.3 EV is asymmetric.  Allow the dark
  pass further down (e.g. 0.25) when HDR is on, with a test on real film.
  Deferred 2026-12-31: the documented guidance (lower Exposure, keep the
  bracket) covers the need for now; see README "Clipping, exposure and HDR".
