"""Tests for the tkinter GUI's command builder and window construction."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from tkinter import TclError, Tk

import gui
import settings


def options(**overrides: object) -> dict[str, object]:
    """Minimal option set matching the GUI's defaults."""
    opts: dict[str, object] = {
        "output_dir": "outputs",
        "workers": "1",
        "threads": "0",
        "timeout": "0",
        "recursive": False,
        "skip_existing": False,
        "no_overwrite": False,
        "dry_run": False,
        "quiet": False,
        "verbose": False,
    }
    opts.update(overrides)
    return opts


class HelperTests(unittest.TestCase):
    def test_add_value_skips_empty_and_quotes_dashes(self):
        args: list[str] = []
        gui.add_value(args, "--suffix", "-cut")
        gui.add_value(args, "--preset", "  ")
        gui.add_value(args, "--crf", None)
        gui.add_value(args, "--audio", "aac")
        self.assertEqual(args, ["--suffix=-cut", "--audio", "aac"])

    def test_add_flag(self):
        args: list[str] = []
        gui.add_flag(args, True, "--dry-run")
        gui.add_flag(args, False, "--verbose")
        self.assertEqual(args, ["--dry-run"])


class BuildCommandTests(unittest.TestCase):
    def test_rejects_unknown_operation_and_empty_inputs(self):
        with self.assertRaises(ValueError):
            gui.build_commands("Missing", ["a.mp4"], options())
        with self.assertRaises(ValueError):
            gui.build_commands("Watermark", [], options())

    def test_watermark_maps_files_to_parent_folders(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "a.mp4"
            source.write_bytes(b"")
            commands = gui.build_commands(
                "Watermark",
                [str(source)],
                options(brand="mobile", crf="20", preset="fast",
                        recursive=True, dry_run=True, skip_existing=True),
            )
        self.assertEqual(len(commands), 1)
        command = commands[0]
        self.assertEqual(
            command[:2], [sys.executable, str(gui.SCRIPT_DIR / "watermark.py")]
        )
        self.assertEqual(command[command.index("--brand") + 1], "mobile")
        self.assertEqual(command[command.index("--input") + 1], str(Path(directory)))
        self.assertEqual(command[command.index("--crf") + 1], "20")
        self.assertEqual(command[command.index("--preset") + 1], "fast")
        self.assertIn("--recursive", command)
        self.assertIn("--dry-run", command)
        self.assertIn("--skip-existing", command)

    def test_concat_uses_paths_and_ignores_unsupported_workers(self):
        command = gui.build_commands(
            "Concat",
            ["a.mp4", "b.mp4"],
            options(output="joined/final.mp4", output_dir="joined", crf="21",
                    preset="medium", workers="4", recursive=True,
                    reencode=True, no_auto_reencode=True, skip_checks=True),
        )[0]
        self.assertEqual(command[2:4], ["a.mp4", "b.mp4"])
        self.assertEqual(command[command.index("--output") + 1], "joined/final.mp4")
        self.assertEqual(command[command.index("--output-dir") + 1], "joined")
        for flag in ("--recursive", "--reencode", "--no-auto-reencode",
                     "--skip-checks"):
            self.assertIn(flag, command)
        self.assertNotIn("--workers", command)

    def test_convert_normalizes_extension_and_flags(self):
        with self.assertRaises(ValueError):
            gui.build_commands("Convert", ["a.mp4"], options())

        command = gui.build_commands(
            "Convert",
            ["a.mp4", "folder"],
            options(format="hevc", ext="mkv", audio="aac", crf="19",
                    hardware=True, two_pass=True, verbose=True),
        )[0]
        self.assertEqual(command[command.index("--format") + 1], "hevc")
        self.assertEqual(command[command.index("--ext") + 1], ".mkv")
        self.assertEqual(command[command.index("--audio") + 1], "aac")
        for flag in ("--hardware", "--two-pass", "--verbose"):
            self.assertIn(flag, command)

    def test_trim_crop_validates_and_selects_mode(self):
        with self.assertRaises(ValueError):
            gui.build_commands(
                "Trim / Crop", ["a.mp4"],
                options(start="5", end="12", duration="3"),
            )
        with self.assertRaises(ValueError):
            gui.build_commands(
                "Trim / Crop", ["a.mp4"], options(crop="1080:1920", aspect="9:16")
            )
        with self.assertRaises(ValueError):
            gui.build_commands("Trim / Crop", ["a.mp4"], options())

        command = gui.build_commands(
            "Trim / Crop",
            ["a.mp4"],
            options(start="5", end="12", suffix="-cut", force_mode="copy",
                    no_overwrite=True),
        )[0]
        self.assertEqual(command[command.index("--start") + 1], "5")
        self.assertEqual(command[command.index("--end") + 1], "12")
        self.assertIn("--suffix=-cut", command)
        self.assertIn("--copy", command)
        self.assertIn("--no-overwrite", command)
        self.assertNotIn("--accurate", command)

    def test_split_seconds_and_minutes(self):
        with self.assertRaises(ValueError):
            gui.build_commands("Split", ["a.mp4"], options(length="0"))
        with self.assertRaises(ValueError):
            gui.build_commands("Split", ["a.mp4"], options(unit="hours", length="1"))
        with self.assertRaises(ValueError):
            gui.build_commands("Split", ["a.mp4"], options(length="abc"))

        command = gui.build_commands(
            "Split", ["a.mp4"],
            options(unit="seconds", length="30", copy=True, crf="20",
                    recursive=True, workers="2"),
        )[0]
        self.assertEqual(command[:2], [sys.executable, str(gui.SCRIPT_DIR / "split.py")])
        self.assertEqual(command[2], "a.mp4")
        self.assertEqual(command[command.index("--seconds") + 1], "30")
        self.assertNotIn("--minutes", command)
        self.assertIn("--copy", command)
        self.assertEqual(command[command.index("--crf") + 1], "20")
        self.assertIn("--recursive", command)
        self.assertEqual(command[command.index("--workers") + 1], "2")

        command = gui.build_commands(
            "Split", ["a.mp4"], options(unit="minutes", length="1.5"),
        )[0]
        self.assertEqual(command[command.index("--minutes") + 1], "1.5")
        self.assertNotIn("--copy", command)


class AppTests(unittest.TestCase):
    def test_window_and_operation_frames_build(self):
        try:
            root = Tk()
        except TclError as exc:  # pragma: no cover - headless environments
            self.skipTest(f"no display available: {exc}")
        try:
            root.withdraw()
            app = gui.App(root)
            for operation in gui.OPERATIONS:
                app.op_var.set(operation)
                app._show_operation()
                self.assertIsInstance(app._options(), dict)
        finally:
            root.destroy()

    def test_app_loads_saved_settings(self):
        try:
            root = Tk()
        except TclError as exc:  # pragma: no cover - headless environments
            self.skipTest(f"no display available: {exc}")
        saved = settings.default_settings()
        saved["operation"] = "Convert"
        saved["common"]["output_dir"] = "saved-output"
        saved["specific"]["Convert"]["format"] = "hevc"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            settings.save_settings(saved, path)
            original_path = settings.SETTINGS_PATH
            settings.SETTINGS_PATH = path
            try:
                root.withdraw()
                app = gui.App(root)
                self.assertEqual(app.op_var.get(), "Convert")
                self.assertEqual(app.common["output_dir"].get(), "saved-output")
                self.assertEqual(app.specific["Convert"]["format"].get(), "hevc")
                self.assertEqual(app._settings()["operation"], "Convert")
            finally:
                settings.SETTINGS_PATH = original_path
                root.destroy()


if __name__ == "__main__":
    unittest.main()
