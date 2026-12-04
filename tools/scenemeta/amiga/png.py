"""Decode the emulator's RGB screenshots for visual measurements."""

import struct
import zlib


def _unfilter_row(ft, row, prev):
    for x in range(len(row)):
        a = row[x - 3] if x >= 3 else 0
        b, c = prev[x], (prev[x - 3] if x >= 3 else 0)
        if ft == 1:
            row[x] = (row[x] + a) & 255
        elif ft == 2:
            row[x] = (row[x] + b) & 255
        elif ft == 3:
            row[x] = (row[x] + (a + b) // 2) & 255
        elif ft == 4:
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            pr = a if pa <= pb and pa <= pc else b if pb <= pc else c
            row[x] = (row[x] + pr) & 255


def _parse_chunks(png):
    pos, idat, ihdr = 8, [], None
    while pos < len(png):
        if pos + 8 > len(png):
            raise ValueError("truncated PNG chunk header")
        n, kind = struct.unpack(">I4s", png[pos:pos + 8])
        if pos + 12 + n > len(png):
            raise ValueError("truncated PNG chunk body")
        body = png[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            if len(body) != 13:
                raise ValueError("invalid IHDR chunk")
            ihdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        pos += 12 + n
    if ihdr is None:
        raise ValueError("missing IHDR chunk")
    return ihdr, idat


def rows(png, max_rows=None):
    """The height of an 8-bit RGB non-interlaced PNG, then its unfiltered
    rows (at most ``max_rows`` when given)."""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    ihdr, idat = _parse_chunks(png)
    w, h, depth, color, _, _, interlace = ihdr
    if (depth, color, interlace) != (8, 2, 0):
        raise ValueError("only 8-bit RGB PNGs")
    yield h
    stride = w * 3
    try:
        data = zlib.decompress(b"".join(idat))
    except zlib.error as e:
        raise ValueError(f"corrupt PNG data: {e}") from None
    limit = h if max_rows is None else min(h, max_rows)
    if len(data) < limit * (stride + 1):
        raise ValueError("truncated PNG image data")
    prev = bytearray(stride)
    for y in range(limit):
        base = y * (stride + 1)
        ft, row = data[base], bytearray(data[base + 1:base + 1 + stride])
        _unfilter_row(ft, row, prev)
        yield row
        prev = row
