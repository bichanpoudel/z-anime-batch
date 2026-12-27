# zanime_gui.py - window version of zanime_batch.py.
# Double-click "Z-Anime Batch.exe" (or run_zanime_gui.bat, or drag a .txt onto either).
# It starts ComfyUI if it is not running and closes it again on quit. build_app.bat rebuilds the .exe.
#
# Everything in one place: pick the prompt file, connect to ComfyUI, pick the model,
# change settings, see which images are done / missing / failed, make all missing ones,
# redo single images (with an edited prompt if you want), preview, delete, pause and stop.
# Tab "Characters & places": a sheet of trigger words (mira_baker, bakery_inside ...) that are
# replaced with their saved description in every prompt.
# Settings > Speed & breaks: images per minute, a break every N minutes, retries, reconnect.
#
# Keys: Ctrl+Enter make/redo selected | F5 reload file | Delete delete images of selected rows
#       Ctrl+F filter the list | Ctrl+S save settings

import json
import math
import os
import queue
import shutil
import sys
import threading
import time
import traceback
import uuid
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont

import zanime_batch as core

try:                                   # optional: sharper, smoother previews (pip install pillow)
    from PIL import Image, ImageTk
except ImportError:
    Image = None

SETTINGS_FILE = core.GUI_SETTINGS_FILE
NO_SHEET = "(no sheet)"

SIZE_PRESETS = {
    "16:9 YouTube  1344 x 768": (1344, 768),
    "9:16 Shorts  768 x 1344": (768, 1344),
    "1:1 Square  1024 x 1024": (1024, 1024),
    "4:3  1152 x 864": (1152, 864),
    "3:4  864 x 1152": (864, 1152),
}

STATUS_TEXT = {"todo": "○  missing", "done": "✓  done", "failed": "✗  failed",
               "running": "●  making", "queued": "…  waiting"}

# Settings > Appearance picks one (applied at the next start). C is filled from it in App.__init__.
THEMES = {
    "dark": {"bg": "#101217", "panel": "#171a21", "field": "#1c2029", "hover": "#242936",
             "pressed": "#2c3242", "border": "#2a2f3b", "text": "#e7e9ee", "muted": "#8f97a8",
             "subtle": "#5f6779", "accent": "#7c5cff", "accent_dark": "#6a4ae6", "accent_soft": "#2b2552",
             "ok": "#4ade80", "err": "#f87171", "run": "#60a5fa", "warn": "#fbbf24", "stripe": "#14171d",
             "preview": "#0b0d11", "danger": "#e5484d", "danger_dark": "#c93c40", "trough": "#262b36",
             "disabled_bg": "#1f232c", "disabled_fg": "#596071"},
    "light": {"bg": "#f3f4f6", "panel": "#ffffff", "field": "#ffffff", "hover": "#f3f4f6",
              "pressed": "#e5e7eb", "border": "#d1d5db", "text": "#111827", "muted": "#6b7280",
              "subtle": "#9ca3af", "accent": "#6d4aff", "accent_dark": "#5b38f0", "accent_soft": "#ece8ff",
              "ok": "#15803d", "err": "#dc2626", "run": "#2563eb", "warn": "#b45309", "stripe": "#f9fafb",
              "preview": "#1f2937", "danger": "#dc2626", "danger_dark": "#b91c1c", "trough": "#e5e7eb",
              "disabled_bg": "#e5e7eb", "disabled_fg": "#9ca3af"},
}
C = dict(THEMES["dark"])
FONT = ("Segoe UI", 10)
FONT_B = ("Segoe UI Semibold", 10)


def _dpi_scale():
    """Sharp text on scaled screens (125 %, 200 % ...): tell Windows we draw at full resolution
    instead of letting it blow up a blurry small window. Returns how much bigger pixel sizes must be."""
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return ctypes.windll.user32.GetDpiForSystem() / 96
    except Exception:
        return 1.0


SCALE = _dpi_scale()


def px(*n):
    """Pixel size(s) for this screen: px(8) -> 16 at 200 %, px(4, 0) -> (8, 0)."""
    v = tuple(int(round(x * SCALE)) for x in n)
    return v[0] if len(v) == 1 else v


class ScrollFrame(ttk.Frame):
    """A frame with a vertical scrollbar (for the settings on small screens)."""

    def __init__(self, parent, padding=px(10)):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, bg=C["bg"], bd=0, height=px(120))
        sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas, padding=padding)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(win, width=e.width))
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def _wheel(self, e):
        if self.inner.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-e.delta / 120), "units")


class App(tk.Tk):
    def __init__(self, start_file=None):
        super().__init__()
        self.title("Z-Anime Batch")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry("{}x{}+{}+{}".format(min(px(1320), sw - px(40)), min(px(860), sh - px(90)),
                                           px(10), px(10)))
        self.minsize(px(960), px(620))
        if sw <= px(1366) or sh <= px(820):
            self.state("zoomed")      # small / scaled laptop screens: use all of it

        self.s = core.default_settings()
        saved = self._load_saved()
        self.s.update(saved.get("settings", {}))
        self.avg_job = saved.get("avg_seconds")   # measured seconds per prompt, for estimates

        self.items = []          # parsed prompts (each has number, label, prompt, info)
        self.status = {}         # label -> todo / done / failed / running / queued
        self.errors = {}         # label -> last error text
        self.overrides = {}      # label -> edited prompt text (this session only)
        self.server = None
        self.options = {}
        self.comfy_proc = None   # the ComfyUI this window started (closed again on quit)
        self.worker = None
        self.stop_flag = threading.Event()
        self.pause_flag = threading.Event()
        self.events = queue.Queue()
        self.preview_img = None
        self.preview_version = 0
        self._thumbs = {}        # (path, mtime, w, h) -> PhotoImage
        self.current_label = None
        self.eta_text = ""
        self.unseen_errors = 0
        self.sheet_name = None   # character / place sheet in use
        self.sheet = None
        self.entry_index = None  # sheet entry being edited (None = a new one)
        self.e_refs = []         # reference pictures of that entry (paths relative to the sheets folder)
        self.describing = False
        self.sheet_for = saved.get("sheet_for", {})   # prompt file -> sheet name

        C.update(THEMES.get(self.s.get("theme"), THEMES["dark"]))
        self._style()
        self._title_bar()
        self._build_ui()
        self._fill_settings_fields()
        self.refresh_sheet_list()
        self.sheet_var.set(NO_SHEET)
        self._bind_keys()

        start_file = start_file or saved.get("last_file")
        if start_file and os.path.isfile(start_file):
            self.file_var.set(start_file)
            self.load_file()

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self._poll_events)
        self.after(300, lambda: self.connect(start_app=True))

    # ------------------------------------------------------------------ look

    def _style(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        self.configure(bg=C["bg"])
        b, bg, panel, field, text = C["border"], C["bg"], C["panel"], C["field"], C["text"]
        hover, pressed, trough = C["hover"], C["pressed"], C["trough"]
        for opt, val in (("font", FONT), ("background", field), ("foreground", text),
                         ("selectBackground", C["accent"]), ("selectForeground", "white")):
            self.option_add("*TCombobox*Listbox." + opt, val)
        st.configure(".", background=bg, foreground=text, font=FONT, bordercolor=b, troughcolor=trough,
                     focuscolor=C["accent"], selectbackground=C["accent_soft"], selectforeground=text,
                     insertcolor=text)
        st.configure("Card.TFrame", background=panel)
        st.configure("Card.TLabel", background=panel)
        st.configure("Title.TLabel", background=panel, font=("Segoe UI Semibold", 14))
        st.configure("Sub.TLabel", background=panel, foreground=C["muted"])
        st.configure("Muted.TLabel", foreground=C["muted"])
        st.configure("Bold.TLabel", font=FONT_B)
        st.configure("Section.TLabel", font=("Segoe UI Semibold", 11))
        st.configure("Pill.TFrame", background=field)
        st.configure("Pill.TLabel", background=field, foreground=C["muted"])

        st.configure("TButton", padding=px(12, 6), background=field, foreground=text, bordercolor=b,
                     lightcolor=field, darkcolor=field, relief="flat")
        st.map("TButton",
               background=[("disabled", C["disabled_bg"]), ("pressed", pressed), ("active", hover)],
               lightcolor=[("pressed", pressed), ("active", hover)],
               darkcolor=[("pressed", pressed), ("active", hover)],
               foreground=[("disabled", C["disabled_fg"])], bordercolor=[("active", C["subtle"])])
        for name, color, dark in (("Accent", C["accent"], C["accent_dark"]),
                                  ("Danger", C["danger"], C["danger_dark"])):
            st.configure(name + ".TButton", background=color, foreground="white", bordercolor=color,
                         lightcolor=color, darkcolor=color, font=FONT_B, padding=px(18, 8))
            st.map(name + ".TButton",
                   background=[("disabled", C["disabled_bg"]), ("pressed", dark), ("active", dark)],
                   foreground=[("disabled", C["disabled_fg"])],
                   bordercolor=[("disabled", C["disabled_bg"]), ("active", dark)],
                   lightcolor=[("disabled", C["disabled_bg"]), ("active", dark)],
                   darkcolor=[("disabled", C["disabled_bg"]), ("active", dark)])
        st.configure("Big.TButton", padding=px(16, 8), font=FONT_B)

        st.configure("TEntry", fieldbackground=field, foreground=text, bordercolor=b, lightcolor=field,
                     darkcolor=field, padding=px(6, 4))
        st.map("TEntry", bordercolor=[("focus", C["accent"])], lightcolor=[("focus", C["accent"])],
               fieldbackground=[("readonly", panel)], foreground=[("readonly", C["muted"])])
        st.configure("TCombobox", fieldbackground=field, background=field, foreground=text, bordercolor=b,
                     lightcolor=field, darkcolor=field, arrowcolor=C["muted"], padding=px(6, 3))
        st.map("TCombobox", fieldbackground=[("readonly", field)], background=[("active", hover)],
               selectbackground=[("readonly", field)], selectforeground=[("readonly", text)],
               bordercolor=[("focus", C["accent"])], arrowcolor=[("active", text)])

        st.configure("TNotebook", background=bg, borderwidth=0, tabmargins=(0, 0, 0, 0),
                     bordercolor=b, lightcolor=bg, darkcolor=bg)
        st.configure("TNotebook.Tab", padding=px(18, 8), background=bg, foreground=C["muted"],
                     bordercolor=bg, lightcolor=bg, font=FONT_B)
        st.map("TNotebook.Tab", background=[("selected", panel), ("active", hover)],
               foreground=[("selected", text), ("active", text)],
               bordercolor=[("selected", b)], lightcolor=[("selected", C["accent"])],
               expand=[("selected", (0, 0, 0, 0))])

        row_h = tkfont.Font(self, font=FONT).metrics("linespace") + px(12)
        st.configure("Treeview", background=field, fieldbackground=field, foreground=text, rowheight=row_h,
                     bordercolor=b, lightcolor=field, darkcolor=field, font=FONT)
        st.configure("Treeview.Heading", background=panel, foreground=C["muted"], relief="flat",
                     font=("Segoe UI Semibold", 9), padding=px(8, 6), bordercolor=b,
                     lightcolor=panel, darkcolor=panel)
        st.map("Treeview", background=[("selected", C["accent_soft"])], foreground=[("selected", text)])
        st.map("Treeview.Heading", background=[("active", hover)])

        st.configure("Horizontal.TProgressbar", background=C["accent"], troughcolor=trough,
                     bordercolor=trough, lightcolor=C["accent"], darkcolor=C["accent"], thickness=px(8))
        for name, back in (("TCheckbutton", bg), ("Card.TCheckbutton", panel)):
            st.configure(name, background=back, indicatorbackground=field, indicatorforeground="white",
                         upperbordercolor=C["subtle"], lowerbordercolor=C["subtle"])
            st.map(name, background=[("active", back)],
                   indicatorbackground=[("selected", C["accent"]), ("pressed", hover)],
                   upperbordercolor=[("selected", C["accent"])], lowerbordercolor=[("selected", C["accent"])])
        st.configure("TLabelframe", background=bg, bordercolor=b, lightcolor=bg, darkcolor=bg)
        st.configure("TLabelframe.Label", background=bg, foreground=C["accent"],
                     font=("Segoe UI Semibold", 9))
        st.configure("TPanedwindow", background=bg)
        st.configure("Sash", sashthickness=px(8), gripcount=0, background=bg, lightcolor=bg, bordercolor=bg)
        st.configure("Vertical.TScrollbar", background=hover, troughcolor=bg, bordercolor=bg,
                     arrowcolor=C["muted"], lightcolor=hover, darkcolor=hover, gripcount=0)
        st.map("Vertical.TScrollbar", background=[("active", pressed)])

    def _title_bar(self):
        """Dark Windows title bar to match the dark theme (Windows 10 20H1+ / 11)."""
        if self.s.get("theme") != "dark":
            return
        try:
            import ctypes
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            on = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
        except Exception:
            pass

    def _text(self, parent, height, **kw):
        """A flat text box that matches the entries."""
        return tk.Text(parent, height=height, wrap="word", font=kw.pop("font", FONT), relief="flat",
                       bd=0, highlightthickness=1, highlightbackground=C["border"],
                       highlightcolor=C["accent"], padx=px(10), pady=px(8), bg=kw.pop("bg", C["field"]),
                       fg=C["text"], insertbackground=C["text"], selectbackground=C["accent_soft"],
                       selectforeground=C["text"], **kw)

    # ------------------------------------------------------------------ UI

    def _build_ui(self):
        # --- header: title, connection, model
        head = ttk.Frame(self, style="Card.TFrame", padding=px(16, 12))
        head.pack(fill="x")
        tk.Frame(self, height=1, bg=C["border"]).pack(fill="x")
        tk.Label(head, text="Z", bg=C["accent"], fg="white", font=("Segoe UI Black", 15),
                 width=2).pack(side="left", padx=px(0, 12))
        titles = ttk.Frame(head, style="Card.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Z-Anime Batch", style="Title.TLabel").pack(anchor="w")
        self.file_title = ttk.Label(titles, text="No prompt file", style="Sub.TLabel")
        self.file_title.pack(anchor="w")

        ttk.Button(head, text="⟳  Connect", command=self.connect).pack(side="right")
        self.model_var = tk.StringVar()
        self.model_box = ttk.Combobox(head, textvariable=self.model_var, width=36)
        self.model_box.pack(side="right", padx=px(6, 10))
        ttk.Label(head, text="MODEL", style="Sub.TLabel", font=("Segoe UI Semibold", 8)).pack(side="right")
        pill = ttk.Frame(head, style="Pill.TFrame", padding=px(10, 4))
        pill.pack(side="right", padx=px(0, 20))
        self.conn_dot = tk.Label(pill, text="●", fg=C["err"], bg=C["field"], font=("Segoe UI", 10))
        self.conn_dot.pack(side="left")
        self.conn_label = ttk.Label(pill, text="not connected", style="Pill.TLabel")
        self.conn_label.pack(side="left", padx=px(4, 0))

        body = ttk.Frame(self, padding=px(14, 12, 14, 0))
        body.pack(fill="both", expand=True)

        # --- files
        files = ttk.Frame(body)
        files.pack(fill="x", pady=px(0, 10))
        files.columnconfigure(1, weight=1)
        pad = {"padx": px(4), "pady": px(3)}
        ttk.Label(files, text="Prompt file", style="Muted.TLabel").grid(row=0, column=0, sticky="w", **pad)
        self.file_var = tk.StringVar()
        fe = ttk.Entry(files, textvariable=self.file_var)
        fe.grid(row=0, column=1, sticky="ew", **pad)
        fe.bind("<Return>", lambda e: self.load_file())
        ttk.Button(files, text="Browse...", command=self.browse_file).grid(row=0, column=2, sticky="ew", **pad)
        ttk.Button(files, text="Reload", command=self.load_file).grid(row=0, column=3, sticky="ew", **pad)
        ttk.Button(files, text="Edit", command=self.edit_file).grid(row=0, column=4, sticky="ew", **pad)
        ttk.Label(files, text="Images go to", style="Muted.TLabel").grid(row=1, column=0, sticky="w", **pad)
        self.out_var = tk.StringVar(value="(pick a prompt file)")
        ttk.Entry(files, textvariable=self.out_var, state="readonly").grid(row=1, column=1, sticky="ew", **pad)
        ttk.Button(files, text="Change...", command=self.browse_save_to).grid(row=1, column=2, sticky="ew", **pad)
        ttk.Button(files, text="Open folder", command=self.open_out_dir).grid(
            row=1, column=3, columnspan=2, sticky="ew", **pad)

        # --- middle: list | tabs
        paned = ttk.PanedWindow(body, orient="horizontal")
        paned.pack(fill="both", expand=True)

        left = ttk.Frame(paned)
        paned.add(left, weight=3)
        lt = ttk.Frame(left)
        lt.pack(fill="x", pady=px(0, 4))
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *a: self._schedule_filter())
        self._filter_job = None
        self.filter_entry = ttk.Entry(lt, textvariable=self.filter_var, width=18)
        self.filter_entry.pack(side="right")
        ttk.Label(lt, text="Filter", style="Muted.TLabel").pack(side="right", padx=px(4))
        self.summary_label = ttk.Label(lt, text="No prompt file loaded.", style="Bold.TLabel")
        self.summary_label.pack(side="left")
        self.chips = {}          # done / todo / failed counters next to the summary
        for key, color in (("done", C["ok"]), ("todo", C["muted"]), ("failed", C["err"])):
            self.chips[key] = tk.Label(lt, text="", bg=C["field"], fg=color, font=FONT_B,
                                       padx=px(8), pady=px(1))
        self.estimate_label = ttk.Label(left, text="", style="Muted.TLabel")
        self.estimate_label.pack(fill="x", pady=px(0, 4))

        tree_frame = ttk.Frame(left)
        tree_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tree_frame, columns=("file", "status", "info"),
                                 show="headings", selectmode="extended")
        self.tree.heading("file", text="IMAGE", anchor="w")
        self.tree.heading("status", text="STATUS", anchor="w")
        self.tree.heading("info", text="PROMPT", anchor="w")
        self.tree.column("file", width=px(80), stretch=False)
        self.tree.column("status", width=px(110), stretch=False)
        self.tree.column("info", width=px(360))
        self.tree.tag_configure("done", foreground=C["text"])
        self.tree.tag_configure("failed", foreground=C["err"], font=FONT_B)
        self.tree.tag_configure("running", foreground=C["run"], font=FONT_B)
        self.tree.tag_configure("queued", foreground=C["subtle"])
        self.tree.tag_configure("todo", foreground=C["muted"])
        self.tree.tag_configure("odd", background=C["stripe"])
        sb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", lambda e: self.open_image())
        self.tree.bind("<Delete>", lambda e: self.delete_selected())

        sel = ttk.Frame(left)
        sel.pack(fill="x", pady=px(6, 0))
        ttk.Button(sel, text="Select missing", command=lambda: self.select_by("todo")).pack(side="left")
        ttk.Button(sel, text="Select failed", command=lambda: self.select_by("failed")).pack(side="left", padx=px(4))
        ttk.Button(sel, text="Select all", command=lambda: self.tree.selection_set(self.tree.get_children())).pack(side="left")
        ttk.Button(sel, text="Delete images", command=self.delete_selected).pack(side="right")

        right = ttk.Notebook(paned)
        paned.add(right, weight=4)
        self.right = right
        right.add(self._build_prompt_tab(right), text="Prompt")
        right.add(self._build_sheet_tab(right), text="Characters")
        right.add(self._build_settings_tab(right), text="Settings")
        self.log_tab = self._build_log_tab(right)
        right.add(self.log_tab, text="Log")
        right.bind("<<NotebookTabChanged>>", self._on_tab)

        # --- run bar (packed before the body so it never gets pushed off a small screen)
        run = ttk.Frame(self, style="Card.TFrame", padding=px(10, 8))
        run.pack(fill="x", side="bottom", before=body)
        tk.Frame(self, height=1, bg=C["border"]).pack(fill="x", side="bottom", before=body, pady=px(8, 0))
        self.start_btn = ttk.Button(run, text="▶  Make all missing", style="Accent.TButton",
                                    command=self.start_missing)
        self.start_btn.pack(side="left")
        self.sel_btn = ttk.Button(run, text="Make / redo selected", style="Big.TButton",
                                  command=self.start_selected)
        self.sel_btn.pack(side="left", padx=px(6))
        self.pause_btn = ttk.Button(run, text="Pause", style="Big.TButton", command=self.toggle_pause,
                                    state="disabled", width=9)
        self.pause_btn.pack(side="left")
        self.stop_btn = ttk.Button(run, text="Stop", style="Danger.TButton", command=self.stop,
                                   state="disabled")
        self.stop_btn.pack(side="left", padx=px(6))
        self.follow_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(run, text="Show each new image", variable=self.follow_var,
                        style="Card.TCheckbutton").pack(side="left", padx=px(10))
        right_box = ttk.Frame(run, style="Card.TFrame")
        right_box.pack(side="left", fill="x", expand=True, padx=px(8, 0))
        self.progress = ttk.Progressbar(right_box, mode="determinate")
        self.progress.pack(fill="x", pady=px(2, 3))
        self.prog_label = ttk.Label(right_box, text="Ready.", style="Sub.TLabel")
        self.prog_label.pack(fill="x")

    def _build_prompt_tab(self, parent):
        f = ttk.Frame(parent, padding=px(10))
        f.columnconfigure(0, weight=1)
        f.rowconfigure(7, weight=1)

        self.info_label = ttk.Label(f, text="Select an image on the left.", style="Section.TLabel")
        self.info_label.grid(row=0, column=0, sticky="w")
        self.err_label = ttk.Label(f, text="", foreground=C["err"], wraplength=px(600))
        self.err_label.grid(row=1, column=0, sticky="w")

        self.prompt_text = self._text(f, 5, undo=True)
        self.prompt_text.grid(row=2, column=0, sticky="ew", pady=px(4))
        self.prompt_text.bind("<<Modified>>", self.on_prompt_modified)

        pb = ttk.Frame(f)
        pb.grid(row=3, column=0, sticky="ew")
        self.edit_label = ttk.Label(pb, text="", style="Muted.TLabel")
        self.edit_label.pack(side="left")
        ttk.Button(pb, text="Back to file prompt", command=self.reset_prompt).pack(side="right")
        ttk.Button(pb, text="Copy", command=self.copy_prompt).pack(side="right", padx=px(4))

        ttk.Label(f, text="What ComfyUI gets (trigger words filled in + style)",
                  style="Muted.TLabel").grid(row=4, column=0, sticky="w", pady=px(8, 2))
        self.final_text = self._text(f, 2, state="disabled", bg=C["panel"], font=("Segoe UI", 9))
        self.final_text.grid(row=5, column=0, sticky="ew")

        vb = ttk.Frame(f)
        vb.grid(row=6, column=0, sticky="ew", pady=px(8, 4))
        ttk.Button(vb, text="◀ Prev", command=lambda: self.step_version(-1)).pack(side="left")
        ttk.Button(vb, text="Next ▶", command=lambda: self.step_version(1)).pack(side="left", padx=px(4, 0))
        self.version_label = ttk.Label(vb, text="", style="Muted.TLabel")
        self.version_label.pack(side="left", padx=px(8))
        ttk.Button(vb, text="Open image", command=self.open_image).pack(side="right")
        ttk.Button(vb, text="Delete image", command=self.delete_current).pack(side="right", padx=px(4))

        self.preview = tk.Label(f, text="No image yet", bg=C["preview"], fg=C["subtle"], font=FONT)
        self.preview.grid(row=7, column=0, sticky="nsew")
        self.preview.bind("<Configure>", lambda e: self._schedule_preview())
        self.preview.bind("<Double-1>", lambda e: self.open_image())
        self._preview_job = None
        return f

    def _build_sheet_tab(self, parent):
        f = ttk.Frame(parent, padding=px(10))
        f.columnconfigure(0, weight=1)
        f.rowconfigure(3, weight=1)

        top = ttk.Frame(f)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="Sheet", style="Bold.TLabel").pack(side="left")
        self.sheet_var = tk.StringVar()
        self.sheet_box = ttk.Combobox(top, textvariable=self.sheet_var, state="readonly", width=30)
        self.sheet_box.pack(side="left", padx=px(6))
        self.sheet_box.bind("<<ComboboxSelected>>", lambda e: self.pick_sheet(self.sheet_var.get()))
        ttk.Button(top, text="New...", command=self.new_sheet).pack(side="left")
        ttk.Button(top, text="Import .txt...", command=self.import_sheet).pack(side="left", padx=px(4))
        ttk.Button(top, text="Delete", command=self.delete_sheet).pack(side="left")
        ttk.Button(top, text="Folder", command=self.open_sheets_dir).pack(side="right")

        self.keep_trigger_var = tk.BooleanVar()
        ttk.Checkbutton(f, text="Keep the trigger word in the prompt too (turn on once you have a LoRA)",
                        variable=self.keep_trigger_var, command=self.on_keep_trigger).grid(
            row=1, column=0, sticky="w", pady=px(6, 0))
        ttk.Label(f, text="In prompts write the trigger word (\"mira_baker, kneading dough\"); "
                          "it becomes the description.", style="Muted.TLabel", wraplength=px(600)).grid(
            row=2, column=0, sticky="w", pady=px(2, 0))

        # list on top, editor below; drag the divider, the editor scrolls if it doesn't fit
        split = ttk.PanedWindow(f, orient="vertical")
        split.grid(row=3, column=0, sticky="nsew", pady=px(6))
        lf = ttk.Frame(split)
        split.add(lf, weight=1)
        ed_wrap = ScrollFrame(split, padding=px(0))
        split.add(ed_wrap, weight=2)

        def first_layout(e):
            split.unbind("<Configure>")
            self.after_idle(lambda: split.sashpos(0, max(px(150), int(e.height * 0.42))))
        split.bind("<Configure>", first_layout)
        self.sheet_tree = ttk.Treeview(lf, columns=("type", "trigger", "name"), show="headings",
                                       selectmode="browse", height=8)
        self.sheet_tree.heading("type", text="TYPE", anchor="w")
        self.sheet_tree.heading("trigger", text="TRIGGER WORD", anchor="w")
        self.sheet_tree.heading("name", text="NAME", anchor="w")
        self.sheet_tree.column("type", width=px(80), stretch=False)
        self.sheet_tree.column("trigger", width=px(170), stretch=False)
        self.sheet_tree.column("name", width=px(200))
        ssb = ttk.Scrollbar(lf, orient="vertical", command=self.sheet_tree.yview)
        self.sheet_tree.configure(yscrollcommand=ssb.set)
        self.sheet_tree.pack(side="left", fill="both", expand=True)
        ssb.pack(side="right", fill="y")
        self.sheet_tree.bind("<<TreeviewSelect>>", self.on_sheet_select)

        ed = ttk.LabelFrame(ed_wrap.inner, text="CHARACTER / PLACE / ITEM", padding=px(6))
        ed.pack(fill="both", expand=True)
        ed.columnconfigure(1, weight=1)
        self.e_name, self.e_type, self.e_trigger = tk.StringVar(), tk.StringVar(), tk.StringVar()
        ttk.Label(ed, text="Name").grid(row=0, column=0, sticky="w", padx=px(4), pady=px(3))
        ttk.Entry(ed, textvariable=self.e_name).grid(row=0, column=1, sticky="ew", padx=px(4), pady=px(3))
        ttk.Label(ed, text="Type").grid(row=0, column=2, sticky="w", padx=px(4), pady=px(3))
        ttk.Combobox(ed, textvariable=self.e_type, values=core.SHEET_TYPES, state="readonly",
                     width=11).grid(row=0, column=3, sticky="w", padx=px(4), pady=px(3))
        ttk.Label(ed, text="Trigger word").grid(row=1, column=0, sticky="w", padx=px(4), pady=px(3))
        ttk.Entry(ed, textvariable=self.e_trigger).grid(row=1, column=1, sticky="ew", padx=px(4), pady=px(3))
        ttk.Label(ed, text="Description (what the trigger word becomes)", style="Muted.TLabel").grid(
            row=2, column=0, columnspan=4, sticky="w", padx=px(4), pady=px(4, 0))
        self.e_text = self._text(ed, 4, undo=True)
        self.e_text.grid(row=3, column=0, columnspan=4, sticky="ew", padx=px(4), pady=px(3))

        rf = ttk.Frame(ed)
        rf.grid(row=4, column=0, columnspan=4, sticky="ew", padx=px(4), pady=px(4, 2))
        ttk.Label(rf, text="Reference pictures", style="Bold.TLabel").pack(side="left")
        self.describe_btn = ttk.Button(rf, text="✨ Describe from pictures", style="Accent.TButton",
                                       command=self.describe_entry)
        self.describe_btn.pack(side="right")
        ttk.Button(rf, text="Clear", command=self.clear_refs).pack(side="right", padx=px(4))
        ttk.Button(rf, text="Add pictures...", command=self.add_refs).pack(side="right")
        self.thumb_bar = tk.Frame(ed, bg=C["bg"], height=px(84))
        self.thumb_bar.grid(row=5, column=0, columnspan=4, sticky="ew", padx=px(4))
        self.ref_status = ttk.Label(ed, text="", style="Muted.TLabel", wraplength=px(600))
        self.ref_status.grid(row=6, column=0, columnspan=4, sticky="w", padx=px(4))
        self._ref_imgs = []

        eb = ttk.Frame(ed)
        eb.grid(row=7, column=0, columnspan=4, sticky="ew", padx=px(4), pady=px(4, 0))
        ttk.Button(eb, text="New entry", command=self.new_entry).pack(side="left")
        ttk.Button(eb, text="Save entry", style="Accent.TButton", command=self.save_entry).pack(side="left", padx=px(4))
        ttk.Button(eb, text="Delete entry", command=self.delete_entry).pack(side="left")
        ttk.Button(eb, text="Insert into prompt", command=self.insert_trigger).pack(side="right")
        return f

    def _build_settings_tab(self, parent):
        outer = ScrollFrame(parent)
        f = outer.inner
        f.columnconfigure(0, weight=1)
        rows = iter(range(100))

        def box(title, stretch=2):
            """A settings group. They are stacked in one column so nothing gets cut off."""
            lf = ttk.LabelFrame(f, text="  " + title + "  ", padding=px(12, 8))
            lf.grid(row=next(rows), column=0, sticky="nsew", padx=px(4), pady=px(6))
            lf.columnconfigure(stretch, weight=1)   # tips (column 2) shrink first, never the fields
            return lf

        def field(parent, label, var, row, width=10, values=None, tip="", readonly=False):
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=px(4), pady=px(3))
            if values is not None:
                w = ttk.Combobox(parent, textvariable=var, values=values, width=width,
                                 state="readonly" if readonly else "normal")
            else:
                w = ttk.Entry(parent, textvariable=var, width=width)
            w.grid(row=row, column=1, sticky="w", padx=px(4), pady=px(3))
            if tip:
                ttk.Label(parent, text=tip, style="Muted.TLabel").grid(row=row, column=2, sticky="w", padx=px(4))
            return w

        names = ("width", "height", "steps", "cfg", "sampler", "sched", "ipp", "pad", "seed", "maxsec",
                 "per_min", "rest_every", "rest_for", "retries", "reconnect", "hq_strength",
                 "text_encoder", "vae")
        self.v = {n: tk.StringVar() for n in names}
        v = self.v

        img = box("IMAGE")
        self.preset_var = tk.StringVar()
        pbox = field(img, "Size preset", self.preset_var, 0, width=26, values=list(SIZE_PRESETS), readonly=True)
        pbox.grid(columnspan=2)
        pbox.bind("<<ComboboxSelected>>", self.on_preset)
        field(img, "Width", v["width"], 1)
        field(img, "Height", v["height"], 2)
        field(img, "Steps", v["steps"], 3)
        field(img, "CFG", v["cfg"], 4)
        self.sampler_box = field(img, "Sampler", v["sampler"], 5, width=18, values=[])
        self.sched_box = field(img, "Scheduler", v["sched"], 6, width=18, values=[])
        field(img, "Seed", v["seed"], 7, tip="-1 = random")
        self.hq_var = tk.BooleanVar()
        ttk.Checkbutton(img, text="High quality pass: enlarge 1.5x and redraw details (sharper, about 2x slower)",
                        variable=self.hq_var).grid(row=8, column=0, columnspan=3, sticky="w", padx=px(4),
                                                   pady=px(6, 3))
        self.te_box = field(img, "Text encoder", v["text_encoder"], 10, width=30, values=[],
                            tip="only for models in diffusion_models")
        self.vae_box = field(img, "VAE", v["vae"], 11, width=30, values=[])
        field(img, "Quality strength", v["hq_strength"], 9, width=6, values=["0.3", "0.35", "0.4", "0.5"],
              tip="0.3 = only sharpen, 0.5 = redraw more detail")

        spd = box("SPEED & BREAKS")
        field(spd, "Max images / minute", v["per_min"], 0, width=6, tip="0 = as fast as possible")
        field(spd, "Break every (min)", v["rest_every"], 1, width=6, tip="0 = no breaks")
        field(spd, "Break length (min)", v["rest_for"], 2, width=6, tip="cool-down time")
        self.free_var = tk.BooleanVar()
        ttk.Checkbutton(spd, text="Unload model during breaks (frees GPU)",
                        variable=self.free_var).grid(row=3, column=0, columnspan=3, sticky="w", padx=px(4), pady=px(3))
        field(spd, "Max seconds / image", v["maxsec"], 4, width=6, tip="skip it after this")
        field(spd, "Retries if it fails", v["retries"], 5, width=6, values=["0", "1", "2", "3"])
        field(spd, "Wait for ComfyUI (min)", v["reconnect"], 6, width=6, tip="if it closes / crashes")

        out = box("FILES")
        field(out, "Images per prompt", v["ipp"], 0, width=6, values=["1", "2", "3", "4"],
              tip="2-4 = extra 7_v2.png ...")
        field(out, "Zero pad names", v["pad"], 1, width=6, values=["0", "2", "3", "4"], tip="3 = 001.png")

        srv = box("COMFYUI", stretch=1)
        self.server_var = tk.StringVar()
        ttk.Label(srv, text="Servers").grid(row=0, column=0, sticky="w", padx=px(4), pady=px(3))
        ttk.Entry(srv, textvariable=self.server_var).grid(row=0, column=1, sticky="ew", padx=px(4), pady=px(3))
        ttk.Label(srv, text="Desktop app: 8000, portable: 8188. Separate with commas.",
                  style="Muted.TLabel").grid(row=1, column=0, columnspan=3, sticky="w", padx=px(4))
        self.comfy_app_var = tk.StringVar()
        ttk.Label(srv, text="ComfyUI app").grid(row=2, column=0, sticky="w", padx=px(4), pady=px(3))
        ttk.Entry(srv, textvariable=self.comfy_app_var).grid(row=2, column=1, sticky="ew", padx=px(4), pady=px(3))
        ttk.Button(srv, text="Browse...", command=self.browse_comfy_app).grid(row=2, column=2, padx=px(4), pady=px(3))
        ttk.Label(srv, text="Empty = the ComfyUI from Comfy Desktop (hidden). Portable: run_nvidia_gpu.bat.",
                  style="Muted.TLabel").grid(row=3, column=0, columnspan=3, sticky="w", padx=px(4))
        self.start_comfy_var = tk.BooleanVar()
        ttk.Checkbutton(srv, text="Start ComfyUI when this app opens (and close it when this app closes)",
                        variable=self.start_comfy_var).grid(row=4, column=0, columnspan=3, sticky="w",
                                                            padx=px(4), pady=px(3))

        look = box("APPEARANCE")
        self.theme_var = tk.StringVar()
        field(look, "Theme", self.theme_var, 0, width=8, values=list(THEMES), readonly=True,
              tip="applied when you restart the app")

        pr = box("PROMPT", stretch=1)
        ttk.Label(pr, text="Style added at the end (only if the prompt has no style words)").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=px(4))
        self.suffix_text = self._text(pr, 3)
        self.suffix_text.grid(row=1, column=0, columnspan=2, sticky="ew", padx=px(4), pady=px(2, 6))
        self.english_var = tk.BooleanVar()
        ttk.Checkbutton(pr, text="Text in images only in English (adds a line to every prompt that "
                                 "doesn't say \"no text\")", variable=self.english_var,
                        command=self.update_final_prompt).grid(row=2, column=0, columnspan=2, sticky="w", padx=px(4))
        ttk.Label(pr, text="Negative prompt (ignored by ComfyUI when CFG is 1.0)").grid(
            row=3, column=0, columnspan=2, sticky="w", padx=px(4), pady=px(6, 0))
        self.neg_text = self._text(pr, 2)
        self.neg_text.grid(row=4, column=0, columnspan=2, sticky="ew", padx=px(4), pady=px(2))

        b = ttk.Frame(f)
        b.grid(row=next(rows), column=0, sticky="w", padx=px(4), pady=px(8))
        ttk.Button(b, text="Save settings", style="Accent.TButton", command=self.save_settings).pack(side="left")
        ttk.Button(b, text="Reset to defaults", command=self.reset_settings).pack(side="left", padx=px(6))
        ttk.Label(f, text="Saved in zanime_gui_settings.json. The console version (run_zanime_batch.bat) "
                          "uses the values at the top of zanime_batch.py.", style="Muted.TLabel",
                  wraplength=px(600)).grid(row=next(rows), column=0, sticky="w", padx=px(4))
        return outer

    def _build_log_tab(self, parent):
        f = ttk.Frame(parent, padding=px(10))
        top = ttk.Frame(f)
        top.pack(fill="x", pady=px(0, 6))
        ttk.Button(top, text="Clear", command=self.clear_log).pack(side="right")
        ttk.Button(top, text="Copy all", command=self.copy_log).pack(side="right", padx=px(4))
        lf = ttk.Frame(f)
        lf.pack(fill="both", expand=True)
        self.log_text = self._text(lf, 10, state="disabled", font=("Consolas", 9))
        lsb = ttk.Scrollbar(lf, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=lsb.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        lsb.pack(side="right", fill="y")
        self.log_text.tag_configure("err", foreground=C["err"])
        self.log_text.tag_configure("ok", foreground=C["ok"])
        self.log_text.tag_configure("time", foreground=C["subtle"])
        return f

    def _bind_keys(self):
        self.bind("<Control-Return>", lambda e: self.start_selected())
        self.bind("<F5>", lambda e: self.load_file())
        self.bind("<Control-f>", lambda e: (self.filter_entry.focus_set(), "break")[1])
        self.bind("<Control-s>", lambda e: self.save_settings())
        self.filter_entry.bind("<Escape>", lambda e: self.filter_var.set(""))

    def _on_tab(self, _e=None):
        if self.right.select() == str(self.log_tab):
            self.unseen_errors = 0
            self.right.tab(self.log_tab, text="Log")

    # ------------------------------------------------------------------ settings

    def _load_saved(self):
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return {}

    def _fill_settings_fields(self):
        s, v = self.s, self.v
        self.model_var.set(s["model"])
        for key, name in (("width", "width"), ("height", "height"), ("steps", "steps"), ("cfg", "cfg"),
                          ("sampler", "sampler"), ("scheduler", "sched"), ("images_per_prompt", "ipp"),
                          ("zero_pad", "pad"), ("seed", "seed"), ("max_seconds", "maxsec"),
                          ("max_per_minute", "per_min"), ("rest_every_min", "rest_every"),
                          ("rest_for_min", "rest_for"), ("retries", "retries"),
                          ("reconnect_min", "reconnect"), ("hires_strength", "hq_strength"),
                          ("text_encoder", "text_encoder"), ("vae", "vae")):
            v[name].set(str(s[key]))
        self.free_var.set(bool(s["free_on_rest"]))
        self.hq_var.set(bool(s["hires"]))
        self.english_var.set(bool(s["english_text"]))
        self.server_var.set(", ".join(s["servers"]))
        self.comfy_app_var.set(s["comfy_app"])
        self.start_comfy_var.set(bool(s["start_comfy"]))
        self.theme_var.set(s["theme"] if s["theme"] in THEMES else "dark")
        for box, text in ((self.suffix_text, s["style_suffix"]), (self.neg_text, s["negative"])):
            box.delete("1.0", "end")
            box.insert("1.0", text)
        self.preset_var.set(next((k for k, val in SIZE_PRESETS.items()
                                  if val == (int(s["width"]), int(s["height"]))), ""))

    def read_settings(self, quiet=False):
        """Reads the fields into a settings dict. Returns None (and explains) if something is wrong."""
        s, v = dict(self.s), self.v
        try:
            s["width"] = int(v["width"].get())
            s["height"] = int(v["height"].get())
            s["steps"] = int(v["steps"].get())
            s["cfg"] = float(v["cfg"].get())
            s["images_per_prompt"] = int(v["ipp"].get())
            s["zero_pad"] = int(v["pad"].get() or 0)
            s["seed"] = int(v["seed"].get() or -1)
            s["max_seconds"] = int(v["maxsec"].get() or 0)
            s["max_per_minute"] = _num(v["per_min"].get())
            s["rest_every_min"] = _num(v["rest_every"].get())
            s["rest_for_min"] = _num(v["rest_for"].get())
            s["retries"] = int(v["retries"].get() or 0)
            s["reconnect_min"] = _num(v["reconnect"].get())
            s["hires_strength"] = float(v["hq_strength"].get() or core.HIRES_STRENGTH)
        except ValueError:
            if not quiet:
                messagebox.showerror("Settings", "Width, height, steps, images per prompt, zero pad, seed, "
                                                 "max seconds and retries must be whole numbers; CFG, "
                                                 "images per minute and minutes must be numbers.")
            return None
        problems = []
        if not (256 <= s["width"] <= 4096 and 256 <= s["height"] <= 4096):
            problems.append("Width and height must be between 256 and 4096.")
        elif s["width"] % 16 or s["height"] % 16:
            problems.append("Width and height must be multiples of 16 (e.g. 1344 x 768).")
        if not 1 <= s["steps"] <= 150:
            problems.append("Steps must be 1-150.")
        if not 1 <= s["images_per_prompt"] <= 8:
            problems.append("Images per prompt must be 1-8.")
        if not 0 <= s["zero_pad"] <= 6:
            problems.append("Zero pad must be 0-6.")
        if min(s["max_per_minute"], s["rest_every_min"], s["rest_for_min"], s["reconnect_min"],
               s["retries"], s["max_seconds"]) < 0:
            problems.append("Speed & breaks values can't be negative.")
        s["model"] = self.model_var.get().strip()
        s["sampler"] = v["sampler"].get().strip()
        s["text_encoder"] = v["text_encoder"].get().strip()
        s["vae"] = v["vae"].get().strip()
        o = self.options or {}
        if s["model"] in o.get("unets", []) and s["model"] not in o.get("models", []):
            s["model_type"] = "diffusion"
        elif s["model"] in o.get("models", []):
            s["model_type"] = "checkpoint"
        s["scheduler"] = v["sched"].get().strip()
        if not s["model"]:
            problems.append("Pick a model.")
        s["free_on_rest"] = bool(self.free_var.get())
        s["hires"] = bool(self.hq_var.get())
        if not 0.1 <= s["hires_strength"] <= 0.8:
            problems.append("Quality strength must be 0.1-0.8.")
        s["english_text"] = bool(self.english_var.get())
        s["style_suffix"] = self.suffix_text.get("1.0", "end").strip()
        s["negative"] = self.neg_text.get("1.0", "end").strip()
        s["servers"] = [x.strip() for x in self.server_var.get().replace(";", ",").split(",") if x.strip()]
        s["comfy_app"] = self.comfy_app_var.get().strip().strip('"')
        s["start_comfy"] = bool(self.start_comfy_var.get())
        s["theme"] = self.theme_var.get() or "dark"
        if problems:
            if not quiet:
                messagebox.showerror("Settings", "\n".join(problems))
            return None
        return s

    def save_settings(self, quiet=False, reload=True):
        s = self.read_settings(quiet)
        if s is None:
            return False
        names_changed = (s["zero_pad"] != self.s["zero_pad"]
                         or s["images_per_prompt"] != self.s["images_per_prompt"]
                         or s["save_to"] != self.s["save_to"])
        self.s = s
        self._write_settings_file()
        if not quiet:
            self.log("Settings saved.", "ok")
        if reload and names_changed and self.items:
            self.load_file()
        else:
            self.update_summary()
        self.update_final_prompt()
        return True

    def _write_settings_file(self):
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as fh:
                json.dump({"settings": self.s, "last_file": self.file_var.get(),
                           "sheet_for": self.sheet_for, "avg_seconds": self.avg_job}, fh, indent=2)
        except OSError as e:
            self.log("Could not save settings: {}".format(e), "err")

    def reset_settings(self):
        if messagebox.askyesno("Settings", "Reset all settings to the defaults from zanime_batch.py?"):
            self.s = core.default_settings()
            self._fill_settings_fields()
            self.save_settings()
            self.refresh_server_lists()

    def on_preset(self, _e=None):
        w, h = SIZE_PRESETS[self.preset_var.get()]
        self.v["width"].set(str(w))
        self.v["height"].set(str(h))

    # ------------------------------------------------------------------ files

    def browse_file(self):
        start = os.path.dirname(self.file_var.get()) or core.HERE
        path = filedialog.askopenfilename(initialdir=start, title="Pick a prompt file",
                                          filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if path:
            self.file_var.set(os.path.normpath(path))
            self.overrides.clear()
            self.load_file()

    def browse_comfy_app(self):
        path = filedialog.askopenfilename(title="ComfyUI program (Comfy Desktop.exe or run_nvidia_gpu.bat)",
                                          filetypes=[("Programs", "*.exe *.bat *.cmd"), ("All files", "*.*")])
        if path:
            self.comfy_app_var.set(os.path.normpath(path))

    def browse_save_to(self):
        path = filedialog.askdirectory(initialdir=self.s["save_to"] or core.HERE,
                                       title="Base folder (a sub folder per prompt file is made in it)")
        if path:
            self.s["save_to"] = os.path.normpath(path)
            self.save_settings(quiet=True)
            self.load_file()

    def out_dir(self):
        path = self.file_var.get().strip()
        return core.output_dir(path, self.s["save_to"]) if path else None

    def load_file(self):
        if self.busy():
            messagebox.showinfo("Busy", "Stop the batch first.")
            return
        path = self.file_var.get().strip()
        if not os.path.isfile(path):
            messagebox.showerror("Prompt file", "File not found:\n" + path)
            return
        try:
            items, mode, empty = core.parse_prompt_file(path)
        except Exception as e:
            messagebox.showerror("Prompt file", "Could not read the file:\n{}".format(e))
            return
        self.save_settings(quiet=True, reload=False)   # use the zero pad etc. now in the fields
        dups = core.make_names_unique(items, self.s["zero_pad"])
        self.items = items
        self.status.clear()
        self.errors.clear()
        self.current_label = None
        self.out_var.set(self.out_dir())
        self.refresh_status(rebuild=True)

        name = os.path.basename(path)
        self.title("Z-Anime Batch - " + name)
        self.file_title.configure(text=name)
        self.log("Loaded {}: {} prompts ({} format).".format(name, len(items), mode))
        if not items:
            self.log("No prompts found. Use 'Prompt: ...' lines, or one prompt per line.", "err")
        nums = [it["number"] for it in items]
        if mode == "script" and nums:
            missing = sorted(set(range(min(nums), max(nums) + 1)) - set(nums))
            if missing:
                self.log("! Missing IMAGE numbers: " + ", ".join(map(str, missing)), "err")
        if empty:
            self.log("! IMAGE blocks without a 'Prompt:' line (skipped): " + ", ".join(map(str, empty)), "err")
        if dups:
            self.log("! IMAGE numbers used twice: {} (extra ones saved as 7b, 7c ...)".format(
                ", ".join(map(str, dups))), "err")
        key = core.sheet_key(path)
        sheet = self.sheet_for.get(key)
        if sheet not in core.list_sheets():
            sheet = self.sheet_name           # new prompt file: keep the sheet in use
        if sheet != self.sheet_name:
            self.pick_sheet(sheet, remember=False)
        if self.sheet_name:
            self.sheet_for[key] = self.sheet_name
            self.log("Using sheet '{}' ({} characters / places).".format(
                self.sheet_name, len(self.sheet["entries"])))
        kids = self.tree.get_children()
        if kids:
            self.tree.selection_set(kids[0])
            self.tree.see(kids[0])
        else:
            self.show_item(None)

    def edit_file(self):
        path = self.file_var.get().strip()
        if os.path.isfile(path):
            os.startfile(path)

    def open_out_dir(self):
        d = self.out_dir()
        if not d:
            return
        os.makedirs(d, exist_ok=True)
        os.startfile(d)

    # ------------------------------------------------------------------ list / status

    def item_by_label(self, label):
        return self._by_label.get(label) if hasattr(self, "_by_label") else None

    def _visible_items(self):
        words = self.filter_var.get().lower().split()
        if not words:
            return self.items
        out = []
        for it in self.items:
            hay = " ".join((it["label"], it["info"], self.overrides.get(it["label"], it["prompt"]),
                            STATUS_TEXT[self.status.get(it["label"], "todo")])).lower()
            if all(w in hay for w in words):
                out.append(it)
        return out

    def _schedule_filter(self):
        if self._filter_job:
            self.after_cancel(self._filter_job)
        self._filter_job = self.after(200, lambda: self.refresh_status(rebuild=True, scan=False))

    def refresh_status(self, rebuild=False, scan=True):
        """Checks which images exist (scan) and updates the list. Only rebuilds rows when needed."""
        self._filter_job = None
        self._by_label = {it["label"]: it for it in self.items}
        if scan:
            d = self.out_dir()
            ipp = self.s["images_per_prompt"]
            existing = set(os.listdir(d)) if d and os.path.isdir(d) else set()
            for it in self.items:
                if self.status.get(it["label"]) in ("running", "queued") and self.busy():
                    continue
                if all(n in existing for n in core.image_names(it["label"], ipp)):
                    self.status[it["label"]] = "done"
                elif self.status.get(it["label"]) != "failed":
                    self.status[it["label"]] = "todo"
        visible = self._visible_items()
        labels = [it["label"] for it in visible]
        if rebuild or list(self.tree.get_children()) != labels:
            keep = set(self.tree.selection())
            self.tree.delete(*self.tree.get_children())
            for i, it in enumerate(visible):
                values, tags = self._row_values(it, i)
                self.tree.insert("", "end", iid=it["label"], values=values, tags=tags)
            self.tree.selection_set([k for k in keep if self.tree.exists(k)])
        else:
            for i, it in enumerate(visible):
                values, tags = self._row_values(it, i)
                self.tree.item(it["label"], values=values, tags=tags)
        self.update_summary()

    def _row_values(self, it, index=None):
        st = self.status.get(it["label"], "todo")
        info = it["info"] or it["prompt"]
        if it["label"] in self.overrides:
            info = "[edited] " + info
        if index is None:
            index = self.tree.index(it["label"]) if self.tree.exists(it["label"]) else 0
        tags = (st, "odd") if index % 2 else (st,)
        return (it["label"] + ".png", STATUS_TEXT[st], core.short(info, 140)), tags

    def update_row(self, label):
        it = self.item_by_label(label)
        if it and self.tree.exists(label):
            values, tags = self._row_values(it)
            self.tree.item(label, values=values, tags=tags)
        self.update_summary()

    def update_summary(self):
        counts = {}
        for st in self.status.values():
            counts[st] = counts.get(st, 0) + 1
        n = len(self.items)
        for chip in self.chips.values():
            chip.pack_forget()
        if not n:
            self.summary_label.configure(text="No prompts loaded.")
            self.estimate_label.configure(text="")
            return
        self.summary_label.configure(text="{} prompts".format(n))
        for key, fmt in (("done", "✓ {} done"), ("todo", "○ {} missing"), ("failed", "✗ {} failed")):
            if counts.get(key) or key != "failed":
                self.chips[key].configure(text=fmt.format(counts.get(key, 0)))
                self.chips[key].pack(side="left", padx=px(8, 0))
        left = counts.get("todo", 0) + counts.get("failed", 0)
        if self.busy() or not left:
            self.estimate_label.configure(text="" if self.busy() else "All images are made.")
            return
        txt = "About {} for the rest".format(core.fmt_duration(
            core.estimate_seconds(left, self.s, self.avg_job)))
        extras = []
        if self.s["rest_every_min"] and self.s["rest_for_min"]:
            extras.append("{:g} min break every {:g} min".format(self.s["rest_for_min"], self.s["rest_every_min"]))
        if self.s["max_per_minute"]:
            extras.append("max {:g} / min".format(self.s["max_per_minute"]))
        if not self.avg_job:
            extras.append("guess - gets exact after the first images")
        self.estimate_label.configure(text=txt + ("  (" + ", ".join(extras) + ")" if extras else ""))

    def select_by(self, status):
        rows = [it["label"] for it in self.items
                if self.status.get(it["label"]) == status and self.tree.exists(it["label"])]
        self.tree.selection_set(rows)
        if rows:
            self.tree.see(rows[0])

    def on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        if sel[0] != self.current_label:
            self.show_item(sel[0])

    def show_item(self, label):
        it = self.item_by_label(label)
        self.current_label = label if it else None
        self.preview_version = 0
        self.prompt_text.delete("1.0", "end")
        if it:
            self.info_label.configure(text="{}.png   {}".format(label, it["info"]))
            self.err_label.configure(text=self.errors.get(label, ""))
            self.prompt_text.insert("1.0", self.overrides.get(label, it["prompt"]))
        else:
            self.info_label.configure(text="Select an image on the left.")
            self.err_label.configure(text="")
        self.prompt_text.edit_modified(False)
        self.prompt_text.edit_reset()
        self._update_edit_label()
        self._schedule_preview()
        self.update_final_prompt()

    # ------------------------------------------------------------------ prompt editing

    def on_prompt_modified(self, _e=None):
        if not self.prompt_text.edit_modified():
            return
        self.prompt_text.edit_modified(False)
        self.update_final_prompt()
        it = self.item_by_label(self.current_label)
        if not it:
            return
        text = " ".join(self.prompt_text.get("1.0", "end").split())
        if text and text != " ".join(it["prompt"].split()):
            self.overrides[it["label"]] = text
        else:
            self.overrides.pop(it["label"], None)
        self._update_edit_label()
        self.update_row(it["label"])

    def _update_edit_label(self):
        if self.current_label in self.overrides:
            self.edit_label.configure(text="Edited - used when you make / redo it (the .txt is not changed).",
                                      foreground=C["warn"])
        else:
            self.edit_label.configure(text="Prompt from the file. You can edit it here.",
                                      foreground=C["muted"])

    def reset_prompt(self):
        it = self.item_by_label(self.current_label)
        if it:
            self.overrides.pop(it["label"], None)
            self.show_item(it["label"])
            self.update_row(it["label"])

    def copy_prompt(self):
        self.clipboard_clear()
        self.clipboard_append(self.prompt_text.get("1.0", "end").strip())
        self.log("Prompt copied.")

    def update_final_prompt(self):
        text = " ".join(self.prompt_text.get("1.0", "end").split()) if self.current_label else ""
        final = core.finish_prompt(core.apply_sheet(text, self.sheet),
                                   self.suffix_text.get("1.0", "end").strip(),
                                   self.english_var.get()) if text else ""
        self.final_text.configure(state="normal")
        self.final_text.delete("1.0", "end")
        self.final_text.insert("1.0", final)
        self.final_text.configure(state="disabled")

    # ------------------------------------------------------------------ character / place sheets

    def refresh_sheet_list(self):
        self.sheet_box.configure(values=[NO_SHEET] + core.list_sheets())

    def pick_sheet(self, name, remember=True):
        self.commit_entry()
        if name == NO_SHEET:
            name = None
        sheet = None
        if name:
            try:
                sheet = core.load_sheet(name)
            except Exception as e:
                self.log("Could not read sheet {}: {}".format(name, e), "err")
                name = None
        self.sheet_name, self.sheet = name, sheet
        self.sheet_var.set(name or NO_SHEET)
        self.keep_trigger_var.set(bool(sheet and sheet["keep_trigger"]))
        self.fill_sheet_tree()
        self.show_entry(None)
        if remember and self.file_var.get().strip():
            key = core.sheet_key(self.file_var.get().strip())
            if name:
                self.sheet_for[key] = name
            else:
                self.sheet_for.pop(key, None)
            self._write_settings_file()
        self.update_final_prompt()

    def write_sheet(self):
        try:
            core.save_sheet(self.sheet_name, self.sheet)
        except OSError as e:
            self.log("Could not save sheet: {}".format(e), "err")

    def _entry_row(self, e):
        refs = len(e.get("refs", []))
        return (e.get("type", ""), e["trigger"],
                e.get("name", "") + ("   \U0001f5bc {}".format(refs) if refs else ""))

    def fill_sheet_tree(self):
        self.sheet_tree.delete(*self.sheet_tree.get_children())
        for i, e in enumerate(self.sheet["entries"] if self.sheet else []):
            self.sheet_tree.insert("", "end", iid=str(i), values=self._entry_row(e),
                                   tags=("odd",) if i % 2 else ())
        self.sheet_tree.tag_configure("odd", background=C["stripe"])

    def show_entry(self, index):
        self.entry_index = index
        e = self.sheet["entries"][index] if index is not None else {}
        self.e_name.set(e.get("name", ""))
        self.e_type.set(e.get("type", "character"))
        self.e_trigger.set(e.get("trigger", ""))
        self.e_text.delete("1.0", "end")
        self.e_text.insert("1.0", e.get("text", ""))
        self.e_refs = list(e.get("refs", []))
        self.ref_status.configure(text="")
        self.render_refs()

    def _entry_fields(self):
        return {"name": self.e_name.get().strip(), "type": self.e_type.get() or "character",
                "trigger": self.e_trigger.get().strip(),
                "text": " ".join(self.e_text.get("1.0", "end").split()),
                "refs": list(self.e_refs)}

    # --- reference pictures

    def _ref_dir(self):
        return os.path.join(core.SHEETS_DIR, self.sheet_name + " - pictures")

    def render_refs(self):
        for w in self.thumb_bar.winfo_children():
            w.destroy()
        self._ref_imgs = []
        if not self.e_refs:
            ttk.Label(self.thumb_bar, text="No pictures. Add 1-4 clear pictures of this character "
                                           "(full body + face works best), then press Describe.",
                      style="Muted.TLabel").pack(side="left", pady=px(6))
            return
        for rel in self.e_refs:
            path = core.ref_path(rel)
            if not path:
                continue
            try:
                img = self._thumb(path, px(120), px(78))
                w = tk.Label(self.thumb_bar, image=img, bg=C["bg"], cursor="hand2")
                self._ref_imgs.append(img)
            except Exception:          # JPG / WebP without Pillow: show the name instead
                w = tk.Label(self.thumb_bar, text=os.path.basename(rel)[:18], bg=C["field"], fg=C["muted"],
                             width=16, height=4, relief="solid", bd=1, cursor="hand2")
            w.pack(side="left", padx=px(0, 6), pady=px(4))
            w.bind("<Button-1>", lambda e, p=path: os.path.exists(p) and os.startfile(p))
            w.bind("<Button-3>", lambda e, r=rel: self.remove_ref(r))

    def add_refs(self):
        if not self.sheet:
            messagebox.showinfo("Sheet", "Make a sheet first (New...) or pick one.")
            return
        paths = filedialog.askopenfilenames(
            title="Pictures of this character", initialdir=os.path.expanduser("~"),
            filetypes=[("Pictures", "*.png *.jpg *.jpeg *.webp"), ("All files", "*.*")])
        if not paths:
            return
        os.makedirs(self._ref_dir(), exist_ok=True)
        base = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in
                       (self.e_trigger.get().strip() or "character"))
        for src in paths:
            ext = os.path.splitext(src)[1].lower()
            name = "{}_{}{}".format(base, uuid.uuid4().hex[:6], ext)
            try:
                shutil.copyfile(src, os.path.join(self._ref_dir(), name))
            except OSError as e:
                self.log("Could not copy {}: {}".format(src, e), "err")
                continue
            self.e_refs.append(os.path.relpath(os.path.join(self._ref_dir(), name), core.SHEETS_DIR))
        self.render_refs()
        self._save_refs()
        self.ref_status.configure(text="{} picture(s). Right-click a picture to remove it. "
                                       "Press Describe to write the description.".format(len(self.e_refs)))

    def _save_refs(self):
        if self.entry_index is not None:
            self.commit_entry()

    def remove_ref(self, rel):
        if rel in self.e_refs and messagebox.askyesno("Pictures", "Remove {}?".format(os.path.basename(rel))):
            self.e_refs.remove(rel)
            self._delete_ref_files([rel])
            self.render_refs()
            self._save_refs()

    def clear_refs(self):
        if self.e_refs and messagebox.askyesno("Pictures", "Remove all {} pictures of this entry?".format(
                len(self.e_refs))):
            self._delete_ref_files(self.e_refs)
            self.e_refs = []
            self.render_refs()
            self._save_refs()

    def _delete_ref_files(self, rels):
        for rel in rels:
            try:
                path = core.ref_path(rel)
                if path:
                    os.remove(path)
            except OSError:
                pass

    def describe_entry(self):
        if self.describing:
            return
        paths = [p for p in map(core.ref_path, self.e_refs) if p and os.path.isfile(p)]
        if not paths:
            messagebox.showinfo("Describe", "Add pictures of the character first (Add pictures...).")
            return
        if not self.server:
            messagebox.showerror("ComfyUI", "Not connected to ComfyUI. Open ComfyUI and press Connect.")
            return
        if " ".join(self.e_text.get("1.0", "end").split()) and not messagebox.askyesno(
                "Describe", "Replace the description with a new one written from the pictures?"):
            return
        self.describing = True
        self.describe_btn.configure(state="disabled")
        hint = self.e_name.get().strip()
        token = (self.sheet_name, self.entry_index, tuple(self.e_refs))
        self.ref_status.configure(text="Looking at the pictures... (about 10 s each, waits for an image "
                                       "being made first)", foreground=C["accent"])
        server = self.server

        def job():
            try:
                text = core.describe_character(server, paths, hint, lambda k, n: self.events.put(
                    ("describe_step", k, n)))
                self.events.put(("described", token, text, None))
            except Exception as e:
                self.events.put(("described", token, None, str(e)))
        threading.Thread(target=job, daemon=True).start()

    def on_described(self, token, text, error):
        self.describing = False
        self.describe_btn.configure(state="normal")
        if error:
            self.ref_status.configure(text="Could not describe: " + error, foreground=C["err"])
            self.log("Describe failed: " + error, "err")
            return
        if token != (self.sheet_name, self.entry_index, tuple(self.e_refs)):
            self.clipboard_clear()
            self.clipboard_append(text)
            self.ref_status.configure(text="You switched entries, so the description was copied to the "
                                           "clipboard instead.", foreground=C["warn"])
            return
        self.e_text.delete("1.0", "end")
        self.e_text.insert("1.0", text)
        if self.entry_index is not None:
            self.commit_entry()
            note = "Saved."
        else:
            note = "Give it a trigger word and press Save entry."
        self.ref_status.configure(text="Description written from the pictures - check it and edit if "
                                       "something is wrong. " + note, foreground=C["ok"])
        self.log("Described '{}' from {} picture(s).".format(self.e_trigger.get().strip() or "new entry",
                                                              len(token[2])), "ok")

    def on_sheet_select(self, _e=None):
        sel = self.sheet_tree.selection()
        if not sel or int(sel[0]) == self.entry_index:
            return
        self.commit_entry()
        self.show_entry(int(sel[0]))

    def commit_entry(self, quiet=True):
        """Saves the entry being edited into the sheet. Returns False if it can't."""
        new = self._entry_fields()
        if not self.sheet:
            if not quiet and (new["trigger"] or new["text"]):
                messagebox.showinfo("Sheet", "Make a sheet first (New...) or pick one.")
                return False
            return True
        entries = self.sheet["entries"]
        old = entries[self.entry_index] if self.entry_index is not None else None
        if old is not None and all(old.get(k, [] if k == "refs" else "") == val for k, val in new.items()):
            return True
        if old is None and not (new["trigger"] or new["text"] or new["name"] or new["refs"]):
            return True
        problem = None
        if not new["trigger"]:
            problem = "Give it a trigger word (the word you write in prompts)."
        elif not new["text"]:
            problem = "Write the description the trigger word is replaced with."
        else:
            clash = next((e for i, e in enumerate(entries) if i != self.entry_index
                          and e["trigger"].lower() == new["trigger"].lower()), None)
            if clash:
                problem = "The trigger word '{}' is already used by {}.".format(
                    new["trigger"], clash.get("name") or "another entry")
        if problem:
            if quiet:
                self.log("Sheet entry not saved: " + problem, "err")
            else:
                messagebox.showerror("Sheet", problem)
            return False
        if old is None:
            entries.append(new)
            self.entry_index = len(entries) - 1
            self.sheet_tree.insert("", "end", iid=str(self.entry_index), values=self._entry_row(new),
                                   tags=("odd",) if self.entry_index % 2 else ())
        else:
            old.update(new)
            self.sheet_tree.item(str(self.entry_index), values=self._entry_row(old))
        self.write_sheet()
        self.update_final_prompt()
        return True

    def save_entry(self):
        if self.commit_entry(quiet=False) and self.entry_index is not None:
            self.sheet_tree.selection_set(str(self.entry_index))
            self.sheet_tree.see(str(self.entry_index))
            self.log("Saved '{}' in sheet '{}'.".format(self.e_trigger.get().strip(), self.sheet_name), "ok")

    def new_entry(self):
        self.commit_entry()
        self.sheet_tree.selection_remove(*self.sheet_tree.selection())
        self.show_entry(None)

    def delete_entry(self):
        if self.entry_index is None or not self.sheet:
            self.show_entry(None)
            return
        e = self.sheet["entries"][self.entry_index]
        if not messagebox.askyesno("Sheet", "Delete '{}' from the sheet?".format(e.get("name") or e["trigger"])):
            return
        self._delete_ref_files(e.get("refs", []))
        del self.sheet["entries"][self.entry_index]
        self.write_sheet()
        self.fill_sheet_tree()
        self.show_entry(None)
        self.update_final_prompt()

    def insert_trigger(self):
        trigger = self.e_trigger.get().strip()
        if not trigger:
            return
        if not self.current_label:
            messagebox.showinfo("Insert", "Select an image on the left first.")
            return
        self.prompt_text.insert("insert", trigger + ", ")
        self.right.select(0)
        self.prompt_text.focus_set()

    def on_keep_trigger(self):
        if self.sheet:
            self.sheet["keep_trigger"] = bool(self.keep_trigger_var.get())
            self.write_sheet()
            self.update_final_prompt()

    def _ask_sheet_name(self, default=""):
        name = simpledialog.askstring("New sheet", "Name of the sheet (e.g. the story name):",
                                      initialvalue=default, parent=self)
        name = "".join(c for c in (name or "") if c not in '<>:"/\\|?*').strip(" .")
        if name and name in core.list_sheets():
            messagebox.showerror("Sheet", "A sheet called '{}' already exists.".format(name))
            return None
        return name or None

    def _create_sheet(self, name):
        self.commit_entry()
        self.sheet_name, self.sheet = name, {"keep_trigger": False, "entries": []}
        self.show_entry(None)
        self.write_sheet()
        self.refresh_sheet_list()

    def new_sheet(self):
        name = self._ask_sheet_name()
        if name:
            self._create_sheet(name)
            self.pick_sheet(name)

    def import_sheet(self):
        path = filedialog.askopenfilename(
            initialdir=os.path.dirname(self.file_var.get()) or core.HERE,
            title="Pick a character / location sheet (.txt with 'Trigger word:' lines)",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if not path:
            return
        try:
            found = core.import_sheet_text(path)
        except Exception as e:
            messagebox.showerror("Import", "Could not read the file:\n{}".format(e))
            return
        if not found:
            messagebox.showerror("Import", "No characters found. The file needs 'Trigger word: x' lines.")
            return
        target = self.sheet_name
        if target:
            ans = messagebox.askyesnocancel(
                "Import", "Found {} characters / places / items.\n\nYes = add them to the sheet '{}'\n"
                          "No = make a new sheet".format(len(found), target))
            if ans is None:
                return
            if not ans:
                target = None
        if not target:
            target = self._ask_sheet_name(os.path.splitext(os.path.basename(path))[0])
            if not target:
                return
            self._create_sheet(target)
        self.pick_sheet(target)
        entries = self.sheet["entries"]
        index = {e["trigger"].lower(): i for i, e in enumerate(entries)}
        added = replaced = 0
        for e in found:
            i = index.get(e["trigger"].lower())
            if i is None:
                entries.append(e)
                added += 1
            else:
                entries[i] = e
                replaced += 1
        self.write_sheet()
        self.fill_sheet_tree()
        self.update_final_prompt()
        self.log("Imported into sheet '{}': {} new, {} replaced.".format(target, added, replaced), "ok")

    def delete_sheet(self):
        if not self.sheet_name:
            return
        if not messagebox.askyesno("Sheet", "Delete the whole sheet '{}' ({} entries)?".format(
                self.sheet_name, len(self.sheet["entries"]))):
            return
        name = self.sheet_name
        self.entry_index = None
        self.sheet_name, self.sheet = None, None
        try:
            os.remove(core.sheet_path(name))
            shutil.rmtree(os.path.join(core.SHEETS_DIR, name + " - pictures"), ignore_errors=True)
        except OSError as e:
            self.log("Could not delete sheet: {}".format(e), "err")
        self.sheet_for = {k: val for k, val in self.sheet_for.items() if val != name}
        self.refresh_sheet_list()
        self.pick_sheet(None)

    def open_sheets_dir(self):
        os.makedirs(core.SHEETS_DIR, exist_ok=True)
        os.startfile(core.SHEETS_DIR)

    # ------------------------------------------------------------------ preview

    def image_paths(self, label):
        d = self.out_dir()
        if not d or not label:
            return []
        return [os.path.join(d, n) for n in core.image_names(label, self.s["images_per_prompt"])]

    def _existing_images(self):
        return [p for p in self.image_paths(self.current_label) if os.path.exists(p)]

    def _schedule_preview(self):
        if self._preview_job:
            self.after_cancel(self._preview_job)
        self._preview_job = self.after(80, self.show_preview)

    def show_preview(self):
        self._preview_job = None
        paths = self._existing_images()
        if not paths:
            self.preview_img = None
            self.preview.configure(image="", text="No image yet")
            self.version_label.configure(text="")
            return
        self.preview_version %= len(paths)
        path = paths[self.preview_version]
        bw = max(self.preview.winfo_width() - px(8), px(100))
        bh = max(self.preview.winfo_height() - px(8), px(100))
        try:
            img = self._thumb(path, bw, bh)
        except Exception:
            self.preview.configure(image="", text="Can't show " + os.path.basename(path))
            return
        self.preview_img = img
        self.preview.configure(image=img, text="")
        self.version_label.configure(text="{}   ({} of {})".format(
            os.path.basename(path), self.preview_version + 1, len(paths)))

    def _thumb(self, path, bw, bh):
        key = (path, os.path.getmtime(path), bw, bh)
        img = self._thumbs.get(key)
        if img is None:
            if Image is not None:
                im = Image.open(path)
                im.thumbnail((bw, bh), getattr(Image, "Resampling", Image).LANCZOS)
                img = ImageTk.PhotoImage(im)
            else:
                img = tk.PhotoImage(file=path)
                factor = max(1, math.ceil(img.width() / bw), math.ceil(img.height() / bh))
                if factor > 1:
                    img = img.subsample(factor, factor)
            if len(self._thumbs) > 40:
                self._thumbs.clear()
            self._thumbs[key] = img
        return img

    def step_version(self, d):
        self.preview_version += d
        self.show_preview()

    def current_image(self):
        paths = self._existing_images()
        return paths[self.preview_version % len(paths)] if paths else None

    def open_image(self):
        p = self.current_image()
        if p:
            os.startfile(p)

    def delete_current(self):
        p = self.current_image()
        if not p or self.status.get(self.current_label) == "running":
            return
        if messagebox.askyesno("Delete", "Delete {} ?".format(os.path.basename(p))):
            self._remove(p)
            self.refresh_status()
            self.show_preview()

    def delete_selected(self):
        if self.busy():
            messagebox.showinfo("Busy", "Stop the batch first.")
            return
        files = [p for label in self.tree.selection() for p in self.image_paths(label) if os.path.exists(p)]
        if not files:
            messagebox.showinfo("Delete", "The selected rows have no images yet.")
            return
        if messagebox.askyesno("Delete", "Delete {} image file(s) of {} selected row(s)?".format(
                len(files), len(self.tree.selection()))):
            for p in files:
                self._remove(p)
            self.refresh_status()
            self.show_preview()

    def _remove(self, path):
        try:
            os.remove(path)
            self.log("Deleted " + os.path.basename(path))
        except OSError as e:
            self.log("Could not delete {}: {}".format(path, e), "err")

    # ------------------------------------------------------------------ ComfyUI

    def connect(self, start_app=False):
        """start_app: if ComfyUI isn't running, open it and wait until it answers (used at startup)."""
        servers = [x.strip() for x in self.server_var.get().replace(";", ",").split(",") if x.strip()]
        self._set_conn("connecting...", C["warn"])
        cmd = core.comfy_command(self.comfy_app_var.get().strip().strip('"'))
        start_app = start_app and self.start_comfy_var.get()

        def job():
            server = core.find_server(servers)
            if not server and start_app:
                if cmd:
                    server = self._start_comfy(cmd, servers)
                else:
                    self.events.put(("log", "Can't start ComfyUI: no Comfy Desktop install found. "
                                            "Pick it in Settings > ComfyUI app.", "err"))
            opts = core.server_options(server) if server else None
            self.events.put(("connected", server, opts))
        threading.Thread(target=job, daemon=True).start()

    def _start_comfy(self, cmd, servers, wait=300):
        """Runs in the connect thread. Returns the server once ComfyUI answers, None after `wait` seconds."""
        self.events.put(("log", "ComfyUI is not running - starting " + cmd[2]))
        try:
            self.comfy_proc = core.start_comfy(cmd)
        except OSError as e:
            self.events.put(("log", "Could not start ComfyUI: {}".format(e), "err"))
            return None
        hidden = cmd[0][0].lower().endswith("python.exe")
        start = time.time()
        while time.time() - start < wait:
            self.events.put(("conn_status", "starting ComfyUI... {}".format(_clock(time.time() - start))))
            time.sleep(2)
            server = core.find_server(servers)
            if server:
                self.events.put(("log", "ComfyUI is up after {:.0f} s.".format(time.time() - start), "ok"))
                return server
            if hidden and self.comfy_proc.poll() is not None:
                self.events.put(("log", "ComfyUI closed while starting. See comfyui_log.txt in the tool "
                                        "folder.", "err"))
                return None
        self.events.put(("log", "ComfyUI did not answer within {} minutes.".format(wait // 60), "err"))
        return None

    def _set_conn(self, text, color):
        self.conn_label.configure(text=text)
        self.conn_dot.configure(fg=color)

    def on_connected(self, server, opts):
        if not server:
            if not self.busy():
                self.server = None
            self._set_conn("ComfyUI not found", C["err"])
            self.log("Could not reach ComfyUI at {}. Open ComfyUI, check its port "
                     "(Settings > Server-Config) and press Connect.".format(self.server_var.get()), "err")
            return
        self.server = server
        self._set_conn(server.replace("http://", ""), C["ok"])
        self.log("Connected to ComfyUI at " + server, "ok")
        self.options = opts or {}
        self.refresh_server_lists()

    def refresh_server_lists(self):
        opts = self.options or {}
        models = opts.get("models", []) + opts.get("unets", [])
        self.te_box.configure(values=opts.get("text_encoders", []))
        self.vae_box.configure(values=opts.get("vaes", []))
        self.model_box.configure(values=models)
        self.sampler_box.configure(values=opts.get("samplers", []))
        self.sched_box.configure(values=opts.get("schedulers", []))
        if models and self.model_var.get() not in models:
            guess = next((m for m in models if any(k in m.lower() for k in ("z_image", "z-image", "z-anime"))), None)
            self.log("! Model '{}' is not in ComfyUI.".format(self.model_var.get()), "err")
            if guess:
                self.model_var.set(guess)
                self.log("  Picked '{}' instead. Press Save settings to keep it.".format(guess))
            else:
                self.log("  Pick a model in the Model box (top right).", "err")

    # ------------------------------------------------------------------ running

    def busy(self):
        return self.worker is not None and self.worker.is_alive()

    def start_missing(self):
        todo = [it for it in self.items if self.status.get(it["label"]) in ("todo", "failed")]
        if not todo:
            messagebox.showinfo("Nothing to do", "All images are made. Select rows and press "
                                                 "'Make / redo selected' to redo some.")
            return
        self.start(todo)

    def start_selected(self):
        if self.busy():
            return
        labels = set(self.tree.selection())
        todo = [it for it in self.items if it["label"] in labels]
        if not todo:
            messagebox.showinfo("Nothing selected", "Select one or more rows on the left first.")
            return
        existing = [it["label"] for it in todo if self.status.get(it["label"]) == "done"]
        if existing and not messagebox.askyesno(
                "Redo", "{} of these already have images ({}). Replace them with new ones?".format(
                    len(existing), ", ".join(existing[:10]) + (" ..." if len(existing) > 10 else ""))):
            return
        self.start(todo)

    def start(self, todo):
        if self.busy():
            return
        if not self.save_settings(quiet=False):
            return
        if not self.server:
            messagebox.showerror("ComfyUI", "Not connected to ComfyUI. Open ComfyUI and press Connect.")
            self.connect()
            return
        if not self.file_var.get().strip():
            return
        self.commit_entry()
        jobs = []
        filled = 0
        for it in todo:
            text = self.overrides.get(it["label"], it["prompt"])
            final = core.apply_sheet(text, self.sheet)
            filled += final != text
            jobs.append(dict(it, prompt=final))
        if self.sheet_name:
            self.log("Sheet '{}': trigger words filled in for {} of {} prompt(s).".format(
                self.sheet_name, filled, len(jobs)))
        for it in jobs:
            self.status[it["label"]] = "queued"
            self.update_row(it["label"])
        self.stop_flag.clear()
        self.pause_flag.clear()
        self._set_running(True)
        self.progress.configure(maximum=len(jobs), value=0)
        self.eta_text = "0 / {}  |  about {} total".format(
            len(jobs), core.fmt_duration(core.estimate_seconds(len(jobs), self.s, self.avg_job)))
        self.prog_label.configure(text=self.eta_text)
        self.log("Starting {} prompt(s) -> {}".format(len(jobs), self.out_dir()))
        self.update_summary()
        self.worker = threading.Thread(
            target=self.run_batch, args=(jobs, dict(self.s), self.server, self.out_dir()), daemon=True)
        self.worker.start()

    def _set_running(self, running):
        self.start_btn.configure(state="disabled" if running else "normal")
        self.sel_btn.configure(state="disabled" if running else "normal")
        self.stop_btn.configure(state="normal" if running else "disabled")
        self.pause_btn.configure(state="normal" if running else "disabled", text="Pause")

    def run_batch(self, jobs, s, server, out_dir):
        """Runs in a background thread. Only talks to the window through self.events."""
        put = self.events.put
        try:
            made, failed, stopped = core.run_batch(server, jobs, s, out_dir, lambda *ev: put(ev),
                                                   self.stop_flag.is_set, self.pause_flag.is_set)
        except Exception:
            put(("fatal", "Unexpected error:\n" + traceback.format_exc()))
            made, failed, stopped = 0, [j["label"] for j in jobs], False
        put(("finished", made, failed, stopped))

    def toggle_pause(self):
        if not self.busy():
            return
        if self.pause_flag.is_set():
            self.pause_flag.clear()
            self.pause_btn.configure(text="Pause")
            self.log("Resumed.")
        else:
            self.pause_flag.set()
            self.pause_btn.configure(text="Resume")
            self.log("Pausing after the image being made now...")
            self.prog_label.configure(text="Pausing after this image...")

    def stop(self):
        if not self.busy():
            return
        self.stop_flag.set()
        self.stop_btn.configure(state="disabled")
        self.pause_btn.configure(state="disabled")
        self.log("Stopping... (the image being made is cancelled in ComfyUI)")
        server = self.server
        threading.Thread(target=lambda: core.interrupt(server), daemon=True).start()

    # ------------------------------------------------------------------ events from threads

    def _poll_events(self):
        try:
            for _ in range(200):           # don't freeze the window if many events pile up
                self.handle_event(self.events.get_nowait())
        except queue.Empty:
            pass
        self.after(100, self._poll_events)

    def handle_event(self, ev):
        kind = ev[0]
        if kind == "connected":
            self.on_connected(ev[1], ev[2])
        elif kind == "conn_status":
            self._set_conn(ev[1], C["warn"])
        elif kind == "describe_step":
            _, k, n = ev
            self.ref_status.configure(text="Looking at picture {} of {}...".format(k, n) if k <= n else
                                      "Combining the {} descriptions...".format(n), foreground=C["accent"])
        elif kind == "described":
            self.on_described(*ev[1:])
        elif kind == "server":
            self.server = ev[1]
            self._set_conn(ev[1].replace("http://", ""), C["ok"])
        elif kind == "log":
            self.log(ev[1], ev[2] if len(ev) > 2 else None)
        elif kind in ("running", "failed"):
            label = ev[1]
            self.status[label] = kind
            if kind == "failed":
                self.errors[label] = ev[2]
                self.log("{}.png failed: {}".format(label, ev[2]), "err")
            else:
                self.errors.pop(label, None)
            self.update_row(label)
            if kind == "running" and self.follow_var.get() and self.tree.exists(label):
                self.tree.see(label)
            if label == self.current_label:
                self.err_label.configure(text=self.errors.get(label, ""))
        elif kind == "done":
            _, label, paths, took = ev
            self.status[label] = "done"
            self.errors.pop(label, None)
            self.update_row(label)
            self.log("{} saved ({:.1f}s)".format(", ".join(os.path.basename(p) for p in paths), took), "ok")
            if self.follow_var.get() and self.tree.exists(label):
                self.tree.selection_set(label)
                self.tree.see(label)
                self.show_item(label)
            elif label == self.current_label:
                self.show_preview()
        elif kind == "wait":
            _, why, secs = ev
            if why == "break":
                self.prog_label.configure(text="☕  Break - cooling down, {} left".format(_clock(secs)),
                                          foreground=C["warn"])
            elif why == "speed":
                self.prog_label.configure(text="Speed limit - next image in {}".format(_clock(secs)),
                                          foreground=C["muted"])
            elif why == "paused":
                self.prog_label.configure(text="⏸  Paused for {} - press Resume".format(_clock(secs)),
                                          foreground=C["warn"])
            elif why == "reconnect":
                self._set_conn("waiting for ComfyUI...", C["warn"])
                self.prog_label.configure(text="ComfyUI lost - next try in {}".format(_clock(secs)),
                                          foreground=C["err"])
            else:
                self.prog_label.configure(text=self.eta_text, foreground=C["muted"])
        elif kind == "progress":
            _, k, n, avg, left = ev
            self.progress.configure(value=k)
            if avg:
                self.avg_job = avg
                self.eta_text = "{} / {}  |  {:.1f}s each  |  about {} left".format(
                    k, n, avg, core.fmt_duration(left))
            else:
                self.eta_text = "{} / {}".format(k, n)
            if not self.pause_flag.is_set():
                self.prog_label.configure(text=self.eta_text, foreground=C["muted"])
        elif kind == "fatal":
            self.log(ev[1], "err")
            messagebox.showerror("Stopped", ev[1])
        elif kind == "finished":
            _, made, failed, stopped = ev
            for label in failed:
                if self.status.get(label) in ("queued", "running"):
                    self.status[label] = "todo"
            self.worker = None
            self._set_running(False)
            self.refresh_status()
            self._write_settings_file()            # keeps the measured speed for next time
            msg = "{} {} image prompt(s).".format("Stopped after" if stopped else "Finished:", made)
            if failed:
                msg += " Not made: " + ", ".join(failed[:30]) + (" ..." if len(failed) > 30 else "")
            self.log(msg, "err" if failed else "ok")
            self.prog_label.configure(text=msg[:90], foreground=C["err"] if failed else C["ok"])
            self.bell()

    def log(self, text, tag=None):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", time.strftime("%H:%M:%S  "), "time")
        self.log_text.insert("end", text + "\n", tag or ())
        if int(self.log_text.index("end-1c").split(".")[0]) > 3000:
            self.log_text.delete("1.0", "500.0")        # keep the log small and fast
        self.log_text.see("end")
        self.log_text.configure(state="disabled")
        if tag == "err" and self.right.select() != str(self.log_tab):
            self.unseen_errors += 1
            self.right.tab(self.log_tab, text="Log  ({} ⚠)".format(self.unseen_errors))

    def clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def copy_log(self):
        self.clipboard_clear()
        self.clipboard_append(self.log_text.get("1.0", "end"))

    def on_close(self):
        if self.busy():
            if not messagebox.askyesno("Quit", "A batch is running. Stop it and quit?"):
                return
            self.stop_flag.set()
            core.interrupt(self.server)
        self.commit_entry()
        self.save_settings(quiet=True, reload=False)
        self._write_settings_file()
        if self.comfy_proc and self.comfy_proc.poll() is None:
            self.conn_label.configure(text="closing ComfyUI...")
            self.update_idletasks()
            core.stop_comfy(self.comfy_proc)
        self.destroy()


def _num(text):
    return float(text) if text.strip() else 0.0


def _clock(seconds):
    seconds = int(max(seconds, 0))
    return "{}:{:02d}".format(seconds // 60, seconds % 60)


def report_crash(exc_type, exc, tb):
    report = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        with open(os.path.join(core.HERE, "error_log.txt"), "w", encoding="utf-8") as fh:
            fh.write("Python " + sys.version + "\n\n" + report)
    except Exception:
        pass
    try:
        messagebox.showerror("Something went wrong",
                             report[-1500:] + "\n\n(Saved to error_log.txt in the tool folder.)")
    except Exception:
        pass


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else None
    try:
        app = App(os.path.abspath(arg) if arg else None)
        app.report_callback_exception = report_crash
        app.mainloop()
    except Exception:
        report_crash(*sys.exc_info())
