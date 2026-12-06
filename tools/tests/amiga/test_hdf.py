"""Unit tests for the Amiga RDB OFS/FFS .hdf image builder."""

import pathlib
import struct
import tempfile
import unittest
from unittest import mock

from scenemeta.amiga import hdf


def _u32(buf, off):
    return struct.unpack_from(">I", buf, off)[0]


def _sum_longs(buf, n):
    return sum(struct.unpack_from(f">{n}I", buf, 0)) & 0xFFFFFFFF


class HdfBuilderTest(unittest.TestCase):
    def _tree(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        for rel, content in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)
        return root

    def test_ffs_layout_checksums_and_nested_dirs(self):
        src = self._tree({
            "demo.exe": b"\x00\x00\x03\xf3" + b"A" * 1024,
            "s/startup-sequence": b"demo.exe\n",
        })
        img = hdf.build_hdf(src, volname="TestVol", ffs=True)

        # RDSK at block 0, PART at block 1, both with valid 64-longword RDB checksums.
        rdsk = img[0:hdf.BSIZE]
        part_blk = img[hdf.BSIZE:2 * hdf.BSIZE]
        self.assertEqual(rdsk[0:4], b"RDSK")
        self.assertEqual(part_blk[0:4], b"PART")
        self.assertEqual(_sum_longs(rdsk, 64), 0)
        self.assertEqual(_sum_longs(part_blk, 64), 0)
        self.assertEqual(_u32(part_blk, 192), hdf.DOSTYPE_FFS)

        # Partition starts at cylinder 1 (block 64).
        part_off = hdf.LOWCYL * hdf.BLOCKS_PER_CYL * hdf.BSIZE
        part = img[part_off:]
        self.assertEqual(_u32(part, 0), hdf.DOSTYPE_FFS)

        numblocks = len(part) // hdf.BSIZE
        rootblock = (hdf.RESERVED + numblocks - 1) // 2
        root = part[rootblock * hdf.BSIZE:(rootblock + 1) * hdf.BSIZE]
        self.assertEqual(_u32(root, hdf.BLK_TYPE), hdf.T_HEADER)
        self.assertEqual(_u32(root, hdf.HDR_SECTYPE), hdf.ST_ROOT)
        self.assertEqual(_u32(root, hdf.ROOT_BMFLAG), 0xFFFFFFFF)
        self.assertEqual(_sum_longs(root, 128), 0)
        nlen = root[hdf.HDR_NAMELEN]
        self.assertEqual(root[hdf.HDR_NAMELEN + 1:hdf.HDR_NAMELEN + 1 + nlen], b"TestVol")

        # Bitmap page 0 has a valid checksum.
        bm0_blk = _u32(root, hdf.ROOT_BMPAGE0)
        bm0 = part[bm0_blk * hdf.BSIZE:(bm0_blk + 1) * hdf.BSIZE]
        self.assertEqual(_sum_longs(bm0, 128), 0)

    def test_ofs_layout_and_t_list_extension_blocks(self):
        # > 72 OFS data blocks (~36 KB) forces a T_LIST extension block.
        payload = bytes(range(256)) * 160
        src = self._tree({"big.dat": payload})
        img = hdf.build_hdf(src, volname="OFS", ffs=False)
        part_off = hdf.LOWCYL * hdf.BLOCKS_PER_CYL * hdf.BSIZE
        part = img[part_off:]
        self.assertEqual(_u32(part, 0), hdf.DOSTYPE_OFS)

        numblocks = len(part) // hdf.BSIZE
        rootblock = (hdf.RESERVED + numblocks - 1) // 2
        root = part[rootblock * hdf.BSIZE:(rootblock + 1) * hdf.BSIZE]
        bucket = hdf.ofs_hash("big.dat")
        fh_blk = _u32(root, hdf.BLK_HASHTAB + bucket * 4)
        self.assertGreater(fh_blk, 0)
        fh = part[fh_blk * hdf.BSIZE:(fh_blk + 1) * hdf.BSIZE]
        self.assertEqual(_sum_longs(fh, 128), 0)
        self.assertEqual(_u32(fh, hdf.HDR_BYTESIZE), len(payload))
        ext_blk = _u32(fh, hdf.HDR_EXTENSION)
        self.assertGreater(ext_blk, 0)
        xb = part[ext_blk * hdf.BSIZE:(ext_blk + 1) * hdf.BSIZE]
        self.assertEqual(_u32(xb, hdf.BLK_TYPE), hdf.T_LIST)
        self.assertEqual(_sum_longs(xb, 128), 0)

        # Follow OFS data chain and verify exact payload reconstruction.
        data_blk = _u32(fh, hdf.BLK_FIRSTDATA)
        out = bytearray()
        while data_blk:
            db = part[data_blk * hdf.BSIZE:(data_blk + 1) * hdf.BSIZE]
            self.assertEqual(_u32(db, hdf.BLK_TYPE), hdf.T_DATA)
            self.assertEqual(_sum_longs(db, 128), 0)
            sz = _u32(db, hdf.DAT_DATASIZE)
            out.extend(db[hdf.DAT_DATA:hdf.DAT_DATA + sz])
            data_blk = _u32(db, hdf.DAT_NEXTDATA)
        self.assertEqual(bytes(out), payload)

    def test_hash_collisions_chain_via_nexthash(self):
        # Find two distinct names that hash to the same OFS bucket.
        by_b = {}
        pair = None
        for i in range(200):
            name = f"f{i}.bin"
            b = hdf.ofs_hash(name)
            if b in by_b:
                pair = (by_b[b], name, b)
                break
            by_b[b] = name
        self.assertIsNotNone(pair)
        n1, n2, bucket = pair
        src = self._tree({n1: b"one", n2: b"two"})
        img = hdf.build_hdf(src, ffs=True)
        part = img[hdf.LOWCYL * hdf.BLOCKS_PER_CYL * hdf.BSIZE:]
        numblocks = len(part) // hdf.BSIZE
        rootblock = (hdf.RESERVED + numblocks - 1) // 2
        root = part[rootblock * hdf.BSIZE:(rootblock + 1) * hdf.BSIZE]
        h1 = _u32(root, hdf.BLK_HASHTAB + bucket * 4)
        self.assertGreater(h1, 0)
        b1 = part[h1 * hdf.BSIZE:(h1 + 1) * hdf.BSIZE]
        h2 = _u32(b1, hdf.HDR_NEXTHASH)
        self.assertGreater(h2, 0)

    def test_validation_errors(self):
        with self.assertRaisesRegex(ValueError, "30-byte"):
            hdf.build_hdf(self._tree({"a" * 31: b"x"}))
        with self.assertRaisesRegex(ValueError, "volume name"):
            hdf.build_hdf(self._tree({"a": b"x"}), volname="V" * 31)
        with self.assertRaisesRegex(ValueError, "collision"):
            hdf.build_hdf(self._tree({"Demo": b"1", "demo": b"2"}))
        # Non-ASCII Latin-1 uppercase/lowercase are distinct under ASCII-only folding.
        img = hdf.build_hdf(self._tree({"\xc4": b"1", "\xe4": b"2"}))
        self.assertGreater(len(img), 0)

    def _walk_bm_exts(self, part, root):
        pages = [_u32(root, hdf.ROOT_BMPAGE0 + i * 4) for i in range(2)]
        ext_blocks = []
        cur = _u32(root, hdf.ROOT_BMEXT)
        while cur:
            ext_blocks.append(cur)
            eb = part[cur * hdf.BSIZE:(cur + 1) * hdf.BSIZE]
            pages += [p for i in range(4) if (p := _u32(eb, i * 4))]
            cur = _u32(eb, 4 * 4)
        return pages, ext_blocks

    def _assert_allocated_in_bitmap(self, part, pages, blocks):
        for pi, p in enumerate(pages):
            bm = part[p * hdf.BSIZE:(p + 1) * hdf.BSIZE]
            self.assertEqual(sum(struct.unpack(">128I", bm)) & 0xFFFFFFFF, 0)
            for blk in blocks:
                bit_idx = blk - hdf.RESERVED - pi * 32
                if 0 <= bit_idx < 32:
                    word = _u32(bm, 4 + (bit_idx // 32) * 4)
                    self.assertEqual((word >> (bit_idx % 32)) & 1, 0)

    def test_bitmap_extension_blocks_chain_beyond_25_pages(self):
        # Normal small image leaves ROOT_BMEXT == 0.
        small = hdf.build_hdf(self._tree({"a": b"x"}))
        spart = small[hdf.LOWCYL * hdf.BLOCKS_PER_CYL * hdf.BSIZE:]
        sroot = (hdf.RESERVED + len(spart) // hdf.BSIZE - 1) // 2
        self.assertEqual(_u32(spart[sroot * hdf.BSIZE:(sroot + 1) * hdf.BSIZE], hdf.ROOT_BMEXT), 0)

        # Unmocked _partition_geometry handles >25 bitmap pages (~52+ MB).
        cyls, nblks, nbm, nbmext = hdf._partition_geometry(26 * hdf.BITS_PER_BMPAGE)
        self.assertGreater(nbm, hdf.ROOT_BMPAGES)
        self.assertGreaterEqual(nbmext, 1)
        self.assertEqual(nblks, cyls * hdf.BLOCKS_PER_CYL)

        for ffs in (True, False):
            with mock.patch.object(hdf, "BITS_PER_BMPAGE", 32), \
                    mock.patch.object(hdf, "ROOT_BMPAGES", 2), \
                    mock.patch.object(hdf, "BMPAGES_PER_EXT", 4):
                img = hdf.build_hdf(self._tree({"a": b"hello" * 200}), ffs=ffs)
            part = img[hdf.LOWCYL * hdf.BLOCKS_PER_CYL * hdf.BSIZE:]
            numblocks = len(part) // hdf.BSIZE
            rootblock = (hdf.RESERVED + numblocks - 1) // 2
            root = part[rootblock * hdf.BSIZE:(rootblock + 1) * hdf.BSIZE]
            self.assertEqual(sum(struct.unpack(">128I", root)) & 0xFFFFFFFF, 0)
            self.assertGreater(_u32(root, hdf.ROOT_BMEXT), 0)
            pages, ext_blocks = self._walk_bm_exts(part, root)
            expected_pages = ((numblocks - hdf.RESERVED) + 31) // 32
            self.assertEqual(len(pages), expected_pages)
            self.assertEqual(len(set(pages)), expected_pages)
            self.assertTrue(set(pages).isdisjoint(ext_blocks))
            self.assertGreaterEqual(len(ext_blocks), 2)
            self._assert_allocated_in_bitmap(part, pages, [rootblock] + pages + ext_blocks)

    def test_header_blocks_carry_nonzero_datestamp(self):
        img = hdf.build_hdf(self._tree({"sub/f.txt": b"hi"}))
        part = img[hdf.LOWCYL * hdf.BLOCKS_PER_CYL * hdf.BSIZE:]
        numblocks = len(part) // hdf.BSIZE
        rootblock = (hdf.RESERVED + numblocks - 1) // 2
        root = part[rootblock * hdf.BSIZE:(rootblock + 1) * hdf.BSIZE]
        sub_blk = _u32(root, hdf.BLK_HASHTAB + hdf.ofs_hash("sub") * 4)
        sub = part[sub_blk * hdf.BSIZE:(sub_blk + 1) * hdf.BSIZE]
        self.assertEqual(_u32(sub, hdf.HDR_DAYS), hdf.DEFAULT_DAYS)
        f_blk = _u32(sub, hdf.BLK_HASHTAB + hdf.ofs_hash("f.txt") * 4)
        fh = part[f_blk * hdf.BSIZE:(f_blk + 1) * hdf.BSIZE]
        self.assertEqual(_u32(fh, hdf.HDR_DAYS), hdf.DEFAULT_DAYS)


if __name__ == "__main__":
    unittest.main()
