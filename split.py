"""Split videos into fixed-length parts.

Usage:
    python split.py clip.mp4 --seconds 30
    python split.py originals\\ --minutes 2 --recursive
    python split.py a.mp4 b.mp4 -s 45 --copy --workers 2

Each input produces ``<stem>_part_<n>_of_<total><ext>`` files in the output
directory, where ``total`` is the number of parts of that input. Accurate mode
(default) re-encodes so every part has the requested length; ``--copy`` is a
fast keyframe-based stream copy, so cut points and part lengths are approximate.
Generated files inside the output directory are never used as inputs.
"""

from __future__ import annotations

import argparse
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import mediapipeline as mp

logger = mp.logger

# Tolerance for float rounding when duration is an exact multiple of the part length.
_EPSILON = 1e-6


@dataclass(frozen=True)
class PartTask:
    video: str
    index: int
    total: int
    start: float
    duration: float
    output: Path


def part_seconds(seconds: float | None, minutes: float | None) -> float:
    """Return the part length in seconds from --seconds or --minutes."""
    if seconds is not None and minutes is not None:
        raise ValueError("use either --seconds or --minutes, not both")
    if minutes is not None:
        length = minutes * 60.0
    elif seconds is not None:
        length = seconds
    else:
        raise ValueError("specify --seconds or --minutes")
    if not math.isfinite(length) or length <= 0:
        raise ValueError("part length must be a positive finite number")
    return length


def part_count(duration: float, length: float) -> int:
    """Number of parts needed to cover ``duration`` in chunks of ``length``."""
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("cannot determine input duration")
    return max(1, math.ceil((duration - _EPSILON) / length))


def part_filename(video: str, index: int, total: int) -> str:
    """Build ``original_filename_part_#_of_total.ext``."""
    path = Path(video)
    return f"{path.stem}_part_{index}_of_{total}{path.suffix}"


def output_for(
    video: str, index: int, total: int,
    output_dir: str, roots: list[Path],
) -> Path:
    """Preserve the folder's relative subpath when splitting a folder."""
    path = Path(video)
    filename = part_filename(video, index, total)
    for root in roots:
        try:
            relative = path.resolve().relative_to(root)
        except ValueError:
            continue
        return Path(output_dir) / Path(*relative.parts[:-1]) / filename
    return Path(output_dir) / filename


def build_tasks(
    videos: list[str],
    length: float,
    output_dir: str,
    roots: list[Path],
    timeout: float,
) -> list[PartTask]:
    """Probe each input once and plan every part with its start and length."""
    tasks: list[PartTask] = []
    for video in videos:
        info = mp.probe(video, timeout)
        if not info.width or not info.height:
            raise ValueError("input has no video stream")
        total = part_count(info.duration, length)
        for index in range(1, total + 1):
            start = (index - 1) * length
            chunk = min(length, max(0.0, info.duration - start))
            tasks.append(PartTask(
                video=video,
                index=index,
                total=total,
                start=start,
                duration=chunk,
                output=output_for(video, index, total, output_dir, roots),
            ))
    return tasks


def build_args(
    task: PartTask,
    copy: bool,
    crf: str,
    preset: str,
    overwrite: bool,
    threads: int,
) -> list[str]:
    args = [
        "-hide_banner", "-v", "error",
        "-ss", f"{task.start:g}",
        "-i", task.video,
        "-t", f"{task.duration:g}",
        "-map", "0:v:0", "-map", "0:a?",
    ]
    if copy:
        args.extend(["-c", "copy"])
    else:
        args.extend([
            "-c:v", mp.DEFAULT_VIDEO_CODEC,
            "-crf", crf,
            "-preset", preset,
            "-c:a", "aac",
        ])
        args.extend(mp.thread_args(threads))
    args.extend(["-map_metadata", "-1"])
    args.extend(mp.faststart_args(task.output))
    args.append("-y" if overwrite else "-n")
    return args


def split_one(
    task: PartTask,
    copy: bool,
    crf: str,
    preset: str,
    overwrite: bool,
    skip_existing: bool,
    dry_run: bool,
    timeout: float,
    threads: int,
) -> None:
    output = task.output
    if output.exists():
        if skip_existing:
            logger.info("Skipping existing output: %s", output)
            return
        if not overwrite:
            raise FileExistsError(f"output already exists: {output}")
    if output.resolve() == Path(task.video).resolve():
        raise ValueError(f"output would overwrite the input file: {task.video}")
    output.parent.mkdir(parents=True, exist_ok=True)

    args = build_args(task, copy, crf, preset, overwrite, threads)
    mode = "stream copy" if copy else "re-encode"
    logger.info(
        "Splitting %s (part %d/%d) -> %s (%s)",
        task.video, task.index, task.total, output, mode,
    )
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
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("-s", "--seconds", type=float, help="part length in seconds")
    group.add_argument("-m", "--minutes", type=float, help="part length in minutes")
    parser.add_argument("--copy", action="store_true",
                        help="stream copy instead of frame-accurate re-encode (approximate cuts)")
    parser.add_argument("--crf", default=mp.DEFAULT_CRF)
    parser.add_argument("--preset", default=mp.DEFAULT_PRESET)
    parser.add_argument("--output-dir", default=mp.DEFAULT_OUTPUT_DIR)
    parser.add_argument("--recursive", action="store_true", help="scan folders recursively")
    parser.add_argument("--workers", type=int, default=1, help="parallel parts (0 = CPU count)")
    parser.add_argument("--threads", type=int, default=0, help="encoder threads (0 = auto budget)")
    parser.add_argument("--skip-existing", action="store_true", help="leave existing outputs alone")
    parser.add_argument("--no-overwrite", action="store_true")
    mp.add_common_args(parser)
    args = parser.parse_args(argv)

    mp.configure_logging(args.verbose, args.quiet)
    if args.workers < 0 or args.threads < 0:
        logger.error("--workers and --threads cannot be negative")
        return 1

    try:
        length = part_seconds(args.seconds, args.minutes)
        found = mp.discover_mixed(args.inputs, args.recursive, [args.output_dir])
        videos = [path for path in found if mp.media_type(path) == mp.MediaType.VIDEO]
        for path in found:
            if mp.media_type(path) != mp.MediaType.VIDEO:
                logger.info("Skipping non-video file: %s", path)
        if not videos:
            raise ValueError("no video files found")

        roots = [Path(raw).resolve() for raw in args.inputs if Path(raw).is_dir()]
        tasks = build_tasks(videos, length, args.output_dir, roots, args.timeout)

        workers = mp.worker_count(args.workers)
        threads = args.threads
        if workers > 1 and threads == 0:
            threads = max(1, (os.process_cpu_count() or 1) // workers)

        failures: list[str] = []
        failure_lock = threading.Lock()

        def work(task: PartTask) -> None:
            try:
                split_one(
                    task, args.copy, args.crf, args.preset,
                    not args.no_overwrite, args.skip_existing, args.dry_run,
                    args.timeout, threads,
                )
            except Exception as exc:
                with failure_lock:
                    failures.append(f"{task.video} (part {task.index}): {exc}")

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
