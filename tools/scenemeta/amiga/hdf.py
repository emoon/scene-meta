"""Author a conforming RDB .hdf image (single bootable FFS/OFS partition)
from a host directory tree, matching Demokick's HD image profile
(``demokick/docs/hd-image-profile.md``):

- 512-byte blocks everywhere
- RDSK at block 0, single bootable PART at block 1, RDB area = cylinder 0
- DosType ``DOS\\1`` (FFS, default — raw 512-byte data blocks) or ``DOS\\0`` (OFS)
- Root block at ``(de_Reserved + numBlocks - 1) // 2``
- Partition-relative bitmap blocks (up to 25 in-root pointers = ~52 MB)
"""

import dataclasses
import pathlib
import struct

BSIZE = 512
HTSIZE = 72
T_HEADER = 2
T_DATA = 8
T_LIST = 16
ST_ROOT = 1
ST_USERDIR = 2
ST_FILE = -3 & 0xFFFFFFFF

BLK_TYPE = 0
BLK_HDRKEY = 4
BLK_HIGHSEQ = 8
BLK_FIRSTDATA = 16
BLK_CHKSUM = 20
BLK_HASHTAB = 24
ROOT_HTSIZE_OFF = 12
ROOT_BMFLAG = 312
ROOT_BMPAGE0 = 316
ROOT_BMEXT = 416
HDR_BYTESIZE = 324
HDR_DAYS = 420
HDR_NAMELEN = 432
DEFAULT_DAYS = 4000  # non-zero AmigaOS DateStamp (CompareDates vs {0,0,0})
HDR_NEXTHASH = 496
HDR_PARENT = 500
HDR_EXTENSION = 504
HDR_SECTYPE = 508

DAT_HDRKEY = 4
DAT_SEQNUM = 8
DAT_DATASIZE = 12
DAT_NEXTDATA = 16
DAT_DATA = 24
OFS_MAXBYTES = BSIZE - DAT_DATA  # 488

DOSTYPE_OFS = 0x444F5300  # DOS\0
DOSTYPE_FFS = 0x444F5301  # DOS\1

HEADS = 2
SECS = 32
BLOCKS_PER_CYL = HEADS * SECS  # 64 (32 KiB per cylinder)
LOWCYL = 1
RESERVED = 2
ROOT_BMPAGES = 25
BMPAGES_PER_EXT = 127
BITS_PER_BMPAGE = (BSIZE - 4) * 8  # 4064


def _putl(buf, off, val):
    struct.pack_into(">I", buf, off, val & 0xFFFFFFFF)


def _putname(buf, off, name):
    raw = name.encode("latin-1", errors="replace")[:30]
    buf[off] = len(raw)
    buf[off + 1:off + 1 + len(raw)] = raw


def _block_checksum(buf, cksum_off=BLK_CHKSUM):
    _putl(buf, cksum_off, 0)
    total = sum(struct.unpack(">128I", buf)) & 0xFFFFFFFF
    _putl(buf, cksum_off, (-total) & 0xFFFFFFFF)


def _rdb_checksum(buf, nlongs=64):
    _putl(buf, 8, 0)
    total = sum(struct.unpack(f">{nlongs}I", buf[:nlongs * 4])) & 0xFFFFFFFF
    _putl(buf, 8, (-total) & 0xFFFFFFFF)


def ofs_hash(name):
    """Standard Amiga OFS/FFS non-international filename hash."""
    raw = name.encode("latin-1", errors="replace")
    h = len(raw)
    for b in raw:
        if 97 <= b <= 122:  # 'a'..'z' -> 'A'..'Z'
            b -= 32
        h = ((h * 13 + b) & 0x7FF)
    return h % HTSIZE


def _rdsk_block(cyls):
    b = bytearray(BSIZE)
    b[0:4] = b"RDSK"
    _putl(b, 4, 64)
    _putl(b, 16, BSIZE)
    _putl(b, 20, 0)
    _putl(b, 24, 0xFFFFFFFF)
    _putl(b, 28, 1)            # first PART at block 1
    _putl(b, 32, 0xFFFFFFFF)   # no FSHD
    _putl(b, 36, 0xFFFFFFFF)   # no bad blocks
    for off in range(40, 64):
        b[off] = 0xFF
    _putl(b, 64, cyls)
    _putl(b, 68, SECS)
    _putl(b, 72, HEADS)
    _putl(b, 76, 1)
    _putl(b, 80, 0)
    _putl(b, 128, 0)
    _putl(b, 132, BLOCKS_PER_CYL - 1)
    _putl(b, 136, LOWCYL)
    _putl(b, 140, cyls - 1)
    _putl(b, 144, BLOCKS_PER_CYL)
    _rdb_checksum(b, 64)
    return b


def _part_block(cyls, dostype):
    b = bytearray(BSIZE)
    b[0:4] = b"PART"
    _putl(b, 4, 64)
    _putl(b, 16, 0xFFFFFFFF)   # pb_Next
    _putl(b, 20, 1)            # pb_Flags: bootable
    _putl(b, 32, 0)
    b[36] = 3
    b[37:40] = b"DH0"
    _putl(b, 128, 16)          # de_TableSize
    _putl(b, 132, BSIZE // 4)  # de_SizeBlock = 128 longs
    _putl(b, 136, 0)           # de_SecOrg
    _putl(b, 140, HEADS)       # de_Surfaces
    _putl(b, 144, 1)           # de_SectorPerBlock
    _putl(b, 148, SECS)        # de_BlocksPerTrack
    _putl(b, 152, RESERVED)    # de_Reserved
    _putl(b, 156, 0)
    _putl(b, 160, 0)
    _putl(b, 164, LOWCYL)      # de_LowCyl
    _putl(b, 168, cyls - 1)    # de_HighCyl
    _putl(b, 172, 30)          # de_NumBuffers
    _putl(b, 176, 0)           # de_BufMemType
    _putl(b, 180, 0x7FFFFFFF)  # de_MaxTransfer
    _putl(b, 184, 0xFFFFFFFE)  # de_Mask
    _putl(b, 188, 0)           # de_BootPri
    _putl(b, 192, dostype)     # de_DosType
    _rdb_checksum(b, 64)
    return b


class _Alloc:
    def __init__(self, first_free, numblocks, rootblock):
        self.free = (list(range(first_free, numblocks))
                     + list(range(RESERVED, rootblock)))
        self.idx = 0

    def take(self, n=1):
        end = self.idx + n
        if end > len(self.free):
            raise ValueError("tree does not fit on the partition")
        got = self.free[self.idx:end]
        self.idx = end
        return got


def _ascii_lower(name):
    """ASCII-only lowercase matching Amiga OFS/FFS non-international hashing."""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in name)


def _read_tree(srcdir):
    """Read host directory into ``[(bucket, name, ('file', bytes) | ('dir', children))]``."""
    entries = []
    seen = set()
    for p in sorted(pathlib.Path(srcdir).iterdir()):
        name = p.name
        raw = name.encode("latin-1", errors="replace")
        if len(raw) > 30:
            raise ValueError(f"filename exceeds 30-byte Amiga limit: {name!r}")
        low = _ascii_lower(name)
        if low in seen:
            raise ValueError(f"case-insensitive filename collision: {name!r}")
        seen.add(low)
        if p.is_dir():
            entries.append((ofs_hash(name), name, ("dir", _read_tree(p))))
        elif p.is_file():
            entries.append((ofs_hash(name), name, ("file", p.read_bytes())))
    return entries


def _count_blocks(entries, ffs):
    """Exact number of partition blocks needed for ``entries``."""
    chunk = BSIZE if ffs else OFS_MAXBYTES
    total = 0
    for _, _, (kind, payload) in entries:
        total += 1  # header block
        if kind == "dir":
            total += _count_blocks(payload, ffs)
        else:
            n = (len(payload) + chunk - 1) // chunk if payload else 0
            ext = max(0, (n - 1) // HTSIZE) if n else 0
            total += n + ext
    return total


def _write_file(img, hdr_block, name, parent, content, alloc, next_hash, ffs):
    chunk_size = BSIZE if ffs else OFS_MAXBYTES
    nblocks = (len(content) + chunk_size - 1) // chunk_size if content else 0
    groups, data, exts = [], [], []
    remaining = nblocks
    while True:
        take = min(remaining, HTSIZE)
        blks = alloc.take(take) if take else []
        groups.append(blks)
        data += blks
        remaining -= take
        if remaining <= 0:
            break
        exts += alloc.take(1)

    fh = bytearray(BSIZE)
    _putl(fh, BLK_TYPE, T_HEADER)
    _putl(fh, BLK_HDRKEY, hdr_block)
    _putl(fh, BLK_HIGHSEQ, len(groups[0]))
    _putl(fh, BLK_FIRSTDATA, data[0] if nblocks else 0)
    for i, blk in enumerate(groups[0]):
        _putl(fh, BLK_HASHTAB + (HTSIZE - 1 - i) * 4, blk)
    _putl(fh, HDR_BYTESIZE, len(content))
    _putl(fh, HDR_DAYS, DEFAULT_DAYS)
    _putname(fh, HDR_NAMELEN, name)
    _putl(fh, HDR_NEXTHASH, next_hash)
    _putl(fh, HDR_EXTENSION, exts[0] if exts else 0)
    _putl(fh, HDR_PARENT, parent)
    _putl(fh, HDR_SECTYPE, ST_FILE)
    _block_checksum(fh)
    img[hdr_block * BSIZE:(hdr_block + 1) * BSIZE] = fh

    for gi, eb in enumerate(exts):
        ptrs = groups[gi + 1]
        xb = bytearray(BSIZE)
        _putl(xb, BLK_TYPE, T_LIST)
        _putl(xb, BLK_HDRKEY, eb)
        _putl(xb, BLK_HIGHSEQ, len(ptrs))
        for i, blk in enumerate(ptrs):
            _putl(xb, BLK_HASHTAB + (HTSIZE - 1 - i) * 4, blk)
        _putl(xb, HDR_EXTENSION, exts[gi + 1] if gi + 1 < len(exts) else 0)
        _putl(xb, HDR_PARENT, hdr_block)
        _putl(xb, HDR_SECTYPE, ST_FILE)
        _block_checksum(xb)
        img[eb * BSIZE:(eb + 1) * BSIZE] = xb

    if ffs:
        for i, blkno in enumerate(data):
            chunk = content[i * BSIZE:(i + 1) * BSIZE]
            off = blkno * BSIZE
            img[off:off + len(chunk)] = chunk
    else:
        for i, blkno in enumerate(data):
            chunk = content[i * OFS_MAXBYTES:(i + 1) * OFS_MAXBYTES]
            nxt = data[i + 1] if i + 1 < nblocks else 0
            db = bytearray(BSIZE)
            _putl(db, BLK_TYPE, T_DATA)
            _putl(db, DAT_HDRKEY, hdr_block)
            _putl(db, DAT_SEQNUM, i + 1)
            _putl(db, DAT_DATASIZE, len(chunk))
            _putl(db, DAT_NEXTDATA, nxt)
            db[DAT_DATA:DAT_DATA + len(chunk)] = chunk
            _block_checksum(db)
            img[blkno * BSIZE:(blkno + 1) * BSIZE] = db


def _write_tree(img, dir_block, entries, alloc, ffs):
    heads = [0] * HTSIZE
    hdr_blocks = alloc.take(len(entries))
    by_bucket = {}
    for (bucket, name, node), hdr in zip(entries, hdr_blocks):
        by_bucket.setdefault(bucket, []).append((name, node, hdr))
    for bucket, chain in by_bucket.items():
        heads[bucket] = chain[0][2]
        for i, (name, node, hdr) in enumerate(chain):
            next_hash = chain[i + 1][2] if i + 1 < len(chain) else 0
            kind, payload = node
            if kind == "file":
                _write_file(img, hdr, name, dir_block, payload, alloc,
                            next_hash, ffs)
            else:
                child_heads = _write_tree(img, hdr, payload, alloc, ffs)
                d = bytearray(BSIZE)
                _putl(d, BLK_TYPE, T_HEADER)
                _putl(d, BLK_HDRKEY, hdr)
                for b, h in enumerate(child_heads):
                    _putl(d, BLK_HASHTAB + b * 4, h)
                _putl(d, HDR_DAYS, DEFAULT_DAYS)
                _putname(d, HDR_NAMELEN, name)
                _putl(d, HDR_NEXTHASH, next_hash)
                _putl(d, HDR_PARENT, dir_block)
                _putl(d, HDR_SECTYPE, ST_USERDIR)
                _block_checksum(d)
                img[hdr * BSIZE:(hdr * BSIZE) + BSIZE] = d
    return heads


@dataclasses.dataclass(frozen=True)
class _RootInfo:
    bitmap0: int
    nbitmap: int
    bmext0: int
    volname: str


@dataclasses.dataclass(frozen=True)
class _BitmapLayout:
    numblocks: int
    free_set: set


def _write_root_block(part, rootblock, heads, info):
    root = bytearray(BSIZE)
    _putl(root, BLK_TYPE, T_HEADER)
    _putl(root, ROOT_HTSIZE_OFF, HTSIZE)
    for b, h in enumerate(heads):
        _putl(root, BLK_HASHTAB + b * 4, h)
    _putl(root, ROOT_BMFLAG, 0xFFFFFFFF)
    for i in range(min(info.nbitmap, ROOT_BMPAGES)):
        _putl(root, ROOT_BMPAGE0 + i * 4, info.bitmap0 + i)
    if info.nbitmap > ROOT_BMPAGES:
        _putl(root, ROOT_BMEXT, info.bmext0)
    _putname(root, HDR_NAMELEN, info.volname)
    _putl(root, HDR_SECTYPE, ST_ROOT)
    _block_checksum(root)
    part[rootblock * BSIZE:(rootblock + 1) * BSIZE] = root


def _build_bitmap_page(base_bit, numblocks, free_set):
    bm = bytearray(BSIZE)
    for lw in range(127):
        word = 0
        for bit in range(32):
            blk = RESERVED + base_bit + lw * 32 + bit
            if blk < numblocks and blk in free_set:
                word |= (1 << bit)
        _putl(bm, 4 + lw * 4, word)
    _block_checksum(bm, 0)
    return bm


def _write_bitmap_pages(part, bitmap0, nbitmap, layout):
    for pi in range(nbitmap):
        bm = _build_bitmap_page(pi * BITS_PER_BMPAGE, layout.numblocks, layout.free_set)
        bm_blk = bitmap0 + pi
        part[bm_blk * BSIZE:(bm_blk + 1) * BSIZE] = bm


def _write_bitmap_exts(part, info, nbmext):
    for ei in range(nbmext):
        ext = bytearray(BSIZE)
        start = ROOT_BMPAGES + ei * BMPAGES_PER_EXT
        end = min(info.nbitmap, start + BMPAGES_PER_EXT)
        for j, pi in enumerate(range(start, end)):
            _putl(ext, j * 4, info.bitmap0 + pi)
        if ei + 1 < nbmext:
            _putl(ext, BMPAGES_PER_EXT * 4, info.bmext0 + ei + 1)
        eb_blk = info.bmext0 + ei
        part[eb_blk * BSIZE:(eb_blk + 1) * BSIZE] = ext


def _partition_geometry(used_blocks):
    """Return ``(part_cyls, numblocks, nbitmap, nbmext)`` fitting ``used_blocks``."""
    base = used_blocks + RESERVED + 1 + 64
    part_cyls = max(4, (base + BLOCKS_PER_CYL - 1) // BLOCKS_PER_CYL)
    while True:
        numblocks = part_cyls * BLOCKS_PER_CYL
        nbitmap = ((numblocks - RESERVED) + BITS_PER_BMPAGE - 1) // BITS_PER_BMPAGE
        extra = max(0, nbitmap - ROOT_BMPAGES)
        nbmext = (extra + BMPAGES_PER_EXT - 1) // BMPAGES_PER_EXT if extra else 0
        if base + nbitmap + nbmext <= numblocks:
            return part_cyls, numblocks, nbitmap, nbmext
        part_cyls += 1


def build_hdf(srcdir, volname="Demo", ffs=True):
    """Build a conforming RDB .hdf image (bytes) from ``srcdir``.

    Sizes the partition automatically to fit ``srcdir`` with headroom, using
    bitmap extension blocks when the partition exceeds 25 bitmap pages (~52 MB).
    Raises ``ValueError`` if a filename or ``volname`` exceeds 30 bytes or on
    ASCII case-insensitive filename collisions.
    """
    if len(volname.encode("latin-1", errors="replace")) > 30:
        raise ValueError(f"volume name exceeds 30-byte Amiga limit: {volname!r}")
    entries = _read_tree(srcdir)
    part_cyls, numblocks, nbitmap, nbmext = _partition_geometry(_count_blocks(entries, ffs))
    cyls = LOWCYL + part_cyls
    rootblock = (RESERVED + numblocks - 1) // 2
    bitmap0 = rootblock + 1
    bmext0 = bitmap0 + nbitmap if nbmext else 0
    dostype = DOSTYPE_FFS if ffs else DOSTYPE_OFS

    part = bytearray(numblocks * BSIZE)
    _putl(part, 0, dostype)  # id-only boot block

    alloc = _Alloc(bitmap0 + nbitmap + nbmext, numblocks, rootblock)
    heads = _write_tree(part, rootblock, entries, alloc, ffs)
    root_info = _RootInfo(bitmap0, nbitmap, bmext0, volname)
    _write_root_block(part, rootblock, heads, root_info)
    free_set = set(alloc.free[alloc.idx:])
    _write_bitmap_pages(part, bitmap0, nbitmap, _BitmapLayout(numblocks, free_set))
    if nbmext:
        _write_bitmap_exts(part, root_info, nbmext)

    rdb = bytearray(LOWCYL * BLOCKS_PER_CYL * BSIZE)
    rdb[0:BSIZE] = _rdsk_block(cyls)
    rdb[BSIZE:2 * BSIZE] = _part_block(cyls, dostype)
    return bytes(rdb) + bytes(part)


def write_hdf(srcdir, outpath, volname="Demo", ffs=True):
    """Write a conforming RDB .hdf from ``srcdir`` to ``outpath``."""
    data = build_hdf(srcdir, volname=volname, ffs=ffs)
    pathlib.Path(outpath).write_bytes(data)
    return len(data)
