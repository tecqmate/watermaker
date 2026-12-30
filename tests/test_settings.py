"""Tests for the JSON settings file shared with external GUIs."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import settings


class SettingsTests(unittest.TestCase):
    def test_template_loads(self):
        data = settings.default_settings()
        self.assertEqual(data["operation"], "Watermark")
        self.assertIn("common", data)
        self.assertIn("specific", data)

    def test_load_merges_user_values_over_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps({
                "operation": "Convert",
                "common": {"output_dir": "custom", "unknown": 1},
                "specific": {
                    "Convert": {"format": "hevc"},
                    "Bogus": {"x": 1},
                },
            }), encoding="utf-8")
            data = settings.load_settings(path)
        self.assertEqual(data["operation"], "Convert")
        self.assertEqual(data["common"]["output_dir"], "custom")
        self.assertEqual(data["common"]["workers"], "1")
        self.assertNotIn("unknown", data["common"])
        self.assertEqual(data["specific"]["Convert"]["format"], "hevc")
        self.assertEqual(data["specific"]["Convert"]["crf"], "18")
        self.assertEqual(data["specific"]["Split"]["unit"], "seconds")
        self.assertNotIn("Bogus", data["specific"])

    def test_save_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            settings.save_settings(
                {"operation": "Watermark", "common": {}, "specific": {}}, path
            )
            self.assertEqual(settings.load_settings(path)["operation"], "Watermark")

    def test_corrupt_file_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text("{bad", encoding="utf-8")
            data = settings.load_settings(path)
        self.assertEqual(data, settings.default_settings())


if __name__ == "__main__":
    unittest.main()
