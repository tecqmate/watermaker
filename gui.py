"""Tkinter GUI front-end for the existing media CLI scripts.

Launch with ``python gui.py``.  The GUI only builds command lines and runs the
already-tested scripts; it does not duplicate any ffmpeg logic.  Jobs run on a
worker thread, so the window stays responsive and the Cancel button terminates
the active child process.
"""

from __future__ import annotations

import math
import os
import queue
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import brand
import mediapipeline as mp
import settings

SCRIPT_DIR = Path(__file__).resolve().parent
OPERATIONS = {
    "Watermark": "watermark.py",
    "Concat": "concat.py",
    "Convert": "convert.py",
    "Trim / Crop": "trimcrop.py",
    "Split": "split.py",
}
VIDEO_TYPES = (
    ("Media files", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.mpeg *.mpg "
                    "*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff"),
    ("All files", "*.*"),
)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def terminate_process_tree(proc: subprocess.Popen[Any]) -> None:
    """Stop a CLI process and any ffmpeg children it started."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                check=False,
            )
            return
        except OSError:
            pass
    proc.terminate()


def add_value(args: list[str], flag: str, value: Any) -> None:
    """Append ``flag value`` unless the value is empty.

    Values starting with ``-`` use ``flag=value`` so argparse does not mistake
    them for another option (for example ``--suffix=-trimcrop``).
    """
    if value is None:
        return
    text = str(value).strip()
    if not text:
        return
    if text.startswith("-"):
        args.append(f"{flag}={text}")
    else:
        args.extend([flag, text])


def add_flag(args: list[str], enabled: Any, flag: str) -> None:
    if enabled:
        args.append(flag)


def _common_flags(args: list[str], opts: dict[str, Any]) -> None:
    add_flag(args, opts.get("skip_existing"), "--skip-existing")
    add_flag(args, opts.get("no_overwrite"), "--no-overwrite")
    add_flag(args, opts.get("dry_run"), "--dry-run")
    add_flag(args, opts.get("quiet"), "--quiet")
    add_flag(args, opts.get("verbose"), "--verbose")


def _watermark_folders(paths: list[str]) -> list[str]:
    """watermark.py accepts folders, so map files to their parent folders."""
    folders: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        path = Path(raw)
        folder = path if path.is_dir() else path.parent
        key = str(folder.resolve()) if folder.exists() else str(folder)
        if key not in seen:
            seen.add(key)
            folders.append(str(folder))
    return folders


def build_commands(
    operation: str, paths: list[str], opts: dict[str, Any]
) -> list[list[str]]:
    """Return the CLI commands the GUI would run.

    Validation that affects command construction lives here so it can be unit
    tested without creating a GUI.  Remaining validation is left to the CLI.
    """
    if operation not in OPERATIONS:
        raise ValueError(f"unknown operation: {operation}")
    if not paths:
        raise ValueError("add at least one input file or folder")

    python = sys.executable
    script = str(SCRIPT_DIR / OPERATIONS[operation])
    base = [python, script]
    recursive = bool(opts.get("recursive"))

    if operation == "Watermark":
        folders = _watermark_folders(paths)
        if not folders:
            raise ValueError("no input folders found")
        commands: list[list[str]] = []
        for folder in folders:
            args = base + [
                "--brand", str(opts.get("brand") or "mobile"),
                "--input", folder,
            ]
            add_value(args, "--output-dir", opts.get("output_dir"))
            add_value(args, "--crf", opts.get("crf"))
            add_value(args, "--preset", opts.get("preset"))
            add_value(args, "--workers", opts.get("workers"))
            add_value(args, "--threads", opts.get("threads"))
            add_value(args, "--timeout", opts.get("timeout"))
            args.append("--recursive" if recursive else "--no-recursive")
            _common_flags(args, opts)
            commands.append(args)
        return commands

    if operation == "Concat":
        args = base + list(paths)
        add_value(args, "--output", opts.get("output"))
        add_value(args, "--output-dir", opts.get("output_dir"))
        add_value(args, "--crf", opts.get("crf"))
        add_value(args, "--preset", opts.get("preset"))
        add_value(args, "--threads", opts.get("threads"))
        add_value(args, "--timeout", opts.get("timeout"))
        add_flag(args, recursive, "--recursive")
        add_flag(args, opts.get("reencode"), "--reencode")
        add_flag(args, opts.get("no_auto_reencode"), "--no-auto-reencode")
        add_flag(args, opts.get("skip_checks"), "--skip-checks")
        _common_flags(args, opts)
        return [args]

    if operation == "Convert":
        fmt = str(opts.get("format") or "").strip()
        if not fmt:
            raise ValueError("choose a target format")
        ext = str(opts.get("ext") or "").strip()
        if ext and not ext.startswith("."):
            ext = "." + ext
        args = base + list(paths) + ["--format", fmt]
        add_value(args, "--ext", ext)
        add_value(args, "--audio", opts.get("audio"))
        add_value(args, "--crf", opts.get("crf"))
        add_value(args, "--preset", opts.get("preset"))
        add_value(args, "--output-dir", opts.get("output_dir"))
        add_value(args, "--workers", opts.get("workers"))
        add_value(args, "--threads", opts.get("threads"))
        add_value(args, "--timeout", opts.get("timeout"))
        add_flag(args, recursive, "--recursive")
        add_flag(args, opts.get("hardware"), "--hardware")
        add_flag(args, opts.get("two_pass"), "--two-pass")
        _common_flags(args, opts)
        return [args]

    if operation == "Split":
        unit = str(opts.get("unit") or "seconds").strip().lower()
        if unit not in {"seconds", "minutes"}:
            raise ValueError("Split unit must be Seconds or Minutes")
        raw_length = str(opts.get("length") or "").strip()
        try:
            length = float(raw_length)
        except ValueError as exc:
            raise ValueError("Split length must be a positive number") from exc
        if not math.isfinite(length) or length <= 0:
            raise ValueError("Split length must be a positive number")
        args = base + list(paths) + [f"--{unit}", f"{length:g}"]
        add_flag(args, opts.get("copy"), "--copy")
        add_value(args, "--crf", opts.get("crf"))
        add_value(args, "--preset", opts.get("preset"))
        add_value(args, "--output-dir", opts.get("output_dir"))
        add_value(args, "--workers", opts.get("workers"))
        add_value(args, "--threads", opts.get("threads"))
        add_value(args, "--timeout", opts.get("timeout"))
        add_flag(args, recursive, "--recursive")
        _common_flags(args, opts)
        return [args]

    # Trim / Crop
    start = str(opts.get("start") or "").strip()
    end = str(opts.get("end") or "").strip()
    duration = str(opts.get("duration") or "").strip()
    crop = str(opts.get("crop") or "").strip()
    aspect = str(opts.get("aspect") or "").strip()
    if end and duration:
        raise ValueError("use either End or Duration, not both")
    if crop and aspect:
        raise ValueError("use either Crop or Aspect, not both")
    if not any((start not in ("", "0", "0.0"), end, duration, crop, aspect)):
        raise ValueError("set a start/end/duration, crop, or aspect")

    args = base + list(paths)
    add_value(args, "--start", start or "0")
    add_value(args, "--end", end)
    add_value(args, "--duration", duration)
    add_value(args, "--crop", crop)
    add_value(args, "--aspect", aspect)
    add_value(args, "--crf", opts.get("crf"))
    add_value(args, "--preset", opts.get("preset"))
    add_value(args, "--suffix", opts.get("suffix"))
    add_value(args, "--output-dir", opts.get("output_dir"))
    add_value(args, "--workers", opts.get("workers"))
    add_value(args, "--threads", opts.get("threads"))
    add_value(args, "--timeout", opts.get("timeout"))
    add_flag(args, recursive, "--recursive")
    force = str(opts.get("force_mode") or "auto")
    if force in {"copy", "accurate"}:
        args.append("--" + force)
    _common_flags(args, opts)
    return [args]


class App:
    """Main application window."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Media Tool")
        self.root.geometry("860x720")
        self.root.minsize(760, 620)

        saved = settings.load_settings()
        self.python_exe = str(saved.get("python_exe", "python"))
        self.project_dir = str(saved.get("project_dir", ".."))

        operation = str(saved.get("operation") or next(iter(OPERATIONS)))
        if operation not in OPERATIONS:
            operation = next(iter(OPERATIONS))
        self.op_var = tk.StringVar(value=operation)

        common_defaults: dict[str, Any] = {
            "output_dir": "outputs",
            "workers": "1",
            "threads": "0",
            "timeout": "0",
            "recursive": False,
            "skip_existing": False,
            "no_overwrite": False,
            "dry_run": False,
            "quiet": False,
            "verbose": False,
        }
        saved_common = saved.get("common", {})
        if not isinstance(saved_common, dict):
            saved_common = {}
        self.common: dict[str, tk.Variable] = {}
        for key, default in common_defaults.items():
            value = saved_common.get(key, default)
            if isinstance(default, bool):
                self.common[key] = tk.BooleanVar(value=bool(value))
            else:
                self.common[key] = tk.StringVar(value=str(value))

        specific_defaults: dict[str, dict[str, Any]] = {
            "Watermark": {
                "brand": "mobile",
                "crf": mp.DEFAULT_CRF,
                "preset": mp.DEFAULT_PRESET,
            },
            "Concat": {
                "output": "",
                "crf": mp.DEFAULT_CRF,
                "preset": mp.DEFAULT_PRESET,
                "reencode": False,
                "no_auto_reencode": False,
                "skip_checks": False,
            },
            "Convert": {
                "format": "h264",
                "ext": "",
                "audio": mp.DEFAULT_AUDIO_CODEC,
                "crf": mp.DEFAULT_CRF,
                "preset": mp.DEFAULT_PRESET,
                "hardware": False,
                "two_pass": False,
            },
            "Trim / Crop": {
                "start": "0",
                "end": "",
                "duration": "",
                "crop": "",
                "aspect": "",
                "suffix": "-trimcrop",
                "crf": mp.DEFAULT_CRF,
                "preset": mp.DEFAULT_PRESET,
                "force_mode": "auto",
            },
            "Split": {
                "unit": "seconds",
                "length": "60",
                "copy": False,
                "crf": mp.DEFAULT_CRF,
                "preset": mp.DEFAULT_PRESET,
            },
        }
        saved_specific = saved.get("specific", {})
        if not isinstance(saved_specific, dict):
            saved_specific = {}
        self.specific: dict[str, dict[str, tk.Variable]] = {}
        for name, defaults in specific_defaults.items():
            values = saved_specific.get(name, {})
            if not isinstance(values, dict):
                values = {}
            self.specific[name] = {}
            for key, default in defaults.items():
                value = values.get(key, default)
                if isinstance(default, bool):
                    self.specific[name][key] = tk.BooleanVar(value=bool(value))
                else:
                    self.specific[name][key] = tk.StringVar(value=str(value))

        self.q: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.proc: subprocess.Popen[str] | None = None
        self.proc_lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None

        self._build_ui()
        self._show_operation()
        self.root.after(100, self._poll_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------- UI build

    def _build_ui(self) -> None:
        main = ttk.Frame(self.root, padding=10)
        main.pack(fill=tk.BOTH, expand=True)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(2, weight=1)
        main.rowconfigure(8, weight=2)

        ttk.Label(main, text="Operation:").grid(row=0, column=0, sticky="w")
        op = ttk.Combobox(
            main, textvariable=self.op_var, values=list(OPERATIONS),
            state="readonly", width=18,
        )
        op.grid(row=0, column=1, sticky="w")
        op.bind("<<ComboboxSelected>>", lambda _: self._show_operation())

        ttk.Label(main, text="Inputs (files and/or folders):").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(10, 2)
        )
        input_frame = ttk.Frame(main)
        input_frame.grid(row=2, column=0, columnspan=2, sticky="nsew")
        input_frame.columnconfigure(0, weight=1)
        input_frame.rowconfigure(0, weight=1)
        self.listbox = tk.Listbox(input_frame, height=6, selectmode=tk.EXTENDED)
        self.listbox.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(
            input_frame, orient=tk.VERTICAL, command=self.listbox.yview
        )
        scroll.grid(row=0, column=1, sticky="ns")
        self.listbox.configure(yscrollcommand=scroll.set)

        buttons = ttk.Frame(main)
        buttons.grid(row=3, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Button(buttons, text="Add files", command=self._add_files).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(buttons, text="Add folder", command=self._add_folder).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(buttons, text="Remove", command=self._remove_selected).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(buttons, text="Clear", command=self._clear_inputs).pack(side=tk.LEFT)

        self.option_host = ttk.LabelFrame(main, text="Options", padding=8)
        self.option_host.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self._build_option_frames()

        common = ttk.LabelFrame(main, text="Common", padding=8)
        common.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Label(common, text="Output dir:").grid(row=0, column=0, sticky="w")
        ttk.Entry(common, textvariable=self.common["output_dir"], width=28).grid(
            row=0, column=1, sticky="w", padx=(4, 10)
        )
        ttk.Button(common, text="Browse...", command=self._browse_output).grid(
            row=0, column=2, sticky="w"
        )
        for col, (label, key, width) in enumerate((
            ("Workers", "workers", 6),
            ("Threads", "threads", 6),
            ("Timeout", "timeout", 8),
        ), start=3):
            ttk.Label(common, text=label + ":").grid(row=0, column=col * 2, sticky="w", padx=(8, 2))
            ttk.Entry(common, textvariable=self.common[key], width=width).grid(
                row=0, column=col * 2 + 1, sticky="w"
            )
        checks = ttk.Frame(common)
        checks.grid(row=1, column=0, columnspan=9, sticky="w", pady=(6, 0))
        for key, label in (
            ("recursive", "Recursive"),
            ("skip_existing", "Skip existing"),
            ("no_overwrite", "No overwrite"),
            ("dry_run", "Dry run"),
            ("quiet", "Quiet"),
            ("verbose", "Verbose"),
        ):
            ttk.Checkbutton(checks, text=label, variable=self.common[key]).pack(
                side=tk.LEFT, padx=(0, 10)
            )

        actions = ttk.Frame(main)
        actions.grid(row=6, column=0, columnspan=2, sticky="ew", pady=8)
        self.run_btn = ttk.Button(actions, text="Run", command=self._start_job)
        self.run_btn.pack(side=tk.LEFT)
        self.cancel_btn = ttk.Button(
            actions, text="Cancel", command=self._cancel_job, state=tk.DISABLED
        )
        self.cancel_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(actions, text="Preview command", command=self._preview).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(actions, text="Open output", command=self._open_output).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(actions, text="Clear log", command=self._clear_log).pack(side=tk.LEFT)
        self.status = ttk.Label(actions, text="Ready", anchor="e")
        self.status.pack(side=tk.RIGHT, fill=tk.X, expand=True)

        self.progress = ttk.Progressbar(main, mode="indeterminate")
        self.progress.grid(row=7, column=0, columnspan=2, sticky="ew")

        log_frame = ttk.LabelFrame(main, text="Log", padding=4)
        log_frame.grid(row=8, column=0, columnspan=2, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log = tk.Text(log_frame, height=12, wrap="none", state=tk.DISABLED)
        self.log.grid(row=0, column=0, sticky="nsew")
        log_scroll = ttk.Scrollbar(
            log_frame, orient=tk.VERTICAL, command=self.log.yview
        )
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=log_scroll.set)

    def _build_option_frames(self) -> None:
        self.frames: dict[str, ttk.Frame] = {}
        for name in OPERATIONS:
            frame = ttk.Frame(self.option_host, padding=2)
            vars_ = self.specific[name]

            if name == "Watermark":
                ttk.Label(frame, text="Brand:").grid(row=0, column=0, sticky="w")
                ttk.Combobox(
                    frame, textvariable=vars_["brand"], values=brand.BRAND_NAMES,
                    state="readonly", width=18,
                ).grid(row=0, column=1, sticky="w", padx=(4, 12))
                ttk.Label(frame, text="Files map to their parent folder.").grid(
                    row=0, column=2, sticky="w", columnspan=4
                )
            elif name == "Concat":
                for col, key, label in (
                    (0, "reencode", "Always re-encode"),
                    (1, "no_auto_reencode", "Force stream copy"),
                    (2, "skip_checks", "Skip checks"),
                ):
                    ttk.Checkbutton(frame, text=label, variable=vars_[key]).grid(
                        row=0, column=col, sticky="w", padx=(0, 10)
                    )
                ttk.Label(frame, text="Output file:").grid(
                    row=1, column=0, sticky="w", pady=(6, 0)
                )
                ttk.Entry(frame, textvariable=vars_["output"], width=32).grid(
                    row=1, column=1, columnspan=3, sticky="w",
                    padx=(4, 0), pady=(6, 0)
                )
            elif name == "Convert":
                for col, (label, key, width) in enumerate((
                    ("Format", "format", 14),
                    ("Ext", "ext", 8),
                    ("Audio", "audio", 12),
                )):
                    ttk.Label(frame, text=label + ":").grid(row=0, column=col * 2, sticky="w")
                    ttk.Entry(frame, textvariable=vars_[key], width=width).grid(
                        row=0, column=col * 2 + 1, sticky="w", padx=(4, 10)
                    )
                ttk.Checkbutton(frame, text="Hardware", variable=vars_["hardware"]).grid(
                    row=0, column=6, sticky="w", padx=(0, 10)
                )
                ttk.Checkbutton(frame, text="Two pass", variable=vars_["two_pass"]).grid(
                    row=0, column=7, sticky="w"
                )
            elif name == "Split":
                ttk.Label(frame, text="Part length:").grid(row=0, column=0, sticky="w")
                ttk.Entry(frame, textvariable=vars_["length"], width=10).grid(
                    row=0, column=1, sticky="w", padx=(4, 8)
                )
                ttk.Combobox(
                    frame, textvariable=vars_["unit"],
                    values=["seconds", "minutes"], state="readonly", width=10,
                ).grid(row=0, column=2, sticky="w")
                ttk.Checkbutton(
                    frame, text="Stream copy (fast, approximate cuts)",
                    variable=vars_["copy"],
                ).grid(row=0, column=3, sticky="w", padx=(10, 0))
            else:  # Trim / Crop
                for col, (label, key, width) in enumerate((
                    ("Start", "start", 7), ("End", "end", 7),
                    ("Duration", "duration", 7), ("Crop", "crop", 16),
                    ("Aspect", "aspect", 10), ("Suffix", "suffix", 12),
                )):
                    ttk.Label(frame, text=label + ":").grid(row=0, column=col * 2, sticky="w")
                    ttk.Entry(frame, textvariable=vars_[key], width=width).grid(
                        row=0, column=col * 2 + 1, sticky="w", padx=(4, 8)
                    )
                ttk.Label(frame, text="Mode:").grid(row=1, column=0, sticky="w", pady=(6, 0))
                ttk.Combobox(
                    frame, textvariable=vars_["force_mode"],
                    values=["auto", "copy", "accurate"], state="readonly", width=10,
                ).grid(row=1, column=1, sticky="w", padx=(4, 0), pady=(6, 0))

            crf_row = 1 if name in {"Watermark", "Convert", "Split"} else 2
            if "crf" in vars_:
                ttk.Label(frame, text="CRF:").grid(row=crf_row, column=0, sticky="w")
                ttk.Entry(frame, textvariable=vars_["crf"], width=8).grid(
                    row=crf_row, column=1, sticky="w", padx=(4, 10)
                )
                ttk.Label(frame, text="Preset:").grid(row=crf_row, column=2, sticky="w")
                ttk.Entry(frame, textvariable=vars_["preset"], width=14).grid(
                    row=crf_row, column=3, sticky="w", padx=(4, 0)
                )
            self.frames[name] = frame

    # ------------------------------------------------------------ UI helpers

    def _show_operation(self) -> None:
        for frame in self.frames.values():
            frame.pack_forget()
        self.frames[self.op_var.get()].pack(fill=tk.X)

    def _paths(self) -> list[str]:
        return [self.listbox.get(i) for i in range(self.listbox.size())]

    def _options(self) -> dict[str, Any]:
        opts = {
            key: value.get() for key, value in self.common.items()
        }
        opts.update({
            key: value.get()
            for key, value in self.specific[self.op_var.get()].items()
        })
        return opts

    def _settings(self) -> dict[str, Any]:
        """Full GUI state, persisted for any front-end that reads JSON."""
        return {
            "operation": self.op_var.get(),
            "python_exe": self.python_exe,
            "project_dir": self.project_dir,
            "common": {key: value.get() for key, value in self.common.items()},
            "specific": {
                operation: {
                    key: value.get() for key, value in variables.items()
                }
                for operation, variables in self.specific.items()
            },
        }

    def _commands(self) -> list[list[str]]:
        return build_commands(self.op_var.get(), self._paths(), self._options())

    def _append_log(self, text: str) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, text)
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def _clear_log(self) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.configure(state=tk.DISABLED)

    def _add_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Select input files", filetypes=VIDEO_TYPES
        )
        for path in paths:
            self.listbox.insert(tk.END, path)
        if paths:
            self.status.configure(text=f"{self.listbox.size()} input(s)")

    def _add_folder(self) -> None:
        path = filedialog.askdirectory(title="Select input folder")
        if path:
            self.listbox.insert(tk.END, path)
            self.status.configure(text=f"{self.listbox.size()} input(s)")

    def _remove_selected(self) -> None:
        for index in reversed(self.listbox.curselection()):
            self.listbox.delete(index)

    def _clear_inputs(self) -> None:
        self.listbox.delete(0, tk.END)

    def _browse_output(self) -> None:
        path = filedialog.askdirectory(title="Select output folder")
        if path:
            self.common["output_dir"].set(path)

    def _open_output(self) -> None:
        path = Path(str(self.common["output_dir"].get())).resolve()
        if not path.exists():
            messagebox.showinfo("Output folder", f"Folder does not exist yet:\n{path}")
            return
        try:
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            else:
                webbrowser.open(path.as_uri())
        except Exception as exc:
            messagebox.showerror("Output folder", str(exc))

    def _preview(self) -> None:
        try:
            commands = self._commands()
        except ValueError as exc:
            messagebox.showerror("Cannot preview", str(exc))
            return
        self._clear_log()
        for command in commands:
            self._append_log(subprocess.list2cmdline(command) + "\n\n")
        self.status.configure(text=f"Preview: {len(commands)} command(s)")

    # --------------------------------------------------------------- running

    def _start_job(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        try:
            commands = self._commands()
        except ValueError as exc:
            messagebox.showerror("Cannot run", str(exc))
            return

        self._clear_log()
        self.cancel_event.clear()
        self.run_btn.configure(state=tk.DISABLED)
        self.cancel_btn.configure(state=tk.NORMAL)
        self.progress.start(12)
        self.status.configure(text="Running...")
        self.worker = threading.Thread(
            target=self._run_commands, args=(commands,), daemon=True
        )
        self.worker.start()

    def _run_commands(self, commands: list[list[str]]) -> None:
        exit_code = 0
        cancelled = False
        for command in commands:
            if self.cancel_event.is_set():
                cancelled = True
                break
            self.q.put(("log", "$ " + subprocess.list2cmdline(command) + "\n"))
            try:
                proc = subprocess.Popen(
                    command,
                    cwd=str(SCRIPT_DIR),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=CREATE_NO_WINDOW,
                )
            except Exception as exc:
                self.q.put(("log", f"Failed to start: {exc}\n"))
                exit_code = 1
                break
            with self.proc_lock:
                self.proc = proc
            assert proc.stdout is not None
            for line in proc.stdout:
                if self.cancel_event.is_set() and proc.poll() is None:
                    self.q.put(("log", "Cancelling...\n"))
                    terminate_process_tree(proc)
                    break
                self.q.put(("log", line))
            exit_code = proc.wait()
            with self.proc_lock:
                self.proc = None
            if self.cancel_event.is_set():
                cancelled = True
                self.q.put(("log", "Cancelled\n"))
                break
            if exit_code != 0:
                self.q.put(("log", f"Command failed with exit code {exit_code}\n"))
                break
        self.q.put(("done", (cancelled, exit_code)))

    def _cancel_job(self) -> None:
        self.cancel_event.set()
        self.status.configure(text="Cancelling...")
        with self.proc_lock:
            proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                terminate_process_tree(proc)
            except Exception:
                pass
        self._append_log("Cancel requested\n")

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._append_log(str(payload))
                elif kind == "done":
                    cancelled, exit_code = payload
                    self.progress.stop()
                    self.run_btn.configure(state=tk.NORMAL)
                    self.cancel_btn.configure(state=tk.DISABLED)
                    if cancelled:
                        self.status.configure(text="Cancelled")
                    elif exit_code == 0:
                        self.status.configure(text="Done")
                    else:
                        self.status.configure(text=f"Failed ({exit_code})")
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _on_close(self) -> None:
        if self.worker and self.worker.is_alive():
            if not messagebox.askokcancel(
                "Quit", "A job is running. Cancel it and quit?"
            ):
                return
            self._cancel_job()
        try:
            settings.save_settings(self._settings())
        except OSError:
            pass
        self.root.destroy()


def main() -> int:
    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
