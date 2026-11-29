"""Trim and/or crop videos with the same input conventions as the other scripts.

Usage:
    python trimcrop.py clip.mp4 --start 5 --end 12
    python trimcrop.py originals\\ --duration 10 --crop 1080:1350 --recursive
    python trimcrop.py a.mp4 b.mp4 --aspect 9:16 --workers 2

Trimming uses stream copy when the start time lands on a keyframe and falls
back to a frame-accurate re-encode otherwise. Cropping always re-encodes.
"""

from __future__ import annotations

import argparse
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mediapipeline as mp

logger = mp.logger

CROP_RE = re.compile(r"^(\d+):(\d+)(?::(-?\d+):(-?\d+))?$")
ASPECT_RE = re.compile(r"^(\d+):(\d+)$")


def keyframe_offset(path: str, start: float, timeout: float) -> float | None:
    """Distance from ``start`` to the nearest keyframe, or None if unknown."""
    begin = max(0.0, start - 1.0)
    query = f"{begin:.3f}%+2"
    try:
        data = mp.output_of(
            "ffprobe", "-v", "error",
            "-select_streams", "v:0", "-skip_frame", "nokey",
            "-show_entries", "frame=best_effort_timestamp_time",
            "-of", "csv=p=0", "-read_intervals", query,
            path, timeout=timeout,
        )
    except Exception:
        return None
    times = [float(line.split(",")[0]) for line in data.splitlines() if line.strip()]
    if not times:
        return None
    return min(abs(value - start) for value in times)


def crop_expression(width: int, height: int, crop: str, aspect: str) -> str:
    if crop and aspect:
        raise ValueError("use either --crop or --aspect, not both")

    if crop:
        match = CROP_RE.match(crop)
        if not match:
            raise ValueError("--crop must be W:H[:X:Y]")
        out_w, out_h = int(match.group(1)), int(match.group(2))
        x, y = match.group(3), match.group(4)
        if out_w <= 0 or out_h <= 0:
            raise ValueError("crop width and height must be positive")
    elif aspect:
        match = ASPECT_RE.match(aspect)
        if not match:
            raise ValueError("--aspect must be W:H")
        ratio_w, ratio_h = int(match.group(1)), int(match.group(2))
        if ratio_w <= 0 or ratio_h <= 0:
            raise ValueError("aspect values must be positive")
        ratio = ratio_w / ratio_h
        if width / height > ratio:
            out_h = height
            out_w = int(height * ratio)
        else:
            out_w = width
            out_h = int(width / ratio)
        x = y = None
    else:
        return ""

    out_w -= out_w % 2
    out_h -= out_h % 2
    if out_w <= 0 or out_h <= 0:
        raise ValueError("crop result would be empty")
    if out_w > width or out_h > height:
        raise ValueError(f"crop {out_w}x{out_h} exceeds input {width}x{height}")

    x_expr = x if x is not None else "(iw-ow)/2"
    y_expr = y if y is not None else "(ih-oh)/2"
    return f"crop={out_w}:{out_h}:{x_expr}:{y_expr}"


def trimcrop_one(
    video: str,
    output: Path,
    start: float,
    duration: float,
    crop_filter: str,
    aspect: str,
    force_mode: str,
    crf: str,
    preset: str,
    overwrite: bool,
    skip_existing: bool,
    dry_run: bool,
    timeout: float,
    threads: int,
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
    crop = crop_expression(info.width, info.height, crop_filter, aspect)

    copy_possible = start == 0 or (
        (offset := keyframe_offset(video, start, timeout)) is not None and offset <= 0.05
    )
    if force_mode == "accurate" or crop:
        copy = False
    elif force_mode == "copy":
        copy = True
    else:
        copy = copy_possible
    if force_mode == "copy" and crop:
        logger.warning("Cropping requires re-encoding; ignoring --copy")

    args = ["-hide_banner", "-v", "error"]
    if start > 0:
        args.extend(["-ss", f"{start:g}"])
    args.extend(["-i", video])
    if duration > 0:
        args.extend(["-t", f"{duration:g}"])
    args.extend(["-map", "0:v:0", "-map", "0:a?"])

    if copy and not crop:
        args.extend(["-c", "copy"])
    else:
        if crop:
            args.extend(["-vf", crop])
        args.extend([
            "-c:v", mp.DEFAULT_VIDEO_CODEC,
            "-crf", crf,
            "-preset", preset,
            "-c:a", "aac",
        ])
        args.extend(mp.thread_args(threads))

    args.extend(["-map_metadata", "-1"])
    args.extend(mp.faststart_args(output))
    args.append("-y" if overwrite else "-n")

    mode = "stream copy" if copy and not crop else "re-encode"
    logger.info("Trimming %s -> %s (%s)", video, output, mode)
    if dry_run:
        logger.info("DRY RUN: ffmpeg %s", " ".join([*args, str(output)]))
        return

    def write(temp: str) -> None:
        mp.run("ffmpeg", *args, temp, timeout=timeout)

    mp.atomic_write(output, write, overwrite)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("inputs", nargs="+", help="video files and/or folders")
    parser.add_argument("--start", type=float, default=0.0, help="start time in seconds")
    parser.add_argument("--end", type=float, default=None, help="end time in seconds")
    parser.add_argument("--duration", type=float, default=None, help="clip length in seconds")
    parser.add_argument("--crop", default="", help="crop W:H[:X:Y] (center if X/Y omitted)")
    parser.add_argument("--aspect", default="", help="center-crop to W:H ratio")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--copy", dest="force_mode", action="store_const", const="copy",
                       help="force stream copy even if the cut is inaccurate")
    group.add_argument("--accurate", dest="force_mode", action="store_const", const="accurate",
                       help="force frame-accurate re-encode")
    parser.set_defaults(force_mode="auto")
    parser.add_argument("--crf", default=mp.DEFAULT_CRF)
    parser.add_argument("--preset", default=mp.DEFAULT_PRESET)
    parser.add_argument("--output-dir", default=mp.DEFAULT_OUTPUT_DIR)
    parser.add_argument("--suffix", default="-trimcrop", help="output name suffix")
    parser.add_argument("--recursive", action="store_true", help="scan folders recursively")
    parser.add_argument("--workers", type=int, default=1, help="parallel jobs (0 = CPU count)")
    parser.add_argument("--threads", type=int, default=0, help="encoder threads (0 = auto budget)")
    parser.add_argument("--skip-existing", action="store_true", help="leave existing outputs alone")
    parser.add_argument("--no-overwrite", action="store_true")
    mp.add_common_args(parser)
    args = parser.parse_args(argv)

    if args.start < 0:
        logger.error("--start cannot be negative")
        return 1
    if args.workers < 0 or args.threads < 0:
        logger.error("--workers and --threads cannot be negative")
        return 1
    if args.duration is not None and args.end is not None:
        logger.error("use either --duration or --end, not both")
        return 1

    duration = 0.0
    if args.duration is not None:
        duration = args.duration
    elif args.end is not None:
        if args.end <= args.start:
            logger.error("--end must be greater than --start")
            return 1
        duration = args.end - args.start
    if duration < 0:
        logger.error("--duration cannot be negative")
        return 1
    if args.start == 0 and duration == 0 and not args.crop and not args.aspect:
        logger.error("specify --start, --end, --duration, --crop or --aspect")
        return 1
    if args.crop and args.aspect:
        logger.error("use either --crop or --aspect, not both")
        return 1

    mp.configure_logging(args.verbose, args.quiet)
    mp.install_signal_handlers()

    try:
        found = mp.discover_mixed(args.inputs, args.recursive, [args.output_dir])
        videos = [path for path in found if mp.media_type(path) == mp.MediaType.VIDEO]
        if not videos:
            raise ValueError("no video files found")

        roots = [Path(raw).resolve() for raw in args.inputs if Path(raw).is_dir()]
        tasks = []
        for video in videos:
            path = Path(video)
            name = f"{path.stem}{args.suffix}{path.suffix}"
            if roots:
                for root in roots:
                    try:
                        relative = path.resolve().relative_to(root)
                    except ValueError:
                        continue
                    output = Path(args.output_dir) / Path(*relative.parts[:-1]) / name
                    break
                else:
                    output = Path(args.output_dir) / name
            else:
                output = Path(args.output_dir) / name
            tasks.append((video, output))

        workers = mp.worker_count(args.workers)
        threads = args.threads
        if workers > 1 and threads == 0:
            threads = max(1, (os.process_cpu_count() or 1) // workers)

        failures: list[str] = []
        failure_lock = threading.Lock()

        def work(task: tuple[str, Path]) -> None:
            video, output = task
            try:
                trimcrop_one(
                    video, output, args.start, duration, args.crop, args.aspect,
                    args.force_mode, args.crf, args.preset,
                    not args.no_overwrite, args.skip_existing, args.dry_run,
                    args.timeout, threads,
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
