"""Tests for JSON-backed brand profiles (no ffmpeg needed)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import brand
import mediapipeline as mp


class ProfileFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.original_dir = brand.PROFILES_DIR
        brand.PROFILES_DIR = self.root

    def tearDown(self):
        brand.PROFILES_DIR = self.original_dir
        self.temp.cleanup()

    def write(self, name: str, data: object) -> None:
        (self.root / f"{name}.json").write_text(
            json.dumps(data), encoding="utf-8"
        )

    def test_new_file_is_discovered_without_code_change(self):
        self.assertEqual(brand.profile_names(), ())
        self.write("newprofile", {
            "name": "newprofile",
            "steps": [{"type": "Mobile", "background": "0xffffff"}],
        })
        self.assertEqual(brand.profile_names(), ("newprofile",))
        config = brand.get_config("newprofile")
        self.assertEqual(config.name, "newprofile")
        self.assertFalse(config.recursive)
        self.assertEqual(config.prefix, "")
        self.assertFalse(config.use_pattern)
        self.assertIsInstance(config.steps[0], mp.Mobile)

    def test_compact_keys_and_defaults(self):
        self.write("compact", {
            "name": "compact",
            "defaults": {"t": {
                "font_file": "Arimo-Bold.ttf", "color": "white", "box_width": 20,
            }},
            "steps": [
                {"m": {"background": "0xffffff"}},
                {"t": {"value": " hi ", "x": "20", "y": "h-40"}},
                {"t": {"value": " bye ", "x": "20", "y": "20", "color": "black"}},
            ],
        })
        config = brand.get_config("compact")
        mobile, first, second = config.steps
        self.assertIsInstance(mobile, mp.Mobile)
        # Dataclass defaults no longer need to be written out.
        self.assertEqual((mobile.width, mobile.height), (0, 0))
        self.assertEqual(mobile.background, "0xffffff")

        self.assertIsInstance(first, mp.Text)
        self.assertEqual(first.font_file, "Arimo-Bold.ttf")
        self.assertEqual(first.color, "white")  # from defaults
        self.assertEqual(first.box_width, 20)  # from defaults
        self.assertEqual(first.font_size, 0)  # dataclass default
        self.assertFalse(first.prerender)
        self.assertEqual((first.x, first.y), ("20", "h-40"))

        self.assertEqual(second.color, "black")  # step overrides defaults
        self.assertEqual(second.box_width, 20)  # still inherited

    def test_array_fields_expand_by_zip(self):
        self.write("zipped", {"name": "zipped", "steps": [{
            "t": {
                "value": " hi ",
                "font_file": "Arimo-Bold.ttf",
                "x": ["20", "w-100"],
                "y": ["20", "h-40"],
            },
        }]})
        steps = brand.get_config("zipped").steps
        self.assertEqual(len(steps), 2)
        self.assertEqual([(s.x, s.y) for s in steps], [("20", "20"), ("w-100", "h-40")])
        self.assertEqual([s.value for s in steps], [" hi ", " hi "])
        self.assertEqual(steps[0].font_file, "Arimo-Bold.ttf")

    def test_grid_expands_cartesian_with_row_values(self):
        self.write("gridded", {"name": "gridded", "steps": [{
            "t": {
                "grid": [["text_w", "(w-text_w)/2"], ["h*0.02", "h-text_h*2"]],
                "value": [" phone ", " Brand "],
                "font_file": "Arimo-Bold.ttf",
            },
        }]})
        steps = brand.get_config("gridded").steps
        self.assertEqual(
            [(s.x, s.y, s.value) for s in steps],
            [
                ("text_w", "h*0.02", " phone "),
                ("text_w", "h-text_h*2", " Brand "),
                ("(w-text_w)/2", "h*0.02", " phone "),
                ("(w-text_w)/2", "h-text_h*2", " Brand "),
            ],
        )

    def test_grid_object_form_and_scalar_broadcast(self):
        self.write("gridobj", {"name": "gridobj", "steps": [{
            "t": {
                "grid": {"x": "20", "y": ["1", "2"]},
                "value": " hi ",
                "font_file": "Arimo-Bold.ttf",
            },
        }]})
        steps = brand.get_config("gridobj").steps
        self.assertEqual([(s.x, s.y) for s in steps], [("20", "1"), ("20", "2")])
        self.assertEqual([s.value for s in steps], [" hi ", " hi "])

    def test_compact_matrix_sets_every_cell(self):
        self.write("matrix", {
            "name": "matrix",
            "vars": {"a": " A ", "b": " B "},
            "steps": [{
                "t": {
                    "grid": [["0", "1", "2"], ["0", "1", "2"]],
                    "value": "{a}\t{b}\t{a}\n{b}\t{a}\t{b}\n{a}\t{b}\t{a}",
                    "order": "row",
                    "font_file": "Arimo-Bold.ttf",
                },
            }],
        })
        steps = brand.get_config("matrix").steps
        self.assertEqual(len(steps), 9)
        self.assertEqual(
            [(s.x, s.y, s.value) for s in steps],
            [
                ("0", "0", " A "), ("1", "0", " B "), ("2", "0", " A "),
                ("0", "1", " B "), ("1", "1", " A "), ("2", "1", " B "),
                ("0", "2", " A "), ("1", "2", " B "), ("2", "2", " A "),
            ],
        )

    def test_nested_matrix_uses_default_column_order(self):
        self.write("nested", {"steps": [{
            "t": {
                "grid": [["0", "1"], ["0", "1"]],
                "value": [["a", "b"], ["c", "d"]],
                "font_file": "Arimo-Bold.ttf",
            },
        }]})
        steps = brand.get_config("nested").steps
        self.assertEqual(
            [(s.x, s.y, s.value) for s in steps],
            [("0", "0", "a"), ("0", "1", "c"), ("1", "0", "b"), ("1", "1", "d")],
        )

    def test_explicit_order_sequence(self):
        self.write("ordered", {"steps": [{
            "t": {
                "grid": [["0", "1"], ["0", "1"]],
                "value": [["a", "b"], ["c", "d"]],
                "order": [[1, 0], [1, 1], [0, 0], [0, 1]],
                "font_file": "Arimo-Bold.ttf",
            },
        }]})
        steps = brand.get_config("ordered").steps
        self.assertEqual([s.value for s in steps], ["b", "d", "a", "c"])

    def test_pipe_semicolon_and_one_row_broadcast(self):
        self.write("pipes", {"steps": [{
            "t": {
                "grid": [["0", "1", "2"], ["0", "1"]],
                "value": "a|b|c;d|e|f",
                "order": "row",
                "font_file": "Arimo-Bold.ttf",
            },
        }]})
        self.assertEqual(
            [s.value for s in brand.get_config("pipes").steps],
            ["a", "b", "c", "d", "e", "f"],
        )
        self.write("broadcast", {"steps": [{
            "t": {
                "grid": [["0", "1", "2"], ["0", "1"]],
                "value": "a|b|c",
                "order": "row",
                "font_file": "Arimo-Bold.ttf",
            },
        }]})
        self.assertEqual(
            [s.value for s in brand.get_config("broadcast").steps],
            ["a", "b", "c", "a", "b", "c"],
        )

    def test_at_points_encode_non_grid_layouts(self):
        self.write("points", {"steps": [{
            "t": {
                "at": [[" hi ", "20", "h-40"], [" bye ", "{center_x}", "h*0.02"]],
                "font_file": "Arimo-Bold.ttf",
                "color": "red",
            },
        }]})
        steps = brand.get_config("points").steps
        self.assertEqual(
            [(s.value, s.x, s.y) for s in steps],
            [(" hi ", "20", "h-40"), (" bye ", "(w-text_w)/2", "h*0.02")],
        )
        self.assertEqual([s.color for s in steps], ["red", "red"])

    def test_at_rows_can_be_objects_or_compact_strings(self):
        self.write("objpoints", {"steps": [{
            "t": {
                "at": [
                    {"value": " a ", "x": "1", "y": "2", "color": "red"},
                    {"value": " b ", "x": "3", "y": "4", "color": "blue"},
                ],
                "font_file": "Arimo-Bold.ttf",
            },
        }]})
        steps = brand.get_config("objpoints").steps
        self.assertEqual([(s.value, s.x, s.y, s.color) for s in steps],
                         [(" a ", "1", "2", "red"), (" b ", "3", "4", "blue")])

        self.write("strpoints", {
            "vars": {"phone": " P ", "text": " T "},
            "steps": [{
                "t": {
                    "at": "{phone}|20|h-40\n{text}|{center_x}|h*0.02",
                    "font_file": "Arimo-Bold.ttf",
                },
            }],
        })
        self.assertEqual(
            [(s.value, s.x, s.y) for s in brand.get_config("strpoints").steps],
            [(" P ", "20", "h-40"), (" T ", "(w-text_w)/2", "h*0.02")],
        )

    def test_non_grid_order_reverses_and_permutes(self):
        rows = [["a", "1", "1"], ["b", "2", "2"], ["c", "3", "3"]]
        self.write("revpts", {"steps": [{
            "t": {"at": rows, "order": "reverse", "font_file": "Arimo-Bold.ttf"},
        }]})
        self.assertEqual(
            [s.value for s in brand.get_config("revpts").steps], ["c", "b", "a"]
        )
        self.write("permpts", {"steps": [{
            "t": {"at": rows, "order": [2, 0, 1], "font_file": "Arimo-Bold.ttf"},
        }]})
        self.assertEqual(
            [s.value for s in brand.get_config("permpts").steps], ["c", "a", "b"]
        )
        self.write("ziporder", {"steps": [{
            "t": {"value": ["a", "b"], "x": ["1", "2"], "order": "reverse",
                  "font_file": "Arimo-Bold.ttf"},
        }]})
        self.assertEqual(
            [s.value for s in brand.get_config("ziporder").steps], ["b", "a"]
        )

    def test_full_names_and_legacy_type_form_still_work(self):
        self.write("legacy", {"name": "legacy", "steps": [
            {"type": "Square", "size": 10, "margin": 2},
            {"text": {"value": " x ", "font_file": "Arimo-Bold.ttf"}},
        ]})
        square, text = brand.get_config("legacy").steps
        self.assertIsInstance(square, mp.Square)
        self.assertEqual((square.size, square.margin), (10, 2))
        self.assertIsInstance(text, mp.Text)
        self.assertEqual(text.value, " x ")

    def test_expand_steps_exposes_effective_fields(self):
        data = {
            "defaults": {"t": {"color": "red", "box_width": 5}},
            "steps": [{"t": {"value": "hi", "color": "blue"}}],
        }
        expanded = brand.expand_steps(data, "test")
        self.assertEqual(len(expanded), 1)
        cls, fields = expanded[0]
        self.assertIs(cls, mp.Text)
        self.assertEqual(fields["color"], "blue")
        self.assertEqual(fields["box_width"], 5)
        self.assertEqual(fields["font_size"], 0)

    def test_random_placeholders_are_resolved(self):
        self.write("animated", {
            "name": "animated",
            "random": {"amp": [4, 4], "freq": [3, 3]},
            "steps": [{
                "type": "Text",
                "value": "hi",
                "x": "sin(t*{freq})*{amp}",
                "font_file": "Arimo-Bold.ttf",
            }],
        })
        step = brand.get_config("animated").steps[0]
        self.assertEqual(step.x, "sin(t*3)*4")

    def test_invalid_profiles_are_rejected(self):
        with self.assertRaises(ValueError):
            brand.get_config("../mobile")
        self.write("badstep", {"steps": [{"type": "Exec", "code": "x"}]})
        with self.assertRaises(ValueError):
            brand.get_config("badstep")
        self.write("badrange", {"random": {"amp": "x"}, "steps": []})
        with self.assertRaises(ValueError):
            brand.get_config("badrange")
        self.write("twotypes", {"steps": [{"t": {"value": "x"}, "m": {}}]})
        with self.assertRaises(ValueError):
            brand.get_config("twotypes")
        self.write("baddefault", {"defaults": {"x": {"a": 1}}, "steps": []})
        with self.assertRaises(ValueError):
            brand.get_config("baddefault")
        self.write("badfields", {"steps": [{"t": "not an object"}]})
        with self.assertRaises(ValueError):
            brand.get_config("badfields")
        self.write("unequal", {"steps": [{
            "t": {"x": ["1", "2"], "y": ["3"], "font_file": "Arimo-Bold.ttf"},
        }]})
        with self.assertRaises(ValueError):
            brand.get_config("unequal")
        self.write("badgrid", {"steps": [{
            "t": {"grid": [["1"], ["2"], ["3"]], "font_file": "Arimo-Bold.ttf"},
        }]})
        with self.assertRaises(ValueError):
            brand.get_config("badgrid")
        self.write("badrow", {"steps": [{
            "t": {"grid": [["1"], ["2", "3"]], "value": ["a", "b", "c"],
                  "font_file": "Arimo-Bold.ttf"},
        }]})
        with self.assertRaises(ValueError):
            brand.get_config("badrow")
        self.write("badmatrix", {"steps": [{
            "t": {"grid": [["0", "1"], ["0", "1"]], "value": [["a", "b", "c"]],
                  "font_file": "Arimo-Bold.ttf"},
        }]})
        with self.assertRaises(ValueError):
            brand.get_config("badmatrix")
        self.write("badorder", {"steps": [{
            "t": {"grid": [["0", "1"], ["0", "1"]], "value": " a ",
                  "order": [[0, 0]], "font_file": "Arimo-Bold.ttf"},
        }]})
        with self.assertRaises(ValueError):
            brand.get_config("badorder")
        self.write("badat", {"steps": [{
            "t": {"at": [["a", "1"]], "font_file": "Arimo-Bold.ttf"},
        }]})
        with self.assertRaises(ValueError):
            brand.get_config("badat")
        self.write("badziporder", {"steps": [{
            "t": {"value": ["a", "b"], "x": ["1", "2"], "order": [0, 0],
                  "font_file": "Arimo-Bold.ttf"},
        }]})
        with self.assertRaises(ValueError):
            brand.get_config("badziporder")


class GlobalConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.original_dir = brand.PROFILES_DIR
        self.original_global = brand.GLOBAL_DEFAULTS_PATH
        brand.PROFILES_DIR = self.root
        brand.GLOBAL_DEFAULTS_PATH = self.root / "profile_defaults.json"

    def tearDown(self):
        brand.PROFILES_DIR = self.original_dir
        brand.GLOBAL_DEFAULTS_PATH = self.original_global
        self.temp.cleanup()

    def write_global(self, data: object) -> None:
        brand.GLOBAL_DEFAULTS_PATH.write_text(json.dumps(data), encoding="utf-8")

    def write(self, name: str, data: object) -> None:
        (self.root / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")

    def test_global_defaults_apply_and_override_in_layers(self):
        self.write_global({"defaults": {"t": {
            "font_file": "global.ttf", "color": "red", "box_width": 9,
        }}})
        self.write("layers", {
            "defaults": {"t": {"color": "blue"}},
            "steps": [
                {"t": {"value": "a"}},
                {"t": {"value": "b", "color": "green"}},
            ],
        })
        first, second = brand.get_config("layers").steps
        self.assertEqual(first.font_file, "global.ttf")
        self.assertEqual(first.box_width, 9)
        self.assertEqual(first.color, "blue")  # profile beats global
        self.assertEqual(second.color, "green")  # step beats both

    def test_global_vars_are_nested_and_profile_can_override(self):
        self.write_global({"vars": {"a": "A", "center": "(w-text_w)/2"}})
        self.write("vars", {
            "vars": {"b": "{a}+B"},
            "steps": [{"t": {"value": "{b}", "x": "{center}"}}],
        })
        step = brand.get_config("vars").steps[0]
        self.assertEqual(step.value, "A+B")
        self.assertEqual(step.x, "(w-text_w)/2")

    def test_global_random_is_used(self):
        self.write_global({"random": {"amp": [4, 4]}})
        self.write("rand", {"steps": [{
            "t": {"value": " hi ", "x": "sin(t*{amp})", "font_file": "Arimo-Bold.ttf"},
        }]})
        self.assertEqual(brand.get_config("rand").steps[0].x, "sin(t*4)")

    def test_global_var_can_hold_a_whole_matrix(self):
        self.write_global({"vars": {
            "layout": "{a}\t{b}\n{b}\t{a}",
            "a": " A ",
            "b": " B ",
        }})
        self.write("vargrid", {"steps": [{
            "t": {
                "grid": [["0", "1"], ["0", "1"]],
                "value": "{layout}",
                "order": "row",
                "font_file": "Arimo-Bold.ttf",
            },
        }]})
        steps = brand.get_config("vargrid").steps
        self.assertEqual([s.value for s in steps], [" A ", " B ", " B ", " A "])

    def test_shadow_pairs_emit_offset_then_base(self):
        self.write("shadow", {"steps": [{
            "t": {
                "value": [" hi ", " bye "],
                "x": ["20", "40"],
                "y": ["30", "50"],
                "box_color": [["black@1", "yellow"], ["red", "blue"]],
                "shadow": 7,
            },
        }]})
        steps = brand.get_config("shadow").steps
        self.assertEqual(
            [(s.x, s.y, s.box_color) for s in steps],
            [
                ("20+7", "30+7", "black@1"),
                ("20", "30", "yellow"),
                ("40+7", "50+7", "red"),
                ("40", "50", "blue"),
            ],
        )

    def test_shadow_with_one_shared_pair(self):
        self.write("sharedshadow", {"steps": [{
            "t": {
                "value": [" hi ", " bye "],
                "x": ["20", "40"],
                "y": "30",
                "box_color": ["black@1", "yellow"],
                "shadow": "7",
            },
        }]})
        steps = brand.get_config("sharedshadow").steps
        self.assertEqual([s.box_color for s in steps],
                         ["black@1", "yellow", "black@1", "yellow"])
        self.assertEqual([s.y for s in steps], ["30+7", "30", "30+7", "30"])


class ShippedProfileTests(unittest.TestCase):
    def test_every_json_file_loads(self):
        names = brand.profile_names()
        files = tuple(sorted(p.stem for p in brand.PROFILES_DIR.glob("*.json")))
        self.assertEqual(names, files)
        self.assertTrue(names)
        for name in names:
            config = brand.get_config(name)
            self.assertTrue(config.steps)
            for step in config.steps:
                self.assertIsInstance(step, mp.Step)

    def test_fashluxee_overrides_the_shared_phone(self):
        steps = [s for s in brand.get_config("fashluxee").steps
                 if isinstance(s, mp.Text)]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0].value, " +919503021689 ")
        self.assertNotEqual(steps[0].value, " +91 9152521689 ")

    def test_grid_profiles_use_the_shared_checkerboard(self):
        phone = " +91 9152521689 "
        for name, text in (
            ("baggance", " Baggance "),
            ("opulent", " Opulent Horology "),
            ("replica", " Replica Watch "),
        ):
            steps = [s for s in brand.get_config(name).steps if isinstance(s, mp.Text)]
            self.assertEqual(
                [s.value for s in steps],
                [phone, text, phone, text, phone, text,
                 phone, text, phone],
                name,
            )
            self.assertEqual(
                [(s.x, s.y) for s in steps][:3],
                [("text_w", "h*0.02"), ("(w-text_w)/2", "h*0.02"),
                 ("w-text_w*2", "h*0.02")],
            )


if __name__ == "__main__":
    unittest.main()
