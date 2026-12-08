import pathlib
import struct
import unittest
import zlib

from scenemeta.amiga import alertshot, verdict
from scenemeta.amiga.emulator import NO_ALERT, RunLog, Sample

DATA = pathlib.Path(__file__).parent / "data"


def png(name):
    return (DATA / name).read_bytes()


def make_rgb(width, height, draw):
    """Build an 8-bit RGB PNG calling ``draw(x, y) -> (r, g, b)`` or sparse rows."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + b"\0\0\0\0"
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw.extend(draw(y))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw))))


def black(width, height):
    """A black 8-bit RGB PNG."""
    return make_rgb(width, height, lambda y: bytes(3 * width))


class AlertScreenTest(unittest.TestCase):
    def test_software_failure_box(self):
        # Incal Breakdown on KS1.3, the box's text with the border blinked off.
        self.assertEqual("guru", alertshot.box(png("guru_software_failure.png")))

    def test_ks3_software_failure_box(self):
        # KS 3.0 dead-end alert ("Software Failure.") captured black-box.
        self.assertEqual("guru", alertshot.box(png("ks3_software_failure.png")))

    def test_ks13_software_failure_over_cli(self):
        self.assertEqual("guru", alertshot.box(png("ks13_software_failure_over_cli.png")))

    def test_ks2_and_ks3_amber_recoverable_alerts(self):
        for name in ("ks3_recoverable_alert.png",
                     "ks3_recoverable_alert_blink_off.png",
                     "ks204_recoverable_alert.png"):
            with self.subTest(name=name):
                self.assertEqual("guru", alertshot.box(png(name)))

    def test_amber_top_band_without_execs_words_is_not_a_guru(self):
        w, h = 756, 140
        amber = bytes([255, 170, 34]) * 140
        row = bytes(3 * 115) + amber + bytes(3 * (w - 255))
        image = make_rgb(w, h, lambda y: row if 56 <= y < 70 else bytes(3 * w))
        self.assertEqual("", alertshot.box(image))

    def test_box_with_border(self):
        self.assertEqual("guru", alertshot.box(png("guru_blink_on.png")))

    def test_box_above_the_screen_it_pushed_down(self):
        # Colour Me AGA on KS1.3: a recoverable alert, the AmigaDOS window
        # still showing above and below it.
        self.assertEqual("guru", alertshot.box(png("guru_over_cli.png")))

    def test_box_above_the_screen_with_the_border_blinked_off(self):
        self.assertEqual("guru",
                         alertshot.box(png("guru_over_cli_blink_off.png")))

    def test_text_a_demo_shows_with_display_alert_is_not_a_guru(self):
        # Tankstellenbande!: its credits, taller than exec's box.
        self.assertEqual("", alertshot.box(png("display_alert_text.png")))

    def test_wide_guru_on_a_dark_grey_background(self):
        # Copy Party 252140: KS1.3's post-reset Guru, 752x576, grey #101010.
        for name in ("guru_wide_grey.png", "guru_wide_grey_blink_off.png"):
            with self.subTest(name=name):
                self.assertEqual("guru", alertshot.box(png(name)))

    def test_red_top_band_without_execs_words_is_not_a_guru(self):
        # Red credits in the same band must not be mistaken for exec.
        w, h = 752, 574
        red = bytes([240, 0, 0]) * 100
        row = bytes(3 * 200) + red + bytes(3 * (w - 300))
        image = make_rgb(w, h, lambda y: row if 56 <= y < 62 else bytes(3 * w))
        self.assertEqual("", alertshot.box(image))

    def test_real_display_alert_messages_are_not_exec_alerts(self):
        for prod in (40861, 8590, 221531, 378045):
            with self.subTest(prod=prod):
                self.assertEqual("", alertshot.box(png(f"display_alert_{prod}.png")))

    def test_demo_screen_is_not_an_alert(self):
        self.assertEqual("", alertshot.box(png("demo_screen.png")))

    def test_unreadable_png_is_not_an_alert(self):
        from scenemeta.amiga import png as pngmod
        self.assertEqual("", alertshot.box(b""))
        self.assertEqual("", alertshot.box(b"\x89PNG\r\n\x1a\nxx"))
        for bad in (b"\x89PNG\r\n\x1a\n", b"\x89PNG\r\n\x1a\n\0\0\0\x05IHDR"):
            with self.assertRaises(ValueError):
                list(pngmod.rows(bad))
        # max_rows limits decoded scanlines.
        full = black(16, 10)
        dec = pngmod.rows(full, max_rows=3)
        self.assertEqual(next(dec), 10)
        self.assertEqual(len(list(dec)), 3)
        # Corrupt zlib IDAT payload raises ValueError.
        ihdr = struct.pack(">I", 13) + b"IHDR" + struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0) + b"\0\0\0\0"
        bad_idat = struct.pack(">I", 4) + b"IDAT" + b"xxxx" + b"\0\0\0\0"
        with self.assertRaises(ValueError):
            list(pngmod.rows(b"\x89PNG\r\n\x1a\n" + ihdr + bad_idat))
        # Truncated decompressed buffer raises ValueError.
        short_z = zlib.compress(b"\x00" * 5)
        short_idat = struct.pack(">I", len(short_z)) + b"IDAT" + short_z + b"\0\0\0\0"
        with self.assertRaises(ValueError):
            list(pngmod.rows(b"\x89PNG\r\n\x1a\n" + ihdr + short_idat))

    def test_solid_red_intuition_title_bar_is_not_a_guru(self):
        # Colour Me AGA exits to a black Intuition screen with a solid red title bar.
        w, h = 320, 256
        red_row = bytes([200, 0, 0]) * w
        blk_row = bytes(3 * w)
        img = make_rgb(w, h, lambda y: red_row if 10 <= y < 30 else blk_row)
        self.assertEqual("", alertshot.box(img))

    def test_red_top_box_with_bottom_half_scroller_is_not_a_guru(self):
        # Parody Guru box in top quarter + animated scroller in bottom half.
        w, h = 320, 256
        blk_row = bytes(3 * w)
        red_text = bytes([0, 0, 0]) * 80 + bytes([200, 0, 0]) * 100 + bytes([0, 0, 0]) * 140
        img = make_rgb(w, h, lambda y: red_text if (20 <= y < 24 or 200 <= y < 205) else blk_row)
        self.assertEqual("", alertshot.box(img))

    def test_red_text_on_dark_night_sky_is_not_a_guru(self):
        # Xmas Lights: bright red text in top band over dark teal (r+g+b=20) sky.
        w, h = 320, 256
        sky_row = bytes([0, 10, 10]) * w
        red_text = bytes([0, 10, 10]) * 80 + bytes([200, 0, 0]) * 100 + bytes([0, 10, 10]) * 140
        img = make_rgb(w, h, lambda y: red_text if 20 <= y < 25 else sky_row)
        self.assertEqual("", alertshot.box(img))

    def test_parody_guru_box_without_exec_header_is_not_a_guru(self):
        # 329777 Efter Plugget: "Not enough memory." + "Guru Meditation #00010000.48454C50".
        self.assertEqual("", alertshot.box(png("parody_guru_329777.png")))
        # Wide "Guru Meditation #" on line 2 alone (blank line 1) is also rejected.
        x0, y0, x1, y1 = alertshot.GURU_WIDE_BOX
        w, h = 752, 140
        width = x1 - x0

        def draw_row(y):
            if not (y0 <= y < y1):
                return bytes(3 * w)
            mask = alertshot.GURU_WIDE_MASK[y - y0]
            mid = b"".join(
                bytes([240, 0, 0]) if (mask >> (width - 1 - i)) & 1 else b"\0\0\0"
                for i in range(width)
            )
            return bytes(3 * x0) + mid + bytes(3 * (w - x1))

        self.assertEqual("", alertshot.box(make_rgb(w, h, draw_row)))


class TaskHeldTest(unittest.TestCase):
    def test_requester_on_the_wb_palette(self):
        self.assertEqual("task-held", alertshot.box(png("task_held.png")))

    def test_requester_in_another_palette(self):
        self.assertEqual("task-held", alertshot.box(png("task_held_blue.png")))

    def test_the_alert_above_the_screen_it_pushed_down(self):
        # Journey to VIP on KS1.3: the same words as an alert, not a
        # requester, over the AmigaDOS window.
        self.assertEqual("task-held",
                         alertshot.box(png("task_held_alert_over_cli.png")))

    def test_requester_over_a_demo_screen(self):
        self.assertEqual("task-held", alertshot.box(png("task_held_demo_bg.png")))

    def test_a_screen_too_small_for_the_requester_is_not_it(self):
        x0, _, x1, y1 = alertshot.HELD_BOX
        for width, height in ((x0, 2 * y1), (x0 + 100, 2 * y1), (x1 - 1, 2 * y1),
                              (x1, 2 * y1 - 2)):
            self.assertEqual("", alertshot.box(black(width, height)),
                             (width, height))
        self.assertEqual("", alertshot.box(black(x1, 2 * y1)))

    def test_other_requester_is_not_it(self):
        self.assertEqual("", alertshot.box(png("asl_requester.png")))

    def test_ks2_and_ks3_software_failure_requesters(self):
        for name in ("ks30_software_failure_req.png",
                     "ks30_software_failure_req_wb.png"):
            with self.subTest(name=name):
                self.assertEqual("task-held", alertshot.box(png(name)))


class SystemRequestTest(unittest.TestCase):
    def test_ks2_and_ks3_system_requests(self):
        for name in ("ks30_system_request.png",
                     "ks30_system_request_wb.png",
                     "ks30_system_request_23778.png"):
            with self.subTest(name=name):
                self.assertEqual("system-request", alertshot.box(png(name)))

    def test_other_windows_are_not_system_requests(self):
        self.assertEqual("", alertshot.box(png("asl_requester.png")))
        w, h = 756, 140
        blue = bytes([102, 136, 187]) * w
        self.assertEqual("", alertshot.box(make_rgb(w, h, lambda y: blue)))


class InsertFloppyTest(unittest.TestCase):
    def test_ks2_and_ks3_insert_floppy_screens_are_recognized(self):
        for name in ("ks204_insert_floppy.png", "ks30_insert_floppy.png",
                     "ks30_insert_floppy_2.png", "ks31_insert_floppy.png"):
            with self.subTest(name=name):
                self.assertEqual("insert-floppy", alertshot.box(png(name)))

    def test_solid_purple_screen_without_copyright_text_is_not_insert_floppy(self):
        w, h = 756, 420
        purple = bytes(alertshot.KS_BOOT_BG) * w
        self.assertEqual("", alertshot.box(make_rgb(w, h, lambda y: purple)))

    def test_short_purple_screen_is_not_insert_floppy(self):
        w, h = 756, 200
        purple = bytes(alertshot.KS_BOOT_BG) * w
        self.assertEqual("", alertshot.box(make_rgb(w, h, lambda y: purple)))


def _floppy_sample(i, box="insert-floppy", **overrides):
    fields = dict(
        frame=(i + 1) * 250, pc=0xF84906, dmacon=0x3D0, bplcon0=0x8201,
        resets=0, df0="", shot=f"s{i}", alert=NO_ALERT, box=box,
        cop1lc=0xD28, bpl_active=True,
    )
    fields.update(overrides)
    return Sample(**fields)


class InsertFloppyVerdictTest(unittest.TestCase):
    def test_ks3_animated_insert_floppy_is_no_activity(self):
        boxes = [alertshot.box(png(name))
                 for name in ("ks30_insert_floppy.png", "ks30_insert_floppy_2.png")]
        self.assertEqual(boxes, ["insert-floppy", "insert-floppy"])
        samples = [
            _floppy_sample(i, box=boxes[i % 2], pc=0x64A if i % 5 == 0 else 0xF84906)
            for i in range(24)
        ]
        lg = RunLog(samples, [], 0, False, "", system_copper=0x1028)
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.alive, got.crash), ("no-activity", 0, None))

    def test_boot_flicker_then_insert_floppy_is_not_clean_exit(self):
        samples = [
            _floppy_sample(0, box="", pc=0x1000, cop1lc=0x1028, shot="boot"),
            _floppy_sample(1, box="", pc=0x1000, cop1lc=0x30000, shot="f1"),
            _floppy_sample(2, box="", pc=0x1000, cop1lc=0x1028, shot="f2"),
        ] + [_floppy_sample(i, cop1lc=0x1028) for i in range(3, 23)]
        lg = RunLog(samples, [], 0, False, "", system_copper=0x1028)
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.crash), ("no-activity", None))

    def test_insert_floppy_before_demo_starts_still_works(self):
        samples = [_floppy_sample(i) for i in range(3)] + [
            _floppy_sample(i, box="", pc=0x1000, dmacon=0x20F, shot="demo")
            for i in range(3, 13)
        ]
        lg = RunLog(samples, [], 0, False, "", system_copper=0x1028)
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.crash), ("works", None))

    def test_alert_followed_by_insert_floppy_stays_crash(self):
        samples = [_floppy_sample(i, box="", shot="boot") for i in range(2)] + [
            _floppy_sample(i, alert=0x80000003) for i in range(2, 12)
        ]
        lg = RunLog(samples, [], 0, False, "", system_copper=0x1028)
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.crash), ("crash", "alert:80000003"))


class CrashBoxVerdictTest(unittest.TestCase):
    def test_amber_recoverable_alert_blinking_is_crash(self):
        boxes = [alertshot.box(png(name)) for name in (
            "ks3_recoverable_alert.png", "ks3_recoverable_alert_blink_off.png")]
        self.assertEqual(boxes, ["guru", "guru"])
        samples = [
            _floppy_sample(0, box="", cop1lc=0x1028, shot="boot"),
            _floppy_sample(1, box="", cop1lc=0x1028, shot="screen"),
        ] + [
            _floppy_sample(i, box=boxes[i % 2], alert=0x0100000F,
                           cop1lc=0x1028, shot=f"alert{i % 2}")
            for i in range(2, 14)
        ]
        lg = RunLog(samples, [], 0, False, "", system_copper=0x1028)
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.crash), ("crash", "alert:0100000f"))

        for s in samples:
            s.alert = NO_ALERT
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.crash), ("crash", "guru"))

    def test_ks13_software_failure_over_cli_with_audio_dma_is_crash(self):
        box = alertshot.box(png("ks13_software_failure_over_cli.png"))
        self.assertEqual(box, "guru")
        samples = [
            _floppy_sample(i, box="", dmacon=0x02D0, cop1lc=0x2E40, shot="boot")
            for i in range(2)
        ] + [
            _floppy_sample(i, box=box, dmacon=0x03DF, alert=0x00000003,
                           cop1lc=0x2E40, shot=f"g{i % 2}")
            for i in range(2, 12)
        ]
        lg = RunLog(samples, [], 0, False, "", system_copper=0x2E40)
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.alive, got.crash),
                         ("crash", 0, "alert:00000003"))

    def test_system_request_with_audio_dma_is_crash(self):
        box = alertshot.box(png("ks30_system_request_23778.png"))
        self.assertEqual(box, "system-request")
        samples = [
            _floppy_sample(i, box="", dmacon=0x02D0, cop1lc=0x468, shot="boot")
            for i in range(2)
        ] + [
            _floppy_sample(i, box=box, dmacon=0x03FF, cop1lc=0x468, shot="req")
            for i in range(2, 12)
        ]
        lg = RunLog(samples, [], 0, False, "", system_copper=0x468)
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.alive, got.crash),
                         ("crash", 0, "system-request"))

    def test_system_request_after_playing_is_works_then_crash(self):
        samples = [
            _floppy_sample(i, box="", dmacon=0x020F, cop1lc=0x30000, shot=f"d{i}")
            for i in range(10)
        ] + [
            _floppy_sample(i, box="system-request", dmacon=0x03D0,
                           cop1lc=0x468, shot="req")
            for i in range(10, 14)
        ]
        lg = RunLog(samples, [], 0, False, "", system_copper=0x468)
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.crash),
                         ("works-then-crash", "system-request"))

    def test_system_request_resolved_by_continued_playback_works(self):
        samples = [
            _floppy_sample(i, box="system-request", cop1lc=0x468, shot="req")
            for i in range(2)
        ] + [
            _floppy_sample(i, box="", dmacon=0x020F, cop1lc=0x30000, shot=f"d{i}")
            for i in range(2, 12)
        ]
        lg = RunLog(samples, [], 0, False, "", system_copper=0x468)
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.crash), ("works", None))

    def test_ks3_software_failure_requester_with_audio_dma_is_crash(self):
        box = alertshot.box(png("ks30_software_failure_req_wb.png"))
        self.assertEqual(box, "task-held")
        samples = [
            _floppy_sample(i, box="", dmacon=0x02D0, cop1lc=0x1068, shot="boot")
            for i in range(2)
        ] + [
            _floppy_sample(i, box=box, dmacon=0x03FF, cop1lc=0x1068, shot="req")
            for i in range(2, 12)
        ]
        lg = RunLog(samples, [], 0, False, "", system_copper=0x1068)
        got = verdict.classify(lg, len(samples))
        self.assertEqual((got.verdict, got.alive, got.crash),
                         ("crash", 0, "task-held"))
