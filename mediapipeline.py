from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import random as mrand
import re
import secrets
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import IntEnum
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable, Sequence

logger = logging.getLogger("mediapipeline")


class MediaType(IntEnum):
    IMAGE = 1
    VIDEO = 2


DEFAULT_FONT_FILE = "Arimo-Bold.ttf"
DEFAULT_VIDEO_CODEC = "libx264"
DEFAULT_CRF = "18"
DEFAULT_PRESET = "veryfast"
DEFAULT_AUDIO_CODEC = "copy"
DEFAULT_OUTPUT_DIR = "outputs"
DEFAULT_TIMEOUT = 0.0

PATTERN_NAME = "{name}"
PATTERN_EXT = "{ext}"
PATTERN_PREFIX = "{prefix}"
PATTERN_FOLDER = "{folder}"
PATTERN_COUNTER = "{counter}"
DEFAULT_NAME_PATTERN = "{prefix}-{folder}-{counter}{ext}"
MOBILE_WIDTH = 1080
MOBILE_HEIGHT = 1350

IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mpeg", ".mpg"})
FASTSTART_EXTENSIONS = frozenset({".mp4", ".m4v"})


@dataclass
class Result:
    input: str
    output: str
    err: Exception | None = None


class Step:
    """Base class for pipeline steps. ``validate`` runs once per job."""

    def append_to(self, graph: "FilterGraph", media_type: int) -> None:
        raise NotImplementedError

    def validate(self) -> None:
        pass


@dataclass
class Job:
    files: list[str] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    output_dir: str = DEFAULT_OUTPUT_DIR
    recursive: bool = False
    overwrite: bool = True
    skip_existing: bool = False
    dry_run: bool = False
    workers: int = 1
    threads_per_job: int = 0
    timeout: float = DEFAULT_TIMEOUT
    steps: list[Step] = field(default_factory=list)

    video_codec: str = DEFAULT_VIDEO_CODEC
    crf: str = DEFAULT_CRF
    preset: str = DEFAULT_PRESET
    audio_codec: str = DEFAULT_AUDIO_CODEC
    output_pattern: str = ""
    output_prefix: str = ""

    _name_counters: dict[str, int] = field(default_factory=dict, init=False)
    _name_lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def set_output_prefix(self, prefix: str) -> "Job":
        self.output_prefix = prefix
        return self

    def output_pattern_set(self, pattern: str) -> "Job":
        return self.set_output_pattern(pattern)

    def set_output_pattern(self, pattern: str) -> "Job":
        self.output_pattern = pattern
        return self

    def add_file(self, *paths: str) -> "Job":
        self.files.extend(paths)
        return self

    def add_files(self, *paths: str) -> "Job":
        return self.add_file(*paths)

    def add_folder(self, *paths: str) -> "Job":
        self.folders.extend(paths)
        return self

    def add_folders(self, *paths: str) -> "Job":
        return self.add_folder(*paths)

    def set_output_dir(self, path: str) -> "Job":
        if path:
            self.output_dir = path
        return self

    def set_recursive(self, enabled: bool) -> "Job":
        self.recursive = enabled
        return self

    def set_overwrite(self, enabled: bool) -> "Job":
        self.overwrite = enabled
        return self

    def set_skip_existing(self, enabled: bool) -> "Job":
        self.skip_existing = enabled
        return self

    def set_dry_run(self, enabled: bool) -> "Job":
        self.dry_run = enabled
        return self

    def set_workers(self, workers: int) -> "Job":
        if workers < 0:
            raise ValueError("workers cannot be negative")
        self.workers = workers
        return self

    def set_threads(self, threads: int) -> "Job":
        if threads < 0:
            raise ValueError("threads cannot be negative")
        self.threads_per_job = threads
        return self

    def set_timeout(self, seconds: float) -> "Job":
        if seconds < 0:
            raise ValueError("timeout cannot be negative")
        self.timeout = seconds
        return self

    def use(self, *steps: Step) -> "Job":
        self.steps.extend(steps)
        return self

    def encoding(self, codec: str = "", crf: str = "", preset: str = "") -> "Job":
        if codec:
            self.video_codec = codec
        if crf:
            self.crf = crf
        if preset:
            self.preset = preset
        return self

    def set_audio_codec(self, codec: str) -> "Job":
        if codec:
            self.audio_codec = codec
        return self

    def run(self) -> tuple[list[Result], ExceptionGroup | None]:
        started = time.perf_counter()
        logger.info("Running job ...")
        try:
            inputs = self.discover()
            self._validate_steps()
        except Exception as exc:
            logger.error("%s", exc)
            return [], ExceptionGroup("job setup failed", [exc])

        if not inputs:
            error = ValueError("no input files found")
            logger.error("%s", error)
            return [], ExceptionGroup("job setup failed", [error])

        results: list[Result | None] = [None] * len(inputs)
        failures: list[Exception] = []
        failure_lock = threading.Lock()

        workers = worker_count(self.workers)
        threads = self.threads_per_job
        if workers > 1 and threads == 0:
            threads = max(1, (os.process_cpu_count() or 1) // workers)
        logger.info("Processing %d input(s) with %d worker(s)", len(inputs), workers)

        def work(index: int, input_path: str) -> None:
            output = ""
            try:
                output = self.output_path(input_path)
                if not self.dry_run:
                    Path(output).parent.mkdir(parents=True, exist_ok=True)
                logger.info("[%d/%d] Processing %s", index + 1, len(inputs), input_path)
                self.process_one(input_path, output, threads)
                err = None
            except Exception as exc:
                err = exc
                with failure_lock:
                    failures.append(RuntimeError(f"{input_path}: {exc}"))
            results[index] = Result(input=input_path, output=output, err=err)

        if workers == 1:
            for index, input_path in enumerate(inputs):
                work(index, input_path)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                list(pool.map(lambda pair: work(*pair), enumerate(inputs)))

        logger.info("Finished in %.2fs", time.perf_counter() - started)
        if failures:
            joined = ExceptionGroup("job failures", failures)
            for failure in failures:
                logger.error("%s", failure)
            return [result for result in results if result is not None], joined
        return [result for result in results if result is not None], None

    def exit_on_error(self) -> list[Result]:
        """Run the job and exit with status 1 if any input failed."""
        results, error = self.run()
        if error is not None:
            raise SystemExit(1)
        return results

    def _validate_steps(self) -> None:
        for step in self.steps:
            if step is not None:
                step.validate()

    def output_path(self, input_path: str) -> str:
        filename = self.output_filename(input_path)
        relative = filename

        if self.recursive:
            source = Path(input_path).resolve()
            for folder in self.folders:
                if not folder.strip():
                    continue
                root = Path(folder).resolve()
                try:
                    rel = source.relative_to(root)
                except ValueError:
                    continue
                if rel == Path("."):
                    continue
                relative = str(Path(*rel.parts[:-1]) / filename)
                break

        return str(Path(self.output_dir) / relative)

    def output_filename(self, input_path: str) -> str:
        path = Path(input_path)
        kind = media_type(input_path)

        if not kind:
            return path.name

        ext = path.suffix
        name = path.stem
        pattern = self.output_pattern

        if not pattern:
            if kind == MediaType.VIDEO and self.output_prefix:
                return self.output_prefix + name + ext
            return name + ext

        counter = 0
        if PATTERN_COUNTER in pattern:
            with self._name_lock:
                self._name_counters[pattern] = self._name_counters.get(pattern, 0) + 1
                counter = self._name_counters[pattern]

        replacements = {
            PATTERN_NAME: name,
            PATTERN_EXT: ext,
            PATTERN_PREFIX: self.output_prefix,
            PATTERN_FOLDER: path.parent.name,
            PATTERN_COUNTER: f"{counter:03d}",
        }
        for placeholder, value in replacements.items():
            pattern = pattern.replace(placeholder, value)

        while "{random}" in pattern:
            pattern = pattern.replace("{random}", secrets.token_hex(4), 1)

        if Path(pattern).name != pattern or pattern in (".", ".."):
            raise ValueError(f"output pattern must produce a filename, got {pattern!r}")
        if not Path(pattern).suffix:
            pattern += ext
        return pattern

    def discover(self) -> list[str]:
        return discover_inputs(self.files, self.folders, self.recursive)

    def process_one(self, input_path: str, output: str, threads: int = 0) -> None:
        if Path(output).exists():
            if self.skip_existing:
                logger.info("Skipping existing output: %s", output)
                return
            if not self.overwrite:
                raise FileExistsError(f"output already exists: {output}")

        kind = media_type(input_path)
        if not kind:
            logger.info("Copying %s -> %s", input_path, output)
            if self.dry_run:
                return
            atomic_write(
                output,
                lambda temp: shutil.copy2(input_path, temp),
                self.overwrite,
            )
            return

        if kind == MediaType.IMAGE:
            width, height = image_size_from_header(input_path)
            if not width or not height:
                info = probe(input_path, self.timeout)
                width, height = info.width, info.height
            if not width or not height:
                raise ValueError("input has no video stream")
            info = MediaInfo(width=width, height=height)
        else:
            info = probe(input_path, self.timeout)
            if not info.width or not info.height:
                raise ValueError("input has no video stream")

        graph = FilterGraph(width=info.width, height=info.height)
        for step in self.steps:
            if isinstance(step, Text) and step.prerender and not self.dry_run:
                path, x, y = prerender_text(
                    step.value, step.x, step.y, step.color, step.font_file,
                    step.font_size_expr, step.font_size, step.box_color,
                    step.box_width, graph.width or info.width,
                    graph.height or info.height,
                )
                graph.overlays.append(Overlay(path=path, x=x, y=y))
            else:
                step.append_to(graph, kind)

        input_args = ["-i", input_path]
        for entry in [*graph.logos, *graph.overlays]:
            input_args.extend(["-i", entry.path])

        args = ["-hide_banner", "-v", "error", *input_args]
        filter_string = graph.complex_filter()

        if filter_string:
            args.extend(["-filter_complex", filter_string, "-map", "[out]"])
        elif graph.filters:
            args.extend(["-vf", ",".join(graph.filters), "-map", "0:v:0"])
        else:
            args.extend(["-map", "0:v:0"])

        audio_present = kind == MediaType.VIDEO and info.has_audio
        if audio_present:
            args.extend(["-map", "0:a?"])

        filtered = bool(graph.filters or graph.logos or graph.overlays)
        if filtered:
            if kind == MediaType.VIDEO:
                args.extend([
                    "-c:v", self.video_codec,
                    "-crf", self.crf,
                    "-preset", self.preset,
                ])
                args.extend(thread_args(threads))
        elif kind == MediaType.VIDEO:
            args.extend(["-c:v", "copy"])

        if audio_present:
            args.extend(["-c:a", "aac" if filtered else self.audio_codec])

        args.extend(["-map_metadata", "-1"])
        args.extend(faststart_args(output))
        args.append("-y" if self.overwrite else "-n")
        if kind == MediaType.IMAGE:
            args.extend(["-frames:v", "1"])

        if self.dry_run:
            logger.info("DRY RUN: ffmpeg %s", " ".join([*args, output]))
            return

        def write(temp: str) -> None:
            run("ffmpeg", *args, temp, timeout=self.timeout)

        atomic_write(output, write, self.overwrite)


@lru_cache(maxsize=None)
def media_type(path: str) -> int:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return MediaType.IMAGE
    if ext in VIDEO_EXTENSIONS:
        return MediaType.VIDEO
    return 0


def discover_inputs(
    files: Iterable[str],
    folders: Iterable[str],
    recursive: bool = False,
    exclude: Iterable[str] = (),
    log: bool = True,
) -> list[str]:
    """Validate and resolve inputs into a sorted, de-duplicated list."""
    excluded = [Path(path).resolve() for path in exclude]

    def is_excluded(path: str | Path) -> bool:
        resolved = Path(path).resolve()
        return any(resolved == root or root in resolved.parents for root in excluded)

    found: list[str] = []
    for path in files:
        if not path.strip():
            continue
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"input {path!r}: no such file")
        if not p.is_file():
            raise ValueError(f"input {path!r} is not a regular file")
        if is_excluded(path):
            logger.info("Skipping excluded path: %s", path)
            continue
        found.append(path)

    for folder in folders:
        if not folder.strip():
            continue
        root = Path(folder)
        if not root.exists():
            raise FileNotFoundError(f"folder {folder!r}: no such file or directory")
        if not root.is_dir():
            raise ValueError(f"{folder!r} is not a directory")
        iterator = root.rglob("*") if recursive else root.iterdir()
        found.extend(str(entry) for entry in iterator if entry.is_file() and not is_excluded(entry))

    unique = sorted({str(Path(path).resolve()) for path in found})
    if log:
        for path in unique:
            logger.info("Found path: %s", path)
    return unique


def discover_mixed(
    inputs: Iterable[str], recursive: bool = False, exclude: Iterable[str] = ()
) -> list[str]:
    """Discover a mix of files and folders without duplicate discovery logs."""
    files: list[str] = []
    folders: list[str] = []
    for raw in inputs:
        path = Path(raw)
        if not path.exists():
            raise FileNotFoundError(f"input {raw!r}: no such file")
        if path.is_file():
            files.append(raw)
        elif path.is_dir():
            folders.append(raw)
        else:
            raise ValueError(f"input {raw!r} is not a regular file or directory")

    excluded = [Path(path).resolve() for path in exclude]
    found = list(files)
    for folder in folders:
        root = Path(folder).resolve()
        local_exclude = [path for path in excluded if path != root and root in path.parents]
        found.extend(discover_inputs([], [folder], recursive, local_exclude, log=False))

    unique = sorted(set(found))
    for path in unique:
        logger.info("Found path: %s", path)
    return unique


def worker_count(workers: int) -> int:
    if workers > 0:
        return workers
    return os.process_cpu_count() or 1


def thread_args(threads: int) -> list[str]:
    return [] if threads <= 0 else ["-threads", str(threads)]


def faststart_args(output: str | Path) -> list[str]:
    if Path(output).suffix.lower() in FASTSTART_EXTENSIONS:
        return ["-movflags", "+faststart"]
    return []


def atomic_write(
    output: str | Path, writer: Callable[[str], None], overwrite: bool = True
) -> None:
    """Write via a sibling temp file, replacing/linking only on success."""
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.stem}.{secrets.token_hex(4)}.tmp{target.suffix}")
    try:
        writer(str(temp))
        if overwrite:
            os.replace(temp, target)
        else:
            os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)


@dataclass
class Overlay:
    path: str
    scale: str = ""
    x: str = "2"
    y: str = "H-h-2"


@dataclass
class FilterGraph:
    width: int = 0
    height: int = 0
    filters: list[str] = field(default_factory=list)
    logos: list["Logo"] = field(default_factory=list)
    overlays: list[Overlay] = field(default_factory=list)

    def add(self, filter_expression: str) -> None:
        self.filters.append(filter_expression)

    def complex_filter(self) -> str:
        entries = [*self.logos, *self.overlays]
        if not entries:
            return ""

        parts: list[str] = []
        base = "[0:v]"
        if self.filters:
            parts.append(base + ",".join(self.filters) + "[base]")
            base = "[base]"

        for i, entry in enumerate(entries):
            input_index = i + 1
            label = f"[ov{i}]"
            next_label = "[out]" if i == len(entries) - 1 else f"[v{i}]"
            if entry.scale:
                parts.append(
                    f"[{input_index}:v]scale=trunc(iw*{entry.scale}/2)*2:-1{label}"
                )
            else:
                parts.append(f"[{input_index}:v]format=rgba{label}")
            parts.append(f"{base}{label}overlay={value_or(entry.x, '2')}:"
                         f"{value_or(entry.y, 'H-h-2')}{next_label}")
            base = next_label

        return ";".join(parts)


@dataclass
class Canvas(Step):
    width: int
    height: int
    background: str = ""

    def append_to(self, graph: FilterGraph, _media_type: int) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("canvas width and height must be positive")
        graph.add(
            f"scale={self.width}:{self.height}:force_original_aspect_ratio=decrease"
        )
        graph.add(
            f"pad={self.width}:{self.height}:(ow-iw)/2:(oh-ih)/2:"
            f"color={value_or(self.background, 'black')}"
        )
        graph.width, graph.height = self.width, self.height


@dataclass
class Square(Step):
    size: int = 0
    margin: int = 0
    background: str = ""

    def append_to(self, graph: FilterGraph, _media_type: int) -> None:
        if self.size < 0 or self.margin < 0:
            raise ValueError("square size and margin cannot be negative")
        side = self.size or max(graph.width, graph.height)
        if side <= 0:
            raise ValueError("cannot determine square canvas size")
        graph.add(
            f"scale={side - self.margin}:{side - self.margin}:"
            "force_original_aspect_ratio=decrease"
        )
        graph.add(
            f"pad={side}:{side}:(ow-iw)/2:(oh-ih)/2:"
            f"color={value_or(self.background, 'black')}"
        )
        graph.width = graph.height = side


@dataclass
class Mobile(Step):
    width: int = 0
    height: int = 0
    background: str = ""

    def append_to(self, graph: FilterGraph, media_type_value: int) -> None:
        width = self.width or MOBILE_WIDTH
        height = self.height or MOBILE_HEIGHT
        if width <= 0 or height <= 0:
            raise ValueError("mobile width and height must be positive")
        Canvas(width, height, self.background).append_to(graph, media_type_value)


@dataclass
class Text(Step):
    value: str
    x: str = ""
    y: str = ""
    color: str = ""
    font_file: str = ""
    font_size: int = 0
    font_size_expr: str = ""
    box_color: str = ""
    box_width: int = 0
    prerender: bool = False

    def validate(self) -> None:
        if not self.font_file:
            raise ValueError("text font file is required")
        if not Path(self.font_file).exists():
            raise FileNotFoundError(f"text font file {self.font_file!r}: not found")
        if self.box_width < 0 or self.font_size < 0:
            raise ValueError("font size and box width cannot be negative")

    def append_to(self, graph: FilterGraph, _media_type: int) -> None:
        font_size = self.font_size_expr or str(self.font_size or 48)
        graph.add(
            "drawtext="
            f"fontfile='{escape_filter(self.font_file)}':"
            f"text='{escape_filter(self.value)}':"
            f"fontcolor={value_or(self.color, 'white')}:"
            f"fontsize='{escape_filter(font_size)}':"
            f"x='{escape_filter(value_or(self.x, '20'))}':"
            f"y='{escape_filter(value_or(self.y, '20'))}':"
            "box=1:"
            f"boxcolor={value_or(self.box_color, 'black@0.5')}:"
            f"boxborderw={self.box_width}"
        )


def _expr_size(expr: str, width: int, height: int) -> int:
    """Evaluate a simple font-size expression using only w/h and arithmetic."""
    expr = (expr or "").strip()
    try:
        return max(1, int(float(expr)))
    except ValueError:
        pass
    if not re.fullmatch(r"[0-9wh+\-*/(). ]+", expr):
        raise ValueError(f"invalid font size expression: {expr!r}")
    try:
        value = eval(expr, {"__builtins__": {}}, {"w": width, "h": height})
        return max(1, int(value))
    except Exception as exc:
        raise ValueError(f"invalid font size expression: {expr!r}") from exc


def _parse_rgba(value: str, fallback: str) -> tuple[int, int, int, int]:
    value = (value or fallback).strip()
    alpha = 255
    if "@" in value:
        value, alpha_text = value.rsplit("@", 1)
        try:
            alpha = max(0, min(255, round(float(alpha_text) * 255)))
        except ValueError:
            alpha = 255
    if value.startswith("#"):
        text = value.lstrip("#")
        if len(text) == 6:
            return (*(int(text[i:i + 2], 16) for i in (0, 2, 4)), alpha)
        if len(text) == 8:
            return (int(text[0:2], 16), int(text[2:4], 16),
                    int(text[4:6], 16), int(text[6:8], 16))
    colors = {
        "black": (0, 0, 0), "white": (255, 255, 255),
        "red": (255, 0, 0), "green": (0, 128, 0), "blue": (0, 0, 255),
        "yellow": (255, 255, 0), "gray": (128, 128, 128),
    }
    return (*colors.get(value.lower(), (255, 255, 255)), alpha)


@lru_cache(maxsize=64)
def prerender_text(
    value: str, x: str, y: str, color: str, font_file: str,
    font_size_expr: str, font_size: int, box_color: str, box_width: int,
    width: int, height: int,
) -> tuple[str, str, str]:
    """Render drawtext once to a transparent PNG; return (path, x, y).

    Results are cached by arguments so batch jobs reuse the same overlay.
    """
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError("Pillow is required for prerendered text") from exc

    size = _expr_size(font_size_expr or str(font_size or 48), width, height)
    font = ImageFont.truetype(str(font_file), size)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bbox = probe.textbbox((0, 0), value, font=font)
    pad = max(0, box_width)
    image_width = max(1, bbox[2] - bbox[0] + 2 * pad)
    image_height = max(1, bbox[3] - bbox[1] + 2 * pad)

    image = Image.new("RGBA", (image_width, image_height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle(
        [0, 0, image_width - 1, image_height - 1],
        fill=_parse_rgba(box_color, "black@0.5"),
    )
    draw.text(
        (pad - bbox[0], pad - bbox[1]), value, font=font,
        fill=_parse_rgba(color, "white"),
    )

    payload = "\x00".join(map(str, (
        value, color, font_file, size, box_color, box_width,
    )))
    signature = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    directory = Path(tempfile.gettempdir()) / "watermaker-overlays"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"text-{signature}.png"
    if not path.exists():
        image.save(path)

    def translate(expr: str, default: str) -> str:
        # drawtext uses w/h for the video and text_w/text_h for the text;
        # overlay uses W/H for the main video and w/h for the overlay image.
        expr = (expr or default)
        expr = re.sub(r"\btext_w\b", "__TW__", expr)
        expr = re.sub(r"\btext_h\b", "__TH__", expr)
        expr = re.sub(r"\bw\b", "W", expr)
        expr = re.sub(r"\bh\b", "H", expr)
        return expr.replace("__TW__", "w").replace("__TH__", "h")

    return str(path), translate(x, "20"), translate(y, "20")


@dataclass
class Logo(Step):
    path: str
    scale: str = "0.20"
    x: str = ""
    y: str = ""

    def validate(self) -> None:
        if not self.path:
            raise ValueError("logo path is required")
        path = Path(self.path)
        if not path.exists():
            raise FileNotFoundError(f"logo file {self.path!r}: not found")
        if not path.is_file():
            raise ValueError(f"logo path is not a regular file: {self.path}")

    def append_to(self, graph: FilterGraph, _media_type: int) -> None:
        graph.logos.append(self)


@dataclass
class MediaInfo:
    width: int = 0
    height: int = 0
    duration: float = 0.0
    has_audio: bool = False
    video_codec: str = ""
    audio_codec: str = ""
    pix_fmt: str = ""
    fps: str = ""
    rotation: int = 0


def probe(file: str, timeout: float = DEFAULT_TIMEOUT) -> MediaInfo:
    data = output_of(
        "ffprobe",
        "-v", "error",
        "-show_streams", "-show_format",
        "-of", "json",
        file,
        timeout=timeout,
    )
    response = json.loads(data)
    info = MediaInfo(
        duration=_parse_float(response.get("format", {}).get("duration", ""))
    )
    for stream in response.get("streams", []):
        codec_type = stream.get("codec_type")
        if codec_type == "video" and not info.width:
            info.width = stream.get("width", 0) or 0
            info.height = stream.get("height", 0) or 0
            info.video_codec = stream.get("codec_name", "") or ""
            info.pix_fmt = stream.get("pix_fmt", "") or ""
            info.fps = stream.get("r_frame_rate", "") or ""
            rotation = _parse_int(stream.get("tags", {}).get("rotate", 0))
            for side in stream.get("side_data_list", []):
                if side.get("rotation") is not None:
                    rotation = _parse_int(side["rotation"])
            info.rotation = rotation
        elif codec_type == "audio":
            info.has_audio = True
            if not info.audio_codec:
                info.audio_codec = stream.get("codec_name", "") or ""
    return info


def has_audio(path: str, timeout: float = DEFAULT_TIMEOUT) -> bool:
    try:
        return probe(path, timeout).has_audio
    except Exception:
        return False


def compatibility_issues(infos: Sequence[MediaInfo]) -> list[str]:
    if len(infos) < 2:
        return []
    issues: list[str] = []
    fields = (
        ("dimensions", lambda info: f"{info.width}x{info.height}"),
        ("video codecs", lambda info: info.video_codec),
        ("pixel formats", lambda info: info.pix_fmt),
        ("frame rates", lambda info: info.fps),
        ("rotations", lambda info: str(info.rotation)),
    )
    for label, getter in fields:
        values = {getter(info) for info in infos}
        if len(values) > 1:
            issues.append(f"mixed {label}: {', '.join(sorted(values))}")
    if len({info.has_audio for info in infos}) > 1:
        issues.append("some clips have no audio stream")
    audio_codecs = {info.audio_codec for info in infos if info.has_audio and info.audio_codec}
    if len(audio_codecs) > 1:
        issues.append(f"mixed audio codecs: {', '.join(sorted(audio_codecs))}")
    return issues


def image_size_from_header(path: str) -> tuple[int, int]:
    """Read PNG/JPEG/BMP dimensions directly, avoiding an ffprobe process."""
    with open(path, "rb") as handle:
        head = handle.read(32)

    if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
        width, height = struct.unpack(">II", head[16:24])
        return width, height

    if head.startswith(b"BM") and len(head) >= 26:
        width, height = struct.unpack("<ii", head[18:26])
        return abs(width), abs(height)

    if head.startswith(b"\xff\xd8"):
        with open(path, "rb") as handle:
            handle.read(2)
            while True:
                byte = handle.read(1)
                if not byte:
                    return 0, 0
                if byte != b"\xff":
                    continue
                marker = handle.read(1)
                while marker == b"\xff":
                    marker = handle.read(1)
                if not marker or marker[0] in (0xD8, 0xD9) or 0xD0 <= marker[0] <= 0xD7:
                    continue
                length_bytes = handle.read(2)
                if len(length_bytes) < 2:
                    return 0, 0
                length = struct.unpack(">H", length_bytes)[0]
                if marker[0] in {
                    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
                }:
                    data = handle.read(5)
                    if len(data) < 5:
                        return 0, 0
                    height, width = struct.unpack(">HH", data[1:5])
                    return width, height
                handle.seek(length - 2, 1)
    return 0, 0


def extract_audio(input_path: str, output: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    run("ffmpeg", "-hide_banner", "-v", "error",
        "-i", input_path, "-vn", "-c:a", "copy",
        "-map_metadata", "-1", "-y", output, timeout=timeout)


def mute_video(input_path: str, output: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    run("ffmpeg", "-hide_banner", "-v", "error",
        "-i", input_path, "-an", "-c:v", "copy",
        "-map_metadata", "-1", "-y", output, timeout=timeout)


def audio_to_wav(input_path: str, output: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    run("ffmpeg", "-hide_banner", "-v", "error",
        "-err_detect", "ignore_err", "-i", input_path,
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
        "-map_metadata", "-1", "-y", output, timeout=timeout)


def add_audio(video: str, audio: str, output: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    run("ffmpeg", "-hide_banner", "-v", "error",
        "-i", video, "-stream_loop", "-1", "-i", audio,
        "-shortest", "-c:v", "copy", "-c:a", "aac",
        "-map_metadata", "-1", "-y", output, timeout=timeout)


def image_dimensions(path: str, timeout: float = DEFAULT_TIMEOUT) -> tuple[int, int]:
    width, height = image_size_from_header(path)
    if width and height:
        return width, height
    try:
        info = probe(path, timeout)
        return info.width, info.height
    except Exception:
        return 0, 0


_children: set[subprocess.Popen] = set()
_children_lock = threading.Lock()
_STOP = threading.Event()


def install_signal_handlers() -> None:
    """Terminate active ffmpeg children on Ctrl+C, then re-raise."""

    def handler(_signum, _frame):
        _STOP.set()
        with _children_lock:
            for process in list(_children):
                if process.poll() is None:
                    with contextlib.suppress(OSError):
                        process.terminate()
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, handler)


def _spawn(command: list[str], timeout: float, stdout: int | None):
    try:
        with subprocess.Popen(
            command,
            stdout=stdout,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        ) as process:
            with _children_lock:
                _children.add(process)
            try:
                out, err = process.communicate(timeout=timeout or None)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise RuntimeError(f"{command[0]}: timed out after {timeout:g}s") from None
            finally:
                with _children_lock:
                    _children.discard(process)
            if process.returncode:
                raise RuntimeError(f"{command[0]}: {(err or '').strip()}")
            return out or ""
    except FileNotFoundError as exc:
        raise RuntimeError(f"{command[0]}: executable not found") from exc


def run(name: str, *args: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    logger.debug("run: %s %s", name, " ".join(args))
    _spawn([name, *args], timeout, subprocess.DEVNULL)


def output_of(name: str, *args: str, timeout: float = DEFAULT_TIMEOUT) -> str:
    logger.debug("output_of: %s %s", name, " ".join(args))
    return _spawn([name, *args], timeout, subprocess.PIPE)


def encoder_available(name: str) -> bool:
    """Check ffmpeg's encoder list once per name."""
    return name in _encoder_names()


@lru_cache(maxsize=1)
def _encoder_names() -> frozenset[str]:
    try:
        data = output_of("ffmpeg", "-hide_banner", "-encoders")
    except RuntimeError:
        return frozenset()
    names = set()
    for line in data.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] and parts[0][0] in "VAS":
            names.add(parts[1])
    return frozenset(names)


def escape_filter(value: str) -> str:
    replacements = {
        "\\": r"\\",
        "'": r"\'",
        ":": r"\:",
        "%": r"\%",
        ",": r"\,",
        ";": r"\;",
        "[": r"\[",
        "]": r"\]",
    }
    value = value.replace(os.sep, "/")
    for char, escaped in replacements.items():
        value = value.replace(char, escaped)
    return value


def value_or(value: str, fallback: str) -> str:
    return value or fallback


def _parse_float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _parse_int(value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def rand_int(minimum: int, maximum: int) -> int:
    if maximum < minimum:
        raise ValueError("maximum must be >= minimum")
    return mrand.randint(minimum, maximum)


def configure_logging(verbose: bool = False, quiet: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.ERROR if quiet else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(message)s"))
        root.addHandler(handler)
    else:
        for handler in root.handlers:
            handler.setLevel(level)


def add_common_args(parser) -> None:
    parser.add_argument("-q", "--quiet", action="store_true", help="only report errors")
    parser.add_argument("-v", "--verbose", action="store_true", help="verbose logging")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help="per-process timeout in seconds (0 = none)")
    parser.add_argument("--dry-run", action="store_true", help="show planned commands only")
