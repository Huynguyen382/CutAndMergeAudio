"""Modern GUI application for cutting and merging MP3 files."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Optional

import customtkinter as ctk

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    _HAS_DND = True
except Exception:
    DND_FILES = "DND_Files"
    TkinterDnD = None
    _HAS_DND = False

from audio_engine import (
    AudioEngineError,
    AudioInfo,
    AudioPlayer,
    TimelineSegment,
    build_timeline_mp3,
    cut_mp3,
    format_time,
    get_audio_info,
    merge_mp3,
    parse_time,
)

APP_TITLE = "Cut & Merge MP3"
APP_SUBTITLE = "Công cụ cắt & ghép nối tiếp file MP3 đơn giản, nhanh chóng"
BITRATE_OPTIONS = ["128k", "192k", "256k", "320k"]


def _settings_file_path() -> Path:
    """Return the per-user settings JSON path."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home())
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "CutAndMergeMP3" / "settings.json"


def load_settings() -> dict[str, str]:
    """Load persisted user settings safely."""
    defaults = {"default_input_dir": "", "default_output_dir": ""}
    path = _settings_file_path()
    if not path.is_file():
        return defaults
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for key in defaults:
                val = data.get(key)
                if isinstance(val, str):
                    defaults[key] = val.strip()
    except Exception:
        pass
    return defaults


def save_settings(settings: dict[str, str]) -> None:
    """Persist user settings to disk."""
    path = _settings_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "default_input_dir": str(settings.get("default_input_dir", "")).strip(),
        "default_output_dir": str(settings.get("default_output_dir", "")).strip(),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _asset_path(rel_path: str) -> str:
    """Resolve an asset path both from source and from a PyInstaller bundle."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, rel_path)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), rel_path)


def open_folder_and_select(file_path: str) -> None:
    """Open the containing folder in the system file manager."""
    abs_path = os.path.abspath(file_path)
    if sys.platform == "win32":
        if os.path.isfile(abs_path):
            subprocess.Popen(["explorer", "/select,", abs_path])
        else:
            subprocess.Popen(["explorer", os.path.dirname(abs_path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", abs_path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(abs_path)])


_BaseApp = (
    type("_CTkDnD", (ctk.CTk, TkinterDnD.DnDWrapper), {})
    if _HAS_DND and TkinterDnD is not None
    else ctk.CTk
)


class CutMergeApp(_BaseApp):
    def __init__(self) -> None:
        super().__init__()
        self._dnd_enabled = False
        if _HAS_DND and TkinterDnD is not None:
            try:
                self.TkdndVersion = TkinterDnD._require(self)
                self._dnd_enabled = True
            except Exception:
                self._dnd_enabled = False

        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")

        self.title(APP_TITLE)
        self.geometry("960x740")
        self.minsize(860, 660)
        self._apply_app_icon()

        # State
        self.settings: dict[str, str] = load_settings()
        self.player = AudioPlayer()
        self.insert_player = AudioPlayer(alias="mp3insert")
        self.cut_info: Optional[AudioInfo] = None
        self.merge_items: list[AudioInfo] = []
        self.insert_base_info: Optional[AudioInfo] = None
        self.insert_segments: list[TimelineSegment] = []
        self.insert_cursor_idx: Optional[int] = None  # Index after which new items are inserted
        self.is_busy = False
        self._slider_dragging = False
        self._insert_slider_dragging = False
        self._poll_job: Optional[str] = None
        self._insert_poll_job: Optional[str] = None
        self._last_cut_output: Optional[str] = None
        self._last_merge_output: Optional[str] = None
        self._last_insert_output: Optional[str] = None

        self._build_layout()
        self._setup_drag_and_drop()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _apply_app_icon(self) -> None:
        """Apply custom launcher icon to window title bar and taskbar."""
        ico_path = _asset_path(os.path.join("assets", "app_icon.ico"))
        png_path = _asset_path(os.path.join("assets", "app_icon.png"))
        try:
            if sys.platform == "win32" and os.path.isfile(ico_path):
                self.iconbitmap(default=ico_path)
                # Re-apply after CTk init finishes (CTk overrides default icon ~200ms later)
                self.after(250, lambda: self.iconbitmap(ico_path))
            elif os.path.isfile(png_path):
                icon_img = tk.PhotoImage(file=png_path)
                self.iconphoto(True, icon_img)
                self._icon_img_ref = icon_img
        except Exception:
            pass

    # ------------------------------------------------------------------ Layout
    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Header
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 6))
        header.grid_columnconfigure(0, weight=1)

        title_frame = ctk.CTkFrame(header, fg_color="transparent")
        title_frame.grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            title_frame,
            text="🎵  Cut & Merge MP3",
            font=ctk.CTkFont(size=24, weight="bold"),
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_frame,
            text=APP_SUBTITLE,
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray70"),
        ).pack(anchor="w")

        theme_frame = ctk.CTkFrame(header, fg_color="transparent")
        theme_frame.grid(row=0, column=1, sticky="e")

        ctk.CTkButton(
            theme_frame,
            text="⚙  Cài đặt",
            width=105,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=self._open_settings_dialog,
        ).pack(side="left", padx=(0, 12))

        ctk.CTkLabel(theme_frame, text="Giao diện:", font=ctk.CTkFont(size=12)).pack(
            side="left", padx=(0, 8)
        )
        self.theme_menu = ctk.CTkOptionMenu(
            theme_frame,
            values=["System", "Dark", "Light"],
            width=100,
            command=lambda mode: ctk.set_appearance_mode(mode),
        )
        self.theme_menu.set("System")
        self.theme_menu.pack(side="left")

        # Tabs
        self.tabview = ctk.CTkTabview(self, corner_radius=12)
        self.tabview.grid(row=1, column=0, sticky="nsew", padx=20, pady=(4, 8))
        self.tab_cut = self.tabview.add("  ✂️  Cắt file MP3  ")
        self.tab_merge = self.tabview.add("  🔗  Ghép file MP3  ")
        self.tab_insert = self.tabview.add("  🧩  Tách & Chèn  ")

        self._build_cut_tab()
        self._build_merge_tab()
        self._build_insert_tab()

        # Status bar
        status_bar = ctk.CTkFrame(self, height=34, corner_radius=8)
        status_bar.grid(row=2, column=0, sticky="ew", padx=20, pady=(0, 14))
        status_bar.grid_columnconfigure(0, weight=1)

        self.status_var = tk.StringVar(value="Sẵn sàng.")
        self.status_label = ctk.CTkLabel(
            status_bar,
            textvariable=self.status_var,
            font=ctk.CTkFont(size=12),
            anchor="w",
        )
        self.status_label.grid(row=0, column=0, sticky="ew", padx=12, pady=6)

        self.progress = ctk.CTkProgressBar(status_bar, mode="indeterminate", width=180)
        self.progress.grid(row=0, column=1, padx=12, pady=6)
        self.progress.grid_remove()

    # ----------------------------------------------------------------- Cut Tab
    def _build_cut_tab(self) -> None:
        tab = self.tab_cut
        tab.grid_columnconfigure(0, weight=1)

        # File input section
        input_card = ctk.CTkFrame(tab, corner_radius=10)
        input_card.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 6))
        input_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            input_card,
            text="File MP3 nguồn:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, padx=(14, 8), pady=(12, 6), sticky="w")

        self.cut_input_var = tk.StringVar()
        ctk.CTkEntry(
            input_card,
            textvariable=self.cut_input_var,
            placeholder_text="Chọn file MP3 cần cắt...",
            state="readonly",
        ).grid(row=0, column=1, padx=4, pady=(12, 6), sticky="ew")

        ctk.CTkButton(
            input_card,
            text="Chọn file...",
            width=120,
            command=self._choose_cut_input,
        ).grid(row=0, column=2, padx=(6, 14), pady=(12, 6))

        self.cut_info_var = tk.StringVar(
            value="Chưa chọn file MP3. Bạn có thể bấm 'Chọn file...' hoặc kéo thả file MP3 vào đây."
        )
        ctk.CTkLabel(
            input_card,
            textvariable=self.cut_info_var,
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
        ).grid(row=1, column=0, columnspan=3, padx=14, pady=(0, 12), sticky="w")

        # Preview player card
        player_card = ctk.CTkFrame(tab, corner_radius=10)
        player_card.grid(row=1, column=0, sticky="ew", padx=8, pady=6)
        player_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            player_card,
            text="Nghe thử & chọn mốc cắt",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, columnspan=3, padx=14, pady=(10, 4), sticky="w")

        self.play_time_var = tk.StringVar(value="00:00:00.000")
        ctk.CTkLabel(
            player_card,
            textvariable=self.play_time_var,
            font=ctk.CTkFont(family="Consolas", size=12),
            width=105,
        ).grid(row=1, column=0, padx=(14, 6), pady=4)

        self.play_slider = ctk.CTkSlider(
            player_card,
            from_=0,
            to=100,
            command=self._on_play_slider_move,
        )
        self.play_slider.set(0)
        self.play_slider.grid(row=1, column=1, padx=4, pady=4, sticky="ew")
        self.play_slider.bind("<ButtonPress-1>", lambda _e: self._set_slider_dragging(True))
        self.play_slider.bind("<ButtonRelease-1>", self._on_play_slider_release)

        self.play_total_var = tk.StringVar(value="00:00:00.000")
        ctk.CTkLabel(
            player_card,
            textvariable=self.play_total_var,
            font=ctk.CTkFont(family="Consolas", size=12),
            width=105,
        ).grid(row=1, column=2, padx=(6, 14), pady=4)

        ctrl_row = ctk.CTkFrame(player_card, fg_color="transparent")
        ctrl_row.grid(row=2, column=0, columnspan=3, sticky="ew", padx=14, pady=(4, 12))

        self.btn_play = ctk.CTkButton(
            ctrl_row, text="▶  Phát", width=95, command=self._toggle_play, state="disabled"
        )
        self.btn_play.pack(side="left", padx=(0, 6))

        self.btn_stop = ctk.CTkButton(
            ctrl_row,
            text="⏹  Dừng",
            width=95,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=self._stop_play,
            state="disabled",
        )
        self.btn_stop.pack(side="left", padx=(0, 16))

        self.btn_mark_start = ctk.CTkButton(
            ctrl_row,
            text="⇤ Lấy mốc bắt đầu",
            width=145,
            command=self._mark_current_as_start,
            state="disabled",
        )
        self.btn_mark_start.pack(side="left", padx=(0, 6))

        self.btn_mark_end = ctk.CTkButton(
            ctrl_row,
            text="⇥ Lấy mốc kết thúc",
            width=145,
            command=self._mark_current_as_end,
            state="disabled",
        )
        self.btn_mark_end.pack(side="left")

        # Cut range card
        range_card = ctk.CTkFrame(tab, corner_radius=10)
        range_card.grid(row=2, column=0, sticky="ew", padx=8, pady=6)
        range_card.grid_columnconfigure((1, 3), weight=1)

        ctk.CTkLabel(
            range_card,
            text="Khoảng thời gian cắt (HH:MM:SS.mmm hoặc giây)",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, columnspan=4, padx=14, pady=(10, 6), sticky="w")

        ctk.CTkLabel(range_card, text="Bắt đầu:").grid(row=1, column=0, padx=(14, 6), pady=4, sticky="w")
        self.start_var = tk.StringVar(value="00:00:00.000")
        self.start_entry = ctk.CTkEntry(
            range_card, textvariable=self.start_var, font=ctk.CTkFont(family="Consolas", size=13)
        )
        self.start_entry.grid(row=1, column=1, padx=4, pady=4, sticky="ew")
        self.start_entry.bind("<FocusOut>", lambda _e: self._sync_range_from_entries())
        self.start_entry.bind("<Return>", lambda _e: self._sync_range_from_entries())

        ctk.CTkLabel(range_card, text="Kết thúc:").grid(row=1, column=2, padx=(14, 6), pady=4, sticky="w")
        self.end_var = tk.StringVar(value="00:00:00.000")
        self.end_entry = ctk.CTkEntry(
            range_card, textvariable=self.end_var, font=ctk.CTkFont(family="Consolas", size=13)
        )
        self.end_entry.grid(row=1, column=3, padx=(4, 14), pady=4, sticky="ew")
        self.end_entry.bind("<FocusOut>", lambda _e: self._sync_range_from_entries())
        self.end_entry.bind("<Return>", lambda _e: self._sync_range_from_entries())

        self.cut_duration_var = tk.StringVar(value="Độ dài đoạn cắt: --")
        ctk.CTkLabel(
            range_card,
            textvariable=self.cut_duration_var,
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=("#1f6aa5", "#60a5fa"),
        ).grid(row=2, column=0, columnspan=4, padx=14, pady=(4, 10), sticky="w")

        # Options card
        opt_card = ctk.CTkFrame(tab, corner_radius=10)
        opt_card.grid(row=3, column=0, sticky="ew", padx=8, pady=6)
        opt_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            opt_card,
            text="Tùy chọn xuất file",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, columnspan=4, padx=14, pady=(10, 6), sticky="w")

        self.cut_reencode_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            opt_card,
            text="Cắt chính xác (Re-encode)",
            variable=self.cut_reencode_var,
        ).grid(row=1, column=0, padx=14, pady=4, sticky="w")

        br_row = ctk.CTkFrame(opt_card, fg_color="transparent")
        br_row.grid(row=1, column=1, columnspan=3, sticky="w", padx=8, pady=4)
        ctk.CTkLabel(br_row, text="Bitrate:").pack(side="left", padx=(0, 6))
        self.cut_bitrate_var = tk.StringVar(value="192k")
        ctk.CTkOptionMenu(
            br_row, values=BITRATE_OPTIONS, variable=self.cut_bitrate_var, width=90
        ).pack(side="left", padx=(0, 18))

        ctk.CTkLabel(br_row, text="Fade in (s):").pack(side="left", padx=(0, 6))
        self.fade_in_var = tk.StringVar(value="0")
        ctk.CTkEntry(br_row, textvariable=self.fade_in_var, width=55).pack(side="left", padx=(0, 14))

        ctk.CTkLabel(br_row, text="Fade out (s):").pack(side="left", padx=(0, 6))
        self.fade_out_var = tk.StringVar(value="0")
        ctk.CTkEntry(br_row, textvariable=self.fade_out_var, width=55).pack(side="left")

        ctk.CTkLabel(opt_card, text="Lưu file mới:").grid(
            row=2, column=0, padx=(14, 6), pady=(8, 12), sticky="w"
        )
        self.cut_output_var = tk.StringVar()
        ctk.CTkEntry(
            opt_card,
            textvariable=self.cut_output_var,
            placeholder_text="Chọn đường dẫn lưu file MP3 sau khi cắt...",
        ).grid(row=2, column=1, columnspan=2, padx=4, pady=(8, 12), sticky="ew")
        ctk.CTkButton(
            opt_card,
            text="Chọn nơi lưu...",
            width=120,
            command=self._choose_cut_output,
        ).grid(row=2, column=3, padx=(6, 14), pady=(8, 12))

        # Action row
        action_row = ctk.CTkFrame(tab, fg_color="transparent")
        action_row.grid(row=4, column=0, sticky="ew", padx=8, pady=(8, 6))
        action_row.grid_columnconfigure(0, weight=1)

        self.btn_cut = ctk.CTkButton(
            action_row,
            text="✂️  Cắt và lưu file MP3",
            height=44,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._start_cut,
        )
        self.btn_cut.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.btn_cut_open = ctk.CTkButton(
            action_row,
            text="Mở thư mục",
            width=120,
            height=44,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=lambda: self._last_cut_output and open_folder_and_select(self._last_cut_output),
            state="disabled",
        )
        self.btn_cut_open.grid(row=0, column=1)

    # --------------------------------------------------------------- Merge Tab
    def _build_merge_tab(self) -> None:
        tab = self.tab_merge
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)

        # Toolbar
        toolbar = ctk.CTkFrame(tab, corner_radius=10)
        toolbar.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 6))

        ctk.CTkButton(
            toolbar, text="➕  Thêm file MP3", width=140, command=self._add_merge_files
        ).pack(side="left", padx=(10, 6), pady=8)

        ctk.CTkButton(
            toolbar,
            text="↑  Lên",
            width=75,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=lambda: self._move_merge_item(-1),
        ).pack(side="left", padx=4, pady=8)

        ctk.CTkButton(
            toolbar,
            text="↓  Xuống",
            width=85,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=lambda: self._move_merge_item(1),
        ).pack(side="left", padx=4, pady=8)

        ctk.CTkButton(
            toolbar,
            text="🗑  Xóa mục chọn",
            width=125,
            fg_color=("#dc2626", "#991b1b"),
            hover_color=("#b91c1c", "#7f1d1d"),
            command=self._remove_selected_merge_files,
        ).pack(side="left", padx=4, pady=8)

        ctk.CTkButton(
            toolbar,
            text="Xóa tất cả",
            width=95,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=self._clear_merge_files,
        ).pack(side="left", padx=4, pady=8)

        self.merge_summary_var = tk.StringVar(value="0 file  •  Tổng: 00:00")
        ctk.CTkLabel(
            toolbar,
            textvariable=self.merge_summary_var,
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(side="right", padx=14, pady=8)

        # Listbox container
        list_card = ctk.CTkFrame(tab, corner_radius=10)
        list_card.grid(row=1, column=0, sticky="nsew", padx=8, pady=6)
        list_card.grid_columnconfigure(0, weight=1)
        list_card.grid_rowconfigure(0, weight=1)

        self.merge_listbox = tk.Listbox(
            list_card,
            selectmode=tk.EXTENDED,
            font=("Consolas", 11),
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            bg="#1f2937",
            fg="#f3f4f6",
            selectbackground="#2563eb",
            selectforeground="#ffffff",
        )
        self.merge_listbox.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=10)

        scrollbar = ctk.CTkScrollbar(list_card, command=self.merge_listbox.yview)
        scrollbar.grid(row=0, column=1, sticky="ns", padx=(4, 10), pady=10)
        self.merge_listbox.configure(yscrollcommand=scrollbar.set)

        ctk.CTkLabel(
            list_card,
            text="💡 Mẹo: Kéo thả một hoặc nhiều file MP3 trực tiếp vào đây để thêm vào danh sách.",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray65"),
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 8))

        # Options card
        opt_card = ctk.CTkFrame(tab, corner_radius=10)
        opt_card.grid(row=2, column=0, sticky="ew", padx=8, pady=6)
        opt_card.grid_columnconfigure(1, weight=1)

        opts_top = ctk.CTkFrame(opt_card, fg_color="transparent")
        opts_top.grid(row=0, column=0, columnspan=3, sticky="ew", padx=14, pady=(10, 4))

        self.merge_reencode_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            opts_top,
            text="Tương thích cao (Re-encode)",
            variable=self.merge_reencode_var,
        ).pack(side="left", padx=(0, 16))

        self.merge_normalize_var = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            opts_top,
            text="Chuẩn hóa âm lượng",
            variable=self.merge_normalize_var,
        ).pack(side="left", padx=(0, 18))

        ctk.CTkLabel(opts_top, text="Bitrate:").pack(side="left", padx=(0, 6))
        self.merge_bitrate_var = tk.StringVar(value="192k")
        ctk.CTkOptionMenu(
            opts_top, values=BITRATE_OPTIONS, variable=self.merge_bitrate_var, width=85
        ).pack(side="left", padx=(0, 16))

        ctk.CTkLabel(opts_top, text="Nghỉ giữa file (s):").pack(side="left", padx=(0, 6))
        self.silence_gap_var = tk.StringVar(value="0")
        ctk.CTkEntry(opts_top, textvariable=self.silence_gap_var, width=55).pack(side="left")

        ctk.CTkLabel(opt_card, text="Lưu file mới:").grid(
            row=1, column=0, padx=(14, 6), pady=(8, 12), sticky="w"
        )
        self.merge_output_var = tk.StringVar()
        ctk.CTkEntry(
            opt_card,
            textvariable=self.merge_output_var,
            placeholder_text="Chọn đường dẫn lưu file MP3 sau khi ghép...",
        ).grid(row=1, column=1, padx=4, pady=(8, 12), sticky="ew")
        ctk.CTkButton(
            opt_card,
            text="Chọn nơi lưu...",
            width=120,
            command=self._choose_merge_output,
        ).grid(row=1, column=2, padx=(6, 14), pady=(8, 12))

        # Action row
        action_row = ctk.CTkFrame(tab, fg_color="transparent")
        action_row.grid(row=3, column=0, sticky="ew", padx=8, pady=(6, 6))
        action_row.grid_columnconfigure(0, weight=1)

        self.btn_merge = ctk.CTkButton(
            action_row,
            text="🔗  Ghép và lưu file MP3",
            height=44,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._start_merge,
        )
        self.btn_merge.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.btn_merge_open = ctk.CTkButton(
            action_row,
            text="Mở thư mục",
            width=120,
            height=44,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=lambda: self._last_merge_output
            and open_folder_and_select(self._last_merge_output),
            state="disabled",
        )
        self.btn_merge_open.grid(row=0, column=1)

    # -------------------------------------------------------------- Insert Tab
    def _build_insert_tab(self) -> None:
        tab = self.tab_insert
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(2, weight=1)

        # Base file input card
        input_card = ctk.CTkFrame(tab, corner_radius=10)
        input_card.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))
        input_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            input_card,
            text="File MP3 gốc:",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, padx=(14, 8), pady=(10, 4), sticky="w")

        self.insert_input_var = tk.StringVar()
        ctk.CTkEntry(
            input_card,
            textvariable=self.insert_input_var,
            placeholder_text="Chọn hoặc kéo thả file MP3 gốc để tách & chèn...",
            state="readonly",
        ).grid(row=0, column=1, padx=4, pady=(10, 4), sticky="ew")

        ctk.CTkButton(
            input_card,
            text="Chọn file...",
            width=120,
            command=self._choose_insert_base,
        ).grid(row=0, column=2, padx=(6, 14), pady=(10, 4))

        self.insert_info_var = tk.StringVar(
            value="Chưa chọn file MP3 gốc. Kéo thả file vào đây hoặc bấm 'Chọn file...'."
        )
        ctk.CTkLabel(
            input_card,
            textvariable=self.insert_info_var,
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
        ).grid(row=1, column=0, columnspan=3, padx=14, pady=(0, 8), sticky="w")

        # Preview & Split card
        split_card = ctk.CTkFrame(tab, corner_radius=10)
        split_card.grid(row=1, column=0, sticky="ew", padx=8, pady=4)
        split_card.grid_columnconfigure(1, weight=1)

        self.ins_play_time_var = tk.StringVar(value="00:00:00.000")
        ctk.CTkLabel(
            split_card,
            textvariable=self.ins_play_time_var,
            font=ctk.CTkFont(family="Consolas", size=12),
            width=105,
        ).grid(row=0, column=0, padx=(14, 6), pady=(10, 4))

        self.ins_play_slider = ctk.CTkSlider(
            split_card,
            from_=0,
            to=100,
            command=self._on_ins_slider_move,
        )
        self.ins_play_slider.set(0)
        self.ins_play_slider.grid(row=0, column=1, padx=4, pady=(10, 4), sticky="ew")
        self.ins_play_slider.bind("<ButtonPress-1>", lambda _e: self._set_ins_slider_dragging(True))
        self.ins_play_slider.bind("<ButtonRelease-1>", self._on_ins_slider_release)

        self.ins_play_total_var = tk.StringVar(value="00:00:00.000")
        ctk.CTkLabel(
            split_card,
            textvariable=self.ins_play_total_var,
            font=ctk.CTkFont(family="Consolas", size=12),
            width=105,
        ).grid(row=0, column=2, padx=(6, 14), pady=(10, 4))

        split_row = ctk.CTkFrame(split_card, fg_color="transparent")
        split_row.grid(row=1, column=0, columnspan=3, sticky="ew", padx=14, pady=(2, 10))

        self.btn_ins_play = ctk.CTkButton(
            split_row, text="▶ Phát", width=85, command=self._toggle_ins_play, state="disabled"
        )
        self.btn_ins_play.pack(side="left", padx=(0, 6))

        self.btn_ins_stop = ctk.CTkButton(
            split_row,
            text="⏹ Dừng",
            width=85,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=self._stop_ins_play,
            state="disabled",
        )
        self.btn_ins_stop.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(split_row, text="Mốc tách:").pack(side="left", padx=(0, 6))
        self.split_time_var = tk.StringVar(value="00:00:00.000")
        self.split_time_entry = ctk.CTkEntry(
            split_row,
            textvariable=self.split_time_var,
            width=125,
            font=ctk.CTkFont(family="Consolas", size=12),
        )
        self.split_time_entry.pack(side="left", padx=(0, 6))

        self.btn_ins_use_pos = ctk.CTkButton(
            split_row,
            text="Lấy mốc hiện tại",
            width=120,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=self._use_ins_pos_for_split,
            state="disabled",
        )
        self.btn_ins_use_pos.pack(side="left", padx=(0, 8))

        self.btn_split = ctk.CTkButton(
            split_row,
            text="✂  Tách",
            width=95,
            fg_color=("#d97706", "#b45309"),
            hover_color=("#b45309", "#92400e"),
            font=ctk.CTkFont(weight="bold"),
            command=self._split_at_timestamp,
            state="disabled",
        )
        self.btn_split.pack(side="left")

        # Timeline segments list card
        list_card = ctk.CTkFrame(tab, corner_radius=10)
        list_card.grid(row=2, column=0, sticky="nsew", padx=8, pady=4)
        list_card.grid_columnconfigure(0, weight=1)
        list_card.grid_rowconfigure(1, weight=1)

        seg_toolbar = ctk.CTkFrame(list_card, fg_color="transparent")
        seg_toolbar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=(8, 4))

        ctk.CTkButton(
            seg_toolbar,
            text="➕ Chèn file MP3",
            width=130,
            command=self._insert_mp3_dialog,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkLabel(seg_toolbar, text="Chờ (s):").pack(side="left", padx=(6, 4))
        self.insert_silence_var = tk.StringVar(value="2.0")
        ctk.CTkEntry(seg_toolbar, textvariable=self.insert_silence_var, width=55).pack(
            side="left", padx=(0, 4)
        )
        ctk.CTkButton(
            seg_toolbar,
            text="⏸ Chèn chờ",
            width=105,
            command=self._insert_silence_segment,
        ).pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            seg_toolbar,
            text="↑",
            width=36,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=lambda: self._move_insert_segment(-1),
        ).pack(side="left", padx=2)

        ctk.CTkButton(
            seg_toolbar,
            text="↓",
            width=36,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=lambda: self._move_insert_segment(1),
        ).pack(side="left", padx=2)

        ctk.CTkButton(
            seg_toolbar,
            text="🗑 Xóa",
            width=70,
            fg_color=("#dc2626", "#991b1b"),
            hover_color=("#b91c1c", "#7f1d1d"),
            command=self._remove_selected_insert_segment,
        ).pack(side="left", padx=(6, 4))

        ctk.CTkButton(
            seg_toolbar,
            text="↺ Gốc",
            width=68,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=self._reset_insert_segments,
        ).pack(side="left", padx=2)

        self.insert_summary_var = tk.StringVar(value="0 đoạn • Tổng: 00:00.000")
        ctk.CTkLabel(
            seg_toolbar,
            textvariable=self.insert_summary_var,
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(side="right", padx=4)

        self.insert_listbox = tk.Listbox(
            list_card,
            selectmode=tk.SINGLE,
            font=("Consolas", 11),
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            bg="#1f2937",
            fg="#f3f4f6",
            selectbackground="#2563eb",
            selectforeground="#ffffff",
        )
        self.insert_listbox.grid(row=1, column=0, sticky="nsew", padx=(10, 0), pady=(2, 4))
        self.insert_listbox.bind("<<ListboxSelect>>", self._on_insert_select)

        ins_scroll = ctk.CTkScrollbar(list_card, command=self.insert_listbox.yview)
        ins_scroll.grid(row=1, column=1, sticky="ns", padx=(4, 10), pady=(2, 4))
        self.insert_listbox.configure(yscrollcommand=ins_scroll.set)

        self.insert_hint_var = tk.StringVar(
            value="💡 Chọn mốc rồi ấn 'Tách', sau đó bấm 'Chèn file MP3' hoặc 'Chèn chờ' để chèn vào giữa (hỗ trợ kéo thả file MP3)."
        )
        ctk.CTkLabel(
            list_card,
            textvariable=self.insert_hint_var,
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray65"),
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 8))

        # Options & Output card
        opt_card = ctk.CTkFrame(tab, corner_radius=10)
        opt_card.grid(row=3, column=0, sticky="ew", padx=8, pady=4)
        opt_card.grid_columnconfigure(1, weight=1)

        opts_top = ctk.CTkFrame(opt_card, fg_color="transparent")
        opts_top.grid(row=0, column=0, columnspan=3, sticky="ew", padx=14, pady=(8, 4))

        self.insert_normalize_var = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            opts_top,
            text="Chuẩn hóa âm lượng",
            variable=self.insert_normalize_var,
        ).pack(side="left", padx=(0, 18))

        ctk.CTkLabel(opts_top, text="Bitrate:").pack(side="left", padx=(0, 6))
        self.insert_bitrate_var = tk.StringVar(value="192k")
        ctk.CTkOptionMenu(
            opts_top, values=BITRATE_OPTIONS, variable=self.insert_bitrate_var, width=85
        ).pack(side="left")

        ctk.CTkLabel(opt_card, text="Lưu file mới:").grid(
            row=1, column=0, padx=(14, 6), pady=(4, 10), sticky="w"
        )
        self.insert_output_var = tk.StringVar()
        ctk.CTkEntry(
            opt_card,
            textvariable=self.insert_output_var,
            placeholder_text="Chọn đường dẫn lưu file MP3 sau khi tách & chèn...",
        ).grid(row=1, column=1, padx=4, pady=(4, 10), sticky="ew")
        ctk.CTkButton(
            opt_card,
            text="Chọn nơi lưu...",
            width=120,
            command=self._choose_insert_output,
        ).grid(row=1, column=2, padx=(6, 14), pady=(4, 10))

        # Action row
        action_row = ctk.CTkFrame(tab, fg_color="transparent")
        action_row.grid(row=4, column=0, sticky="ew", padx=8, pady=(4, 6))
        action_row.grid_columnconfigure(0, weight=1)

        self.btn_insert_export = ctk.CTkButton(
            action_row,
            text="🧩  Xuất file MP3",
            height=42,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._start_insert_export,
        )
        self.btn_insert_export.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.btn_insert_open = ctk.CTkButton(
            action_row,
            text="Mở thư mục",
            width=120,
            height=42,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=lambda: self._last_insert_output
            and open_folder_and_select(self._last_insert_output),
            state="disabled",
        )
        self.btn_insert_open.grid(row=0, column=1)

    # ------------------------------------------------------------ Drag & Drop
    def _setup_drag_and_drop(self) -> None:
        if not self._dnd_enabled:
            return
        targets = [
            self,
            self.tab_cut,
            self.tab_merge,
            self.merge_listbox,
            self.tab_insert,
            self.insert_listbox,
        ]
        for widget in targets:
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop_files)
            except Exception:
                pass

    def _on_drop_files(self, event: object) -> str:
        raw_data = getattr(event, "data", "")
        if not raw_data:
            return "copy"

        try:
            dropped_paths = [p for p in self.tk.splitlist(raw_data) if os.path.isfile(p)]
        except Exception:
            dropped_paths = [p for p in [str(raw_data).strip("{}")] if os.path.isfile(p)]

        if not dropped_paths:
            self._set_status("Không tìm thấy file hợp lệ được kéo thả.")
            return "copy"

        mp3_paths = [p for p in dropped_paths if p.lower().endswith(".mp3")]
        if not mp3_paths:
            messagebox.showwarning(
                "Định dạng không hỗ trợ",
                "Vui lòng kéo thả file có định dạng .mp3.",
            )
            return "copy"

        active_tab = self.tabview.get()
        if "Ghép" in active_tab:
            self._add_merge_file_paths(mp3_paths)
        elif "Chèn" in active_tab or "Tách" in active_tab:
            if self.insert_base_info is None:
                self._load_insert_base(mp3_paths[0])
                if len(mp3_paths) > 1:
                    self._insert_mp3_paths(mp3_paths[1:])
            else:
                self._insert_mp3_paths(mp3_paths)
        else:
            self._load_cut_file(mp3_paths[0])
            if len(mp3_paths) > 1:
                self._set_status(
                    f"Đã tải: {os.path.basename(mp3_paths[0])} "
                    f"(chế độ Cắt chỉ nhận 1 file; chuyển sang tab Ghép để thêm nhiều file)."
                )
        return "copy"

    # --------------------------------------------------------------- Settings
    def _get_initial_input_dir(self) -> Optional[str]:
        folder = self.settings.get("default_input_dir", "").strip()
        if folder and os.path.isdir(folder):
            return folder
        return None

    def _get_initial_output_dir(self, fallback_path: str = "") -> Optional[str]:
        folder = self.settings.get("default_output_dir", "").strip()
        if folder and os.path.isdir(folder):
            return folder
        if fallback_path:
            parent = os.path.dirname(fallback_path)
            if parent and os.path.isdir(parent):
                return parent
        return None

    def _suggest_output_path(self, source_path: str, filename: str) -> str:
        folder = self.settings.get("default_output_dir", "").strip()
        if folder and os.path.isdir(folder):
            return os.path.join(folder, filename)
        return os.path.join(os.path.dirname(source_path), filename)

    def _open_settings_dialog(self) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title("Cài đặt đường dẫn mặc định")
        dialog.geometry("580x295")
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        dialog.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            dialog,
            text="Đường dẫn thư mục mặc định",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).grid(row=0, column=0, columnspan=4, padx=20, pady=(16, 4), sticky="w")

        ctk.CTkLabel(
            dialog,
            text="Hai thư mục này có thể giống hoặc khác nhau. Để trống nếu muốn dùng thư mục mặc định của hệ thống.",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray70"),
        ).grid(row=1, column=0, columnspan=4, padx=20, pady=(0, 14), sticky="w")

        in_var = tk.StringVar(value=self.settings.get("default_input_dir", ""))
        out_var = tk.StringVar(value=self.settings.get("default_output_dir", ""))

        def pick_folder(target_var: tk.StringVar, title: str) -> None:
            current = target_var.get().strip()
            init_dir = current if current and os.path.isdir(current) else None
            kwargs = {"title": title}
            if init_dir:
                kwargs["initialdir"] = init_dir
            chosen = filedialog.askdirectory(parent=dialog, **kwargs)
            if chosen:
                target_var.set(os.path.normpath(chosen))

        # Input folder row
        ctk.CTkLabel(dialog, text="Nơi thêm file:").grid(
            row=2, column=0, padx=(20, 8), pady=8, sticky="w"
        )
        ctk.CTkEntry(
            dialog,
            textvariable=in_var,
            placeholder_text="Chưa đặt thư mục mặc định khi mở/thêm file...",
        ).grid(row=2, column=1, padx=4, pady=8, sticky="ew")
        ctk.CTkButton(
            dialog,
            text="Chọn...",
            width=76,
            command=lambda: pick_folder(in_var, "Chọn thư mục mặc định khi thêm file"),
        ).grid(row=2, column=2, padx=4, pady=8)
        ctk.CTkButton(
            dialog,
            text="Xóa",
            width=52,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=lambda: in_var.set(""),
        ).grid(row=2, column=3, padx=(2, 20), pady=8)

        # Output folder row
        ctk.CTkLabel(dialog, text="Nơi lưu file:").grid(
            row=3, column=0, padx=(20, 8), pady=8, sticky="w"
        )
        ctk.CTkEntry(
            dialog,
            textvariable=out_var,
            placeholder_text="Chưa đặt thư mục mặc định khi lưu file...",
        ).grid(row=3, column=1, padx=4, pady=8, sticky="ew")
        ctk.CTkButton(
            dialog,
            text="Chọn...",
            width=76,
            command=lambda: pick_folder(out_var, "Chọn thư mục mặc định khi lưu file"),
        ).grid(row=3, column=2, padx=4, pady=8)
        ctk.CTkButton(
            dialog,
            text="Xóa",
            width=52,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=lambda: out_var.set(""),
        ).grid(row=3, column=3, padx=(2, 20), pady=8)

        # Shortcut: sync output folder with input folder
        ctk.CTkButton(
            dialog,
            text="⇄  Dùng chung nơi lưu với nơi thêm file",
            height=28,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray85"),
            command=lambda: out_var.set(in_var.get().strip()),
        ).grid(row=4, column=1, columnspan=3, padx=(4, 20), pady=(2, 12), sticky="w")

        # Bottom buttons
        btn_row = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_row.grid(row=5, column=0, columnspan=4, padx=20, pady=(4, 16), sticky="e")

        def save_and_close() -> None:
            new_in = in_var.get().strip()
            new_out = out_var.get().strip()
            if new_in and not os.path.isdir(new_in):
                messagebox.showerror(
                    "Đường dẫn không hợp lệ",
                    f"Thư mục thêm file không tồn tại:\n{new_in}",
                    parent=dialog,
                )
                return
            if new_out and not os.path.isdir(new_out):
                messagebox.showerror(
                    "Đường dẫn không hợp lệ",
                    f"Thư mục lưu file không tồn tại:\n{new_out}",
                    parent=dialog,
                )
                return
            self.settings = {
                "default_input_dir": new_in,
                "default_output_dir": new_out,
            }
            try:
                save_settings(self.settings)
            except Exception as exc:
                messagebox.showerror(
                    "Lỗi lưu cài đặt",
                    f"Không thể lưu cài đặt:\n{exc}",
                    parent=dialog,
                )
                return
            self._set_status("Đã lưu đường dẫn thư mục mặc định.")
            dialog.destroy()

        ctk.CTkButton(
            btn_row,
            text="Hủy",
            width=90,
            fg_color=("gray65", "gray30"),
            hover_color=("gray55", "gray40"),
            command=dialog.destroy,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_row,
            text="Lưu cài đặt",
            width=120,
            font=ctk.CTkFont(weight="bold"),
            command=save_and_close,
        ).pack(side="left")

    # ------------------------------------------------------------- Cut Actions
    def _choose_cut_input(self) -> None:
        kwargs: dict = {
            "title": "Chọn file MP3 cần cắt",
            "filetypes": [("Audio MP3", "*.mp3"), ("Tất cả file", "*.*")],
        }
        init_dir = self._get_initial_input_dir()
        if init_dir:
            kwargs["initialdir"] = init_dir
        path = filedialog.askopenfilename(**kwargs)
        if not path:
            return
        self._load_cut_file(path)

    def _load_cut_file(self, path: str) -> None:
        try:
            info = get_audio_info(path)
        except AudioEngineError as exc:
            messagebox.showerror("Lỗi đọc file", str(exc))
            return

        self.cut_info = info
        self.cut_input_var.set(path)
        self.cut_info_var.set(
            f"Thời lượng: {format_time(info.duration)}  •  "
            f"Bitrate: {info.bitrate_kbps or '?'} kbps  •  "
            f"Sample rate: {info.sample_rate_hz or '?'} Hz  •  "
            f"{info.channels_label}  •  {info.size_label}"
        )

        self.start_var.set(format_time(0.0))
        self.end_var.set(format_time(info.duration))
        self.play_total_var.set(format_time(info.duration))
        self.play_time_var.set(format_time(0.0))
        self.play_slider.configure(from_=0, to=max(0.1, info.duration))
        self.play_slider.set(0)
        self._update_cut_duration_label()

        # Suggest output path
        src = Path(path)
        self.cut_output_var.set(self._suggest_output_path(path, f"{src.stem}_cut.mp3"))

        # Load preview player
        try:
            self.player.load(path)
            self.btn_play.configure(state="normal", text="▶  Phát")
            self.btn_stop.configure(state="normal")
            self.btn_mark_start.configure(state="normal")
            self.btn_mark_end.configure(state="normal")
        except AudioEngineError:
            self.btn_play.configure(state="disabled")
            self.btn_stop.configure(state="disabled")
            self.btn_mark_start.configure(state="disabled")
            self.btn_mark_end.configure(state="disabled")

        self._set_status(f"Đã tải: {info.filename}")

    def _choose_cut_output(self) -> None:
        initial = self.cut_output_var.get()
        initial_dir = self._get_initial_output_dir(initial)
        initial_file = os.path.basename(initial) if initial else "output_cut.mp3"
        kwargs: dict = {
            "title": "Lưu file MP3 đã cắt",
            "defaultextension": ".mp3",
            "initialfile": initial_file,
            "filetypes": [("Audio MP3", "*.mp3")],
        }
        if initial_dir:
            kwargs["initialdir"] = initial_dir
        path = filedialog.asksaveasfilename(**kwargs)
        if path:
            self.cut_output_var.set(path)

    def _set_slider_dragging(self, dragging: bool) -> None:
        self._slider_dragging = dragging

    def _on_play_slider_move(self, value: float) -> None:
        if self._slider_dragging:
            self.play_time_var.set(format_time(float(value)))

    def _on_play_slider_release(self, _event: object) -> None:
        self._slider_dragging = False
        if not self.cut_info:
            return
        pos_sec = float(self.play_slider.get())
        self.play_time_var.set(format_time(pos_sec))
        try:
            self.player.seek(int(pos_sec * 1000))
        except AudioEngineError:
            pass

    def _toggle_play(self) -> None:
        if not self.player.is_loaded:
            return
        try:
            if self.player.is_playing:
                self.player.pause()
                self.btn_play.configure(text="▶  Tiếp tục")
                self._cancel_poll()
            else:
                pos_ms = int(float(self.play_slider.get()) * 1000)
                if self.player.is_paused:
                    self.player.play()
                else:
                    self.player.play(start_ms=pos_ms)
                self.btn_play.configure(text="⏸  Tạm dừng")
                self._poll_player()
        except AudioEngineError as exc:
            messagebox.showerror("Lỗi phát âm thanh", str(exc))

    def _stop_play(self) -> None:
        self._cancel_poll()
        self.player.stop()
        self.play_slider.set(0)
        self.play_time_var.set(format_time(0.0))
        self.btn_play.configure(text="▶  Phát")

    def _poll_player(self) -> None:
        self._cancel_poll()
        if not self.player.is_loaded or not self.player.is_playing:
            return
        mode = self.player.get_mode()
        pos_sec = self.player.get_position_ms() / 1000.0
        if not self._slider_dragging and self.cut_info:
            clamped = min(pos_sec, self.cut_info.duration)
            self.play_slider.set(clamped)
            self.play_time_var.set(format_time(clamped))
        if mode == "stopped":
            self.player.is_playing = False
            self.player.is_paused = False
            self.btn_play.configure(text="▶  Phát")
            return
        self._poll_job = self.after(120, self._poll_player)

    def _cancel_poll(self) -> None:
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None

    def _mark_current_as_start(self) -> None:
        sec = float(self.play_slider.get())
        self.start_var.set(format_time(sec))
        self._update_cut_duration_label()

    def _mark_current_as_end(self) -> None:
        sec = float(self.play_slider.get())
        self.end_var.set(format_time(sec))
        self._update_cut_duration_label()

    def _sync_range_from_entries(self) -> None:
        self._update_cut_duration_label()

    def _update_cut_duration_label(self) -> None:
        try:
            start = parse_time(self.start_var.get())
            end = parse_time(self.end_var.get())
            if end > start:
                self.cut_duration_var.set(f"Độ dài đoạn cắt: {format_time(end - start)}")
            else:
                self.cut_duration_var.set("Độ dài đoạn cắt: mốc kết thúc phải lớn hơn mốc bắt đầu")
        except ValueError:
            self.cut_duration_var.set("Độ dài đoạn cắt: định dạng thời gian chưa hợp lệ")

    def _start_cut(self) -> None:
        if self.is_busy:
            return
        if not self.cut_info:
            messagebox.showwarning("Thiếu file", "Vui lòng chọn file MP3 cần cắt.")
            return

        output_path = self.cut_output_var.get().strip()
        if not output_path:
            messagebox.showwarning("Thiếu nơi lưu", "Vui lòng chọn đường dẫn lưu file đầu ra.")
            return

        try:
            start_sec = parse_time(self.start_var.get())
            end_sec = parse_time(self.end_var.get())
            fade_in = float(self.fade_in_var.get().strip() or "0")
            fade_out = float(self.fade_out_var.get().strip() or "0")
            if fade_in < 0 or fade_out < 0:
                raise ValueError("Thời gian fade không được âm.")
        except ValueError as exc:
            messagebox.showerror("Thông số không hợp lệ", str(exc))
            return

        if end_sec > self.cut_info.duration + 0.5:
            messagebox.showerror(
                "Mốc thời gian vượt quá độ dài",
                f"Mốc kết thúc ({format_time(end_sec)}) lớn hơn thời lượng file "
                f"({format_time(self.cut_info.duration)}).",
            )
            return
        end_sec = min(end_sec, self.cut_info.duration)

        if end_sec <= start_sec:
            messagebox.showerror("Thông số không hợp lệ", "Mốc kết thúc phải lớn hơn mốc bắt đầu.")
            return

        self._stop_play()
        self._set_busy(True, "Đang cắt file MP3...")

        input_path = self.cut_info.path
        reencode = self.cut_reencode_var.get()
        bitrate = self.cut_bitrate_var.get()

        def worker() -> None:
            try:
                result = cut_mp3(
                    input_path=input_path,
                    output_path=output_path,
                    start_sec=start_sec,
                    end_sec=end_sec,
                    reencode=reencode,
                    bitrate=bitrate,
                    fade_in_sec=fade_in,
                    fade_out_sec=fade_out,
                    progress_cb=lambda msg: self.after(0, lambda m=msg: self._set_status(m)),
                )
                self.after(0, lambda: self._on_cut_done(result))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_task_error("Lỗi khi cắt file", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_cut_done(self, output_path: str) -> None:
        self._set_busy(False, f"Đã cắt thành công: {os.path.basename(output_path)}")
        self._last_cut_output = output_path
        self.btn_cut_open.configure(state="normal")
        messagebox.showinfo(
            "Hoàn tất",
            f"Đã cắt và lưu file thành công!\n\n{output_path}",
        )

    # ----------------------------------------------------------- Merge Actions
    def _add_merge_files(self) -> None:
        kwargs: dict = {
            "title": "Chọn các file MP3 cần ghép",
            "filetypes": [("Audio MP3", "*.mp3"), ("Tất cả file", "*.*")],
        }
        init_dir = self._get_initial_input_dir()
        if init_dir:
            kwargs["initialdir"] = init_dir
        paths = filedialog.askopenfilenames(**kwargs)
        if not paths:
            return
        self._add_merge_file_paths(list(paths))

    def _add_merge_file_paths(self, paths: list[str]) -> None:
        errors: list[str] = []
        added = 0
        for path in paths:
            try:
                info = get_audio_info(path)
                self.merge_items.append(info)
                added += 1
            except AudioEngineError as exc:
                errors.append(str(exc))

        self._refresh_merge_list()
        if not self.merge_output_var.get() and self.merge_items:
            self.merge_output_var.set(
                self._suggest_output_path(self.merge_items[0].path, "merged_output.mp3")
            )

        self._set_status(f"Đã thêm {added} file vào danh sách ghép.")
        if errors:
            messagebox.showwarning("Một số file không đọc được", "\n".join(errors))

    def _refresh_merge_list(self, select_indices: Optional[list[int]] = None) -> None:
        self.merge_listbox.delete(0, tk.END)
        total_sec = 0.0
        for idx, info in enumerate(self.merge_items, start=1):
            total_sec += info.duration
            name = info.filename
            if len(name) > 42:
                name = name[:39] + "..."
            line = (
                f"{idx:02d}. {name:<42s} | "
                f"{format_time(info.duration, include_ms=False):>8s} | "
                f"{str(info.bitrate_kbps or '?'):>3s} kbps | "
                f"{info.size_label:>8s}"
            )
            self.merge_listbox.insert(tk.END, line)

        if select_indices:
            for i in select_indices:
                if 0 <= i < len(self.merge_items):
                    self.merge_listbox.selection_set(i)

        self.merge_summary_var.set(
            f"{len(self.merge_items)} file  •  Tổng: {format_time(total_sec, include_ms=False)}"
        )

    def _move_merge_item(self, direction: int) -> None:
        sel = list(self.merge_listbox.curselection())
        if not sel:
            return
        if direction < 0 and sel[0] == 0:
            return
        if direction > 0 and sel[-1] == len(self.merge_items) - 1:
            return

        new_sel: list[int] = []
        indices = sel if direction < 0 else list(reversed(sel))
        for i in indices:
            j = i + direction
            self.merge_items[i], self.merge_items[j] = self.merge_items[j], self.merge_items[i]
            new_sel.append(j)
        self._refresh_merge_list(select_indices=sorted(new_sel))

    def _remove_selected_merge_files(self) -> None:
        sel = list(self.merge_listbox.curselection())
        if not sel:
            return
        for i in reversed(sel):
            del self.merge_items[i]
        self._refresh_merge_list()
        self._set_status("Đã xóa file khỏi danh sách ghép.")

    def _clear_merge_files(self) -> None:
        if not self.merge_items:
            return
        self.merge_items.clear()
        self._refresh_merge_list()
        self._set_status("Đã xóa toàn bộ danh sách ghép.")

    def _choose_merge_output(self) -> None:
        initial = self.merge_output_var.get()
        initial_dir = self._get_initial_output_dir(initial)
        initial_file = os.path.basename(initial) if initial else "merged_output.mp3"
        kwargs: dict = {
            "title": "Lưu file MP3 đã ghép",
            "defaultextension": ".mp3",
            "initialfile": initial_file,
            "filetypes": [("Audio MP3", "*.mp3")],
        }
        if initial_dir:
            kwargs["initialdir"] = initial_dir
        path = filedialog.asksaveasfilename(**kwargs)
        if path:
            self.merge_output_var.set(path)

    def _start_merge(self) -> None:
        if self.is_busy:
            return
        if len(self.merge_items) < 2:
            messagebox.showwarning("Chưa đủ file", "Vui lòng thêm ít nhất 2 file MP3 để ghép.")
            return

        output_path = self.merge_output_var.get().strip()
        if not output_path:
            messagebox.showwarning("Thiếu nơi lưu", "Vui lòng chọn đường dẫn lưu file đầu ra.")
            return

        try:
            silence_gap = float(self.silence_gap_var.get().strip() or "0")
            if silence_gap < 0:
                raise ValueError("Khoảng nghỉ không được âm.")
        except ValueError as exc:
            messagebox.showerror("Thông số không hợp lệ", str(exc))
            return

        self._set_busy(True, f"Đang ghép {len(self.merge_items)} file MP3...")

        input_paths = [item.path for item in self.merge_items]
        reencode = self.merge_reencode_var.get()
        bitrate = self.merge_bitrate_var.get()
        normalize = self.merge_normalize_var.get()

        def worker() -> None:
            try:
                result = merge_mp3(
                    input_paths=input_paths,
                    output_path=output_path,
                    reencode=reencode,
                    bitrate=bitrate,
                    silence_gap_sec=silence_gap,
                    normalize=normalize,
                    progress_cb=lambda msg: self.after(0, lambda m=msg: self._set_status(m)),
                )
                self.after(0, lambda: self._on_merge_done(result))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_task_error("Lỗi khi ghép file", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_merge_done(self, output_path: str) -> None:
        self._set_busy(False, f"Đã ghép thành công: {os.path.basename(output_path)}")
        self._last_merge_output = output_path
        self.btn_merge_open.configure(state="normal")
        messagebox.showinfo(
            "Hoàn tất",
            f"Đã ghép và lưu file thành công!\n\n{output_path}",
        )

    # ---------------------------------------------------------- Insert Actions
    def _choose_insert_base(self) -> None:
        kwargs: dict = {
            "title": "Chọn file MP3 gốc để tách & chèn",
            "filetypes": [("Audio MP3", "*.mp3"), ("Tất cả file", "*.*")],
        }
        init_dir = self._get_initial_input_dir()
        if init_dir:
            kwargs["initialdir"] = init_dir
        path = filedialog.askopenfilename(**kwargs)
        if not path:
            return
        self._load_insert_base(path)

    def _load_insert_base(self, path: str) -> None:
        try:
            info = get_audio_info(path)
        except AudioEngineError as exc:
            messagebox.showerror("Lỗi đọc file", str(exc))
            return

        self._stop_ins_play()
        self.insert_base_info = info
        self.insert_input_var.set(path)
        self.insert_info_var.set(
            f"Thời lượng: {format_time(info.duration)}  •  "
            f"Bitrate: {info.bitrate_kbps or '?'} kbps  •  "
            f"Sample rate: {info.sample_rate_hz or '?'} Hz  •  "
            f"{info.channels_label}  •  {info.size_label}"
        )

        self.insert_segments = [
            TimelineSegment(
                kind="audio_range",
                path=info.path,
                start_sec=0.0,
                end_sec=info.duration,
                duration=info.duration,
                label=info.filename,
            )
        ]
        self.insert_cursor_idx = 0

        self.ins_play_total_var.set(format_time(info.duration))
        self.ins_play_time_var.set(format_time(0.0))
        self.ins_play_slider.configure(from_=0, to=max(0.1, info.duration))
        self.ins_play_slider.set(0)
        self.split_time_var.set(format_time(info.duration / 2))

        src = Path(path)
        self.insert_output_var.set(self._suggest_output_path(path, f"{src.stem}_inserted.mp3"))

        try:
            self.insert_player.load(path)
            self.btn_ins_play.configure(state="normal", text="▶ Phát")
            self.btn_ins_stop.configure(state="normal")
            self.btn_ins_use_pos.configure(state="normal")
        except AudioEngineError:
            self.btn_ins_play.configure(state="disabled")
            self.btn_ins_stop.configure(state="disabled")
            self.btn_ins_use_pos.configure(state="disabled")

        self.btn_split.configure(state="normal")
        self._refresh_insert_list(select_idx=0)
        self._set_status(f"Đã tải file gốc: {info.filename}")

    def _set_ins_slider_dragging(self, dragging: bool) -> None:
        self._insert_slider_dragging = dragging

    def _on_ins_slider_move(self, value: float) -> None:
        if self._insert_slider_dragging:
            self.ins_play_time_var.set(format_time(float(value)))

    def _on_ins_slider_release(self, _event: object) -> None:
        self._insert_slider_dragging = False
        if not self.insert_base_info:
            return
        pos_sec = float(self.ins_play_slider.get())
        self.ins_play_time_var.set(format_time(pos_sec))
        try:
            self.insert_player.seek(int(pos_sec * 1000))
        except AudioEngineError:
            pass

    def _toggle_ins_play(self) -> None:
        if not self.insert_player.is_loaded:
            return
        try:
            if self.insert_player.is_playing:
                self.insert_player.pause()
                self.btn_ins_play.configure(text="▶ Tiếp")
                self._cancel_ins_poll()
            else:
                pos_ms = int(float(self.ins_play_slider.get()) * 1000)
                if self.insert_player.is_paused:
                    self.insert_player.play()
                else:
                    self.insert_player.play(start_ms=pos_ms)
                self.btn_ins_play.configure(text="⏸ Tạm dừng")
                self._poll_ins_player()
        except AudioEngineError as exc:
            messagebox.showerror("Lỗi phát âm thanh", str(exc))

    def _stop_ins_play(self) -> None:
        self._cancel_ins_poll()
        self.insert_player.stop()
        self.ins_play_slider.set(0)
        self.ins_play_time_var.set(format_time(0.0))
        self.btn_ins_play.configure(text="▶ Phát")

    def _poll_ins_player(self) -> None:
        self._cancel_ins_poll()
        if not self.insert_player.is_loaded or not self.insert_player.is_playing:
            return
        mode = self.insert_player.get_mode()
        pos_sec = self.insert_player.get_position_ms() / 1000.0
        if not self._insert_slider_dragging and self.insert_base_info:
            clamped = min(pos_sec, self.insert_base_info.duration)
            self.ins_play_slider.set(clamped)
            self.ins_play_time_var.set(format_time(clamped))
        if mode == "stopped":
            self.insert_player.is_playing = False
            self.insert_player.is_paused = False
            self.btn_ins_play.configure(text="▶ Phát")
            return
        self._insert_poll_job = self.after(120, self._poll_ins_player)

    def _cancel_ins_poll(self) -> None:
        if self._insert_poll_job is not None:
            try:
                self.after_cancel(self._insert_poll_job)
            except Exception:
                pass
            self._insert_poll_job = None

    def _use_ins_pos_for_split(self) -> None:
        sec = float(self.ins_play_slider.get())
        self.split_time_var.set(format_time(sec))

    def _split_at_timestamp(self) -> None:
        if not self.insert_base_info or not self.insert_segments:
            messagebox.showwarning("Chưa có file", "Vui lòng chọn file MP3 gốc trước.")
            return

        try:
            split_sec = parse_time(self.split_time_var.get())
        except ValueError as exc:
            messagebox.showerror("Mốc tách không hợp lệ", str(exc))
            return

        if split_sec <= 0.05 or split_sec >= self.insert_base_info.duration - 0.05:
            messagebox.showerror(
                "Mốc tách không hợp lệ",
                f"Mốc tách phải nằm trong khoảng 00:00:00.050 đến "
                f"{format_time(self.insert_base_info.duration - 0.05)}.",
            )
            return

        # Find the base audio_range segment that contains split_sec
        base_abs = os.path.abspath(self.insert_base_info.path)
        target_idx: Optional[int] = None
        for idx, seg in enumerate(self.insert_segments):
            if (
                seg.kind == "audio_range"
                and seg.path
                and os.path.abspath(seg.path) == base_abs
                and (seg.start_sec + 0.05) < split_sec < (seg.end_sec - 0.05)
            ):
                target_idx = idx
                break

        if target_idx is None:
            messagebox.showwarning(
                "Không thể tách",
                "Mốc thời gian này đã được tách hoặc đoạn gốc tại vị trí đó đã bị xóa.",
            )
            return

        orig = self.insert_segments[target_idx]
        first = TimelineSegment(
            kind="audio_range",
            path=orig.path,
            start_sec=orig.start_sec,
            end_sec=split_sec,
            duration=split_sec - orig.start_sec,
            label=orig.label,
        )
        second = TimelineSegment(
            kind="audio_range",
            path=orig.path,
            start_sec=split_sec,
            end_sec=orig.end_sec,
            duration=orig.end_sec - split_sec,
            label=orig.label,
        )
        self.insert_segments[target_idx : target_idx + 1] = [first, second]
        self.insert_cursor_idx = target_idx
        self._refresh_insert_list(select_idx=target_idx)
        self.insert_hint_var.set(
            f"✓ Đã tách tại {format_time(split_sec)}! Vị trí chèn hiện tại: ngay sau đoạn #{target_idx + 1:02d}."
        )
        self._set_status(
            f"Đã tách tại {format_time(split_sec)}. Bấm 'Chèn file MP3' hoặc 'Chèn chờ' để chèn vào giữa."
        )

    def _on_insert_select(self, _event: object) -> None:
        sel = self.insert_listbox.curselection()
        if sel:
            self.insert_cursor_idx = sel[0]
            self.insert_hint_var.set(
                f"📍 Vị trí chèn: ngay sau đoạn #{sel[0] + 1:02d} (hoặc ấn 'Tách' để tạo mốc mới)."
            )

    def _insert_position(self) -> int:
        if self.insert_cursor_idx is not None and 0 <= self.insert_cursor_idx < len(self.insert_segments):
            return self.insert_cursor_idx + 1
        return len(self.insert_segments)

    def _insert_mp3_dialog(self) -> None:
        kwargs: dict = {
            "title": "Chọn file MP3 để chèn",
            "filetypes": [("Audio MP3", "*.mp3"), ("Tất cả file", "*.*")],
        }
        init_dir = self._get_initial_input_dir()
        if init_dir:
            kwargs["initialdir"] = init_dir
        paths = filedialog.askopenfilenames(**kwargs)
        if not paths:
            return
        self._insert_mp3_paths(list(paths))

    def _insert_mp3_paths(self, paths: list[str]) -> None:
        new_segs: list[TimelineSegment] = []
        errors: list[str] = []
        for path in paths:
            try:
                info = get_audio_info(path)
                new_segs.append(
                    TimelineSegment(
                        kind="file",
                        path=info.path,
                        start_sec=0.0,
                        end_sec=info.duration,
                        duration=info.duration,
                        label=info.filename,
                    )
                )
            except AudioEngineError as exc:
                errors.append(str(exc))

        if new_segs:
            pos = self._insert_position()
            for offset, seg in enumerate(new_segs):
                self.insert_segments.insert(pos + offset, seg)
            last_idx = pos + len(new_segs) - 1
            self.insert_cursor_idx = last_idx
            self._refresh_insert_list(select_idx=last_idx)
            self._set_status(f"Đã chèn {len(new_segs)} file MP3 vào vị trí #{pos + 1:02d}.")

        if errors:
            messagebox.showwarning("Một số file không đọc được", "\n".join(errors))

    def _insert_silence_segment(self) -> None:
        try:
            dur = float(self.insert_silence_var.get().strip().replace(",", "."))
            if dur <= 0:
                raise ValueError("Thời gian chờ phải lớn hơn 0.")
        except ValueError as exc:
            messagebox.showerror("Thời gian chờ không hợp lệ", str(exc))
            return

        seg = TimelineSegment(
            kind="silence",
            duration=dur,
            label=f"Khoảng chờ ({dur:.2f}s)",
        )
        pos = self._insert_position()
        self.insert_segments.insert(pos, seg)
        self.insert_cursor_idx = pos
        self._refresh_insert_list(select_idx=pos)
        self._set_status(f"Đã chèn khoảng chờ {dur:.2f}s tại vị trí #{pos + 1:02d}.")

    def _move_insert_segment(self, direction: int) -> None:
        sel = self.insert_listbox.curselection()
        if not sel:
            return
        i = sel[0]
        j = i + direction
        if j < 0 or j >= len(self.insert_segments):
            return
        self.insert_segments[i], self.insert_segments[j] = (
            self.insert_segments[j],
            self.insert_segments[i],
        )
        self.insert_cursor_idx = j
        self._refresh_insert_list(select_idx=j)

    def _remove_selected_insert_segment(self) -> None:
        sel = self.insert_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        del self.insert_segments[idx]
        if self.insert_segments:
            new_idx = min(idx, len(self.insert_segments) - 1)
            self.insert_cursor_idx = new_idx
            self._refresh_insert_list(select_idx=new_idx)
        else:
            self.insert_cursor_idx = None
            self._refresh_insert_list()
        self._set_status("Đã xóa đoạn đã chọn khỏi timeline.")

    def _reset_insert_segments(self) -> None:
        if not self.insert_base_info:
            return
        info = self.insert_base_info
        self.insert_segments = [
            TimelineSegment(
                kind="audio_range",
                path=info.path,
                start_sec=0.0,
                end_sec=info.duration,
                duration=info.duration,
                label=info.filename,
            )
        ]
        self.insert_cursor_idx = 0
        self._refresh_insert_list(select_idx=0)
        self.insert_hint_var.set("↺ Đã khôi phục về file MP3 gốc.")
        self._set_status("Đã khôi phục timeline về file gốc.")

    def _refresh_insert_list(self, select_idx: Optional[int] = None) -> None:
        self.insert_listbox.delete(0, tk.END)
        total_sec = 0.0
        for idx, seg in enumerate(self.insert_segments, start=1):
            total_sec += seg.duration
            if seg.kind == "audio_range":
                tag = "[GỐC] "
                name = seg.label
                if len(name) > 28:
                    name = name[:25] + "..."
                detail = f"{format_time(seg.start_sec)} → {format_time(seg.end_sec)}"
            elif seg.kind == "file":
                tag = "[CHÈN]"
                name = seg.label
                if len(name) > 28:
                    name = name[:25] + "..."
                detail = "File MP3 chèn thêm"
            else:
                tag = "[CHỜ] "
                name = "Im lặng / Thời gian chờ"
                detail = f"{seg.duration:.2f} giây"

            line = f"{idx:02d}. {tag} {name:<28s} | {detail:<29s} | {format_time(seg.duration)}"
            self.insert_listbox.insert(tk.END, line)

        if select_idx is not None and 0 <= select_idx < len(self.insert_segments):
            self.insert_listbox.selection_set(select_idx)
            self.insert_listbox.see(select_idx)

        self.insert_summary_var.set(
            f"{len(self.insert_segments)} đoạn  •  Tổng: {format_time(total_sec)}"
        )

    def _choose_insert_output(self) -> None:
        initial = self.insert_output_var.get()
        initial_dir = self._get_initial_output_dir(initial)
        initial_file = os.path.basename(initial) if initial else "output_inserted.mp3"
        kwargs: dict = {
            "title": "Lưu file MP3 sau khi tách & chèn",
            "defaultextension": ".mp3",
            "initialfile": initial_file,
            "filetypes": [("Audio MP3", "*.mp3")],
        }
        if initial_dir:
            kwargs["initialdir"] = initial_dir
        path = filedialog.asksaveasfilename(**kwargs)
        if path:
            self.insert_output_var.set(path)

    def _start_insert_export(self) -> None:
        if self.is_busy:
            return
        if not self.insert_segments:
            messagebox.showwarning("Timeline trống", "Vui lòng chọn file MP3 gốc hoặc thêm đoạn âm thanh.")
            return

        output_path = self.insert_output_var.get().strip()
        if not output_path:
            messagebox.showwarning("Thiếu nơi lưu", "Vui lòng chọn đường dẫn lưu file đầu ra.")
            return

        self._stop_ins_play()
        self._set_busy(True, f"Đang xuất timeline ({len(self.insert_segments)} đoạn)...")

        segments = list(self.insert_segments)
        bitrate = self.insert_bitrate_var.get()
        normalize = self.insert_normalize_var.get()

        def worker() -> None:
            try:
                result = build_timeline_mp3(
                    segments=segments,
                    output_path=output_path,
                    bitrate=bitrate,
                    normalize=normalize,
                    progress_cb=lambda msg: self.after(0, lambda m=msg: self._set_status(m)),
                )
                self.after(0, lambda: self._on_insert_done(result))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_task_error("Lỗi khi xuất file", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_insert_done(self, output_path: str) -> None:
        self._set_busy(False, f"Đã xuất thành công: {os.path.basename(output_path)}")
        self._last_insert_output = output_path
        self.btn_insert_open.configure(state="normal")
        messagebox.showinfo(
            "Hoàn tất",
            f"Đã tách, chèn và lưu file thành công!\n\n{output_path}",
        )

    # ----------------------------------------------------------------- Helpers
    def _set_status(self, message: str) -> None:
        self.status_var.set(message)

    def _set_busy(self, busy: bool, message: str) -> None:
        self.is_busy = busy
        state = "disabled" if busy else "normal"
        self.btn_cut.configure(state=state)
        self.btn_merge.configure(state=state)
        self.btn_insert_export.configure(state=state)
        self._set_status(message)
        if busy:
            self.progress.grid()
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.grid_remove()

    def _on_task_error(self, title: str, message: str) -> None:
        self._set_busy(False, "Đã xảy ra lỗi.")
        messagebox.showerror(title, message)

    def _on_close(self) -> None:
        self._cancel_poll()
        self._cancel_ins_poll()
        self.player.close()
        self.insert_player.close()
        self.destroy()
