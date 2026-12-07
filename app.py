from __future__ import annotations

import datetime
import json
import queue
import threading
import tkinter as tk
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import List, Optional, Set

import customtkinter as ctk

from importer import (
    CATEGORIES, VIDEO_CATEGORY_NAMES,
    VIDEO_EXTS, PHOTO_EXTS,
    PROXY_FORMATS, PROXY_RESOLUTIONS,
    ImportSession, ProxySettings, TaggedFile,
    sanitize_project_name, scan_for_tagging,
    create_project_structure, start_import,
    start_proxy_batch,
    generate_thumbnail,
)

_CURRENT_VERSION  = "1.0.0"
_RELEASES_API     = "https://api.github.com/repos/pbmediatools/eazysd/releases/latest"

def _parse_version(v: str) -> tuple:
    return tuple(int(x) for x in v.lstrip("v").split("."))

# Thumbnail grid constants
_GRID_COLS = 4
_THUMB_W   = 200
_THUMB_H   = 112

# ── Palette ─────────────────────────────────────────────────────────────────
_GREEN    = "#27ae60";  _GREEN_H  = "#2ecc71"
_RED      = "#c0392b";  _RED_H    = "#e74c3c"
_BLUE     = "#2563eb";  _BLUE_H   = "#3b82f6"
_PURPLE   = "#7c3aed";  _PURP_H   = "#8b5cf6"

_CAT_COLORS = {
    "B-Roll":     ("#1e40af", "#2563eb"),   # dark-blue / blue
    "Interviews": ("#065f46", "#047857"),   # dark-green / green
    "Drone":      "#7c2d12",               # can be a str for fg_color when hover not needed
}
# Proper (fg, hover) tuples for each category button
_CAT_BTN = {
    "B-Roll":     ("#1e40af", "#2563eb"),
    "Interviews": ("#065f46", "#047857"),
    "Drone":      ("#7c2d12", "#9a3412"),
}
_CAT_BADGE = {
    "B-Roll":     "#1e40af",
    "Interviews": "#065f46",
    "Drone":      "#7c2d12",
}
_CAT_ICON = {
    "B-Roll":     "🎬",
    "Interviews": "🎤",
    "Drone":      "🚁",
}

_ROW_NORMAL   = "transparent"
_ROW_SELECTED = "#1e3a5f"       # deep blue tint for selected rows


def _fmt_size(n: int) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1e9:.1f} GB"
    if n >= 1_000_000:
        return f"{n / 1e6:.0f} MB"
    return f"{n // 1024} KB"


class SDImporterApp(ctk.CTk):

    MIN_WIDTH  = 980
    MIN_HEIGHT = 680
    POLL_MS    = 100

    def __init__(self):
        super().__init__()
        self.title("EazySD")
        self.geometry(f"{self.MIN_WIDTH}x{self.MIN_HEIGHT}")
        self.minsize(self.MIN_WIDTH, self.MIN_HEIGHT)

        # ── Core state ──────────────────────────────────────────────────────
        self._destinations:    List[Path]      = []
        self._scanned_videos:  List[TaggedFile] = []   # video files — shown in list
        self._scanned_photos:  List[TaggedFile] = []   # photo files — auto → Stills
        self._video_categories: List[str]       = []   # current category per video
        self._selected_indices: Set[int]        = set()
        self._last_clicked:    Optional[int]    = None

        # Thumbnail grid widgets (rebuilt on each scan)
        self._thumb_cell_frames: List[ctk.CTkFrame] = []
        self._video_cat_labels:  List[ctk.CTkLabel] = []   # badge label per video
        self._thumb_image_labels: dict = {}                # idx → CTkLabel (image slot)
        self._thumb_ctk_images:   dict = {}                # idx → CTkImage (keep refs alive)
        self._thumb_queue: queue.Queue = queue.Queue()
        self._thumbs_pending: int = 0

        self._excluded_video_indices: Set[int] = set()   # cards the user has skipped

        self._include_photos_var = tk.BooleanVar(value=True)

        # Import machinery
        self._event_queue:    queue.Queue        = queue.Queue()
        self._cancel_event:   threading.Event    = threading.Event()
        self._import_thread:  Optional[threading.Thread] = None
        self._is_running:     bool               = False
        self._proxy_total:    int                = 0

        # Batch proxy state
        self._batch_source_var:  tk.StringVar     = tk.StringVar()
        self._batch_output_var:  tk.StringVar     = tk.StringVar()
        self._batch_recurse_var: tk.BooleanVar    = tk.BooleanVar(value=True)
        self._batch_format_var:  tk.StringVar     = tk.StringVar(value='ProRes Proxy')
        self._batch_res_var:     tk.StringVar     = tk.StringVar(value='720p')
        self._batch_event_queue: queue.Queue      = queue.Queue()
        self._batch_cancel:      threading.Event  = threading.Event()
        self._batch_thread:      Optional[threading.Thread] = None
        self._batch_running:     bool             = False

        # ── Window grid ─────────────────────────────────────────────────────
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        # Tab view — "Import" and "Batch Proxies"
        self._tabs = ctk.CTkTabview(self, anchor="nw")
        self._tabs.grid(row=0, column=0, sticky="nsew", padx=0, pady=0)
        self._tabs.add("Import")
        self._tabs.add("Batch Proxies")

        for tab_name in ("Import", "Batch Proxies"):
            self._tabs.tab(tab_name).grid_rowconfigure(0, weight=1)
            self._tabs.tab(tab_name).grid_columnconfigure(0, weight=1)

        # ── Import tab — scrollable container ───────────────────────────────
        self._main = ctk.CTkScrollableFrame(
            self._tabs.tab("Import"), corner_radius=0, fg_color="transparent"
        )
        self._main.grid(row=0, column=0, sticky="nsew")
        self._main.grid_columnconfigure(0, weight=1)

        # ── Build Import sections ────────────────────────────────────────────
        self._build_project_frame()      # row 0
        self._build_source_dest_frame()  # row 1
        self._build_ingest_frame()       # row 2
        self._build_options_frame()      # row 3
        self._build_proxy_frame()        # row 4
        self._build_progress_frame()     # row 5
        self._build_log_frame()          # row 6
        self._build_action_frame()       # row 7

        # ── Build Batch Proxies tab ──────────────────────────────────────────
        self._build_batch_proxy_tab()

        # Check for updates in background — 2 s delay so UI is fully ready
        self.after(2000, lambda: threading.Thread(
            target=self._check_for_update, daemon=True
        ).start())

    # =======================================================================
    # Update check
    # =======================================================================

    def _check_for_update(self):
        try:
            req = urllib.request.Request(
                _RELEASES_API, headers={"User-Agent": "EazySD-updater"}
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
            latest_tag   = data.get("tag_name", "")
            download_url = data.get("html_url", "")
            if _parse_version(latest_tag) > _parse_version(_CURRENT_VERSION):
                self.after(0, lambda: self._show_update_dialog(latest_tag, download_url))
        except Exception:
            pass

    def _show_update_dialog(self, latest_version: str, download_url: str):
        if messagebox.askyesno(
            "Update Available",
            f"EazySD {latest_version} is available (you have v{_CURRENT_VERSION}).\n\n"
            "Open the download page?",
        ):
            webbrowser.open(download_url)

    # =======================================================================
    # UI: Project Setup
    # =======================================================================

    def _build_project_frame(self):
        f = ctk.CTkFrame(self._main)
        f.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 6))
        f.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(f, text="Project Setup",
                     font=ctk.CTkFont(size=13, weight="bold"), anchor="w",
                     ).grid(row=0, column=0, columnspan=4, padx=14, pady=(12, 6), sticky="w")

        ctk.CTkLabel(f, text="Project Name:", anchor="w", width=120
                     ).grid(row=1, column=0, padx=(14, 8), pady=(0, 6), sticky="w")

        self._project_var = tk.StringVar()
        ctk.CTkEntry(f, textvariable=self._project_var,
                     placeholder_text="e.g. ClientName_Shoot_2024"
                     ).grid(row=1, column=1, padx=(0, 8), pady=(0, 6), sticky="ew")

        ctk.CTkButton(f, text="🆕  New Project", width=150, height=34,
                      fg_color=_BLUE, hover_color=_BLUE_H,
                      command=self._create_new_project,
                      ).grid(row=1, column=2, padx=(0, 8), pady=(0, 6))

        ctk.CTkButton(f, text="📂  Open Existing", width=150, height=34,
                      command=self._open_existing_project,
                      ).grid(row=1, column=3, padx=(0, 14), pady=(0, 6))

        self._project_status_var = tk.StringVar(value="")
        self._project_status_lbl = ctk.CTkLabel(
            f, textvariable=self._project_status_var,
            anchor="w", text_color="gray55", font=ctk.CTkFont(size=12),
        )
        self._project_status_lbl.grid(row=2, column=0, columnspan=4,
                                       padx=14, pady=(0, 12), sticky="w")

    # =======================================================================
    # UI: Destinations
    # =======================================================================

    def _build_source_dest_frame(self):
        """Source (left) + Destinations (right) in a compact two-column row."""
        outer = ctk.CTkFrame(self._main)
        outer.grid(row=1, column=0, sticky="ew", padx=16, pady=6)
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_columnconfigure(1, weight=1)

        # ── Left: Source ─────────────────────────────────────────────────────
        src_f = ctk.CTkFrame(outer)
        src_f.grid(row=0, column=0, sticky="nsew", padx=(0, 4), pady=0)
        src_f.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(src_f, text="SD Card / Source",
                     font=ctk.CTkFont(size=13, weight="bold"), anchor="w",
                     ).grid(row=0, column=0, columnspan=2, padx=12, pady=(10, 4), sticky="w")

        self._source_var = tk.StringVar()
        ctk.CTkEntry(src_f, textvariable=self._source_var,
                     placeholder_text="Select SD card or folder…",
                     ).grid(row=1, column=0, padx=(12, 4), pady=(0, 10), sticky="ew")
        ctk.CTkButton(src_f, text="Browse", width=80,
                      command=self._browse_source,
                      ).grid(row=1, column=1, padx=(0, 12), pady=(0, 10))

        # ── Right: Destinations ──────────────────────────────────────────────
        dst_f = ctk.CTkFrame(outer)
        dst_f.grid(row=0, column=1, sticky="nsew", padx=(4, 0), pady=0)
        dst_f.grid_columnconfigure(0, weight=1)

        hdr = ctk.CTkFrame(dst_f, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew")
        hdr.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(hdr, text="Destinations (max 3)",
                     font=ctk.CTkFont(size=13, weight="bold"), anchor="w",
                     ).grid(row=0, column=0, padx=12, pady=(10, 4), sticky="w")
        ctk.CTkButton(hdr, text="+ Add", width=70,
                      command=self._add_destination,
                      ).grid(row=0, column=1, padx=(4, 12), pady=(10, 4))

        self._dest_scroll = ctk.CTkScrollableFrame(dst_f, height=50)
        self._dest_scroll.grid(row=1, column=0, padx=12, pady=(0, 10), sticky="ew")
        self._dest_scroll.grid_columnconfigure(0, weight=1)
        self._render_dest_rows()

    def _add_destination(self):
        p = filedialog.askdirectory(title="Select Destination Folder")
        if not p:
            return
        path = Path(p)
        if path in self._destinations:
            messagebox.showwarning("Duplicate", f"Already added:\n{path}")
            return
        self._destinations.append(path)
        self._render_dest_rows()

    def _remove_destination(self, idx: int):
        self._destinations.pop(idx)
        self._render_dest_rows()

    def _render_dest_rows(self):
        for w in self._dest_scroll.winfo_children():
            w.destroy()

        if not self._destinations:
            ctk.CTkLabel(self._dest_scroll,
                         text="No destinations added yet — click '+ Add Destination'.",
                         text_color="gray55", anchor="w",
                         ).grid(row=0, column=0, padx=8, pady=8, sticky="w")
            return

        for idx, dest in enumerate(self._destinations):
            row = ctk.CTkFrame(self._dest_scroll, fg_color="transparent")
            row.grid(row=idx, column=0, sticky="ew", pady=2)
            row.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(row, text=str(dest), anchor="w"
                         ).grid(row=0, column=0, padx=(6, 4), sticky="w")
            ctk.CTkButton(row, text="Remove", width=70, height=26,
                          fg_color="#7f1d1d", hover_color="#991b1b",
                          font=ctk.CTkFont(size=11),
                          command=lambda i=idx: self._remove_destination(i),
                          ).grid(row=0, column=1, padx=(4, 6))

    # =======================================================================
    # UI: Ingest — SD card scan + multi-select file list
    # =======================================================================

    def _build_ingest_frame(self):
        self._ingest_frame = ctk.CTkFrame(self._main)
        self._ingest_frame.grid(row=2, column=0, sticky="ew", padx=16, pady=6)
        self._ingest_frame.grid_columnconfigure(0, weight=1)

        # ── Header ──────────────────────────────────────────────────────────
        ctk.CTkLabel(self._ingest_frame, text="Footage",
                     font=ctk.CTkFont(size=13, weight="bold"), anchor="w",
                     ).grid(row=0, column=0, padx=14, pady=(12, 6), sticky="w")

        # ── Photo summary (shown after scan, if photos found) ────────────────
        self._photo_summary_frame = ctk.CTkFrame(self._ingest_frame, fg_color="transparent")
        self._photo_summary_frame.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 4))
        self._photo_summary_lbl = ctk.CTkLabel(
            self._photo_summary_frame, text="", anchor="w", text_color="#34d399",
        )
        self._photo_summary_lbl.grid(row=0, column=0, sticky="w")
        ctk.CTkCheckBox(
            self._photo_summary_frame,
            text="Include in import",
            variable=self._include_photos_var,
            width=160,
        ).grid(row=0, column=1, padx=(16, 0))
        self._photo_summary_frame.grid_remove()

        # ── Category assignment buttons (shown after scan) ───────────────────
        self._cat_btn_frame = ctk.CTkFrame(self._ingest_frame, fg_color="transparent")
        self._cat_btn_frame.grid(row=2, column=0, sticky="ew", padx=14, pady=(4, 4))

        ctk.CTkLabel(self._cat_btn_frame,
                     text="Tag selected as:", anchor="w",
                     ).grid(row=0, column=0, padx=(0, 10))

        for col, cat in enumerate(VIDEO_CATEGORY_NAMES, start=1):
            fg, hv = _CAT_BTN[cat]
            ctk.CTkButton(
                self._cat_btn_frame,
                text=f"{_CAT_ICON[cat]}  {cat}",
                width=120, height=34,
                fg_color=fg, hover_color=hv,
                command=lambda c=cat: self._assign_category(c),
            ).grid(row=0, column=col, padx=(0, 6))

        # Separator
        ctk.CTkLabel(self._cat_btn_frame, text="│", text_color="gray40"
                     ).grid(row=0, column=4, padx=(4, 4))

        # Skip button — marks selected clips as excluded
        ctk.CTkButton(
            self._cat_btn_frame,
            text="✕  Skip",
            width=100, height=34,
            fg_color="#7f1d1d", hover_color="#991b1b",
            command=self._skip_selected,
        ).grid(row=0, column=5, padx=(0, 6))

        # Restore button — re-includes skipped clips
        ctk.CTkButton(
            self._cat_btn_frame,
            text="↩  Restore",
            width=110, height=34,
            fg_color="#1e3a1e", hover_color="#065f46",
            command=self._restore_selected,
        ).grid(row=0, column=6, padx=(0, 12))

        ctk.CTkLabel(self._cat_btn_frame,
                     text="Click to select · Shift+click for range",
                     anchor="w", text_color="gray55", font=ctk.CTkFont(size=11),
                     ).grid(row=1, column=0, columnspan=7, padx=(0, 0), pady=(2, 4), sticky="w")

        self._cat_btn_frame.grid_remove()

        # ── Thumbnail grid ───────────────────────────────────────────────────
        self._thumb_grid = ctk.CTkScrollableFrame(self._ingest_frame, height=360)
        self._thumb_grid.grid(row=3, column=0, padx=14, pady=(0, 12), sticky="ew")
        self._render_thumbnail_grid()

    # ── Scanning ────────────────────────────────────────────────────────────

    def _browse_source(self):
        p = filedialog.askdirectory(title="Select SD Card or Source Folder")
        if p:
            self._source_var.set(p)
            self._scan_source()

    def _scan_source(self):
        src_str = self._source_var.get().strip()
        if not src_str or not Path(src_str).is_dir():
            messagebox.showerror("Invalid Source", "Select a valid source folder first.")
            return

        all_files = scan_for_tagging(Path(src_str), file_filter="all")

        self._scanned_videos = [tf for tf in all_files if tf.source.suffix.lower() in VIDEO_EXTS]
        self._scanned_photos = [tf for tf in all_files if tf.source.suffix.lower() in PHOTO_EXTS]
        self._video_categories = ["B-Roll"] * len(self._scanned_videos)
        self._selected_indices.clear()
        self._excluded_video_indices.clear()
        self._last_clicked = None

        # Clear any in-flight thumbnail state from a previous scan
        self._thumb_ctk_images.clear()
        self._thumb_image_labels.clear()
        self._thumbs_pending = 0

        # Photo summary
        if self._scanned_photos:
            total_mb = sum(tf.source.stat().st_size for tf in self._scanned_photos) / 1e6
            exts = sorted({tf.source.suffix.upper().lstrip('.') for tf in self._scanned_photos})
            self._photo_summary_lbl.configure(
                text=(f"📸  {len(self._scanned_photos)} photo(s)"
                      f"  ({', '.join(exts)})  ·  {total_mb:.0f} MB"
                      f"  →  auto  →  04_Stills/")
            )
            self._photo_summary_frame.grid()
        else:
            self._photo_summary_frame.grid_remove()

        # Category buttons and video list
        if self._scanned_videos:
            self._cat_btn_frame.grid()
        else:
            self._cat_btn_frame.grid_remove()

        self._render_thumbnail_grid()

        # Start async thumbnail generation once the grid cells are in place
        if self._scanned_videos:
            self._start_thumb_generation(Path(src_str))

        total = len(self._scanned_videos) + len(self._scanned_photos)
        size_mb = sum(tf.source.stat().st_size for tf in self._scanned_videos + self._scanned_photos) / 1e6
        self._append_log(
            f"Scanned {Path(src_str).name}: "
            f"{len(self._scanned_videos)} video(s), {len(self._scanned_photos)} photo(s)"
            f"  ({size_mb:.0f} MB total)",
            "info",
        )

    # ── Thumbnail grid rendering ─────────────────────────────────────────────

    def _render_thumbnail_grid(self):
        for w in self._thumb_grid.winfo_children():
            w.destroy()
        self._thumb_cell_frames.clear()
        self._video_cat_labels.clear()
        self._thumb_image_labels.clear()
        self._thumb_ctk_images.clear()

        if not self._scanned_videos:
            msg = ("No video files found on this card."
                   if self._scanned_photos
                   else "No files scanned yet — select an SD card and click 'Scan Card'.")
            ctk.CTkLabel(self._thumb_grid, text=msg,
                         text_color="gray55", anchor="w",
                         ).grid(row=0, column=0, padx=8, pady=16, sticky="w")
            return

        for col in range(_GRID_COLS):
            self._thumb_grid.grid_columnconfigure(col, weight=1, uniform="cards")

        for idx, tf in enumerate(self._scanned_videos):
            row_num = idx // _GRID_COLS
            col_num = idx % _GRID_COLS
            cat = self._video_categories[idx] if idx < len(self._video_categories) else "B-Roll"

            # Card frame — border goes blue when selected
            card = ctk.CTkFrame(
                self._thumb_grid,
                corner_radius=8,
                border_width=2,
                border_color="#2a2a3a",
                cursor="hand2",
            )
            card.grid(row=row_num, column=col_num, padx=4, pady=4, sticky="nsew")
            card.grid_columnconfigure(0, weight=1)

            # Thumbnail placeholder (shown while loading)
            thumb_lbl = ctk.CTkLabel(
                card,
                text="⏳  loading…",
                text_color="gray40",
                fg_color="#141420",
                corner_radius=6,
                width=_THUMB_W,
                height=_THUMB_H,
            )
            thumb_lbl.grid(row=0, column=0, padx=4, pady=(4, 2), sticky="ew")

            # Filename (truncated to fit)
            name = tf.source.name
            if len(name) > 22:
                name = name[:10] + "…" + name[-9:]
            ctk.CTkLabel(
                card, text=name,
                font=ctk.CTkFont(size=11),
                text_color="gray75",
            ).grid(row=1, column=0, padx=4, pady=(2, 2))

            # Size label
            ctk.CTkLabel(
                card,
                text=_fmt_size(tf.source.stat().st_size),
                font=ctk.CTkFont(size=10),
                text_color="gray50",
            ).grid(row=2, column=0, padx=4, pady=0)

            # Category badge
            badge = ctk.CTkLabel(
                card,
                text=f"{_CAT_ICON.get(cat, '')}  {cat}",
                fg_color=_CAT_BADGE.get(cat, "#374151"),
                corner_radius=4,
                font=ctk.CTkFont(size=11),
            )
            badge.grid(row=3, column=0, padx=8, pady=(3, 8))

            self._bind_cell_click(card, idx)
            self._thumb_cell_frames.append(card)
            self._thumb_image_labels[idx] = thumb_lbl
            self._video_cat_labels.append(badge)

    # ── Async thumbnail loading ──────────────────────────────────────────────

    def _start_thumb_generation(self, source_path):
        import hashlib
        # Hash based on the actual files on the card (name + size + mtime),
        # NOT the folder path — so two different cards that happen to mount
        # at the same path always get separate thumbnail caches.
        all_files = self._scanned_videos + self._scanned_photos
        fingerprint = '\n'.join(
            sorted(
                f"{tf.source.name}:{tf.source.stat().st_size}:{tf.source.stat().st_mtime}"
                for tf in all_files
            )
        )
        src_hash = hashlib.md5(fingerprint.encode()).hexdigest()[:12]
        self._thumbs_pending = len(self._scanned_videos)
        if not self._thumbs_pending:
            return

        vids = list(enumerate(self._scanned_videos))

        def _run():
            from concurrent.futures import ThreadPoolExecutor, as_completed
            with ThreadPoolExecutor(max_workers=4) as ex:
                futs = {
                    ex.submit(generate_thumbnail, tf.source, idx, src_hash): idx
                    for idx, tf in vids
                }
                for fut in as_completed(futs):
                    idx = futs[fut]
                    try:
                        path = fut.result()
                    except Exception:
                        path = None
                    self._thumb_queue.put({
                        'idx': idx,
                        'path': str(path) if path else None,
                    })

        threading.Thread(target=_run, daemon=True).start()
        self.after(150, self._poll_thumb_queue)

    def _poll_thumb_queue(self):
        from PIL import Image
        try:
            while True:
                ev = self._thumb_queue.get_nowait()
                idx  = ev['idx']
                path = ev['path']
                self._thumbs_pending -= 1

                if path and idx in self._thumb_image_labels:
                    try:
                        img     = Image.open(path)
                        ctk_img = ctk.CTkImage(
                            light_image=img, dark_image=img,
                            size=(_THUMB_W, _THUMB_H),
                        )
                        self._thumb_ctk_images[idx] = ctk_img   # prevent GC
                        self._thumb_image_labels[idx].configure(
                            image=ctk_img, text="", fg_color="transparent",
                        )
                    except Exception:
                        self._thumb_image_labels[idx].configure(text="⚠️")
        except queue.Empty:
            pass

        if self._thumbs_pending > 0:
            self.after(100, self._poll_thumb_queue)

    # ── Cell selection ───────────────────────────────────────────────────────

    def _bind_cell_click(self, frame: ctk.CTkFrame, idx: int):
        frame.bind("<Button-1>", lambda e, i=idx: self._on_row_click(i, e))
        for child in frame.winfo_children():
            child.bind("<Button-1>", lambda e, i=idx: self._on_row_click(i, e))
            for grandchild in child.winfo_children():
                grandchild.bind("<Button-1>", lambda e, i=idx: self._on_row_click(i, e))

    def _on_row_click(self, idx: int, event=None):
        shift = event and (event.state & 0x0001)
        if shift and self._last_clicked is not None:
            lo, hi = sorted([self._last_clicked, idx])
            self._selected_indices = set(range(lo, hi + 1))
        else:
            if idx in self._selected_indices:
                self._selected_indices.discard(idx)
            else:
                self._selected_indices.add(idx)
            self._last_clicked = idx
        self._update_row_highlights()

    def _update_row_highlights(self):
        for i, card in enumerate(self._thumb_cell_frames):
            excluded = i in self._excluded_video_indices
            selected = i in self._selected_indices
            card.configure(
                fg_color="#1a0808" if excluded else "#2b2b2b",
                border_color="#7f1d1d" if excluded else ("#3b82f6" if selected else "#2a2a3a"),
            )

    def _skip_selected(self):
        """Mark all selected clips as skipped — they won't be imported."""
        targets = self._selected_indices if self._selected_indices else set()
        if not targets:
            return
        for i in targets:
            self._excluded_video_indices.add(i)
            if i < len(self._video_cat_labels):
                self._video_cat_labels[i].configure(
                    text="✕  Not uploading",
                    fg_color="#7f1d1d",
                )
        self._selected_indices.clear()
        self._last_clicked = None
        self._update_row_highlights()

    def _restore_selected(self):
        """Re-include any selected clips that were previously skipped."""
        targets = self._selected_indices if self._selected_indices else set()
        if not targets:
            return
        for i in targets:
            self._excluded_video_indices.discard(i)
            if i < len(self._video_cat_labels):
                cat = self._video_categories[i] if i < len(self._video_categories) else "B-Roll"
                self._video_cat_labels[i].configure(
                    text=f"{_CAT_ICON.get(cat, '')}  {cat}",
                    fg_color=_CAT_BADGE.get(cat, "#374151"),
                )
        self._selected_indices.clear()
        self._last_clicked = None
        self._update_row_highlights()

    # ── Category assignment ─────────────────────────────────────────────────

    def _assign_category(self, cat: str):
        targets = self._selected_indices if self._selected_indices else set(range(len(self._scanned_videos)))
        for i in targets:
            if i < len(self._video_categories):
                self._video_categories[i] = cat
                # Assigning a category to a skipped clip automatically restores it
                self._excluded_video_indices.discard(i)

        # Update all badges to reflect current state
        for i, label in enumerate(self._video_cat_labels):
            if i in self._excluded_video_indices:
                label.configure(text="✕  Not uploading", fg_color="#7f1d1d")
            else:
                c = self._video_categories[i]
                label.configure(
                    text=f"{_CAT_ICON.get(c, '')}  {c}",
                    fg_color=_CAT_BADGE.get(c, "#374151"),
                )

        self._selected_indices.clear()
        self._last_clicked = None
        self._update_row_highlights()

    # =======================================================================
    # UI: Options
    # =======================================================================

    def _build_options_frame(self):
        f = ctk.CTkFrame(self._main)
        f.grid(row=3, column=0, sticky="ew", padx=16, pady=6)

        ctk.CTkLabel(f, text="Sort Files By:", anchor="w", width=100
                     ).grid(row=0, column=0, padx=(14, 6), pady=12)
        self._sort_var = tk.StringVar(value="Filename")
        ctk.CTkSegmentedButton(f, values=["Filename", "Creation Date"],
                               variable=self._sort_var,
                               ).grid(row=0, column=1, padx=(0, 24), pady=12)

        ctk.CTkLabel(f, text="Duplicates:", anchor="w", width=90
                     ).grid(row=0, column=2, padx=(0, 6), pady=12)
        self._duplicate_var = tk.StringVar(value="Skip")
        ctk.CTkSegmentedButton(f, values=["Skip", "Overwrite"],
                               variable=self._duplicate_var,
                               ).grid(row=0, column=3, padx=(0, 14), pady=12)

    # =======================================================================
    # UI: Proxy
    # =======================================================================

    def _build_proxy_frame(self):
        self._proxy_outer = ctk.CTkFrame(self._main)
        self._proxy_outer.grid(row=4, column=0, sticky="ew", padx=16, pady=6)
        self._proxy_outer.grid_columnconfigure(0, weight=1)

        hdr = ctk.CTkFrame(self._proxy_outer, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(hdr, text="Proxy Generation",
                     font=ctk.CTkFont(size=13, weight="bold"), anchor="w",
                     ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
        self._proxy_enabled_var = tk.BooleanVar(value=False)
        ctk.CTkSwitch(hdr, text="Enable",
                      variable=self._proxy_enabled_var,
                      command=self._on_proxy_toggle,
                      ).grid(row=0, column=1, padx=(8, 14), pady=(12, 4))

        self._proxy_settings = ctk.CTkFrame(self._proxy_outer, fg_color="transparent")
        self._proxy_settings.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 12))

        ctk.CTkLabel(self._proxy_settings, text="Format:", width=70, anchor="w"
                     ).grid(row=0, column=0, padx=(0, 4))
        self._proxy_format_var = tk.StringVar(value="ProRes Proxy")
        ctk.CTkOptionMenu(self._proxy_settings, values=list(PROXY_FORMATS.keys()),
                          variable=self._proxy_format_var, width=180,
                          ).grid(row=0, column=1, padx=(0, 20))

        ctk.CTkLabel(self._proxy_settings, text="Resolution:", width=90, anchor="w"
                     ).grid(row=0, column=2, padx=(0, 4))
        self._proxy_res_var = tk.StringVar(value="720p")
        ctk.CTkOptionMenu(self._proxy_settings, values=list(PROXY_RESOLUTIONS.keys()),
                          variable=self._proxy_res_var, width=140,
                          ).grid(row=0, column=3, padx=(0, 20))

        ctk.CTkLabel(self._proxy_settings, text="Subfolder:", width=80, anchor="w"
                     ).grid(row=0, column=4, padx=(0, 4))
        self._proxy_subfolder_var = tk.StringVar(value="Proxies")
        ctk.CTkEntry(self._proxy_settings, textvariable=self._proxy_subfolder_var, width=110,
                     ).grid(row=0, column=5)

        # Proxy progress bar
        self._proxy_prog_frame = ctk.CTkFrame(self._proxy_outer, fg_color="transparent")
        self._proxy_prog_frame.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 8))
        self._proxy_prog_frame.grid_columnconfigure(1, weight=1)
        self._proxy_prog_lbl  = ctk.CTkLabel(self._proxy_prog_frame, text="Proxies:", width=70, anchor="w")
        self._proxy_bar       = ctk.CTkProgressBar(self._proxy_prog_frame, mode="determinate")
        self._proxy_bar.set(0)
        self._proxy_count_lbl = ctk.CTkLabel(self._proxy_prog_frame, text="0 / 0", width=60, anchor="w")

        self._proxy_settings.grid_remove()
        self._proxy_prog_frame.grid_remove()

    def _on_proxy_toggle(self):
        if self._proxy_enabled_var.get():
            self._proxy_settings.grid()
        else:
            self._proxy_settings.grid_remove()
            self._proxy_prog_frame.grid_remove()

    # =======================================================================
    # UI: Progress
    # =======================================================================

    def _build_progress_frame(self):
        f = ctk.CTkFrame(self._main)
        f.grid(row=5, column=0, sticky="ew", padx=16, pady=6)
        f.grid_columnconfigure(0, weight=1)

        self._progress_bar = ctk.CTkProgressBar(f, mode="determinate")
        self._progress_bar.set(0)
        self._progress_bar.grid(row=0, column=0, padx=14, pady=(14, 4), sticky="ew")

        self._progress_lbl = ctk.CTkLabel(f, text="0 / 0 files", anchor="w")
        self._progress_lbl.grid(row=1, column=0, padx=14, pady=(0, 4), sticky="w")

        self._status_lbl = ctk.CTkLabel(f, text="Ready", anchor="w", text_color="gray60")
        self._status_lbl.grid(row=2, column=0, padx=14, pady=(0, 14), sticky="w")

    # =======================================================================
    # UI: Log
    # =======================================================================

    def _build_log_frame(self):
        f = ctk.CTkFrame(self._main)
        f.grid(row=6, column=0, sticky="ew", padx=16, pady=6)
        f.grid_columnconfigure(0, weight=1)

        hdr = ctk.CTkFrame(f, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew")
        hdr.grid_columnconfigure(0, weight=1)

        self._log_open = False
        self._log_toggle_btn = ctk.CTkButton(
            hdr, text="▶  Log", width=90, height=28,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="transparent", hover_color="#2a2a3a",
            anchor="w", command=self._toggle_log,
        )
        self._log_toggle_btn.grid(row=0, column=0, padx=(8, 4), pady=(8, 4), sticky="w")

        ctk.CTkButton(hdr, text="Clear", width=70, height=28,
                      command=self._clear_log,
                      ).grid(row=0, column=1, padx=(4, 14), pady=(8, 4))

        self._log_box = ctk.CTkTextbox(
            f, state="disabled", wrap="word",
            font=ctk.CTkFont(family="Courier", size=12),
            height=180,
        )
        self._log_box.grid(row=1, column=0, padx=14, pady=(0, 14), sticky="ew")

        tb = self._log_box._textbox
        tb.tag_config("info",      foreground="#a0c4ff")
        tb.tag_config("success",   foreground="#80ff80")
        tb.tag_config("warning",   foreground="#ffd700")
        tb.tag_config("error",     foreground="#ff6b6b")
        tb.tag_config("proxy",     foreground="#c084fc")
        tb.tag_config("structure", foreground="#34d399")
        self._log_box.grid_remove()   # collapsed by default

    def _toggle_log(self):
        if self._log_open:
            self._log_box.grid_remove()
            self._log_toggle_btn.configure(text="▶  Log")
            self._log_open = False
        else:
            self._log_box.grid()
            self._log_toggle_btn.configure(text="▼  Log")
            self._log_open = True

    def _append_log(self, message: str, level: str = "info"):
        ts   = datetime.datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {message}\n"
        self._log_box.configure(state="normal")
        self._log_box.insert("end", line)
        self._log_box._textbox.tag_add(level, f"end-{len(line) + 1}c", "end-1c")
        self._log_box.configure(state="disabled")
        self._log_box.see("end")

    def _clear_log(self):
        self._log_box.configure(state="normal")
        self._log_box.delete("1.0", "end")
        self._log_box.configure(state="disabled")

    # =======================================================================
    # UI: Batch Proxies tab
    # =======================================================================

    def _build_batch_proxy_tab(self):
        tab = self._tabs.tab("Batch Proxies")

        outer = ctk.CTkScrollableFrame(tab, corner_radius=0, fg_color="transparent")
        outer.grid(row=0, column=0, sticky="nsew")
        outer.grid_columnconfigure(0, weight=1)

        # ── Source folder ────────────────────────────────────────────────────
        src_f = ctk.CTkFrame(outer)
        src_f.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 6))
        src_f.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(src_f, text="Batch Proxy Generator",
                     font=ctk.CTkFont(size=14, weight="bold"), anchor="w",
                     ).grid(row=0, column=0, columnspan=3, padx=14, pady=(12, 8), sticky="w")

        ctk.CTkLabel(src_f, text="Source Folder:", anchor="w", width=120
                     ).grid(row=1, column=0, padx=(14, 8), pady=(0, 8), sticky="w")
        ctk.CTkEntry(src_f, textvariable=self._batch_source_var,
                     placeholder_text="Folder containing video files…"
                     ).grid(row=1, column=1, padx=(0, 8), pady=(0, 8), sticky="ew")
        ctk.CTkButton(src_f, text="Browse", width=90,
                      command=self._batch_browse_source,
                      ).grid(row=1, column=2, padx=(0, 14), pady=(0, 8))

        ctk.CTkLabel(src_f, text="Output Folder:", anchor="w", width=120
                     ).grid(row=2, column=0, padx=(14, 8), pady=(0, 8), sticky="w")
        ctk.CTkEntry(src_f, textvariable=self._batch_output_var,
                     placeholder_text="Leave blank → Proxies/ subfolder inside source"
                     ).grid(row=2, column=1, padx=(0, 8), pady=(0, 8), sticky="ew")
        ctk.CTkButton(src_f, text="Browse", width=90,
                      command=self._batch_browse_output,
                      ).grid(row=2, column=2, padx=(0, 14), pady=(0, 8))

        ctk.CTkCheckBox(src_f, text="Include subfolders (recurse)",
                        variable=self._batch_recurse_var,
                        ).grid(row=3, column=0, columnspan=3, padx=14, pady=(0, 12), sticky="w")

        # ── Format & Resolution ──────────────────────────────────────────────
        fmt_f = ctk.CTkFrame(outer)
        fmt_f.grid(row=1, column=0, sticky="ew", padx=16, pady=6)

        ctk.CTkLabel(fmt_f, text="Format:", anchor="w", width=80
                     ).grid(row=0, column=0, padx=(14, 8), pady=12, sticky="w")
        ctk.CTkSegmentedButton(fmt_f, values=list(PROXY_FORMATS.keys()),
                               variable=self._batch_format_var,
                               ).grid(row=0, column=1, padx=(0, 24), pady=12, sticky="w")

        ctk.CTkLabel(fmt_f, text="Resolution:", anchor="w", width=90
                     ).grid(row=0, column=2, padx=(0, 8), pady=12, sticky="w")
        ctk.CTkSegmentedButton(fmt_f, values=list(PROXY_RESOLUTIONS.keys()),
                               variable=self._batch_res_var,
                               ).grid(row=0, column=3, padx=(0, 14), pady=12, sticky="w")

        # ── Progress ─────────────────────────────────────────────────────────
        prog_f = ctk.CTkFrame(outer)
        prog_f.grid(row=2, column=0, sticky="ew", padx=16, pady=6)
        prog_f.grid_columnconfigure(0, weight=1)

        self._batch_progress_bar = ctk.CTkProgressBar(prog_f, mode="determinate")
        self._batch_progress_bar.set(0)
        self._batch_progress_bar.grid(row=0, column=0, padx=14, pady=(12, 4), sticky="ew")

        self._batch_progress_lbl = ctk.CTkLabel(prog_f, text="0 / 0 files", anchor="w")
        self._batch_progress_lbl.grid(row=1, column=0, padx=14, pady=(0, 4), sticky="w")

        self._batch_status_lbl = ctk.CTkLabel(prog_f, text="Ready",
                                              anchor="w", text_color="gray55")
        self._batch_status_lbl.grid(row=2, column=0, padx=14, pady=(0, 12), sticky="w")

        # ── Log ───────────────────────────────────────────────────────────────
        log_f = ctk.CTkFrame(outer)
        log_f.grid(row=3, column=0, sticky="ew", padx=16, pady=6)
        log_f.grid_columnconfigure(0, weight=1)

        log_hdr = ctk.CTkFrame(log_f, fg_color="transparent")
        log_hdr.grid(row=0, column=0, sticky="ew")
        log_hdr.grid_columnconfigure(0, weight=1)

        self._batch_log_open = False
        self._batch_log_btn = ctk.CTkButton(
            log_hdr, text="▶  Log", width=90, height=28,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="transparent", hover_color="#2a2a3a",
            anchor="w", command=self._toggle_batch_log,
        )
        self._batch_log_btn.grid(row=0, column=0, padx=(8, 4), pady=(8, 4), sticky="w")
        ctk.CTkButton(log_hdr, text="Clear", width=70, height=28,
                      command=self._clear_batch_log,
                      ).grid(row=0, column=1, padx=(4, 14), pady=(8, 4))

        self._batch_log_box = ctk.CTkTextbox(
            log_f, state="disabled", wrap="word",
            font=ctk.CTkFont(family="Courier", size=12), height=180,
        )
        # Start collapsed
        tb = self._batch_log_box._textbox
        tb.tag_config("info",    foreground="#a0c4ff")
        tb.tag_config("success", foreground="#80ff80")
        tb.tag_config("warning", foreground="#ffd700")
        tb.tag_config("error",   foreground="#ff6b6b")

        # ── Action buttons ────────────────────────────────────────────────────
        act_f = ctk.CTkFrame(outer, fg_color="transparent")
        act_f.grid(row=4, column=0, sticky="ew", padx=16, pady=(6, 24))

        self._batch_start_btn = ctk.CTkButton(
            act_f, text="Generate Proxies", width=180, height=42,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color=_PURPLE, hover_color=_PURP_H,
            command=self._start_batch_proxies,
        )
        self._batch_start_btn.grid(row=0, column=0, padx=(0, 12))

        self._batch_cancel_btn = ctk.CTkButton(
            act_f, text="Cancel", width=120, height=42,
            fg_color=_RED, hover_color=_RED_H,
            state="disabled",
            command=self._cancel_batch_proxies,
        )
        self._batch_cancel_btn.grid(row=0, column=1)

    def _batch_browse_source(self):
        p = filedialog.askdirectory(title="Select folder containing videos")
        if p:
            self._batch_source_var.set(p)

    def _batch_browse_output(self):
        p = filedialog.askdirectory(title="Select output folder for proxies")
        if p:
            self._batch_output_var.set(p)

    def _toggle_batch_log(self):
        if self._batch_log_open:
            self._batch_log_box.grid_remove()
            self._batch_log_btn.configure(text="▶  Log")
            self._batch_log_open = False
        else:
            self._batch_log_box.grid(row=1, column=0, padx=14, pady=(0, 14), sticky="ew")
            self._batch_log_btn.configure(text="▼  Log")
            self._batch_log_open = True

    def _clear_batch_log(self):
        self._batch_log_box.configure(state="normal")
        self._batch_log_box.delete("1.0", "end")
        self._batch_log_box.configure(state="disabled")

    def _append_batch_log(self, message: str, level: str = "info"):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {message}\n"
        self._batch_log_box.configure(state="normal")
        self._batch_log_box.insert("end", line)
        self._batch_log_box._textbox.tag_add(level, f"end-{len(line) + 1}c", "end-1c")
        self._batch_log_box.configure(state="disabled")
        self._batch_log_box.see("end")

    def _start_batch_proxies(self):
        src = self._batch_source_var.get().strip()
        if not src:
            from tkinter import messagebox
            messagebox.showerror("Missing Source", "Please select a source folder.")
            return
        src_path = Path(src)
        if not src_path.is_dir():
            from tkinter import messagebox
            messagebox.showerror("Invalid Source", f"Folder not found:\n{src}")
            return

        out_raw = self._batch_output_var.get().strip()
        out_path = Path(out_raw) if out_raw else None

        settings = ProxySettings(
            enabled=True,
            format=self._batch_format_var.get(),
            resolution=self._batch_res_var.get(),
        )

        self._batch_cancel.clear()
        self._batch_event_queue = queue.Queue()
        self._batch_running = True
        self._batch_start_btn.configure(state="disabled")
        self._batch_cancel_btn.configure(state="normal")
        self._batch_progress_bar.set(0)
        self._batch_progress_lbl.configure(text="Scanning…")
        self._batch_status_lbl.configure(text="Starting…")

        self._batch_thread = threading.Thread(
            target=start_proxy_batch,
            args=(src_path, out_path, settings,
                  self._batch_event_queue, self._batch_cancel,
                  self._batch_recurse_var.get()),
            daemon=True,
        )
        self._batch_thread.start()
        self._poll_batch_queue()

    def _cancel_batch_proxies(self):
        self._batch_cancel.set()
        self._batch_cancel_btn.configure(state="disabled")
        self._append_batch_log("Cancellation requested…", "warning")

    def _poll_batch_queue(self):
        try:
            while True:
                ev = self._batch_event_queue.get_nowait()
                self._handle_batch_event(ev)
        except queue.Empty:
            pass

        # Safety: detect silent thread death
        if self._batch_running:
            if self._batch_thread and not self._batch_thread.is_alive() \
                    and self._batch_event_queue.empty():
                self._batch_running = False
                self._batch_start_btn.configure(state="normal")
                self._batch_cancel_btn.configure(state="disabled")
                self._batch_status_lbl.configure(text="Ready")
            else:
                self.after(self.POLL_MS, self._poll_batch_queue)

    def _handle_batch_event(self, ev: dict):
        etype = ev['type']

        if etype == 'batch_scan_done':
            n = ev['total']
            if n == 0:
                self._append_batch_log("No video files found in that folder.", "warning")
                self._batch_status_lbl.configure(text="No videos found")
            else:
                self._append_batch_log(f"Found {n} video file(s). Starting transcoding…", "info")
                self._batch_progress_lbl.configure(text=f"0 / {n} files")

        elif etype == 'batch_proxy_start':
            self._batch_status_lbl.configure(
                text=f"Transcoding: {ev['filename']}"
            )
            self._append_batch_log(f"→ {ev['filename']}  [{ev['index']}/{ev['total']}]", "info")

        elif etype == 'batch_proxy_done':
            n, total = ev['index'], ev['total']
            self._batch_progress_bar.set(n / total)
            self._batch_progress_lbl.configure(text=f"{n} / {total} files")
            self._append_batch_log(f"  ✓ {ev['proxy_name']}", "success")

        elif etype == 'batch_proxy_error':
            self._append_batch_log(f"  ✗ {ev['filename']}: {ev['error']}", "error")

        elif etype in ('batch_fatal_error',):
            self._append_batch_log(f"Fatal error: {ev['error']}", "error")

        elif etype in ('batch_done', 'batch_cancelled'):
            self._batch_running = False
            self._batch_start_btn.configure(state="normal")
            self._batch_cancel_btn.configure(state="disabled")
            self._batch_status_lbl.configure(text="Ready")

            if etype == 'batch_done':
                d, e, t = ev['done'], ev['errors'], ev['elapsed']
                msg = f"Done — {d} proxies created, {e} errors ({t:.1f}s)"
                level = "success" if e == 0 else "warning"
                self._append_batch_log(msg, level)
                self._batch_progress_bar.set(1.0 if e == 0 else self._batch_progress_bar.get())
                self._batch_status_lbl.configure(text=f"Complete — {d} proxies")
            else:
                self._append_batch_log("Cancelled.", "warning")
                self._batch_status_lbl.configure(text="Cancelled")

    # =======================================================================
    # UI: Action buttons
    # =======================================================================

    def _build_action_frame(self):
        f = ctk.CTkFrame(self._main, fg_color="transparent")
        f.grid(row=7, column=0, sticky="ew", padx=16, pady=(6, 24))

        self._start_btn = ctk.CTkButton(
            f, text="Start Import", width=160, height=42,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color=_GREEN, hover_color=_GREEN_H,
            command=self._start_import,
        )
        self._start_btn.grid(row=0, column=0, padx=(0, 12))

        self._cancel_btn = ctk.CTkButton(
            f, text="Cancel", width=120, height=42,
            fg_color=_RED, hover_color=_RED_H,
            state="disabled", command=self._cancel_import,
        )
        self._cancel_btn.grid(row=0, column=1, padx=(0, 24))

        self._stats_lbl = ctk.CTkLabel(f, text="", text_color="gray60", anchor="w")
        self._stats_lbl.grid(row=0, column=2, sticky="w")

    # =======================================================================
    # Project Setup Actions
    # =======================================================================

    def _create_new_project(self):
        name_raw = self._project_var.get().strip()
        if not name_raw:
            messagebox.showerror("Missing Name", "Enter a project name first.")
            return
        try:
            project_name = sanitize_project_name(name_raw)
        except ValueError as e:
            messagebox.showerror("Invalid Name", str(e))
            return
        if not self._destinations:
            messagebox.showerror("No Destinations", "Add at least one destination folder first.")
            return

        existing = [d for d in self._destinations if (d / project_name).exists()]
        if existing:
            paths = "\n".join(str(d / project_name) for d in existing)
            if not messagebox.askyesno(
                "Project Already Exists",
                f"Folder already exists at:\n\n{paths}\n\n"
                "Continue and fill in any missing subfolders?",
            ):
                return

        self._append_log(f"Creating project structure: {project_name} …", "structure")
        self._start_btn.configure(state="disabled")
        eq: queue.Queue = queue.Queue()

        def _run():
            create_project_structure(project_name, self._destinations, eq)

        def _poll():
            try:
                while True:
                    ev = eq.get_nowait()
                    t = ev['type']
                    if t == 'structure_done':
                        self._append_log(f"  ✓  {Path(ev['dest']).name}/", "structure")
                    elif t == 'structure_file':
                        self._append_log(f"  ✓  {ev['name']} → {Path(ev['dest']).name}/06_Projects/", "structure")
                    elif t == 'structure_warning':
                        self._append_log(f"  ⚠  {ev['message']}", "warning")
                    elif t == 'structure_error':
                        self._append_log(f"  ✗  {ev['error']}", "error")
            except queue.Empty:
                pass
            if _t.is_alive():
                self.after(100, _poll)
            else:
                self._start_btn.configure(state="normal")
                self._project_status_var.set(f"✓  Project created: {project_name}")
                self._project_status_lbl.configure(text_color="#4ade80")
                self._append_log(f"'{project_name}' ready — insert your SD card and scan.", "structure")

        _t = threading.Thread(target=_run, daemon=True)
        _t.start()
        self.after(100, _poll)

    def _open_existing_project(self):
        p = filedialog.askdirectory(title="Select Existing Project Folder")
        if not p:
            return
        proj_path   = Path(p)
        project_name = proj_path.name
        parent_dir   = proj_path.parent
        self._project_var.set(project_name)
        if parent_dir not in self._destinations:
            self._destinations.append(parent_dir)
            self._render_dest_rows()
        self._project_status_var.set(f"📂  Existing: {project_name}  ({parent_dir})")
        self._project_status_lbl.configure(text_color="#60a5fa")
        self._append_log(f"Opened existing project '{project_name}'.", "info")

    # =======================================================================
    # Validation & Session
    # =======================================================================

    def _validate_inputs(self) -> bool:
        errors = []
        project = self._project_var.get().strip()
        if not project:
            errors.append("Project name is required.")
        else:
            try:
                sanitize_project_name(project)
            except ValueError as e:
                errors.append(str(e))

        if not self._destinations:
            errors.append("At least one destination folder is required.")

        has_videos = bool(self._scanned_videos)
        has_photos = bool(self._scanned_photos) and self._include_photos_var.get()

        if not self._scanned_videos and not self._scanned_photos:
            errors.append("No files scanned.\nSelect an SD card and click 'Scan Card' first.")
        elif not has_videos and not has_photos:
            errors.append("No files selected for import.\nEnable 'Include photos' or make sure videos are scanned.")

        if errors:
            messagebox.showerror("Cannot Start Import", "\n\n".join(errors))
            return False
        return True

    def _build_session(self) -> ImportSession:
        tagged: List[TaggedFile] = []

        # Videos with their assigned categories (skip excluded)
        for idx, tf in enumerate(self._scanned_videos):
            if idx in self._excluded_video_indices:
                continue
            cat = self._video_categories[idx] if idx < len(self._video_categories) else "B-Roll"
            tagged.append(TaggedFile(source=tf.source, category=cat))

        # Photos auto-routed to Stills
        if self._include_photos_var.get():
            for tf in self._scanned_photos:
                tagged.append(TaggedFile(source=tf.source, category="Stills"))

        proxy = ProxySettings(
            enabled=self._proxy_enabled_var.get(),
            format=self._proxy_format_var.get(),
            resolution=self._proxy_res_var.get(),
            subfolder=self._proxy_subfolder_var.get().strip() or "Proxies",
        )

        return ImportSession(
            project_name=sanitize_project_name(self._project_var.get().strip()),
            destinations=list(self._destinations),
            tagged_files=tagged,
            sort_by="date" if self._sort_var.get() == "Creation Date" else "name",
            on_duplicate=self._duplicate_var.get().lower(),
            proxy=proxy,
        )

    # =======================================================================
    # Import Lifecycle
    # =======================================================================

    def _set_ui_running(self, running: bool):
        self._start_btn.configure(state="disabled" if running else "normal")
        self._cancel_btn.configure(state="normal" if running else "disabled")

    def _start_import(self):
        if not self._validate_inputs():
            return

        session = self._build_session()
        self._cancel_event.clear()
        self._event_queue  = queue.Queue()
        self._is_running   = True
        self._proxy_total  = 0
        self._set_ui_running(True)
        self._progress_bar.set(0)
        self._progress_lbl.configure(text="0 / 0 files")
        self._stats_lbl.configure(text="")
        self._proxy_bar.set(0)
        self._proxy_prog_frame.grid_remove()

        dest_names  = ", ".join(d.name for d in session.destinations)
        proxy_note  = (f"  + proxies ({session.proxy.format}, {session.proxy.resolution})"
                       if session.proxy.enabled else "")
        n           = len(session.tagged_files)
        self._append_log(
            f"Starting: {session.project_name}  ·  {n} file(s)  →  {dest_names}{proxy_note}",
            "info",
        )
        from collections import Counter
        for cat, cnt in sorted(Counter(tf.category for tf in session.tagged_files).items()):
            self._append_log(f"  {_CAT_ICON.get(cat,'📄')}  {cat}: {cnt}  →  {CATEGORIES[cat]}/", "info")

        self._import_thread = threading.Thread(
            target=start_import,
            args=(session, self._event_queue, self._cancel_event),
            daemon=True,
        )
        self._import_thread.start()
        self._poll_queue()

    def _cancel_import(self):
        self._cancel_event.set()
        self._append_log("Cancellation requested…", "warning")
        self._cancel_btn.configure(state="disabled")

    def _poll_queue(self):
        try:
            while True:
                self._handle_event(self._event_queue.get_nowait())
        except queue.Empty:
            pass

        if self._is_running:
            if (self._import_thread
                    and not self._import_thread.is_alive()
                    and self._event_queue.empty()):
                self._is_running = False
                self._set_ui_running(False)
                self._append_log("Import thread ended unexpectedly.", "error")
                return
            self.after(self.POLL_MS, self._poll_queue)

    def _handle_event(self, ev: dict):
        t = ev['type']

        if t == 'structure_ensure':
            self._append_log(f"Ensuring project folders exist for '{ev['project']}'…", "structure")

        elif t == 'structure_done':
            self._append_log(f"  ✓  Folder structure ready at {Path(ev['dest']).name}/", "structure")

        elif t == 'structure_file':
            self._append_log(f"  ✓  Copied {ev['name']} → {Path(ev['dest']).name}/06_Projects/", "structure")

        elif t == 'structure_warning':
            self._append_log(f"  ⚠  {ev['message']}", "warning")

        elif t == 'structure_error':
            self._append_log(f"  ✗  {ev['error']}", "error")

        elif t == 'scan_done':
            n      = ev['total_files']
            mb     = ev['total_size_bytes'] / 1_000_000
            vids   = ev.get('video_count', 0)
            note   = f"  ({vids} videos)" if vids else ""
            self._stats_lbl.configure(text=f"{n} files  |  {mb:.1f} MB{note}")

        elif t == 'preflight_warning':
            self._append_log(ev['error'], "warning")

        elif t in ('preflight_error', 'fatal_error'):
            self._append_log(ev['error'], "error")

        elif t == 'copy_start':
            subpath = ev.get('subpath', '')
            arrow   = f"  →  {subpath}/{ev['new_name']}" if subpath else f"  →  {ev['new_name']}"
            self._status_lbl.configure(
                text=f"Copying  [{ev['file_index']}/{ev['total']}]  {ev['source_name']}{arrow}"
            )

        elif t == 'copy_dest_done':
            dp   = Path(ev['destination'])
            if ev.get('skipped'):
                self._append_log(f"  =  {dp.parent.name}/{dp.name}/{ev['new_name']}  (already imported)", "info")
            else:
                self._append_log(f"  ✓  {dp.parent.name}/{dp.name}/{ev['new_name']}", "success")

        elif t == 'copy_dest_error':
            self._append_log(f"  ✗  {Path(ev['destination']).name}: {ev['error']}", "error")

        elif t == 'copy_file_done':
            n, total = ev['file_index'], ev['total']
            self._progress_bar.set(n / total)
            self._progress_lbl.configure(text=f"{n} / {total} files")

        elif t == 'proxy_queued':
            self._proxy_total = ev['total']
            self._proxy_prog_frame.grid()
            self._proxy_prog_lbl.grid(row=0, column=0,  padx=(0, 8), pady=4)
            self._proxy_bar.grid(row=0,      column=1,  padx=(0, 8), pady=4, sticky="ew")
            self._proxy_count_lbl.grid(row=0, column=2, pady=4)
            self._proxy_count_lbl.configure(text=f"0 / {self._proxy_total}")
            self._append_log(f"Proxy queue: {self._proxy_total} video(s) to transcode", "proxy")

        elif t == 'proxy_start':
            self._status_lbl.configure(
                text=f"Proxy {ev['proxy_index']}/{ev['proxy_total']}  —  {ev['source_name']}"
            )
            self._append_log(f"  [proxy]  {ev['source_name']}  →  {ev['new_name']}", "proxy")

        elif t == 'proxy_dest_done':
            dp = Path(ev['destination'])
            self._append_log(f"  ✓  {dp.parent.name}/{dp.name}/{ev['proxy_filename']}", "proxy")

        elif t == 'proxy_error':
            self._append_log(f"  ✗  [proxy] {ev['source_name']}: {ev['error']}", "error")

        elif t == 'proxy_file_done':
            self._proxy_bar.set(ev['proxy_index'] / ev['proxy_total'])
            self._proxy_count_lbl.configure(text=f"{ev['proxy_index']} / {ev['proxy_total']}")

        elif t in ('import_done', 'import_cancelled'):
            self._is_running = False
            self._set_ui_running(False)
            self._status_lbl.configure(text="Ready")

            if t == 'import_done':
                elapsed  = ev['elapsed_seconds']
                n_errors = ev['errors'] + ev.get('proxy_errors', 0)
                proxies  = ev.get('proxies_done', 0)
                skipped  = ev.get('skipped', 0)
                p_note   = f", {proxies} proxies" if proxies else ""
                p_note  += f", {skipped} already imported" if skipped else ""
                level    = "success" if n_errors == 0 else "warning"
                self._append_log(
                    f"Done — {ev['copied']} file(s) copied{p_note}, {n_errors} error(s), {elapsed:.1f}s",
                    level,
                )
                self._progress_bar.set(1.0)
                if proxies:
                    self._proxy_bar.set(1.0)
                if n_errors > 0:
                    detail = "\n".join(ev['error_messages'][:10])
                    messagebox.showwarning("Import Complete with Errors",
                                           f"{n_errors} error(s):\n\n{detail}")
                else:
                    msg = f"All {ev['copied']} file(s) imported in {elapsed:.1f}s."
                    if skipped:
                        msg += f"\n{skipped} file(s) were already in the project and skipped."
                    if proxies:
                        msg += f"\n{proxies} proxy file(s) created."
                    messagebox.showinfo("Import Complete", msg)
            else:
                self._append_log("Import cancelled.", "warning")
