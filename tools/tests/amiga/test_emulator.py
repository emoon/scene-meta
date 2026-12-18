import json
import pathlib
import tempfile
import unittest
from unittest import mock

from scenemeta.amiga import emulator, machines, media, workbench
from scenemeta.core.errors import CannotPlay


class MissingRomTest(unittest.TestCase):
    def test_a_run_without_its_rom_never_starts_the_emulator(self):
        with tempfile.TemporaryDirectory() as empty, \
                mock.patch.object(emulator.config, "ROM_DIR",
                                  pathlib.Path(empty)), \
                mock.patch.object(emulator, "_invoke") as invoke:
            with self.assertRaisesRegex(CannotPlay, "kick13.rom") as e:
                emulator.run(machines.BY_NAME["a500"],
                             media.Variant("floppy", ["a.adf"]), 250)
        self.assertIn(empty, str(e.exception))
        invoke.assert_not_called()


class BareBootTest(unittest.TestCase):
    """What a bare boot of the machine says: ExecBase and COP1LC."""

    def boot(self, peek, status):
        out = "\n".join(json.dumps(r) for r in (
            {"cmd": "peek 4 4", "result": peek},
            {"cmd": "status", "result": status}))
        emulator._bare_cache.clear()
        self.addCleanup(emulator._bare_cache.clear)
        with mock.patch.object(emulator.machines, "uae_text", return_value=""), \
                mock.patch.object(emulator.machines, "rom_path",
                                  return_value="/rom"), \
                mock.patch.object(emulator, "_invoke",
                                  return_value=(out, "", 0, False)):
            return emulator._bare(machines.BY_NAME["a500"], "floppy")

    def test_the_execbase_and_the_copper_list_it_said(self):
        self.assertEqual(self.boot({"hex": "00c00276"}, {"cop1lc": "420"}),
                         (0xc00276, 0x420))

    def test_an_emulator_that_does_not_say_the_copper_list_is_refused(self):
        with self.assertRaisesRegex(CannotPlay, "cop1lc"):
            self.boot({"hex": "00c00276"}, {"frame": 300})

    def test_an_emulator_that_does_not_say_execbase_is_refused(self):
        with self.assertRaisesRegex(CannotPlay, "peek"):
            self.boot({}, {"cop1lc": "420"})


class UaeConfigTest(unittest.TestCase):
    def config(self, variant):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        text, _ = emulator._uae_config(machines.BY_NAME["a500"], variant,
                                       pathlib.Path(tmp.name))
        return text

    def test_floppies_are_write_protected(self):
        # Spinotic only loads from a write-protected disk.
        with tempfile.NamedTemporaryFile(suffix=".adf") as adf:
            adf.write(b"\0" * 901120)
            adf.flush()
            text = self.config(media.Variant("floppy", [adf.name]))
        self.assertIn("floppy_write_protect=true\n", text)
        # Unused floppy slots must be explicitly disabled (-1), else Amiberry
        # leaves DF1 enabled as DRV_35_DD (breaks Manta / external-drive checks).
        self.assertIn("floppy1type=-1\n", text)
        self.assertIn("floppy2type=-1\n", text)
        self.assertIn("floppy3type=-1\n", text)

    def test_random_seed_is_pinned(self):
        # Amiberry seeds its RNG (CPU start delay, floppy rotation phase)
        # from the wall clock: 5316 stalls or works depending on the second
        # it was started in. A fixed seed makes a run reproducible.
        with tempfile.NamedTemporaryFile(suffix=".adf") as adf:
            adf.write(b"\0" * 901120)
            adf.flush()
            v = media.Variant("floppy", [adf.name])
            self.assertIn(f"rndseed={emulator.DEFAULT_SEED}\n", self.config(v))
            with tempfile.TemporaryDirectory() as t:
                text, _ = emulator._uae_config(machines.BY_NAME["a500"], v,
                                               pathlib.Path(t), seed=7)
        self.assertIn("rndseed=7\n", text)
        self.assertNotIn("rndseed=1\n", text)

    def test_hard_drive_stays_writable(self):
        with tempfile.TemporaryDirectory() as root:
            text = self.config(media.Variant("hd", [], root=root,
                                             command='"demo"\n'))
        self.assertNotIn("floppy_write_protect", text)
        self.assertIn("filesystem2=rw,", text)


class HdConfigTest(unittest.TestCase):
    def startup(self, machine, boot_dir=None, assign=()):
        with tempfile.TemporaryDirectory() as t:
            tree, tmp = pathlib.Path(t) / "tree", pathlib.Path(t) / "run"
            tree.mkdir()
            tmp.mkdir()
            (tree / "demo").write_bytes(b"\0\0\3\xf3")
            v = media.Variant("hd", [], root=str(tree), command='"demo"\n')
            boot = pathlib.Path(t) / "no-boot" if boot_dir is None else boot_dir
            with mock.patch.object(emulator.config, "A1200_BOOT", boot):
                cfg, _ = emulator._uae_config(
                    machines.BY_NAME[machine], v, tmp, assign=assign)
            tool = tmp / "hd" / emulator.FPU_ON
            ss = (tmp / "sys" / "S" / "Startup-Sequence"
                  if (tmp / "sys").exists()
                  else tmp / "hd" / "s" / "startup-sequence")
            return (ss.read_text(),
                    tool.read_bytes() if tool.exists() else None,
                    cfg)

    def test_060_with_wb_boot_mounts_system_and_demo(self):
        with tempfile.TemporaryDirectory() as b:
            boot = pathlib.Path(b)
            (boot / "C").mkdir()
            (boot / "Libs").mkdir()
            text, tool, cfg = self.startup(
                "a1200_060", boot_dir=boot, assign=(("Foo", "Demo:sub"),))
        self.assertIsNone(tool)
        self.assertIn("filesystem2=ro,DH0:System:", cfg)
        self.assertIn("filesystem2=rw,DH1:Demo:", cfg)
        self.assertIn("C:SetPatch QUIET\n", text)
        self.assertIn("Stack 131072\n", text)
        self.assertIn('Echo ""\nCD Demo:\nAssign >NIL: Foo: "Demo:sub"\n"demo"\n', text)

    def test_other_machines_skip_the_fpu_tool_and_apply_assign(self):
        text, tool, _ = self.startup("a1200_030", assign=(("Data", "SYS:"),))
        self.assertEqual(
            (text, tool),
            (f'{workbench.SETUP}\nStack 131072\nAssign >NIL: Data: "SYS:"\n"demo"\n', None))

    def test_ks1_uses_the_requested_root_volume_name(self):
        text, _, cfg = self.startup("a500", assign=(("Archive:", "Demo:"),))
        self.assertIn("filesystem2=rw,DH0:Archive:", cfg)
        self.assertEqual(text, f'{workbench.SETUP}\n"demo"\n')

    def test_ks3_uses_assign_for_a_root_alias(self):
        text, _, cfg = self.startup("a1200", assign=(("Archive", "Demo:"),))
        self.assertIn("filesystem2=rw,DH0:Demo:", cfg)
        self.assertIn('Assign >NIL: Archive: "Demo:"\n', text)

    def test_060_without_wb_boot_switches_its_fpu_on_before_the_demo(self):
        # Fallback when a1200.boot is not present: FPU code Gurus 8000000B
        # without 68060.library unless r2-fpu-on clears PCR.DFP.
        text, tool, _ = self.startup("a1200_060")
        self.assertEqual(
            text, f'{workbench.SETUP}\nStack 131072\n{emulator.FPU_ON}\n"demo"\n')
        self.assertEqual(tool[:4], b"\0\0\3\xf3")
        self.assertEqual(len(tool) % 4, 0)

    def test_060_without_wb_boot_prepends_fpu_on_when_command_is_none(self):
        with tempfile.TemporaryDirectory() as t:
            tree, tmp = pathlib.Path(t) / "tree", pathlib.Path(t) / "run"
            (tree / "S").mkdir(parents=True)
            (tree / "S" / "Startup-Sequence").write_text("demo\n", encoding="latin-1")
            tmp.mkdir()
            v = media.Variant("hd", [], root=str(tree), command=None)
            boot = pathlib.Path(t) / "no-boot"
            with mock.patch.object(emulator.config, "A1200_BOOT", boot):
                emulator._uae_config(machines.BY_NAME["a1200_060"], v, tmp)
            self.assertTrue((tmp / "hd" / emulator.FPU_ON).is_file())
            ss = (tmp / "hd" / "S" / "Startup-Sequence").read_text(encoding="latin-1")
            self.assertEqual(ss, f"{emulator.FPU_ON}\ndemo\n")

    def test_hd_staging_mirrors_assigned_subdir_refs(self):
        with tempfile.TemporaryDirectory() as t:
            tree, tmp = pathlib.Path(t) / "tree", pathlib.Path(t) / "run"
            tree.mkdir()
            tmp.mkdir()
            (tree / "abuse").write_bytes(
                b"\x00\x00\x03\xf3" + b"\x00" * 16 + b"DH1:demo/mod.gabbahv5\x00")
            (tree / "mod.gabbahv5").write_bytes(b"MODDATA")
            v = media.Variant("hd", [], root=str(tree), command='"abuse"\n')
            boot = pathlib.Path(t) / "no-boot"
            with mock.patch.object(emulator.config, "A1200_BOOT", boot):
                emulator._uae_config(
                    machines.BY_NAME["a1200"], v, tmp, assign=(("DH1", "Demo:"),))
            self.assertEqual((tmp / "hd" / "demo" / "mod.gabbahv5").read_bytes(), b"MODDATA")


class ScriptTest(unittest.TestCase):
    def script(self, frames=1000, **kw):
        return emulator._script(frames, 250, "peek x 4", pathlib.Path("/s"),
                                [], emulator.Options(**kw))

    def test_no_nudge_by_default(self):
        self.assertFalse([c for c in self.script() if c.startswith("input")])

    def test_click_every(self):
        cmds = self.script(click_every=500)
        self.assertEqual([c for c in cmds if c.startswith("input")],
                         ["input mouse click 0"] * 2)

    def test_keys_cycle_every_period(self):
        # 257354's credits page only moves on Return; others want Space,
        # requester shortcuts, fire, RMB, F-keys, or Esc: one retry tries
        # each in turn.
        cmds = self.script(frames=4500, key_every=500)
        presses = [c for c in cmds if c.startswith("input")]
        self.assertEqual(presses, [
            "input key 68 down", "input key 68 up",
            "input key 64 down", "input key 64 up",
            "input key 102 down", "input key 52 down",
            "input key 52 up", "input key 102 up",
            "input key 103 down", "input key 24 down",
            "input key 24 up", "input key 103 up",
            "input joy 1 fire down", "input joy 1 fire up",
            "input mouse click 1",
            "input key 80 down", "input key 80 up",
            "input key 81 down", "input key 81 up",
            "input key 69 down", "input key 69 up"])

    def test_custom_nudge_keys(self):
        cmds = self.script(frames=1000, key_every=500, nudge_keys=("return",))
        presses = [c for c in cmds if c.startswith("input")]
        self.assertEqual(presses, [
            "input key 68 down", "input key 68 up",
            "input key 68 down", "input key 68 up"])

    def test_key_is_held_across_a_few_frames(self):
        cmds = self.script(frames=500, key_every=500)
        i = cmds.index("input key 68 down")
        self.assertEqual(cmds[i + 1], f"run frames={emulator.KEY_HOLD_FRAMES}")
        self.assertEqual(cmds[i + 2], "input key 68 up")

    def test_the_frames_a_key_is_held_come_off_the_next_interval(self):
        cmds = self.script(frames=750, key_every=500)
        self.assertEqual([c for c in cmds if c.startswith("run")], [
            "run frames=250", "run frames=250",
            f"run frames={emulator.KEY_HOLD_FRAMES}",
            f"run frames={250 - emulator.KEY_HOLD_FRAMES}"])

    def test_a_scheduled_insert_is_clicked_a_sample_later(self):
        cmds = emulator._script(1000, 250, "peek x 4", pathlib.Path("/s"),
                                ["/d/b.adf"], emulator.Options(schedule=(500,)))
        i = cmds.index("disk insert 0 /d/b.adf")
        self.assertEqual(cmds[i + 1], "run frames=250")
        self.assertEqual([c for c in cmds if c.startswith("input")],
                         ["input mouse click 0"])


class PressedTest(unittest.TestCase):
    def test_nudges_at_their_frames(self):
        self.assertEqual(
            emulator.pressed(1000, emulator.Options(click_every=500,
                                                    max_clicks=1)),
            [(500, "lmb", None)])
        self.assertEqual(
            emulator.pressed(4500, emulator.Options(key_every=500)),
            [(500, "return", None), (1000, "space", None),
             (1500, "lamiga_v", None), (2000, "ramiga_o", None),
             (2500, "p2fire", None), (3000, "rmb", None),
             (3500, "f1", None), (4000, "f2", None),
             (4500, "esc", None)])

    def test_a_pulse_s_click_names_its_disk_left_and_right_in_turn(self):
        got = emulator.pressed(4500, emulator.Options(schedule=(500, 1000)))
        self.assertEqual(got[:4], [(750, "lmb", 0), (1250, "rmb", 1),
                                   (2250, "lmb", 0), (2750, "rmb", 1)])

    def test_a_played_run_presses_nothing_of_itself(self):
        self.assertEqual(emulator.pressed(1000, emulator.Options()), [])


class PlayTest(unittest.TestCase):
    """A run that does fixed things at exact frames and nothing else."""

    def play(self, actions, frames=1000):
        return emulator._play(frames, 250, "peek x 4", pathlib.Path("/s"),
                              ["/d/1-b.adf"], emulator.Options(play=actions))

    def test_insert_and_click_at_their_frames(self):
        cmds = self.play([(300, "insert", (0, 0)), (550, "press", "lmb")])
        moves = [c for c in cmds if c.startswith(("run", "disk insert", "input"))]
        self.assertEqual(moves, [
            "run frames=250", "run frames=50", "disk insert 0 /d/1-b.adf",
            "run frames=200", "run frames=50", "input mouse click 0",
            "run frames=200", "run frames=250"])

    def test_an_insert_goes_into_the_drive_it_names(self):
        cmds = self.play([(300, "insert", (0, 1))])
        self.assertIn("disk insert 1 /d/1-b.adf", cmds)

    def test_each_key_by_its_name(self):
        def inputs(key):
            return [c for c in self.play([(100, "press", key)])
                    if c.startswith("input")]
        self.assertEqual(inputs("rmb"), ["input mouse click 1"])
        self.assertEqual(inputs("lmb2"), ["input mouse doubleclick 0"])
        self.assertEqual(inputs("lmb_hold"), ["input mouse 0 down", "input mouse 0 up"])
        self.assertEqual(inputs("rmb_hold"), ["input mouse 1 down", "input mouse 1 up"])
        for key, what in (("return", "key 68"), ("space", "key 64"),
                          ("p1fire", "joy 0 fire"), ("p2fire", "joy 1 fire")):
            self.assertEqual(inputs(key), [f"input {what} down",
                                           f"input {what} up"])
        self.assertEqual(inputs("lamiga_v"), [
            "input key 102 down", "input key 52 down",
            "input key 52 up", "input key 102 up"])
        self.assertEqual(inputs("ramiga_o"), [
            "input key 103 down", "input key 24 down",
            "input key 24 up", "input key 103 up"])
        for key, what in (("esc", "key 69"), ("f1", "key 80"), ("f2", "key 81"),
                          ("f3", "key 82"), ("f4", "key 83"), ("f5", "key 84"),
                          ("down", "key 77")):
            self.assertEqual(inputs(key), [f"input {what} down",
                                           f"input {what} up"])
        self.assertEqual(set(emulator.KEYS),
                         {"lmb", "lmb2", "rmb", "lmb_hold", "rmb_hold",
                          "return", "space", "p1fire",
                          "p2fire", "lamiga_v", "ramiga_o", "esc",
                          "f1", "f2", "f3", "f4", "f5", "down"}
                         | set("0123456789abcdefghijklmnopqrstuvwxyz")
                         | {"f6", "f7", "f8", "f9", "f10"})

    def test_positioned_mouse_click_moves_waits_then_clicks(self):
        cmds = self.play([(100, "click", ("lmb", (150, 390)))], frames=500)
        moves = [c for c in cmds if c.startswith(("run", "input"))]
        wait = emulator._move_frames(150, 390)
        self.assertEqual(moves, [
            "run frames=100",
            "input mouse move 150 390",
            f"run frames={wait}",
            "input mouse click 0",
            f"run frames={250 - 100 - wait}",
            "run frames=250"])

    def test_held_mouse_button_holds_for_mouse_hold_frames(self):
        hold = emulator.MOUSE_HOLD_FRAMES
        self.assertGreaterEqual(hold, 30)
        cmds = self.play([(100, "press", "lmb_hold")], frames=500)
        moves = [c for c in cmds if c.startswith(("run", "input"))]
        self.assertEqual(moves, [
            "run frames=100",
            "input mouse 0 down",
            f"run frames={hold}",
            "input mouse 0 up",
            f"run frames={250 - 100 - hold}",
            "run frames=250"])

    def test_positioned_held_mouse_button_moves_then_holds(self):
        cmds = self.play([(100, "click", ("lmb_hold", (150, 390)))], frames=500)
        moves = [c for c in cmds if c.startswith(("run", "input"))]
        wait = emulator._move_frames(150, 390)
        hold = emulator.MOUSE_HOLD_FRAMES
        self.assertEqual(moves, [
            "run frames=100",
            "input mouse move 150 390",
            f"run frames={wait}",
            "input mouse 0 down",
            f"run frames={hold}",
            "input mouse 0 up",
            f"run frames={250 - 100 - wait - hold}",
            "run frames=250"])

    def test_a_held_key_does_not_move_what_comes_after(self):
        cmds = self.play([(100, "press", "return"), (101, "press", "space"),
                          (300, "insert", (0, 0))], frames=500)
        moves = [c for c in cmds if c.startswith(("run", "disk insert", "input"))]
        self.assertEqual(moves, [
            "run frames=100", "input key 68 down", "run frames=3",
            "input key 68 up", "input key 64 down", "run frames=3",
            "input key 64 up", "run frames=144", "run frames=50",
            "disk insert 0 /d/1-b.adf", "run frames=200"])

    def test_every_sample_reports_the_drives(self):
        cmds = self.play([])
        self.assertEqual(cmds.count("status"), 4)
        self.assertEqual(cmds.count("disk status"), 4)


class ParseTest(unittest.TestCase):
    def test_last_alert_is_read_at_both_chip_and_slow_ram_execbases(self):
        for eb in (0x676, 0xC00276):
            with self.subTest(execbase=hex(eb)):
                alert_peek = f"peek {eb + emulator.LAST_ALERT:x} 4"
                records = [
                    {"cmd": "status", "result": {"frame": 750, "pc": "fe5830",
                                                 "dmacon": 0x3D0, "bplcon0": 0x200}},
                    {"cmd": "peek 4 4", "result": {"hex": f"{eb:08x}"}},
                    {"cmd": alert_peek, "result": {"hex": "0b03800c"}},
                ]
                out = "\n".join(json.dumps(r) for r in records)
                log = emulator._parse((out, "", 0, False), pathlib.Path("/none"),
                                      {}, eb, alert_peek)
                self.assertEqual(log.samples[0].alert, 0x0B03800C)

    def test_head_cylinders_of_a_sample(self):
        out = "\n".join([
            '{"cmd": "status", "result": {"frame": 250, "pc": "0", "dmacon": 0,'
            ' "bplcon0": 0, "cop1lc": "30000", "cop2lc": "40000", "bpl_active": 1}}',
            '{"cmd": "disk status", "result": {"units": [{"cyl": 12, "motor": 1},'
            ' {"cyl": 0, "motor": 0}]}}'])
        log = emulator._parse((out, "", 0, False), pathlib.Path("/none"), {},
                              0, "peek x 4", sys_copper=0x420)
        self.assertEqual(log.samples[0].cyls, [12, 0])
        self.assertEqual((log.samples[0].cop1lc, log.samples[0].cop2lc,
                          log.samples[0].bpl_active, log.system_copper),
                         (0x30000, 0x40000, True, 0x420))

    def test_the_last_display_status_and_the_box_of_each_picture(self):
        def status(frames, screen):
            return ('{"cmd": "display status", "result": {"modes": [{"res": 0,'
                    ' "lace": false, "os": false, "frames": %d, "rows": [],'
                    ' "cols": []}], "diw": [[21121, 1729, 180]],'
                    ' "screen": %s}}' % (frames, screen))
        out = "\n".join([status(250, '{"w": 752, "h": 574}'),
                         status(500, '{"w": 752, "h": 574,'
                                     ' "box": [76, 114, 716, 474]}')])
        log = emulator._parse((out, "", 0, False), pathlib.Path("/none"), {},
                              0, "peek x 4")
        self.assertEqual(log.display["modes"][0]["frames"], 500)
        self.assertEqual(log.display["diw"], [[0x5281, 0x06c1, 180]])
        self.assertEqual(log.boxes, [None, [76, 114, 716, 474]])

    def test_a_run_not_measured_has_no_display(self):
        log = emulator._parse(("", "", 0, False), pathlib.Path("/none"), {},
                              0, "peek x 4")
        self.assertEqual((log.display, log.boxes), (None, []))


class AutoswapTest(unittest.TestCase):
    def test_clicks_when_a_new_disk_is_not_picked_up(self):
        self.assertTrue(emulator._autoswap(emulator.Options()).startswith("disk autoswap click "))

    def test_triggers_and_unit(self):
        cmd = emulator._autoswap(emulator.Options(triggers="reread", unit=1))
        self.assertTrue(cmd.endswith(" unit=1 reread"))

    def test_detector_off(self):
        opts = emulator.Options(triggers="reread", detect=False)
        self.assertEqual(emulator._autoswap(opts), "disk autoswap off")


if __name__ == "__main__":
    unittest.main()


class SampleCommandsTest(unittest.TestCase):
    def cmds(self, **kw):
        return emulator._sample(3, "peek 4 4", pathlib.Path("/s"), False,
                                emulator.Options(**kw))

    def test_the_display_is_read_only_when_the_area_is_asked_for(self):
        self.assertNotIn("display status", self.cmds())
        self.assertEqual(self.cmds(area=True)[-1], "display status")


class AreaRunTest(unittest.TestCase):
    def cmds(self, **kw):
        ran = ("", "", 0, False)
        with tempfile.NamedTemporaryFile(suffix=".adf") as adf, \
                mock.patch.object(emulator.machines, "require_rom"), \
                mock.patch.object(emulator, "_bare",
                                  return_value=(0, 0x420)), \
                mock.patch.object(emulator, "_invoke", return_value=ran) as invoke:
            adf.write(b"\0" * 901120)
            adf.flush()
            emulator.run(machines.BY_NAME["a500"],
                         media.Variant("floppy", [adf.name]), 500,
                         emulator.Options(**kw))
        argv = invoke.call_args.args[0]
        return [argv[i + 1] for i, a in enumerate(argv) if a == "--dbg"
                and not argv[i + 1].startswith("screenshot ")]

    def test_the_measure_is_on_from_the_start(self):
        cmds = self.cmds(area=True)
        # Told the copper list of Kickstart's own screens.
        self.assertLess(cmds.index("display measure on os=420"),
                        cmds.index("run frames=250"))
        self.assertEqual(cmds.count("display status"), 2)

    def test_a_run_not_asked_is_the_run_it_was(self):
        measured = [c for c in self.cmds(area=True)
                    if not c.startswith("display ")]
        self.assertEqual(self.cmds(), measured)


class InvokeIsolationTest(unittest.TestCase):
    def test_invoke_isolates_xdg_runtime_dir_and_kills_pg_on_timeout(self):
        import os
        import stat
        import sys
        with tempfile.TemporaryDirectory() as t:
            tmp = pathlib.Path(t)
            out, _, rc, timed_out = emulator._invoke(
                [sys.executable, "-c",
                 "import os; print(os.environ['XDG_RUNTIME_DIR'])"],
                tmp, timeout=5)
            self.assertEqual(rc, 0)
            self.assertFalse(timed_out)
            run_dir = tmp / "run"
            self.assertEqual(out.strip(), str(run_dir))
            self.assertEqual(stat.S_IMODE(run_dir.stat().st_mode), 0o700)

            _, _, rc2, timed_out2 = emulator._invoke(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                tmp, timeout=0.1)
            self.assertEqual(rc2, -9)
            self.assertTrue(timed_out2)

    def test_play_includes_remainder_frames_and_orders_insert_before_click(self):
        opts = emulator.Options(play=(
            (550, "click", ("lmb", (10, 20))),
            (550, "insert", (1, 0)),
        ))
        cmds = emulator._play(600, 250, "peek x 4", pathlib.Path("/s"),
                              ["/d/0.adf", "/d/1.adf"], opts)
        ins_i = cmds.index("disk insert 0 /d/1.adf")
        mv_i = cmds.index("input mouse move 10 20")
        self.assertLess(ins_i, mv_i)


class KeepShotsTest(unittest.TestCase):
    def _run_with_keep(self, keep_dir):
        def fake_invoke(argv, tmp, timeout):
            shots_dir = tmp / "shots"
            (shots_dir / "0000.png").write_bytes(b"png0")
            (shots_dir / "0001.png").write_bytes(b"png1")
            return ("", "", 0, False)

        with tempfile.NamedTemporaryFile(suffix=".adf") as adf, \
                mock.patch.object(emulator.machines, "require_rom"), \
                mock.patch.object(emulator, "_bare", return_value=(0, 0x420)), \
                mock.patch.object(emulator, "_invoke", side_effect=fake_invoke):
            adf.write(b"\0" * 901120)
            adf.flush()
            emulator.run(machines.BY_NAME["a500"],
                         media.Variant("floppy", [adf.name]), 500,
                         emulator.Options(keep=keep_dir))

    def test_keep_copies_all_sample_pngs(self):
        with tempfile.TemporaryDirectory() as d:
            keep = pathlib.Path(d)
            self._run_with_keep(keep)
            self.assertEqual(sorted(p.name for p in keep.glob("*.png")),
                             ["0000.png", "0001.png"])
            self.assertEqual((keep / "0000.png").read_bytes(), b"png0")

    def test_keep_none_does_not_copy(self):
        import shutil
        with mock.patch.object(emulator.shutil, "copyfile",
                               wraps=shutil.copyfile) as copyfile:
            self._run_with_keep(None)
        png_copies = [c for c in copyfile.call_args_list
                      if str(c.args[0]).endswith(".png")]
        self.assertEqual(png_copies, [])
