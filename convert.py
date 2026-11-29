"""Convert videos to a different video codec (always re-encodes).

Usage:
    python convert.py clip.mp4 --format hevc
    python convert.py originals\\ -f vp9 --recursive --workers 4
    python convert.py a.mp4 b.mp4 -f h264 --crf 20 --ext mkv
    python convert.py clip.mp4 -f av1 --hardware --two-pass --ext mkv

Known names map to ffmpeg encoders; any other value is passed through as an
encoder name. The output container (file extension) is kept unchanged by
default; use --ext to override it. Generated files inside the output directory
are never used as inputs.
"""

from __future__ import annotations

import argparse
import os
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import mediapipeline as mp

logger = mp.logger

CodecOptions = Callable[[str, str], list[str]]

CODEC_PROFILES: dict[str, tuple[str, CodecOptions]] = {
    "h264": ("libx264", lambda crf, preset: ["-crf", crf, "-preset", preset]),
    "hevc": ("libx265", lambda crf, preset: ["-crf", crf, "-preset", preset]),
    "h265": ("libx265", lambda crf, preset: ["-crf", crf, "-preset", preset]),
    "vp9": ("libvpx-vp9", lambda crf, preset: ["-crf", crf, "-b:v", "0", "-row-mt", "1"]),
    "av1": ("libaom-av1", lambda crf, preset: ["-crf", crf, "-cpu-used", "4"]),
}

HARDWARE_PROFILES: dict[str, tuple[str, CodecOptions]] = {
    "h264": ("h264_nvenc", lambda crf, preset: ["-cq", crf, "-preset", "p4"]),
    "hevc": ("hevc_nvenc", lambda crf, preset: ["-cq", crf, "-preset", "p4"]),
    "h265": ("hevc_nvenc", lambda crf, preset: ["-cq", crf, "-preset", "p4"]),
    "av1": ("libsvtav1", lambda crf, preset: ["-crf", crf, "-preset", "8"]),
}

AUDIO_CONTAINERS = (
    (frozenset({".mp4", ".m4v", ".mov"}), frozenset({"aac", "alac", "mp3"}), "aac"),
    (frozenset({".webm"}), frozenset({"opus", "vorbis"}), "libopus"),
)


def resolve_encoder(name: str, hardware: bool, crf: str, preset: str) -> tuple[str, list[str]]:
    encoder, options = CODEC_PROFILES.get(name.lower(), (name, lambda *_: []))
    if hardware:
        profile = HARDWARE_PROFILES.get(name.lower())
        if profile and mp.encoder_available(profile[0]):
            return profile[0], profile[1](crf, preset)
        if profile:
            logger.warning("Hardware encoder %s unavailable; using %s", profile[0], encoder)
        else:
            logger.warning("No hardware profile for %s; using %s", name, encoder)
    return encoder, options(crf, preset)


def container_audio(requested: str, info: mp.MediaInfo, ext: str, target: str) -> str:
    """Force a compatible audio codec when stream copy would break the container."""
    audio = requested
    if info.has_audio and audio == "copy" and info.audio_codec:
        for extensions, supported, replacement in AUDIO_CONTAINERS:
            if ext in extensions and info.audio_codec not in supported:
                logger.warning(
                    "Audio codec %s is not supported in %s; using %s",
                    info.audio_codec, ext, replacement,
                )
                audio = replacement
                break
    if ext in {".mp4", ".m4v"} and target.lower() in {"vp9", "av1"}:
        logger.warning("%s in %s has limited player support; consider --ext .mkv", target, ext)
    return audio


def codec_profile(name: str, crf: str, preset: str) -> tuple[str, list[str]]:
    return resolve_encoder(name, False, crf, preset)


def output_for(video: str, output_dir: str, suffix: str, ext: str, roots: list[Path]) -> Path:
    path = Path(video)
    filename = f"{path.stem}{suffix}{ext or path.suffix}"
    if roots:
        for root in roots:
            try:
                relative = path.resolve().relative_to(root)
            except ValueError:
                continue
            return Path(output_dir) / Path(*relative.parts[:-1]) / filename
    return Path(output_dir) / filename


def convert_one(
    video: str,
    output: Path,
    encoder: str,
    options: list[str],
    audio_codec: str,
    overwrite: bool,
    skip_existing: bool,
    dry_run: bool,
    timeout: float,
    threads: int,
    two_pass: bool,
) -> None:
    if output.exists():
        if skip_existing:
            logger.info("Skipping existing output: %s", output)
            return
        if not overwrite:
            raise FileExistsError(f"output already exists: {output}")
    if output.resolve() == Path(video).resolve():
        raise ValueError(f"output would overwrite the input file: {video}")
    output.parent.mkdir(parents=True, exist_ok=True)

    info = mp.probe(video, timeout)
    if not info.width or not info.height:
        raise ValueError("input has no video stream")
    audio = container_audio(audio_codec, info, output.suffix.lower(), encoder)

    args = [
        "-hide_banner", "-v", "error",
        "-i", video,
        "-map", "0:v:0", "-map", "0:a?",
        "-c:v", encoder, *options,
        *mp.thread_args(threads),
        "-c:a", audio,
        "-map_metadata", "-1",
        *mp.faststart_args(output),
        "-y" if overwrite else "-n",
    ]

    if dry_run:
        logger.info("DRY RUN: ffmpeg %s", " ".join([*args, str(output)]))
        return

    def write(temp: str) -> None:
        if two_pass:
            with tempfile.TemporaryDirectory() as directory:
                passlog = str(Path(directory) / "passlog")
                mp.run(
                    "ffmpeg", *args, "-pass", "1", "-passlogfile", passlog,
                    "-f", "null", os.devnull, timeout=timeout,
                )
                mp.run(
                    "ffmpeg", *args, "-pass", "2", "-passlogfile", passlog,
                    temp, timeout=timeout,
                )
        else:
            mp.run("ffmpeg", *args, temp, timeout=timeout)

    mp.atomic_write(output, write, overwrite)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("inputs", nargs="+", help="video files and/or folders")
    parser.add_argument(
        "-f", "--format", required=True, dest="format",
        help="target video codec (h264, hevc, vp9, av1, or an ffmpeg encoder name)",
    )
    parser.add_argument("--audio", default=mp.DEFAULT_AUDIO_CODEC, help="audio codec/stream copy")
    parser.add_argument("--crf", default=mp.DEFAULT_CRF)
    parser.add_argument("--preset", default=mp.DEFAULT_PRESET)
    parser.add_argument("--output-dir", default=mp.DEFAULT_OUTPUT_DIR)
    parser.add_argument("--ext", default="", help="override the output container extension")
    parser.add_argument("--suffix", default=None, help="name suffix (default: -<format>)")
    parser.add_argument("--recursive", action="store_true", help="scan folders recursively")
    parser.add_argument("--workers", type=int, default=1, help="parallel conversions (0 = CPU count)")
    parser.add_argument("--threads", type=int, default=0, help="encoder threads (0 = auto budget)")
    parser.add_argument("--hardware", action="store_true", help="prefer NVENC/SVT-AV1 when available")
    parser.add_argument("--two-pass", action="store_true", help="two-pass encoding (VP9/AV1 quality)")
    parser.add_argument("--skip-existing", action="store_true", help="leave existing outputs alone")
    parser.add_argument("--no-overwrite", action="store_true")
    mp.add_common_args(parser)
    args = parser.parse_args(argv)

    if args.ext and not args.ext.startswith("."):
        args.ext = "." + args.ext
    if args.workers < 0:
        logger.error("--workers cannot be negative")
        return 1
    if args.threads < 0:
        logger.error("--threads cannot be negative")
        return 1

    mp.configure_logging(args.verbose, args.quiet)
    mp.install_signal_handlers()

    try:
        found = mp.discover_mixed(args.inputs, args.recursive, [args.output_dir])
        videos = [
            path for path in found if mp.media_type(path) == mp.MediaType.VIDEO
        ]
        for path in found:
            if mp.media_type(path) != mp.MediaType.VIDEO:
                logger.info("Skipping non-video file: %s", path)
        if not videos:
            raise ValueError("no video files found")

        roots = [Path(raw).resolve() for raw in args.inputs if Path(raw).is_dir()]
        suffix = args.suffix if args.suffix is not None else f"-{args.format.lower()}"
        encoder, options = resolve_encoder(args.format, args.hardware, args.crf, args.preset)
        tasks = [
            (video, output_for(video, args.output_dir, suffix, args.ext, roots))
            for video in videos
        ]

        workers = mp.worker_count(args.workers)
        threads = args.threads
        if workers > 1 and threads == 0:
            threads = max(1, (os.process_cpu_count() or 1) // workers)

        failures: list[str] = []
        failure_lock = threading.Lock()

        def work(task: tuple[str, Path]) -> None:
            video, output = task
            try:
                logger.info("Converting %s -> %s", video, output)
                convert_one(
                    video, output, encoder, options, args.audio,
                    not args.no_overwrite, args.skip_existing, args.dry_run,
                    args.timeout, threads, args.two_pass,
                )
            except Exception as exc:
                with failure_lock:
                    failures.append(f"{video}: {exc}")

        if workers == 1:
            for task in tasks:
                work(task)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                list(pool.map(work, tasks))

        if failures:
            for failure in failures:
                logger.error("%s", failure)
            return 1
        return 0
    except Exception as exc:
        logger.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
