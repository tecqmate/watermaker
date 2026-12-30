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

Available presets come from the JSON files in `profiles/` (see
[Profiles](#profiles)). Both `watermark.py --brand <name>` and the GUI's brand
dropdown read that directory. The brand-specific scripts are thin wrappers
around `watermark.py`.

### Profiles

Profiles are plain JSON files in `profiles/`; the file name is the `--brand`
value. The Python CLI and an external GUI (for example VB6) read the same
files, so adding a profile needs **no Python code changes**:

1. Copy an existing `profiles/*.json` to `profiles/mybrand.json`.
2. Change `name`, `prefix`, `recursive`, `use_pattern`, and the `steps`.
3. Restart the GUI or CLI so it re-scans the directory.

**Shared config:** `profile_defaults.json` at the repository root holds the
`defaults`, `vars`, and `random` values common to every profile. A profile may
override any of them, and a step may override a profile default. Nothing needs
to be repeated across files. Typical shared entries are the font, box width and
colours, the mobile/square/logo geometry, and the animated random ranges.

Profiles use a deliberately compact format — write each field only once. A
step is a single-key object; the key is the step type (`c` Canvas, `s` Square,
`m` Mobile, `t` Text, `l` Logo — full names also work). Fields equal to a
default are omitted, so the common mobile step is just `{"m": {}}`:

```json
{
  "name": "mybrand",
  "defaults": {"t": {"font_size_expr": "w*0.05"}},
  "steps": [
    {"m": {}},
    {"t": {"value": " hello ", "x": "20", "y": "h-40"}}
  ]
}
```

**Variables.** `vars` are named strings referenced as `{name}` anywhere — in
steps, grid axes, other vars, and even whole cell matrices. `vars` and `random`
are merged from the shared config into each profile:

```json
{
  "vars": {"url": " youtube.com/@mychannel "},
  "steps": [{"t": {"value": "{url}", "x": "{center_x}", "y": "h*0.05"}}]
}
```
`{center_x}`, `{phone}` and `{grid3}` are already defined centrally, as are
`{amp}`, `{freq}`, `{bottom_amp}` and `{bottom_freq}` (inclusive `[min, max]`
ranges resolved with `rand_int` at load time). A profile overrides any of them:
fashluxee sets `"vars": {"phone": " +919503021689 "}` because its number
differs, then writes `"value": "{phone}"` like the other profiles.

**Arrays instead of repeated steps.** Any field may be an array; the step
expands into one step per item (arrays are zipped, scalars are copied):

```json
{"t": {"value": " sale ", "x": ["20", "w-100"], "y": ["20", "h-40"]}}
```
That produces two text steps at `(20, 20)` and `(w-100, h-40)`.

**Not a grid? Use point lists.** `at` expands one step into arbitrary
`[value, x, y]` points; all other fields (font, colour, box, shadow) are shared:

```json
{"t": {"at": [
  ["{phone}", "{center_x}", "h*0.02"],
  ["{text}", "20", "h-40"]
]}}
```
Rows can also be objects (to set extra fields per point) or a compact string
`"{phone}|{center_x}|h*0.02\n{text}|20|h-40"`. `order: "reverse"` or
`order: [1, 0]` reorders rows — and the same works on zipped arrays.

**Shadow pairs.** `"shadow": N` emits an offset copy (`+N` on x and y) followed
by the base copy for every entry — the common outline/drop-shadow pattern:

```json
{"t": {
  "value": " sale ",
  "box_color": [["black@1", "yellow"]],
  "shadow": 7
}}
```

**Coordinate grid + cell matrix.** Use `grid: [xs, ys]` for a cartesian layout.
A plain 1-D field array of length `len(ys)` is indexed by y. For per-cell
control use a matrix: a nested array, or a compact string where `\t`/`|`
separate columns and `\n`/`;` separate rows. Matrices are indexed `[y][x]`:

```json
{
  "vars": {"text": " Brand "},
  "steps": [{
    "t": {
      "grid": [["text_w", "{center_x}", "w-text_w*2"],
               ["h*0.02", "(h-text_h)/2", "h-text_h*2"]],
      "value": "{phone}\t{text}\t{phone}\n{text}\t{phone}\t{text}\n{phone}\t{text}\t{phone}",
      "order": "row"
    }
  }]
}
```
That places the phone number at the corners and centre, the brand text at the
edge centres — nine steps you can rearrange by editing one string. `order`
controls the **sequence** of those nine steps: `"column"` (default, x outer),
`"row"` (y outer), or an explicit array of `[x, y]` cell indices listing every
cell exactly once, e.g. `[[0,0], [1,0], [2,0], [0,1], ...]`. A `1xN` or `Nx1`
matrix broadcasts across the other axis, and `grid: {"x": [...], "y": [...]}`
also works. Any field (not just `value`) can be a matrix.

The shipped grid profiles use the shared `{grid3}` matrix with `order: "row"`;
override `vars.text` per profile to change the brand text. The older
`{"type": "Text", ...}` step form is still accepted. `profiles.schema.json`
documents the full field list.

`baggance` went from 138 lines in the original verbose format to 15 with shared
config and a matrix grid.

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

### Split

```powershell
python split.py clip.mp4 --seconds 30
python split.py originals --minutes 2 --recursive --workers 2
python split.py clip.mp4 -s 45 --copy
```

Splits each video into parts of `--seconds` or `--minutes`, named
`<original_filename>_part_#_of_total.ext` (for example
`clip_part_1_of_4.mp4` … `clip_part_4_of_4.mp4`). The number of parts is
calculated from the probed duration, so the last part may be shorter.

- Default mode re-encodes for frame-accurate cuts (`--crf`, `--preset`)
- `--copy` uses fast stream copy; cuts happen at keyframes, so lengths are approximate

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

A tkinter front-end for the five CLIs is included:

```powershell
python gui.py
```

Add files and folders to the input list, pick an operation, then use
**Preview command** to check the generated command line before **Run**.
Operation-specific and common options (output directory, workers, recursion,
dry run, and so on) are exposed as controls. Jobs run on a worker thread so the
window stays responsive; **Cancel** terminates the active process and its
ffmpeg children. Output is streamed into the log panel.

GUI state is persisted in `settings.json` (see `settings.example.json` for the
template). Both the Python GUI and an external GUI can read or write that file;
corrupt or missing values fall back to the template defaults.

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
