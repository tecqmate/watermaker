"""Unit tests for the concat/convert/trimcrop/watermark CLI helpers."""

from __future__ import annotations

import argparse
import tempfile
import unittest
from pathlib import Path

import brand
import concat
import convert
import mediapipeline as mp
import trimcrop
import watermark


class ConcatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "a.mp4").write_bytes(b"x")
        (self.root / "b.mp4").write_bytes(b"x")
        (self.root / "out").mkdir()
        (self.root / "out" / "old.mp4").write_bytes(b"x")

    def tearDown(self):
        self.temp.cleanup()

    def test_file_group_and_folder_group(self):
        groups = concat.build_groups(
            [str(self.root / "a.mp4"), str(self.root / "b.mp4"), str(self.root)],
            False,
            [self.root / "out"],
        )
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0][0], "a")
        self.assertEqual(len(groups[0][1]), 2)
        self.assertEqual(groups[1][0], self.root.name)
        self.assertEqual(len(groups[1][1]), 2)
        self.assertNotIn(str(self.root / "out" / "old.mp4"), groups[1][1])

    def test_no_videos_raises(self):
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaises(ValueError):
            concat.build_groups([str(empty)], False, [])

    def test_force_and_skip_checks(self):
        videos = [str(self.root / "a.mp4"), str(self.root / "b.mp4")]
        self.assertTrue(concat.choose_reencode(videos, True, True, True, 0))
        self.assertFalse(concat.choose_reencode(videos, False, True, False, 0))

    def test_auto_reencode_on_mismatch(self):
        videos = [str(self.root / "a.mp4"), str(self.root / "b.mp4")]
        original = mp.probe

        def fake_probe(path, timeout=0):
            return (
                mp.MediaInfo(width=100, height=100, pix_fmt="yuv420p")
                if path.endswith("a.mp4")
                else mp.MediaInfo(width=100, height=100, pix_fmt="yuv444p")
            )

        mp.probe = fake_probe
        try:
            self.assertTrue(concat.choose_reencode(videos, False, True, True, 0))
            self.assertFalse(concat.choose_reencode(videos, False, False, True, 0))
        finally:
            mp.probe = original


class ConvertTests(unittest.TestCase):
    def test_codec_profiles(self):
        encoder, options = convert.resolve_encoder("h264", False, "18", "fast")
        self.assertEqual(encoder, "libx264")
        self.assertIn("-crf", options)
        encoder, _ = convert.resolve_encoder("weirdcodec", False, "18", "fast")
        self.assertEqual(encoder, "weirdcodec")

    def test_output_for(self):
        roots = [Path("C:/src").resolve()]
        video = "C:/src/sub/clip.mp4"
        output = convert.output_for(video, "outputs", "-h264", ".mkv", roots)
        self.assertEqual(Path(output).parts[-3:], ("outputs", "sub", "clip-h264.mkv"))

    def test_container_audio(self):
        info = mp.MediaInfo(has_audio=True, audio_codec="pcm_s16le")
        self.assertEqual(convert.container_audio("copy", info, ".mp4", "h264"), "aac")
        self.assertEqual(convert.container_audio("copy", info, ".mkv", "h264"), "copy")
        opus = mp.MediaInfo(has_audio=True, audio_codec="mp3")
        self.assertEqual(convert.container_audio("copy", opus, ".webm", "vp9"), "libopus")


class TrimCropTests(unittest.TestCase):
    def test_center_crop(self):
        self.assertEqual(
            trimcrop.crop_expression(1920, 1080, "1280:720", ""),
            "crop=1280:720:(iw-ow)/2:(ih-oh)/2",
        )

    def test_explicit_position(self):
        self.assertEqual(
            trimcrop.crop_expression(1920, 1080, "1280:720:10:20", ""),
            "crop=1280:720:10:20",
        )

    def test_aspect_crop(self):
        expression = trimcrop.crop_expression(1920, 1080, "", "16:9")
        self.assertEqual(expression, "crop=1920:1080:(iw-ow)/2:(ih-oh)/2")
        expression = trimcrop.crop_expression(1920, 1080, "", "1:1")
        self.assertEqual(expression, "crop=1080:1080:(iw-ow)/2:(ih-oh)/2")

    def test_invalid_crop(self):
        with self.assertRaises(ValueError):
            trimcrop.crop_expression(100, 100, "200:200", "")
        with self.assertRaises(ValueError):
            trimcrop.crop_expression(100, 100, "", "bad")
        with self.assertRaises(ValueError):
            trimcrop.crop_expression(100, 100, "50:50", "1:1")


class BrandTests(unittest.TestCase):
    def test_all_configs_resolve(self):
        for name in brand.BRAND_NAMES:
            config = brand.get_config(name)
            self.assertTrue(config.steps)
            for step in config.steps:
                self.assertIsInstance(step, mp.Step)

    def test_unknown_brand(self):
        with self.assertRaises(ValueError):
            brand.get_config("missing")

    def test_build_job(self):
        args = argparse.Namespace(
            input="originals", output_dir="outputs", no_overwrite=False,
            skip_existing=True, dry_run=True, workers=2, threads=3, timeout=1.0,
            crf="20", preset="fast", recursive=False,
        )
        config = brand.get_config("mobile")
        job = watermark.build_job(args, config)
        self.assertEqual(job.output_dir, "outputs")
        self.assertEqual(job.workers, 2)
        self.assertEqual(job.threads_per_job, 3)
        self.assertTrue(job.skip_existing)
        self.assertTrue(job.dry_run)
        self.assertEqual(len(job.steps), len(config.steps))


if __name__ == "__main__":
    unittest.main()
