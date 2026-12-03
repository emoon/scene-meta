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
