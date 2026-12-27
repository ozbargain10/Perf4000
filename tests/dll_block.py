"""Shared helper for the DLL reference captures (test fixtures only).

The captures (testdata/live_gem{1..4}_{in,out}.bin) are the 3 x 289-bin block
spectrum before and after the DLL's coring (FUN_100136a0) at the four real
GEM strengths, written as interleaved float32 re/im and reshaped to a 17x17
centred grid: index [fy+8, fx+8] with fy, fx = -8..8.  The spectrum is Hermitian
(D[-k] = conj D[k]) and the Nyquist row/column is duplicated at both ends
(fy = -8 and fy = +8 hold the same values).

The port's rfft2 half plane is 16 rows (fft order: row r -> fy = r for r <= 7,
r - 16 for r >= 8) x 9 columns (fx = 0..8).  The DLL block row for half-plane
row r is therefore (r + 8) % 16, and column c is the DLL column 8 + c.

The old mapping (np.fft.ifftshift(block)[:16, :9]) wrapped mod 17 instead of
mod 16, which dropped fy = -1 and fed every negative-fy row from fy - 1
(row 7 came from fy = -2).  That was a bug in the test harness only; the gain
formula itself was always right.
"""

import os

import numpy as np

GRID = 17
TILE = 16


def load_block(path):
    """Load a capture as (3, 17, 17) complex: centred [fy+8, fx+8], fy, fx = -8..8."""
    a = np.fromfile(path, dtype="<f4").astype(np.float64)
    z = a[0::2] + 1j * a[1::2]
    return z.reshape(3, GRID, GRID)


def to_port_half(block):
    """(..., 17, 17) centred DLL block -> (..., 16, 9) rfft2 half plane.

    Half-plane row r holds fy = r (r <= 7) or r - 16 (r >= 8); the 17-wide
    centred grid stores fy at index fy + 8, so row r is centred row
    (r + 8) % 16 (fy = -8 and +8 are the same Nyquist row).
    """
    rows = (np.arange(TILE) + GRID // 2) % TILE
    return block[..., rows, GRID // 2:GRID]


def nonzero_mask(spec17):
    """Bins where the captured input is non-zero (the DC bin is 0 and its gain undefined)."""
    return np.abs(spec17) > 1e-9
