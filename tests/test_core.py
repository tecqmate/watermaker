"""Unit tests for the core mediapipeline API (no ffmpeg needed for most)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import mediapipeline as mp


class MediaTypeTests(unittest.TestCase):
    def test_extension_classification(self):
        self.assertEqual(mp.media_type("a.PNG"), mp.MediaType.IMAGE)
        self.assertEqual(mp.media_type("a.mp4"), mp.MediaType.VIDEO)
        self.assertEqual(mp.media_type("a.txt"), 0)


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "a.mp4").write_bytes(b"x")
        (self.root / "b.png").write_bytes(b"x")
        (self.root / "out").mkdir()
        (self.root / "out" / "old.mp4").write_bytes(b"x")
        (self.root / "sub").mkdir()
        (self.root / "sub" / "c.mp4").write_bytes(b"x")

    def tearDown(self):
        self.temp.cleanup()

    def test_files_only(self):
        found = mp.discover_inputs([str(self.root / "a.mp4")], [])
        self.assertEqual(found, [str((self.root / "a.mp4").resolve())])

    def test_folder_non_recursive(self):
        found = mp.discover_inputs([], [str(self.root)])
        self.assertEqual(found, [
            str((self.root / "a.mp4").resolve()),
            str((self.root / "b.png").resolve()),
        ])

    def test_folder_recursive_with_exclude(self):
        found = mp.discover_inputs(
            [], [str(self.root)], True, [str(self.root / "out")]
        )
        self.assertIn(str((self.root / "sub" / "c.mp4").resolve()), found)
        self.assertNotIn(str((self.root / "out" / "old.mp4").resolve()), found)

    def test_mixed_keeps_explicit_files(self):
        found = mp.discover_mixed(
            [str(self.root / "out" / "old.mp4"), str(self.root)],
            False,
            [str(self.root / "out")],
        )
        self.assertIn(str((self.root / "out" / "old.mp4").resolve()), found)
        self.assertNotIn(str((self.root / "out").resolve()), found)

    def test_missing_input_raises(self):
        with self.assertRaises(FileNotFoundError):
            mp.discover_inputs([str(self.root / "missing.mp4")], [])


class HelperTests(unittest.TestCase):
    def test_worker_count(self):
        self.assertEqual(mp.worker_count(3), 3)
        self.assertGreaterEqual(mp.worker_count(0), 1)

    def test_thread_args(self):
        self.assertEqual(mp.thread_args(0), [])
        self.assertEqual(mp.thread_args(4), ["-threads", "4"])

    def test_faststart_args(self):
        self.assertEqual(mp.faststart_args("a.mp4"), ["-movflags", "+faststart"])
        self.assertEqual(mp.faststart_args("a.mkv"), [])

    def test_rand_int_is_inclusive(self):
        for _ in range(100):
            self.assertIn(mp.rand_int(2, 2), (2,))
        values = {mp.rand_int(0, 1) for _ in range(100)}
        self.assertEqual(values, {0, 1})
        with self.assertRaises(ValueError):
            mp.rand_int(2, 1)

    def test_escape_filter(self):
        self.assertEqual(mp.escape_filter("C:\\dir\\a'txt"), "C\\:/dir/a\\'txt")


class AtomicWriteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "out.txt"

    def tearDown(self):
        self.temp.cleanup()

    def test_success_replaces(self):
        mp.atomic_write(self.path, lambda temp: Path(temp).write_text("first"))
        mp.atomic_write(self.path, lambda temp: Path(temp).write_text("second"))
        self.assertEqual(self.path.read_text(), "second")

    def test_failure_keeps_old_file(self):
        mp.atomic_write(self.path, lambda temp: Path(temp).write_text("good"))

        def failing(temp):
            Path(temp).write_text("partial")
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            mp.atomic_write(self.path, failing)
        self.assertEqual(self.path.read_text(), "good")
        self.assertEqual(list(self.path.parent.glob("*.tmp*")), [])

    def test_no_overwrite(self):
        mp.atomic_write(self.path, lambda temp: Path(temp).write_text("one"))
        with self.assertRaises(FileExistsError):
            mp.atomic_write(self.path, lambda temp: Path(temp).write_text("two"), False)
        self.assertEqual(self.path.read_text(), "one")


class ImageHeaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_png_and_bmp(self):
        from PIL import Image

        Image.new("RGB", (37, 53)).save(self.root / "a.png")
        Image.new("RGB", (41, 59)).save(self.root / "b.bmp")
        self.assertEqual(mp.image_size_from_header(str(self.root / "a.png")), (37, 53))
        self.assertEqual(mp.image_size_from_header(str(self.root / "b.bmp")), (41, 59))

    def test_jpeg(self):
        from PIL import Image

        Image.new("RGB", (61, 43)).save(self.root / "a.jpg")
        self.assertEqual(mp.image_size_from_header(str(self.root / "a.jpg")), (61, 43))


class CompatibilityTests(unittest.TestCase):
    def test_identical_streams(self):
        info = mp.MediaInfo(
            width=1920, height=1080, video_codec="h264", pix_fmt="yuv420p",
            fps="24/1", has_audio=True, audio_codec="aac",
        )
        self.assertEqual(mp.compatibility_issues([info, info]), [])

    def test_mixed_streams(self):
        first = mp.MediaInfo(width=1920, height=1080, video_codec="h264",
                             pix_fmt="yuv420p", fps="24/1")
        second = mp.MediaInfo(width=1280, height=720, video_codec="hevc",
                              pix_fmt="yuv444p", fps="30/1", has_audio=True,
                              audio_codec="aac")
        issues = mp.compatibility_issues([first, second])
        self.assertTrue(any("dimensions" in issue for issue in issues))
        self.assertTrue(any("video codecs" in issue for issue in issues))
        self.assertTrue(any("pixel formats" in issue for issue in issues))
        self.assertTrue(any("frame rates" in issue for issue in issues))
        self.assertTrue(any("no audio" in issue for issue in issues))


class TextPrerenderTests(unittest.TestCase):
    def test_size_expression(self):
        self.assertEqual(mp._expr_size("w*0.05", 1000, 500), 50)
        self.assertEqual(mp._expr_size("48", 1000, 500), 48)
        with self.assertRaises(ValueError):
            mp._expr_size("__import__('os')", 1000, 500)

    def test_rgba(self):
        self.assertEqual(mp._parse_rgba("black@0.5", "white"), (0, 0, 0, 128))
        self.assertEqual(mp._parse_rgba("#ffffff", "black"), (255, 255, 255, 255))

    def test_prerender_translates_expressions(self):
        with tempfile.TemporaryDirectory() as directory:
            font = Path(directory) / "font.ttf"
            font.write_bytes(Path("Arimo-Bold.ttf").read_bytes())
            path, x, y = mp.prerender_text(
                "Hello", "w-(text_w+50)", "h*0.9", "white", str(font),
                "w*0.05", 0, "black@0.5", 2, 1000, 500,
            )
        self.assertTrue(Path(path).exists())
        self.assertEqual(x, "W-(w+50)")
        self.assertEqual(y, "H*0.9")


class OutputNameTests(unittest.TestCase):
    def test_default_and_pattern(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "clip.mp4"
            source.write_bytes(b"x")
            self.assertEqual(mp.Job().output_filename(str(source)), "clip.mp4")
            job = mp.Job().set_output_prefix("brand")
            self.assertEqual(job.output_filename(str(source)), "brandclip.mp4")
            job = mp.Job().set_output_pattern("{prefix}-{folder}-{counter}{ext}")
            job.set_output_prefix("p")
            first = job.output_filename(str(source))
            second = job.output_filename(str(source))
            self.assertEqual(first, "p-" + Path(directory).name + "-001.mp4")
            self.assertEqual(second, "p-" + Path(directory).name + "-002.mp4")
            with self.assertRaises(ValueError):
                mp.Job().set_output_pattern("../bad{ext}").output_filename(str(source))


class JobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        from PIL import Image

        Image.new("RGB", (64, 48), "blue").save(self.root / "pic.png")
        self.source = str(self.root / "pic.png")

    def tearDown(self):
        self.temp.cleanup()

    def test_dry_run_creates_no_output(self):
        output_dir = self.root / "out"
        _, error = (
            mp.Job()
            .add_file(self.source)
            .set_output_dir(str(output_dir))
            .set_dry_run(True)
            .use(mp.Mobile(background="0xffffff"))
            .run()
        )
        self.assertIsNone(error)
        self.assertFalse(output_dir.exists())

    def test_skip_existing_does_not_need_ffmpeg(self):
        output_dir = self.root / "out"
        output_dir.mkdir()
        target = output_dir / "pic.png"
        target.write_bytes(b"original")
        _, error = (
            mp.Job()
            .add_file(self.source)
            .set_output_dir(str(output_dir))
            .set_skip_existing(True)
            .use(mp.Mobile())
            .run()
        )
        self.assertIsNone(error)
        self.assertEqual(target.read_bytes(), b"original")

    def test_step_validation_failure_is_reported(self):
        results, error = (
            mp.Job()
            .add_file(self.source)
            .use(mp.Text(value="x", font_file="missing.ttf"))
            .run()
        )
        self.assertEqual(results, [])
        self.assertIsNotNone(error)
        self.assertIsInstance(error, ExceptionGroup)

    def test_negative_settings_rejected(self):
        with self.assertRaises(ValueError):
            mp.Job().set_workers(-1)
        with self.assertRaises(ValueError):
            mp.Job().set_threads(-1)
        with self.assertRaises(ValueError):
            mp.Job().set_timeout(-1)


@unittest.skipUnless(
    __import__("shutil").which("ffmpeg") and __import__("shutil").which("ffprobe"),
    "ffmpeg/ffprobe not installed",
)
class ProbeTests(unittest.TestCase):
    def test_probe_video(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "clip.mp4")
            mp.run(
                "ffmpeg", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10",
                "-t", "0.3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", path,
            )
            info = mp.probe(path)
            self.assertEqual((info.width, info.height), (160, 120))
            self.assertGreater(info.duration, 0)
            self.assertEqual(info.video_codec, "h264")
            self.assertFalse(info.has_audio)


if __name__ == "__main__":
    unittest.main()
