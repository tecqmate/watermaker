"""JSON-backed watermark profiles.

Each file in ``profiles/`` is one profile.  The Python CLI and an external GUI
(such as a VB6 front-end) read the same files: Python turns them into
``mediapipeline`` steps, while the GUI only needs the names and options to show
and to build command lines.  Adding a profile means dropping in a new JSON
file -- no Python code changes.

Shared config
-------------
``profile_defaults.json`` next to this module holds ``defaults``, ``vars`` and
``random`` values common to every profile. A profile may override any of them;
a step may override a profile default. ``vars`` are named strings referenced as
``{name}`` anywhere in a profile (including grid axes).

Compact format
--------------
A step is a single-key object whose key is the step type and whose value holds
only the fields that differ from the shared/profile defaults::

    {
      "name": "mobile",
      "defaults": {"t": {"font_file": "Arimo-Bold.ttf", "box_width": 20}},
      "steps": [
        {"m": {"background": "0xffffff"}},
        {"t": {"value": "hi", "x": "20", "y": "h-40"}}
      ]
    }

Type keys: ``c``/Canvas, ``s``/Square, ``m``/Mobile, ``t``/Text, ``l``/Logo.
Both the short key and the full class name are accepted.

Array fields expand a single step entry into several steps:

* Without ``grid``: use ``at`` for a list of free-form ``[value, x, y]``
  points (or objects / compact ``a|x|y`` strings), or zip array fields of
  equal length. ``order: "reverse"`` or an array of row indices reorders the
  rows. Scalars are copied to every generated step.
* With ``grid: [xs, ys]``: the cartesian product ``xs x ys`` is generated with
  x as the outer axis by default. ``order: "row"`` reverses that (y outer);
  ``order: [[x, y], ...]`` gives an explicit sequence. A 1-D array field of
  length ``len(ys)`` is indexed by y; a matrix (nested array, or a compact
  ``a\tb\nc\td`` string where ``\t``/``|`` separate columns and ``\n``/``;``
  separate rows) is indexed ``[y][x]`` so every cell can hold a different
  value. Scalars are broadcast.

The optional ``random`` block maps a placeholder name to ``[min, max]``.
Placeholders such as ``{amp}`` in any string are replaced at load time with
``mediapipeline.rand_int(min, max)`` (inclusive), preserving animated presets.

The older ``{"type": "Text", ...}`` step form is still accepted unchanged.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mediapipeline as mp

ROOT = Path(__file__).resolve().parent
PROFILES_DIR = ROOT / "profiles"
GLOBAL_DEFAULTS_PATH = ROOT / "profile_defaults.json"
_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def load_global_defaults() -> dict[str, Any]:
    """Return the shared config, or an empty object if it is missing/invalid."""
    try:
        data = json.loads(GLOBAL_DEFAULTS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


@dataclass
class BrandConfig:
    name: str
    steps: list[mp.Step]
    recursive: bool = False
    prefix: str = ""
    use_pattern: bool = False


# Short keys keep profiles readable; full names (any case) remain valid so old
# files and hand-written ones both work.  No eval: an unknown key is rejected.
STEP_TYPES: dict[str, type[mp.Step]] = {
    "c": mp.Canvas, "canvas": mp.Canvas,
    "s": mp.Square, "square": mp.Square,
    "m": mp.Mobile, "mobile": mp.Mobile,
    "t": mp.Text, "text": mp.Text,
    "l": mp.Logo, "logo": mp.Logo,
}

# Fields whose value equals the dataclass default can be left out of a profile.
_STEP_DEFAULTS: dict[type[mp.Step], dict[str, Any]] = {
    mp.Canvas: {"background": ""},
    mp.Square: {"size": 0, "margin": 0, "background": ""},
    mp.Mobile: {"width": 0, "height": 0, "background": ""},
    mp.Text: {
        "x": "", "y": "", "color": "", "font_file": "", "font_size": 0,
        "font_size_expr": "", "box_color": "", "box_width": 0,
        "prerender": False,
    },
    mp.Logo: {"scale": "0.20", "x": "", "y": ""},
}


def profile_names() -> tuple[str, ...]:
    """Return the profile names currently found in ``profiles/*.json``."""
    return tuple(sorted(path.stem for path in PROFILES_DIR.glob("*.json")))


BRAND_NAMES = profile_names()


def _substitute(value: Any, values: dict[str, Any]) -> Any:
    """Replace ``{key}`` placeholders in strings, lists and dicts.

    Several passes allow a variable to reference another variable or a random
    range. The pass count is bounded so a circular reference cannot loop.
    """
    if isinstance(value, str):
        for _ in range(5):
            updated = value
            for key, replacement in values.items():
                updated = updated.replace("{" + key + "}", str(replacement))
            if updated == value:
                break
            value = updated
        return value
    if isinstance(value, list):
        return [_substitute(item, values) for item in value]
    if isinstance(value, dict):
        return {key: _substitute(item, values) for key, item in value.items()}
    return value


def load_profile(name: str) -> dict[str, Any]:
    """Return the raw JSON object for ``name`` (also usable by other GUIs)."""
    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"invalid profile name: {name}")
    path = PROFILES_DIR / f"{name}.json"
    if not path.is_file():
        raise ValueError(f"unknown brand: {name}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read profile {name!r}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"profile {name!r} must be a JSON object")
    return data


def _step_class(raw: dict[str, Any], index: int, name: str) -> tuple[type[mp.Step], dict[str, Any]]:
    """Resolve one step entry into its class and explicit fields."""
    if "type" in raw:  # legacy form: {"type": "Text", ...}
        fields = dict(raw)
        step_type = fields.pop("type")
    else:  # compact form: {"t": {...}}
        if len(raw) != 1:
            raise ValueError(
                f"profile {name!r}: step {index} must have exactly one type key"
            )
        step_type, fields = next(iter(raw.items()))
        if not isinstance(fields, dict):
            raise ValueError(
                f"profile {name!r}: step {index} fields must be an object"
            )
        fields = dict(fields)

    cls = STEP_TYPES.get(str(step_type).lower())
    if cls is None:
        raise ValueError(f"profile {name!r}: unknown step type {step_type!r}")
    return cls, fields


def _as_list(value: Any, label: str, name: str, index: int) -> list[Any]:
    """Accept a scalar as a one-element list, or validate an actual list."""
    if isinstance(value, list):
        return value
    if isinstance(value, (str, int, float, bool)):
        return [value]
    raise ValueError(
        f"profile {name!r}: step {index}: {label} must be a string or array"
    )


def _parse_matrix(
    value: Any, key: str, name: str, index: int
) -> list[list[Any]] | None:
    """Recognise nested arrays and compact ``a\\tb\\nc\\td`` cell matrices.

    Columns may be separated by a tab or ``|``; rows by a newline or ``;``.
    Regular strings and 1-D arrays are left alone.
    """
    if isinstance(value, str) and any(
        sep in value for sep in ("\t", "\n", "|", ";")
    ):
        rows = [row for row in re.split(r"\n|;", value) if row != ""]
        return [re.split(r"\t|\|", row) for row in rows]
    if isinstance(value, list) and value and all(
        isinstance(row, list) for row in value
    ):
        return [list(row) for row in value]
    return None


def _grid_indexer(
    value: Any, key: str, nx: int, ny: int, name: str, index: int
):
    """Return ``(x_index, y_index) -> value`` for one field of a grid step."""
    matrix = _parse_matrix(value, key, name, index)
    if matrix is not None:
        nr, nc = len(matrix), len(matrix[0])
        if any(len(row) != nc for row in matrix):
            raise ValueError(
                f"profile {name!r}: step {index}: matrix {key!r} has ragged rows"
            )
        if nr not in (1, ny) or nc not in (1, nx):
            raise ValueError(
                f"profile {name!r}: step {index}: matrix {key!r} is {nr}x{nc}; "
                f"expected 1x1, 1x{nx}, {ny}x1 or {ny}x{nx}"
            )

        def at(x: int, y: int) -> Any:
            return matrix[0 if nr == 1 else y][0 if nc == 1 else x]
        return at

    if isinstance(value, list):
        if len(value) == ny:
            def at(x: int, y: int) -> Any:
                return value[y]
            return at
        if len(value) == 1:
            def at(x: int, y: int) -> Any:
                return value[0]
            return at
        raise ValueError(
            f"profile {name!r}: step {index}: array {key!r} has {len(value)} "
            f"items; expected {ny} (or a matrix)"
        )

    def at(x: int, y: int) -> Any:
        return value
    return at


def _cell_order(
    order: Any, nx: int, ny: int, name: str, index: int
) -> list[tuple[int, int]]:
    """Return the order in which grid cells become steps."""
    if order is None:
        order = "column"  # legacy order: x outer, y inner
    if isinstance(order, str):
        kind = order.strip().lower()
        if kind in ("column", "col", "x"):
            return [(x, y) for x in range(nx) for y in range(ny)]
        if kind in ("row", "y"):
            return [(x, y) for y in range(ny) for x in range(nx)]
    elif isinstance(order, list):
        try:
            pairs = [(int(pair[0]), int(pair[1])) for pair in order]
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise ValueError(
                f"profile {name!r}: step {index}: order must contain [x, y] pairs"
            ) from exc
        expected = {(x, y) for x in range(nx) for y in range(ny)}
        if len(pairs) != nx * ny or set(pairs) != expected:
            raise ValueError(
                f"profile {name!r}: step {index}: order must list each of the "
                f"{nx * ny} grid cells exactly once"
            )
        return pairs
    raise ValueError(
        f"profile {name!r}: step {index}: order must be 'row', 'column', or "
        "an array of [x, y] pairs"
    )


def _sequence_order(
    order: Any, count: int, name: str, index: int
) -> list[int]:
    """Return the order of rows for non-grid expansions (``at`` and zip)."""
    if order is None:
        return list(range(count))
    if isinstance(order, str) and order.strip().lower() == "reverse":
        return list(reversed(range(count)))
    if isinstance(order, list):
        try:
            indices = [int(item) for item in order]
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"profile {name!r}: step {index}: order must be 'reverse' "
                "or an array of row indices"
            ) from exc
        if sorted(indices) != list(range(count)):
            raise ValueError(
                f"profile {name!r}: step {index}: order must list all "
                f"{count} rows exactly once"
            )
        return indices
    raise ValueError(
        f"profile {name!r}: step {index}: order must be 'reverse' or an "
        "array of row indices"
    )


def _parse_points(value: Any, name: str, index: int) -> list[dict[str, Any]]:
    """Parse ``at`` rows: [value, x, y] triples, objects, or compact strings."""
    rows: list[Any]
    if isinstance(value, str):
        rows = [row for row in re.split(r"\n|;", value) if row != ""]
        rows = [re.split(r"\t|\|", row) for row in rows]
    elif isinstance(value, list):
        rows = value
    else:
        raise ValueError(
            f"profile {name!r}: step {index}: 'at' must be an array or a "
            "compact string"
        )

    points: list[dict[str, Any]] = []
    for row_number, row in enumerate(rows):
        if isinstance(row, dict):
            points.append(dict(row))
        elif isinstance(row, list) and len(row) == 3:
            points.append({"value": row[0], "x": row[1], "y": row[2]})
        else:
            raise ValueError(
                f"profile {name!r}: step {index}: 'at' row {row_number} must "
                "be [value, x, y] or an object"
            )
    return points


def _offset(expr: Any, amount: Any) -> str:
    """Append a drawtext offset to an expression, e.g. ``h-20`` + ``7``."""
    base = "" if expr is None else str(expr)
    if not base:
        return str(amount)
    return base + "+" + str(amount)


def _expand_shadow(
    fields: dict[str, Any], amount: Any, name: str, index: int
) -> list[dict[str, Any]]:
    """Emit an offset copy then a base copy for each entry (shadow pairs)."""
    rest = {key: value for key, value in fields.items()
            if key not in ("shadow", "box_color")}
    colors = fields.get("box_color")

    if isinstance(colors, list) and colors and all(isinstance(c, list) for c in colors):
        # One [shadow, main] pair per generated entry.
        base_steps = _expand_fields(rest, name, index)
        if len(colors) != len(base_steps):
            raise ValueError(
                f"profile {name!r}: step {index}: box_color needs "
                f"{len(base_steps)} pairs for shadow, got {len(colors)}"
            )
        pairs = [tuple(pair) for pair in colors]
    elif isinstance(colors, list) and len(colors) == 2:
        # A single [shadow, main] pair shared by every entry.
        base_steps = _expand_fields(rest, name, index)
        pairs = [tuple(colors)] * len(base_steps)
    elif colors is None:
        base_steps = _expand_fields(rest, name, index)
        pairs = [("", "")] * len(base_steps)
    else:
        # One colour for both copies; still honour array expansion elsewhere.
        base_steps = _expand_fields(rest, name, index)
        pairs = [(colors, colors)] * len(base_steps)

    result: list[dict[str, Any]] = []
    for step, (shadow_color, main_color) in zip(base_steps, pairs):
        if len(pairs) and len(pairs[0]) != 2:
            raise ValueError(
                f"profile {name!r}: step {index}: shadow box_color pairs "
                "must contain exactly two colours"
            )
        shade = dict(step)
        shade["x"] = _offset(step.get("x"), amount)
        shade["y"] = _offset(step.get("y"), amount)
        if shadow_color != "":
            shade["box_color"] = shadow_color
        main = dict(step)
        if main_color != "":
            main["box_color"] = main_color
        result.extend((shade, main))
    return result


def _expand_fields(
    fields: dict[str, Any], name: str, index: int
) -> list[dict[str, Any]]:
    """Turn array-valued fields into a list of concrete field dicts."""
    shadow = fields.get("shadow")
    if shadow is not None:
        return _expand_shadow(fields, shadow, name, index)

    at = fields.get("at")
    if at is not None:
        rest = {key: value for key, value in fields.items()
                if key not in ("at", "order")}
        points = _parse_points(at, name, index)
        result: list[dict[str, Any]] = []
        for row in _sequence_order(fields.get("order"), len(points), name, index):
            expanded = dict(rest)
            expanded.update(points[row])
            result.append(expanded)
        return result

    grid = fields.get("grid")
    if grid is not None:
        rest = {key: value for key, value in fields.items()
                if key not in ("grid", "order")}
        if isinstance(grid, dict):
            xs = _as_list(grid.get("x", ""), "grid x", name, index)
            ys = _as_list(grid.get("y", ""), "grid y", name, index)
            order_value = fields.get("order", grid.get("order"))
        elif isinstance(grid, list) and 1 <= len(grid) <= 2:
            xs = _as_list(grid[0], "grid x", name, index)
            ys = _as_list(grid[1], "grid y", name, index) if len(grid) == 2 else [""]
            order_value = fields.get("order")
        else:
            raise ValueError(
                f"profile {name!r}: step {index}: grid must be [xs, ys] "
                "or {\"x\": xs, \"y\": ys}"
            )
        if not xs or not ys:
            raise ValueError(f"profile {name!r}: step {index}: empty grid axis")

        indexers = {
            key: _grid_indexer(value, key, len(xs), len(ys), name, index)
            for key, value in rest.items()
        }
        result: list[dict[str, Any]] = []
        for x, y in _cell_order(order_value, len(xs), len(ys), name, index):
            expanded = {key: make(x, y) for key, make in indexers.items()}
            expanded["x"] = xs[x]
            expanded["y"] = ys[y]
            result.append(expanded)
        return result

    rest = {key: value for key, value in fields.items() if key != "order"}
    arrays = {key: value for key, value in rest.items() if isinstance(value, list)}
    if not arrays:
        return [rest]
    lengths = {len(value) for value in arrays.values()}
    if len(lengths) != 1:
        raise ValueError(
            f"profile {name!r}: step {index}: array fields must have equal "
            f"length, got {sorted(lengths)}"
        )
    count = lengths.pop()
    return [
        {
            key: value[i] if isinstance(value, list) else value
            for key, value in rest.items()
        }
        for i in _sequence_order(fields.get("order"), count, name, index)
    ]


def _collect_defaults(
    global_data: dict[str, Any], data: dict[str, Any], name: str
) -> dict[type[mp.Step], dict[str, Any]]:
    """Merge shared and profile defaults; profile values win."""
    defaults: dict[type[mp.Step], dict[str, Any]] = {}
    for source in (global_data.get("defaults", {}), data.get("defaults", {})):
        if not isinstance(source, dict):
            raise ValueError(f"profile {name!r}: 'defaults' must be an object")
        for step_type, fields in source.items():
            cls = STEP_TYPES.get(str(step_type).lower())
            if cls is None:
                raise ValueError(
                    f"profile {name!r}: unknown default type {step_type!r}"
                )
            if not isinstance(fields, dict):
                raise ValueError(
                    f"profile {name!r}: defaults for {step_type!r} must be an object"
                )
            defaults.setdefault(cls, {}).update(fields)
    return defaults


def expand_steps(
    data: dict[str, Any],
    name: str,
    global_data: dict[str, Any] | None = None,
    values: dict[str, Any] | None = None,
) -> list[tuple[type[mp.Step], dict[str, Any]]]:
    """Return ``(class, fields)`` for every step after applying defaults.

    ``values`` (vars + random ranges) is substituted before array/grid
    expansion so a variable may hold a whole matrix or coordinate list. Pass
    it to inspect the effective fields exactly as ``get_config`` builds them.
    """
    if global_data is None:
        global_data = load_global_defaults()
    defaults = _collect_defaults(global_data, data, name)

    raw_steps = data.get("steps", [])
    if not isinstance(raw_steps, list):
        raise ValueError(f"profile {name!r}: 'steps' must be an array")

    result: list[tuple[type[mp.Step], dict[str, Any]]] = []
    for index, raw in enumerate(raw_steps):
        if not isinstance(raw, dict):
            raise ValueError(f"profile {name!r}: step {index} must be an object")
        cls, fields = _step_class(raw, index, name)
        if values:
            fields = _substitute(fields, values)
        for expanded in _expand_fields(fields, name, index):
            effective = {
                **_STEP_DEFAULTS[cls],
                **defaults.get(cls, {}),
                **expanded,
            }
            result.append((cls, effective))
    return result


def get_config(name: str) -> BrandConfig:
    """Build a ``BrandConfig`` from ``profiles/<name>.json``."""
    data = load_profile(name)
    global_data = load_global_defaults()

    random_data = {
        **(global_data.get("random") or {}),
        **(data.get("random") or {}),
    }
    if not isinstance(random_data, dict):
        raise ValueError(f"profile {name!r}: 'random' must be an object")
    random_values: dict[str, int] = {}
    for key, bounds in random_data.items():
        if not isinstance(bounds, list) or len(bounds) != 2:
            raise ValueError(f"profile {name!r}: random {key!r} needs [min, max]")
        try:
            random_values[str(key)] = mp.rand_int(int(bounds[0]), int(bounds[1]))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"profile {name!r}: bad range for random {key!r}: {exc}"
            ) from exc

    vars_data = {
        **(global_data.get("vars") or {}),
        **(data.get("vars") or {}),
    }
    if not isinstance(vars_data, dict):
        raise ValueError(f"profile {name!r}: 'vars' must be an object")
    values: dict[str, Any] = {**vars_data, **random_values}

    steps: list[mp.Step] = []
    for index, (cls, fields) in enumerate(
        expand_steps(data, name, global_data, values)
    ):
        kwargs = _substitute(fields, values)
        try:
            steps.append(cls(**kwargs))
        except TypeError as exc:
            raise ValueError(
                f"profile {name!r}: bad arguments for step {index}: {exc}"
            ) from exc

    return BrandConfig(
        name=str(data.get("name", name)),
        steps=steps,
        recursive=bool(data.get("recursive", False)),
        prefix=str(data.get("prefix", "")),
        use_pattern=bool(data.get("use_pattern", False)),
    )
