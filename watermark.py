"""Generic CLI for the branded watermark presets.

Usage:
    python watermark.py --brand baggance
    python watermark.py --brand devansh --input originals --output-dir outputs
    python watermark.py --brand mobile --dry-run --workers 2
"""

from __future__ import annotations

import argparse

import brand
import mediapipeline as mp

logger = mp.logger


def build_job(args: argparse.Namespace, config: brand.BrandConfig) -> mp.Job:
    job = (
        mp.Job()
        .add_folders(args.input)
        .set_output_dir(args.output_dir)
        .set_overwrite(not args.no_overwrite)
        .set_skip_existing(args.skip_existing)
        .set_dry_run(args.dry_run)
        .set_workers(args.workers)
        .set_threads(args.threads)
        .set_timeout(args.timeout)
        .encoding(crf=args.crf, preset=args.preset)
        .set_recursive(config.recursive if args.recursive is None else args.recursive)
        .use(*config.steps)
    )
    if config.prefix:
        job.set_output_prefix(config.prefix)
    if config.use_pattern:
        job.set_output_pattern(mp.DEFAULT_NAME_PATTERN)
    return job


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--brand", required=True, choices=brand.BRAND_NAMES)
    parser.add_argument("--input", default="originals", help="input folder")
    parser.add_argument("--output-dir", default=mp.DEFAULT_OUTPUT_DIR)
    recursion = parser.add_mutually_exclusive_group()
    recursion.add_argument("--recursive", dest="recursive", action="store_true", default=None)
    recursion.add_argument("--no-recursive", dest="recursive", action="store_false")
    parser.add_argument("--crf", default=mp.DEFAULT_CRF)
    parser.add_argument("--preset", default=mp.DEFAULT_PRESET)
    parser.add_argument("--workers", type=int, default=1, help="parallel jobs (0 = CPU count)")
    parser.add_argument("--threads", type=int, default=0, help="encoder threads (0 = auto budget)")
    parser.add_argument("--skip-existing", action="store_true", help="leave existing outputs alone")
    parser.add_argument("--no-overwrite", action="store_true")
    mp.add_common_args(parser)
    args = parser.parse_args(argv)

    if args.workers < 0 or args.threads < 0:
        logger.error("--workers and --threads cannot be negative")
        return 1

    mp.configure_logging(args.verbose, args.quiet)
    mp.install_signal_handlers()

    try:
        config = brand.get_config(args.brand)
        build_job(args, config).exit_on_error()
        return 0
    except SystemExit as exc:
        return int(exc.code or 0)
    except Exception as exc:
        logger.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
