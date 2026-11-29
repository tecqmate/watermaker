"""Concatenate videos into one output per input group.

Usage:
    python concat.py a.mp4 b.mp4 [-o outputs/joined.mp4]
    python concat.py originals\\ [--recursive] [--reencode]
    python concat.py a.mp4 b.mp4 originals\\ [--recursive]

Explicit file arguments form one group; each folder forms its own group.
Stream copy is the default (fast). Clips are probed first and automatically
re-encoded when their streams differ; --no-auto-reencode forces stream copy.
Generated files inside the output directory are never used as inputs.
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

import mediapipeline as mp

logger = mp.logger


def build_groups(
    inputs: list[str], recursive: bool, exclude: list[Path]
) -> list[tuple[str, list[str]]]:
    for raw in inputs:
        if not Path(raw).exists():
            raise FileNotFoundError(f"input {raw!r}: no such file")

    file_args = [raw for raw in inputs if Path(raw).is_file()]
    folder_args = [raw for raw in inputs if Path(raw).is_dir()]

    groups: list[tuple[str, list[str]]] = []
    if file_args:
        videos = [
            path for path in mp.discover_inputs(file_args, [], False)
            if mp.media_type(path) == mp.MediaType.VIDEO
        ]
        if not videos:
            raise ValueError("no video files found in the file arguments")
        groups.append((Path(videos[0]).stem, videos))

    for folder in folder_args:
        root = Path(folder).resolve()
        local_exclude = [
            path for path in exclude if path != root and root in path.parents
        ]
        videos = [
            path for path in mp.discover_inputs([], [folder], recursive, local_exclude)
            if mp.media_type(path) == mp.MediaType.VIDEO
        ]
        if not videos:
            logger.info("Skipping %r: no video files found", folder)
            continue
        groups.append((root.name, videos))

    if not groups:
        raise ValueError("no video files found")
    return groups


def choose_reencode(
    videos: list[str], force: bool, auto: bool, checks: bool, timeout: float
) -> bool:
    if force:
        return True
    if not checks or len(videos) < 2:
        return False

    try:
        infos = [mp.probe(video, timeout) for video in videos]
    except Exception as exc:
        logger.warning("Could not probe inputs (%s)", exc)
        return auto

    issues = mp.compatibility_issues(infos)
    if not issues:
        return False
    for issue in issues:
        logger.warning("%s", issue)
    if auto:
        logger.warning(
            "Re-encoding for compatibility; use --no-auto-reencode to force stream copy"
        )
        return True
    return False


def concat_group(
    videos: list[str],
    output: Path,
    reencode: bool,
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
    if output.resolve() in {Path(video).resolve() for video in videos}:
        raise ValueError(f"output would overwrite an input file: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(
        "w", suffix=".txt", delete=False, encoding="utf-8"
    ) as handle:
        for video in videos:
            escaped = Path(video).resolve().as_posix().replace("'", "'\\''")
            handle.write(f"file '{escaped}'\n")
        list_path = handle.name

    try:
        args = [
            "-hide_banner", "-v", "error",
            "-f", "concat", "-safe", "0", "-i", list_path,
            "-map", "0:v:0", "-map", "0:a?",
        ]
        if reencode:
            args.extend([
                "-c:v", mp.DEFAULT_VIDEO_CODEC,
                "-crf", crf,
                "-preset", preset,
                "-c:a", "aac",
            ])
            args.extend(mp.thread_args(threads))
        else:
            args.extend(["-c", "copy"])
        args.extend(["-map_metadata", "-1"])
        args.extend(mp.faststart_args(output))
        args.append("-y" if overwrite else "-n")

        if dry_run:
            logger.info("DRY RUN: ffmpeg %s", " ".join([*args, str(output)]))
            return

        def write(temp: str) -> None:
            mp.run("ffmpeg", *args, temp, timeout=timeout)

        mp.atomic_write(output, write, overwrite)
    finally:
        Path(list_path).unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("inputs", nargs="+", help="video files and/or folders")
    parser.add_argument("-o", "--output", help="single output path (only with one group)")
    parser.add_argument("--output-dir", default=mp.DEFAULT_OUTPUT_DIR)
    parser.add_argument("--recursive", action="store_true", help="scan folders recursively")
    parser.add_argument(
        "--reencode", action="store_true",
        help="always re-encode with libx264/aac instead of stream copy",
    )
    parser.add_argument(
        "--no-auto-reencode", action="store_true",
        help="keep stream copy even when clips have incompatible streams",
    )
    parser.add_argument(
        "--skip-checks", action="store_true",
        help="skip the ffprobe compatibility pass (faster, less safe)",
    )
    parser.add_argument("--crf", default=mp.DEFAULT_CRF)
    parser.add_argument("--preset", default=mp.DEFAULT_PRESET)
    parser.add_argument("--threads", type=int, default=0, help="encoder threads (0 = auto)")
    parser.add_argument("--skip-existing", action="store_true", help="leave existing outputs alone")
    parser.add_argument("--no-overwrite", action="store_true")
    mp.add_common_args(parser)
    args = parser.parse_args(argv)

    if args.threads < 0:
        logger.error("--threads cannot be negative")
        return 1

    mp.configure_logging(args.verbose, args.quiet)
    mp.install_signal_handlers()

    try:
        exclude = [Path(args.output_dir).resolve()]
        if args.output:
            exclude.append(Path(args.output).resolve())
        groups = build_groups(args.inputs, args.recursive, exclude)
        if args.output and len(groups) != 1:
            raise ValueError("-o/--output requires exactly one input group")

        for name, videos in groups:
            if len(videos) < 2:
                logger.warning("Group %r has one video; copying it as-is", name)
            output = (
                Path(args.output) if args.output
                else Path(args.output_dir) / f"concat-{name}{Path(videos[0]).suffix}"
            )
            if output.exists() and args.skip_existing:
                logger.info("Skipping existing output: %s", output)
                continue
            reencode = choose_reencode(
                videos,
                args.reencode,
                not args.no_auto_reencode,
                not args.skip_checks,
                args.timeout,
            )
            mode = "re-encode" if reencode else "stream copy"
            logger.info("Concatenating %d video(s) -> %s (%s)", len(videos), output, mode)
            concat_group(
                videos, output, reencode, args.crf, args.preset,
                not args.no_overwrite, args.skip_existing, args.dry_run,
                args.timeout, args.threads,
            )
        return 0
    except Exception as exc:
        logger.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
