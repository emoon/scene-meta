"""Measure visible color-register output without bitplane or sprite DMA."""

import collections
import struct
import zlib

from .png import rows


def _scan_interior(png, *, allow_monochrome=False):
    """Scan the interior raster (ignoring 24px capture border) for visible
    non-uniform output.

    Returns True when at least two distinct bright colors (max(rgb) >= 128)
    each cover >= 8 sampled pixels. When ``allow_monochrome`` is True, also
    accepts high-contrast monochrome/direct-BPLxDAT patterns with at least
    one bright color (>= 8 sampled pixels) and >= 8 dark pixels (max(rgb) < 64).
    Solid blank frames and uniform fades have neither.
    """
    colors = collections.Counter()
    dark = 0
    try:
        decoded = rows(png)
        height = next(decoded)
        for y, row in enumerate(decoded):
            if y < 24 or y >= height - 24:
                continue
            for x in range(24 * 3, len(row) - 24 * 3, 8 * 3):
                rgb = tuple(row[x:x + 3])
                hi = max(rgb)
                if hi >= 128:
                    colors[rgb] += 1
                elif hi < 64:
                    dark += 1
            bright_colors = sum(n >= 8 for n in colors.values())
            if bright_colors >= 2:
                return True
            if allow_monochrome and bright_colors >= 1 and dark >= 8:
                return True
    except (ValueError, TypeError, struct.error, zlib.error, StopIteration):
        return False
    return False


def multicolor(png):
    """At least two bright colors cover a visible part of the raster.

    Sample every interior scanline, ignoring the capture border, so a
    one-line effect is not missed. Color-register effects need no bitplanes
    or sprites; uniform blank frames are not evidence of those effects. This is a measurement, not a verdict.
    """
    return _scan_interior(png, allow_monochrome=False)


def visible(png):
    """Visible non-uniform raster output: multicolor or high-contrast monochrome.

    Recognizes both multicolor color-register effects and monochrome
    direct-BPLxDAT patterns (e.g. black-and-white raster grids) while still
    rejecting solid blank frames and uniform fades.
    """
    return _scan_interior(png, allow_monochrome=True)


def _decode_rows(png):
    decoded = rows(png)
    next(decoded)
    return list(decoded)


def _row_diff_pixels(row_a, row_b):
    if row_a == row_b:
        return 0
    return sum(row_a[i:i + 3] != row_b[i:i + 3] for i in range(0, len(row_a), 3))


def diff_permille(prev_png, cur_png):
    """Differing RGB pixels between two PNGs, in permille (0..1000), or None."""
    try:
        rows_a, rows_b = _decode_rows(prev_png), _decode_rows(cur_png)
    except (ValueError, TypeError, struct.error, zlib.error, StopIteration):
        return None
    if not rows_a or not rows_b:
        return None
    if len(rows_a) != len(rows_b) or len(rows_a[0]) != len(rows_b[0]):
        return 1000.0
    total = len(rows_a) * (len(rows_a[0]) // 3)
    if not total:
        return None
    changed = sum(_row_diff_pixels(a, b) for a, b in zip(rows_a, rows_b))
    return 1000.0 * changed / total
