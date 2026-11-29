# Video watermaker / media pipeline

Batch video and image processing built on `ffmpeg` and `ffprobe`, with a small
Python API (`mediapipeline.py`) and ready-to-run CLI scripts.

## Requirements

- Python 3.13+ (uses `ExceptionGroup` and `os.process_cpu_count()`)
- `ffmpeg` and `ffprobe` on `PATH`
- Pillow (only needed for prerendered text overlays): `pip install pillow`
- `tkinter` for the GUI (included with Python on Windows; on Linux install
  `python3-tk`)

## Scripts

All scripts accept single files, folders, or a mix of both. Folders are scanned
non-recursively by default; add `--recursive` to include subfolders. Generated
files inside the output directory are excluded from folder scans (explicitly
named files are always used).

### Watermark presets

```powershell
python mobile.py                       # default: scan .\originals -> .\outputs
python mobile.py --input clips --output-dir results --recursive
python devansh.py --workers 0 --skip-existing
python watermark.py --brand baggance --dry-run
```

Available presets: `arvind`, `baggance`, `devansh`, `fashluxee`, `mobile`,
`opulent`, `replica`, `tecqmate`. The brand-specific scripts are thin wrappers
around `watermark.py`; shared configs live in `brand.py`.

### Concatenate

```powershell
python concat.py a.mp4 b.mp4 -o outputs/joined.mp4
python concat.py originals --recursive
```

Explicit files form one group; each folder forms its own group. Stream copy is
the default. Clips are probed first and re-encoded automatically when streams
differ (dimensions, codec, pixel format, frame rate, rotation, or audio).

- `--reencode` always re-encode; `--no-auto-reencode` force stream copy
- `--skip-checks` skip the ffprobe compatibility pass
- `-o/--output` single output path (only valid with one group)

### Convert codec

```powershell
python convert.py clip.mp4 --format hevc
python convert.py originals -f vp9 --recursive --workers 4
python convert.py clip.mp4 -f av1 --hardware --two-pass --ext mkv
```

`--format` is a video codec: `h264`, `hevc`/`h265`, `vp9`, `av1`, or any ffmpeg
encoder name. Video is always re-encoded. The output container is unchanged
unless `--ext` is given. Audio stream copy is replaced with a compatible codec
when the container would not support it (for example PCM in MP4).

- `--hardware` prefer `h264_nvenc`, `hevc_nvenc`, or `libsvtav1`, with fallback
- `--two-pass` two-pass encoding for VP9/AV1 quality
- `--workers 0` use all CPUs; `--threads` caps per-job encoder threads

### Trim and crop

```powershell
python trimcrop.py clip.mp4 --start 5 --end 12
python trimcrop.py originals --duration 10 --crop 1080:1350 --recursive
python trimcrop.py a.mp4 b.mp4 --aspect 9:16 --workers 2
```

Trimming uses stream copy when the start time is on a keyframe and falls back
to a frame-accurate re-encode otherwise. Cropping always re-encodes.

- `--crop W:H[:X:Y]` uses ffmpeg crop syntax; `X`/`Y` default to center
- `--aspect W:H` center-crops to a ratio
- `--copy` force stream copy, `--accurate` force re-encode
- `--start`, `--end`, and `--duration` select the time range

### Common flags

All CLIs support:

- `-q/--quiet`, `-v/--verbose` logging control
- `--timeout SECONDS` per-process timeout (`0` = none)
- `--dry-run` print planned commands without writing anything
- `--skip-existing` leave existing outputs alone
- `--no-overwrite` fail instead of replacing existing outputs
- `--workers N` parallel jobs (`0` = CPU count), `--threads N` encoder threads

Running without arguments is safe: failures are logged to stderr and the
process exits with status 1. `Ctrl+C` terminates active ffmpeg children.

## GUI

A tkinter front-end for the four CLIs is included:

```powershell
python gui.py
```

Add files and folders to the input list, pick an operation, then use
**Preview command** to check the generated command line before **Run**.
Operation-specific and common options (output directory, workers, recursion,
dry run, and so on) are exposed as controls. Jobs run on a worker thread so the
window stays responsive; **Cancel** terminates the active process and its
ffmpeg children. Output is streamed into the log panel.

## Python API

```python
import mediapipeline as mp

results, error = (
    mp.Job()
    .add_file("originals/clip.mp4")
    .add_folder("more-clips")
    .set_output_dir("outputs")
    .set_workers(2)
    .set_threads(2)
    .use(
        mp.Mobile(background="0xffffff"),
        mp.Text(value="watermark", font_file="Arimo-Bold.ttf",
                font_size_expr="w*0.05", x="20", y="h-40"),
        mp.Logo(path="logo.png", scale="0.2"),
    )
    .run()
)
if error:
    raise error
```

`Job.exit_on_error()` is a convenience that runs the job and raises
`SystemExit(1)` on any failure. `Job.set_dry_run(True)` logs the equivalent
`ffmpeg` commands without creating files.

Steps: `Canvas`, `Square`, `Mobile`, `Text`, `Logo`. `Text(prerender=True)`
renders the text once to a cached transparent PNG and overlays it with the
same animated position expressions, avoiding per-frame glyph rasterization
(requires Pillow). In the `devansh` and `tecqmate` presets this is enabled by
default.

Helpers: `probe()`, `has_audio()`, `image_dimensions()`, `extract_audio()`,
`mute_video()`, `audio_to_wav()`, `add_audio()`, `compatibility_issues()`,
`encoder_available()`, `configure_logging()`.

## Tests

```powershell
python -m unittest discover -s tests
```

The suite uses only the standard library plus Pillow. Tests that need
`ffmpeg`/`ffprobe` are skipped automatically if the tools are unavailable.

## Notes

- Outputs are written atomically: a hidden sibling temp file is replaced (or
  hard-linked when overwriting is disabled) only after ffmpeg succeeds.
- MP4/M4V outputs get `-movflags +faststart`.
- Image dimensions are read from PNG/JPEG/BMP headers before falling back to
  ffprobe, which avoids a subprocess in the common case.
- `rand_int(min, max)` is inclusive of both endpoints.
