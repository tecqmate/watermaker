from __future__ import annotations

import contextlib
import json
import os
import random as mrand
import secrets
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class MediaType:
    IMAGE = 1
    VIDEO = 2


DEFAULT_FONT_FILE = "Arimo-Bold.ttf"
PATTERN_NAME = "{name}"
PATTERN_EXT = "{ext}"
PATTERN_PREFIX = "{prefix}"
PATTERN_FOLDER = "{folder}"
PATTERN_COUNTER = "{counter}"
DEFAULT_NAME_PATTERN = "{prefix}-{folder}-{counter}{ext}"
MOBILE_WIDTH = 1080
MOBILE_HEIGHT = 1350


@dataclass
class Result:
    input: str
    output: str
    err: Exception | None = None


@dataclass
class Job:
    files: list[str] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    output_dir: str = "outputs"
    recursive: bool = False
    overwrite: bool = True
    steps: list["Step"] = field(default_factory=list)

    video_codec: str = "libx264"
    crf: str = "18"
    preset: str = "veryfast"
    audio_codec: str = "copy"
    output_pattern: str = ""
    output_prefix: str = ""

    _name_counters: dict[str, int] = field(default_factory=dict, init=False)
    _name_lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def set_output_prefix(self, prefix: str) -> "Job":
        self.output_prefix = prefix
        return self

    def output_pattern_set(self, pattern: str) -> "Job":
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

    def use(self, *steps: "Step") -> "Job":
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

    def run(self, ctx=None) -> tuple[list[Result], Exception | None]:
        print("Running job ...")
        try:
            inputs = self.discover()
        except Exception as exc:
            return [], exc

        if not inputs:
            return [], ValueError("no input files found")

        results: list[Result] = []
        failures: list[Exception] = []

        for input_path in inputs:
            output = ""
            try:
                output = self.output_path(input_path)
                Path(output).parent.mkdir(parents=True, exist_ok=True)
                self.process_one(ctx, input_path, output)
                err = None
            except Exception as exc:
                err = exc
                failures.append(RuntimeError(f"{input_path}: {exc}"))

            results.append(Result(input=input_path, output=output, err=err))

        return results, _JoinedError(failures) if failures else None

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

        # Non-media files are copied verbatim, so they keep their original name.
        if media_type(input_path) == 0:
            return path.name

        ext = path.suffix
        name = path.stem
        pattern = self.output_pattern

        if not pattern:
            if media_type(input_path) == MediaType.VIDEO and self.output_prefix:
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
        found: list[str] = []

        for path in self.files:
            if not path.strip():
                continue
            p = Path(path)
            if not p.exists():
                raise FileNotFoundError(f"input {path!r}: no such file")
            if not p.is_file():
                raise ValueError(f"input {path!r} is not a regular file")
            found.append(path)
            print(f"Found path: {path}")

        for folder in self.folders:
            if not folder.strip():
                continue
            root = Path(folder)
            if not root.exists():
                raise FileNotFoundError(f"folder {folder!r}: no such file or directory")
            if not root.is_dir():
                raise ValueError(f"{folder!r} is not a directory")

            iterator = root.rglob("*") if self.recursive else root.iterdir()
            for entry in iterator:
                if entry.is_file():
                    found.append(str(entry))

        unique = sorted({str(Path(path).resolve()) for path in found})
        for path in unique:
            print(f"Found unique path: {path}")
        return unique

    def process_one(self, ctx, input_path: str, output: str) -> None:
        print(f"Processing file: {input_path}")

        if not self.overwrite and Path(output).exists():
            raise FileExistsError(f"output already exists: {output}")

        kind = media_type(input_path)
        if not kind:
            print(f"Copying file: {input_path} -> {output}")
            shutil.copy2(input_path, output)
            return

        graph = FilterGraph()
        if kind == MediaType.IMAGE:
            input_args = ["-loop", "1", "-i", input_path]
            output_args = ["-frames:v", "1"]
            graph.width, graph.height = image_dimensions(ctx, input_path)
        else:
            info = probe(ctx, input_path)
            if not info.width or not info.height:
                raise ValueError("input has no video stream")
            graph.width, graph.height = info.width, info.height
            input_args = ["-i", input_path]
            output_args = []

        for step in self.steps:
            if step is not None:
                step.append_to(graph, kind)

        for logo in graph.logos:
            input_args.extend(["-i", logo.path])

        args = ["-hide_banner", "-v", "error", *input_args]
        filter_string = graph.complex_filter()

        if filter_string:
            args.extend(["-filter_complex", filter_string, "-map", "[out]"])
        elif graph.filters:
            args.extend(["-vf", ",".join(graph.filters), "-map", "0:v:0"])
        else:
            args.extend(["-map", "0:v:0"])

        audio_present = kind == MediaType.VIDEO and has_audio(ctx, input_path)
        if audio_present:
            args.extend(["-map", "0:a?"])

        if graph.filters or graph.logos:
            if kind == MediaType.IMAGE:
                args.extend(["-frames:v", "1"])
            else:
                args.extend([
                    "-c:v", self.video_codec,
                    "-crf", self.crf,
                    "-preset", self.preset,
                ])
        elif kind == MediaType.VIDEO:
            args.extend(["-c:v", "copy"])

        if audio_present:
            args.extend(["-c:a", "aac" if graph.filters or graph.logos else self.audio_codec])

        args.extend(["-map_metadata", "-1"])
        args.append("-y" if self.overwrite else "-n")
        args.extend(output_args)
        args.append(output)
        run(ctx, "ffmpeg", *args)


def media_type(path: str) -> int:
    ext = Path(path).suffix.lower()
    if ext in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}:
        return MediaType.IMAGE
    if ext in {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mpeg", ".mpg"}:
        return MediaType.VIDEO
    return 0


class Step(Protocol):
    def append_to(self, graph: "FilterGraph", media_type: int) -> None: ...


@dataclass
class FilterGraph:
    width: int = 0
    height: int = 0
    filters: list[str] = field(default_factory=list)
    logos: list["Logo"] = field(default_factory=list)

    def add(self, filter_expression: str) -> None:
        self.filters.append(filter_expression)

    def complex_filter(self) -> str:
        if not self.logos:
            return ""

        parts: list[str] = []
        base = "[0:v]"
        if self.filters:
            parts.append(base + ",".join(self.filters) + "[base]")
            base = "[base]"

        for i, logo in enumerate(self.logos):
            input_index = i + 1
            logo_label = f"[logo{i}]"
            next_label = "[out]" if i == len(self.logos) - 1 else f"[v{i}]"

            scale = value_or(logo.scale, "0.20")
            x = value_or(logo.x, "2")
            y = value_or(logo.y, "H-h-2")

            parts.append(
                f"[{input_index}:v]scale=trunc(iw*{scale}/2)*2:-1{logo_label}"
            )
            parts.append(f"{base}{logo_label}overlay={x}:{y}{next_label}")
            base = next_label

        return ";".join(parts)


@dataclass
class Canvas:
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
class Square:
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
class Mobile:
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
class Text:
    value: str
    x: str = ""
    y: str = ""
    color: str = ""
    font_file: str = ""
    font_size: int = 0
    font_size_expr: str = ""
    box_color: str = ""
    box_width: int = 0

    def append_to(self, graph: FilterGraph, _media_type: int) -> None:
        if not self.font_file:
            raise ValueError("text font file is required")
        if not Path(self.font_file).exists():
            raise FileNotFoundError(f"text font file {self.font_file!r}: not found")
        if self.box_width < 0 or self.font_size < 0:
            raise ValueError("font size and box width cannot be negative")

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


@dataclass
class Logo:
    path: str
    scale: str = ""
    x: str = ""
    y: str = ""

    def append_to(self, graph: FilterGraph, _media_type: int) -> None:
        if not self.path:
            raise ValueError("logo path is required")
        path = Path(self.path)
        if not path.exists():
            raise FileNotFoundError(f"logo file {self.path!r}: not found")
        if not path.is_file():
            raise ValueError(f"logo path is not a regular file: {self.path}")
        graph.logos.append(self)


@dataclass
class MediaInfo:
    width: int = 0
    height: int = 0
    duration: float = 0.0
    has_audio: bool = False


def probe(ctx, file: str) -> MediaInfo:
    data = output_of(
        ctx,
        "ffprobe",
        "-v", "error",
        "-show_entries", "stream=codec_type,width,height:format=duration",
        "-of", "json",
        file,
    )
    response = json.loads(data)
    info = MediaInfo(
        duration=_parse_float(response.get("format", {}).get("duration", ""))
    )
    for stream in response.get("streams", []):
        if stream.get("codec_type") == "video" and not info.width:
            info.width = stream.get("width", 0)
            info.height = stream.get("height", 0)
        if stream.get("codec_type") == "audio":
            info.has_audio = True
    return info


def has_audio(ctx, path: str) -> bool:
    try:
        return probe(ctx, path).has_audio
    except Exception:
        return False


def extract_audio(ctx, input_path: str, output: str) -> None:
    run(ctx, "ffmpeg", "-hide_banner", "-v", "error",
        "-i", input_path, "-vn", "-c:a", "copy",
        "-map_metadata", "-1", "-y", output)


def mute_video(ctx, input_path: str, output: str) -> None:
    run(ctx, "ffmpeg", "-hide_banner", "-v", "error",
        "-i", input_path, "-an", "-c:v", "copy",
        "-map_metadata", "-1", "-y", output)


def audio_to_wav(ctx, input_path: str, output: str) -> None:
    run(ctx, "ffmpeg", "-hide_banner", "-v", "error",
        "-err_detect", "ignore_err", "-i", input_path,
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
        "-map_metadata", "-1", "-y", output)


def add_audio(ctx, video: str, audio: str, output: str) -> None:
    run(ctx, "ffmpeg", "-hide_banner", "-v", "error",
        "-i", video, "-stream_loop", "-1", "-i", audio,
        "-shortest", "-c:v", "copy", "-c:a", "aac",
        "-map_metadata", "-1", "-y", output)


def image_dimensions(ctx, path: str) -> tuple[int, int]:
    try:
        info = probe(ctx, path)
        if info.width > 0 and info.height > 0:
            return info.width, info.height
    except Exception:
        pass
    return 0, 0


def run(ctx, name: str, *args: str) -> None:
    try:
        subprocess.run(
            [name, *args],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"{name}: {exc.stderr.strip()}") from exc
    except FileNotFoundError as exc:
        raise RuntimeError(f"{name}: executable not found") from exc


def output_of(ctx, name: str, *args: str) -> bytes:
    try:
        result = subprocess.run(
            [name, *args],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return result.stdout
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"{name}: {message}") from exc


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


def rand_int(minimum: int, maximum: int) -> int:
    return minimum + mrand.randrange(maximum - minimum)


class _JoinedError(Exception):
    def __init__(self, errors: list[Exception]):
        self.errors = errors
        super().__init__("; ".join(str(error) for error in errors))