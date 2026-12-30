"""Unit and integration tests for the split CLI."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import mediapipeline as mp
import split


class SplitHelperTests(unittest.TestCase):
    def test_part_seconds_from_seconds_and_minutes(self):
        self.assertEqual(split.part_seconds(30.0, None), 30.0)
        self.assertEqual(split.part_seconds(None, 1.5), 90.0)
        with self.assertRaises(ValueError):
            split.part_seconds(30.0, 1.0)
        with self.assertRaises(ValueError):
            split.part_seconds(None, None)

    def test_part_seconds_rejects_non_positive(self):
        for value in (0.0, -5.0, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                split.part_seconds(value, None)

    def test_part_count(self):
        self.assertEqual(split.part_count(10.0, 3.0), 4)
        self.assertEqual(split.part_count(9.9, 3.3), 3)
        self.assertEqual(split.part_count(2.0, 10.0), 1)
        with self.assertRaises(ValueError):
            split.part_count(0.0, 10.0)

    def test_part_filename_pattern(self):
        self.assertEqual(
            split.part_filename("C:/videos/my.clip.mp4", 2, 5),
            "my.clip_part_2_of_5.mp4",
        )

    def test_output_for_preserves_relative_folder(self):
        root = Path("C:/src").resolve()
        video = "C:/src/sub/clip.mp4"
        output = split.output_for(video, 1, 3, "outputs", [root])
        self.assertEqual(
            Path(output).parts[-3:], ("outputs", "sub", "clip_part_1_of_3.mp4")
        )
        plain = split.output_for(video, 1, 3, "outputs", [])
        self.assertEqual(Path(plain).parts[-2:], ("outputs", "clip_part_1_of_3.mp4"))

    def test_build_tasks_and_args(self):
        original = mp.probe
        mp.probe = lambda path, timeout=0: mp.MediaInfo(width=64, height=64, duration=7.0)
        try:
            tasks = split.build_tasks(["clip.mp4"], 3.0, "outputs", [], 0)
        finally:
            mp.probe = original

        self.assertEqual(len(tasks), 3)
        self.assertEqual(
            [task.output.name for task in tasks],
            ["clip_part_1_of_3.mp4", "clip_part_2_of_3.mp4", "clip_part_3_of_3.mp4"],
        )
        self.assertEqual([task.start for task in tasks], [0.0, 3.0, 6.0])
        self.assertEqual([task.duration for task in tasks], [3.0, 3.0, 1.0])

        args = split.build_args(tasks[1], False, "20", "fast", True, 2)
        self.assertEqual(args[:7], [
            "-hide_banner", "-v", "error", "-ss", "3", "-i", "clip.mp4",
        ])
        self.assertIn("-t", args)
        self.assertIn("3", args)
        self.assertIn("-c:v", args)
        self.assertIn("libx264", args)
        self.assertIn("-threads", args)
        self.assertIn("-movflags", args)
        self.assertIn("-y", args)

        copy_args = split.build_args(tasks[2], True, "20", "fast", False, 0)
        self.assertIn("copy", copy_args)
        self.assertIn("-n", copy_args)
        self.assertNotIn("-threads", copy_args)


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "ffmpeg/ffprobe are required for integration tests",
)
class SplitIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.video = self.root / "sample.mp4"
        mp.run(
            "ffmpeg", "-hide_banner", "-v", "error",
            "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10",
            "-t", "3.2", "-pix_fmt", "yuv420p", "-y", str(self.video),
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_split_by_seconds(self):
        output_dir = self.root / "parts"
        self.assertEqual(
            split.main([str(self.video), "--seconds", "1", "--output-dir", str(output_dir)]),
            0,
        )
        names = sorted(path.name for path in output_dir.iterdir())
        self.assertEqual(names, [
            "sample_part_1_of_4.mp4",
            "sample_part_2_of_4.mp4",
            "sample_part_3_of_4.mp4",
            "sample_part_4_of_4.mp4",
        ])
        for name in names[:3]:
            self.assertAlmostEqual(
                mp.probe(str(output_dir / name)).duration, 1.0, delta=0.25
            )
        self.assertAlmostEqual(
            mp.probe(str(output_dir / names[3])).duration, 0.2, delta=0.25
        )

    def test_split_by_minutes_and_copy_mode(self):
        output_dir = self.root / "minutes"
        self.assertEqual(
            split.main([str(self.video), "-m", "1", "--output-dir", str(output_dir)]),
            0,
        )
        self.assertEqual(
            [p.name for p in output_dir.iterdir()], ["sample_part_1_of_1.mp4"]
        )

        copy_dir = self.root / "copy"
        self.assertEqual(
            split.main([str(self.video), "-s", "1", "--copy", "--output-dir", str(copy_dir)]),
            0,
        )
        self.assertEqual(len(list(copy_dir.glob("*.mp4"))), 4)


if __name__ == "__main__":
    unittest.main()
