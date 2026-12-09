"""ytv2t 本機版圖形介面 (tkinter + Sun Valley 主題)。

雙擊專案資料夾的「YTV2T.bat」(或桌面捷徑) 即可開啟。操作分兩步:
    ① 下載影片: 貼上網址, 下載 mp4 到影片資料夾
    ② 轉錄:     從已下載的影片中勾選, 轉成 Markdown
支援淺色 / 深色主題 (右上角切換), 所有設定會自動記住。
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import logging
import os
import queue
import sys
import threading
import tkinter as tk
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk
from typing import ClassVar

import sv_ttk

import download_local
from ytv2t.config import (
    DEFAULT_LANGUAGE,
    DEFAULT_MAX_HEIGHT,
    DEFAULT_MODEL,
    LANGUAGES,
    MAX_HEIGHTS,
    WHISPER_MODELS,
    TranscribeSettings,
    normalize_language,
)
from ytv2t.pipeline import StepReport, download_batch, parse_urls, transcribe_batch
from ytv2t.transcriber import WhisperTranscriber, describe_device
from ytv2t.writers import find_transcripts, format_clock
from ytv2t.youtube import VideoInfo, list_local_videos

PROJECT_ROOT = download_local.PROJECT_ROOT
SETTINGS_FILE = PROJECT_ROOT / "gui_settings.json"
COOKIE_FILE_CHOICE = "cookies.txt 檔案"
COOKIE_CHOICES = [*download_local.COOKIE_BROWSERS, COOKIE_FILE_CHOICE]

UI_FONT = "Microsoft JhengHei UI"  # 微軟正黑體 UI 版, 中英文都清楚
MONO_FONT = "Consolas"

log = logging.getLogger("ytv2t")


# ── 主題色票 (配合 Sun Valley 主題) ──────────────────────────


@dataclass(frozen=True, slots=True)
class Palette:
    window_bg: str  # 與 sv-ttk 視窗底色相同
    text_bg: str  # 多行文字框背景
    text_fg: str
    muted: str  # 次要說明文字
    border: str
    accent: str


PALETTES: dict[str, Palette] = {
    "light": Palette("#fafafa", "#ffffff", "#1c1c1c", "#6b6b6b", "#e0e0e0", "#005fb8"),
    "dark": Palette("#1c1c1c", "#272727", "#f3f3f3", "#a6a6a6", "#3a3a3a", "#60cdff"),
}


# ── 設定保存 ────────────────────────────────────────────────


@dataclass
class GuiState:
    """介面上的所有欄位; 關閉時存成 gui_settings.json, 下次開啟自動帶入。"""

    urls: str = ""
    model: str = DEFAULT_MODEL
    language: str = DEFAULT_LANGUAGE
    max_height: int = DEFAULT_MAX_HEIGHT
    translate: bool = False
    include_timestamps: bool = True
    export_subtitles: bool = False
    output_dir: str = "transcripts"
    video_dir: str = "videos"
    cookie_source: str = COOKIE_CHOICES[0]
    cookie_file: str = ""
    sleep_min: float = 5.0
    sleep_max: float = 10.0
    theme: str = "light"

    @classmethod
    def load(cls) -> GuiState:
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self) -> None:
        SETTINGS_FILE.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8"
        )


# ── 把 log 與 stdout/stderr 導到介面 ─────────────────────────


class QueueLogHandler(logging.Handler):
    def __init__(self, sink: queue.Queue[str]) -> None:
        super().__init__()
        self._sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        self._sink.put(self.format(record))


class QueueStream:
    """取代 stdout/stderr (pythonw 執行時兩者為 None, 套件一寫入就會當掉)。

    進度條 (\\r 覆寫) 只保留最後狀態, 換行時才送出。
    """

    def __init__(self, sink: queue.Queue[str]) -> None:
        self._sink = sink
        self._buffer = ""

    def write(self, text: str) -> int:
        for char in text:
            if char == "\r":
                self._buffer = ""
            elif char == "\n":
                if self._buffer.strip():
                    self._sink.put(self._buffer)
                self._buffer = ""
            else:
                self._buffer += char
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


# ── 主視窗 ──────────────────────────────────────────────────


class App(ttk.Frame):
    GAP: ClassVar[int] = 12  # 卡片間距

    def __init__(self, root: tk.Tk) -> None:
        super().__init__(root, padding=(20, 16, 20, 16))
        self.root = root
        self.gui_state = GuiState.load()
        self.messages: queue.Queue[str] = queue.Queue()
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()  # 背景執行緒 -> 主執行緒
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self._transcriber: WhisperTranscriber | None = None  # 同模型重複使用, 不必重載
        self._videos: dict[str, VideoInfo] = {}  # Treeview 項目 id (影片路徑) -> 影片
        self._muted_labels: list[tk.Label] = []
        self._text_boxes: list[tk.Text] = []

        self._build_vars()
        self._build_layout()
        self._on_cookie_source_changed()
        self.apply_theme(self.gui_state.theme)
        self.refresh_videos()
        self.pack(fill="both", expand=True)
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll_queues)

    # ── 建立元件 ──

    def _build_vars(self) -> None:
        s = self.gui_state
        self.model_var = tk.StringVar(value=s.model)
        self.language_var = tk.StringVar(value=self._language_label(s.language))
        self.height_var = tk.StringVar(value=f"{s.max_height}p")
        self.translate_var = tk.BooleanVar(value=s.translate)
        self.timestamps_var = tk.BooleanVar(value=s.include_timestamps)
        self.subtitles_var = tk.BooleanVar(value=s.export_subtitles)
        self.output_dir_var = tk.StringVar(value=s.output_dir)
        self.video_dir_var = tk.StringVar(value=s.video_dir)
        self.cookie_source_var = tk.StringVar(value=s.cookie_source)
        self.cookie_file_var = tk.StringVar(value=s.cookie_file)
        self.sleep_min_var = tk.DoubleVar(value=s.sleep_min)
        self.sleep_max_var = tk.DoubleVar(value=s.sleep_max)
        self.dark_var = tk.BooleanVar(value=s.theme == "dark")
        self.status_var = tk.StringVar(value="準備就緒")
        self.video_count_var = tk.StringVar(value="")

    def _build_layout(self) -> None:
        self.columnconfigure((0, 1), weight=1, uniform="col")
        half = self.GAP // 2
        self._build_header().grid(row=0, column=0, columnspan=2, sticky="ew")
        self._build_download_card().grid(
            row=1, column=0, sticky="nsew", pady=(self.GAP, 0), padx=(0, half)
        )
        self._build_transcribe_card().grid(
            row=1, column=1, sticky="nsew", pady=(self.GAP, 0), padx=(half, 0)
        )
        self._build_folder_card().grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(self.GAP, 0)
        )
        self._build_status_bar().grid(
            row=3, column=0, columnspan=2, sticky="ew", pady=(self.GAP + 2, 0)
        )
        self._build_log_card().grid(
            row=4, column=0, columnspan=2, sticky="nsew", pady=(self.GAP, 0)
        )
        self.rowconfigure(4, weight=1)  # 視窗縮放時只伸縮執行紀錄

    def _build_header(self) -> ttk.Frame:
        frame = ttk.Frame(self)
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text="YouTube 影片轉文字", font=(UI_FONT, 18, "bold")).grid(
            row=0, column=0, sticky="w"
        )
        self._muted(frame, "① 下載影片 (mp4)  →  ② 選取影片轉成 Markdown 逐字稿", size=10).grid(
            row=1, column=0, sticky="w"
        )

        right = ttk.Frame(frame)
        right.grid(row=0, column=1, rowspan=2, sticky="e")
        ttk.Checkbutton(
            right,
            text="深色模式",
            style="Switch.TCheckbutton",
            variable=self.dark_var,
            command=lambda: self.apply_theme("dark" if self.dark_var.get() else "light"),
        ).pack(anchor="e")
        self._muted(right, f"運算裝置: {describe_device()}").pack(anchor="e", pady=(4, 0))
        return frame

    def _build_download_card(self) -> ttk.Frame:
        card = self._card("① 下載影片", "網址一行一個, # 開頭為註解")
        box_frame, self.urls_text = self._text_box(card, height=7, wrap="none")
        self.urls_text.insert("1.0", self.gui_state.urls)
        box_frame.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(8, 4))
        card.rowconfigure(1, weight=1)

        heights = [f"{h}p" for h in MAX_HEIGHTS]
        self._field(card, 2, "解析度上限", self._combo(card, self.height_var, heights))

        interval = ttk.Frame(card)
        spin = {"from_": 0, "to": 120, "increment": 1, "width": 4}
        ttk.Spinbox(interval, textvariable=self.sleep_min_var, **spin).pack(side="left")
        ttk.Label(interval, text="  ~  ").pack(side="left")
        ttk.Spinbox(interval, textvariable=self.sleep_max_var, **spin).pack(side="left")
        ttk.Label(interval, text="  秒").pack(side="left")
        self._field(card, 3, "影片間隔", interval, stretch=False)

        combo = self._combo(card, self.cookie_source_var, COOKIE_CHOICES)
        combo.bind("<<ComboboxSelected>>", lambda _e: self._on_cookie_source_changed())
        self._field(card, 4, "Cookies", combo)

        cookie_row = ttk.Frame(card)
        cookie_row.columnconfigure(0, weight=1)
        self.cookie_entry = ttk.Entry(cookie_row, textvariable=self.cookie_file_var)
        self.cookie_entry.grid(row=0, column=0, sticky="ew")
        self.cookie_button = ttk.Button(cookie_row, text="選擇…", command=self._pick_cookie)
        self.cookie_button.grid(row=0, column=1, padx=(6, 0))
        self._field(card, 5, "cookies.txt", cookie_row)

        self._muted(
            card, "已下載過的影片不會重新下載。被 YouTube 擋時才用 cookies (建議小帳號)。"
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))

        self.download_button = ttk.Button(
            card, text="下載影片", style="Accent.TButton", command=self._start_download
        )
        self.download_button.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(12, 0), ipady=4)
        return card

    def _build_transcribe_card(self) -> ttk.Frame:
        card = self._card("② 轉錄")

        toolbar = ttk.Frame(card)
        toolbar.grid(row=0, column=1, sticky="e")
        count_label = self._muted(toolbar, "")
        count_label.configure(textvariable=self.video_count_var)
        count_label.pack(side="left", padx=(0, 10))
        ttk.Button(toolbar, text="全選", command=self._select_all).pack(side="left")
        ttk.Button(toolbar, text="重新整理", command=self.refresh_videos).pack(
            side="left", padx=(6, 0)
        )

        tree_frame = ttk.Frame(card)
        tree_frame.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(8, 4))
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        self.video_tree = ttk.Treeview(
            tree_frame,
            columns=("title", "duration", "status"),
            show="headings",
            height=7,
            selectmode="extended",
        )
        self.video_tree.heading("title", text="影片", anchor="w")
        self.video_tree.heading("duration", text="長度", anchor="center")
        self.video_tree.heading("status", text="狀態", anchor="center")
        self.video_tree.column("title", width=260, stretch=True)
        self.video_tree.column("duration", width=70, stretch=False, anchor="center")
        self.video_tree.column("status", width=80, stretch=False, anchor="center")
        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.video_tree.yview)
        self.video_tree.configure(yscrollcommand=scroll.set)
        self.video_tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        self.video_tree.bind("<<TreeviewSelect>>", lambda _e: self._update_selection_label())
        self.video_tree.bind("<Double-1>", self._open_selected_video)
        card.rowconfigure(1, weight=1)

        languages = [self._language_label(code) for code in LANGUAGES]
        self._field(card, 2, "模型", self._combo(card, self.model_var, WHISPER_MODELS))
        self._field(card, 3, "語言", self._combo(card, self.language_var, languages))

        options = ttk.Frame(card)
        options.grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        for text, var in [
            ("附時間軸", self.timestamps_var),
            ("另存字幕", self.subtitles_var),
            ("翻成英文", self.translate_var),
        ]:
            ttk.Checkbutton(options, text=text, variable=var).pack(side="left", padx=(0, 16))

        self._muted(card, "中文建議 medium; turbo 更準, 在 GPU 上也很快。雙擊影片可播放。").grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(6, 0)
        )

        self.transcribe_button = ttk.Button(
            card, text="轉錄選取的影片", style="Accent.TButton", command=self._start_transcribe
        )
        self.transcribe_button.grid(
            row=7, column=0, columnspan=2, sticky="ew", pady=(12, 0), ipady=4
        )
        return card

    def _build_folder_card(self) -> ttk.Frame:
        card = self._card("資料夾")
        folders = [
            ("影片 (mp4)", self.video_dir_var, self.refresh_videos),
            ("Markdown 輸出", self.output_dir_var, self.refresh_videos),
        ]
        for row, (label, var, on_change) in enumerate(folders, 1):
            line = ttk.Frame(card)
            line.columnconfigure(0, weight=1)
            entry = ttk.Entry(line, textvariable=var)
            entry.grid(row=0, column=0, sticky="ew")
            entry.bind("<FocusOut>", lambda _e, cb=on_change: cb())
            ttk.Button(
                line, text="選擇…", command=lambda v=var, cb=on_change: self._pick_dir(v, cb)
            ).grid(row=0, column=1, padx=(6, 0))
            ttk.Button(line, text="開啟", command=lambda v=var: self._open_dir(v)).grid(
                row=0, column=2, padx=(6, 0)
            )
            self._field(card, row, label, line)
        return card

    def _build_status_bar(self) -> ttk.Frame:
        bar = ttk.Frame(self)
        bar.columnconfigure(0, weight=1)
        ttk.Label(bar, textvariable=self.status_var).grid(row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(bar, mode="determinate", maximum=1)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.stop_button = ttk.Button(
            bar, text="停止", width=8, command=self._stop, state="disabled"
        )
        self.stop_button.grid(row=0, column=1, rowspan=2, padx=(16, 0), ipady=2)
        return bar

    def _build_log_card(self) -> ttk.Frame:
        card = self._card("執行紀錄")
        ttk.Button(card, text="清除", command=self._clear_log).grid(row=0, column=1, sticky="e")
        box_frame, self.log_text = self._text_box(card, height=8, wrap="word", mono=True)
        self.log_text.configure(state="disabled")
        box_frame.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
        card.rowconfigure(1, weight=1)
        return card

    # ── 元件工廠 ──

    def _card(self, title: str, subtitle: str = "") -> ttk.Frame:
        card = ttk.Frame(self, style="Card.TFrame", padding=(16, 12, 16, 14))
        card.columnconfigure(1, weight=1)
        head = ttk.Frame(card)
        head.grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(head, text=title, font=(UI_FONT, 11, "bold")).pack(side="left")
        if subtitle:
            self._muted(head, f"   {subtitle}").pack(side="left")
        return card

    @staticmethod
    def _field(
        card: ttk.Frame, row: int, label: str, widget: tk.Widget, *, stretch: bool = True
    ) -> None:
        ttk.Label(card, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=4)
        widget.grid(row=row, column=1, sticky="ew" if stretch else "w", pady=4)

    @staticmethod
    def _combo(parent: tk.Widget, var: tk.StringVar, values: Iterable[str]) -> ttk.Combobox:
        return ttk.Combobox(parent, textvariable=var, values=list(values), state="readonly")

    def _muted(self, parent: tk.Widget, text: str, size: int = 9) -> tk.Label:
        """次要說明文字 (顏色隨主題變化)。"""
        label = tk.Label(parent, text=text, font=(UI_FONT, size), justify="left", anchor="w")
        self._muted_labels.append(label)
        return label

    def _text_box(
        self, parent: tk.Widget, *, height: int, wrap: str, mono: bool = False
    ) -> tuple[ttk.Frame, tk.Text]:
        """多行文字框 + 捲軸, 回傳 (外框, 文字框)。"""
        frame = ttk.Frame(parent)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        box = tk.Text(
            frame,
            height=height,
            width=10,  # 實際寬度由版面決定
            wrap=wrap,
            relief="flat",
            borderwidth=0,
            highlightthickness=1,
            padx=10,
            pady=8,
            font=(MONO_FONT, 10) if mono else (UI_FONT, 10),
        )
        scroll = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
        box.configure(yscrollcommand=scroll.set)
        box.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        self._text_boxes.append(box)
        return frame, box

    # ── 主題 ──

    def apply_theme(self, theme: str) -> None:
        """切換淺色 / 深色: ttk 元件交給 sv-ttk, tk 元件 (文字框, 說明文字) 自己上色。"""
        sv_ttk.set_theme(theme, self.root)
        _use_cjk_font()
        ttk.Style(self.root).configure("Treeview", rowheight=28)
        palette = PALETTES[theme]
        for box in self._text_boxes:
            box.configure(
                background=palette.text_bg,
                foreground=palette.text_fg,
                insertbackground=palette.text_fg,
                selectbackground=palette.accent,
                selectforeground="#ffffff" if theme == "light" else "#000000",
                highlightbackground=palette.border,
                highlightcolor=palette.accent,
            )
        # Card 只是外框圖片, 內部底色與視窗相同, 說明文字一律用視窗底色
        for label in self._muted_labels:
            label.configure(foreground=palette.muted, background=palette.window_bg)
        self.video_tree.tag_configure("done", foreground=palette.muted)
        _set_title_bar_theme(self.root, dark=theme == "dark")
        self.gui_state.theme = theme

    # ── 影片清單 ──

    def refresh_videos(self, select: Iterable[Path] = ()) -> None:
        """重新讀取影片資料夾; select 為要預先選取的影片 (例如剛下載完的)。"""
        self._sync_state()
        output_dir = Path(self.gui_state.output_dir)
        self.video_tree.delete(*self.video_tree.get_children())
        self._videos.clear()
        for video in list_local_videos(Path(self.gui_state.video_dir)):
            iid = str(video.path.resolve())
            done = bool(find_transcripts(video, output_dir))
            duration = format_clock(video.duration) if video.duration else "-"
            self.video_tree.insert(
                "",
                "end",
                iid=iid,
                values=(video.title, duration, "已轉錄" if done else "未轉錄"),
                tags=("done",) if done else (),
            )
            self._videos[iid] = video
        wanted = [str(p.resolve()) for p in select if str(p.resolve()) in self._videos]
        if wanted:
            self.video_tree.selection_set(wanted)
            self.video_tree.see(wanted[0])
        self._update_selection_label()

    def _selected_videos(self) -> list[VideoInfo]:
        return [self._videos[iid] for iid in self.video_tree.selection() if iid in self._videos]

    def _select_all(self) -> None:
        self.video_tree.selection_set(self.video_tree.get_children())

    def _update_selection_label(self) -> None:
        count = len(self.video_tree.selection())
        total = len(self._videos)
        text = f"轉錄選取的影片 ({count})" if count else "轉錄選取的影片"
        self.transcribe_button.configure(text=text)
        self.video_count_var.set(f"共 {total} 部影片, 已選取 {count} 部")

    def _open_selected_video(self, _event: tk.Event) -> None:
        if videos := self._selected_videos():
            os.startfile(videos[0].path.resolve())  # 用預設播放器開啟

    # ── 執行: 下載 / 轉錄 ──

    def _start_download(self) -> None:
        self._sync_state()
        s = self.gui_state
        urls = parse_urls(s.urls)
        if not urls:
            messagebox.showwarning("沒有網址", "請至少輸入一個 YouTube 網址")
            return
        if s.cookie_source == COOKIE_FILE_CHOICE and not Path(s.cookie_file).is_file():
            messagebox.showwarning("找不到 cookies.txt", "請選擇有效的 cookies.txt 檔案")
            return
        self._launch(self._download_job, urls, total=len(urls))

    def _start_transcribe(self) -> None:
        self._sync_state()
        videos = self._selected_videos()
        if not videos:
            messagebox.showinfo("尚未選取影片", "請先在清單中選取要轉錄的影片 (可按住 Ctrl 多選)")
            return
        self._launch(self._transcribe_job, videos, total=len(videos))

    def _launch(self, job: Callable[[list], None], items: list, total: int) -> None:
        self.gui_state.save()
        self.cancel_event.clear()
        self._set_running(True, total=total)
        self.worker = threading.Thread(target=job, args=(items,), daemon=True)
        self.worker.start()

    def _download_job(self, urls: list[str]) -> None:
        """背景執行緒 (不可直接操作 tk 元件, 一律透過 self.events)。"""
        report = None
        try:
            s = self.gui_state
            download_local.prepare_environment()
            use_cookie_file = s.cookie_source == COOKIE_FILE_CHOICE
            options = download_local.build_options(
                Path(s.video_dir),
                max_height=s.max_height,
                sleep_min=s.sleep_min,
                sleep_max=s.sleep_max,
                cookies_from_browser=download_local.COOKIE_BROWSERS.get(s.cookie_source),
                cookie_file=Path(s.cookie_file) if use_cookie_file else None,
            )
            report = download_batch(
                urls,
                download_local.make_downloader(options),
                cancel_event=self.cancel_event,
                on_progress=self._progress_reporter("下載中"),
            )
        except Exception:
            log.exception("❌ 發生未預期的錯誤")
        finally:
            self.events.put(("downloaded", report))

    def _transcribe_job(self, videos: list[VideoInfo]) -> None:
        """背景執行緒 (不可直接操作 tk 元件, 一律透過 self.events)。"""
        report = None
        try:
            s = self.gui_state
            settings = TranscribeSettings(
                model_size=s.model,
                language=normalize_language(s.language),
                translate=s.translate,
                output_dir=Path(s.output_dir),
                include_timestamps=s.include_timestamps,
                export_subtitles=s.export_subtitles,
            )
            download_local.prepare_environment()  # Whisper 解碼 mp4 需要 FFmpeg
            if self._transcriber is None or self._transcriber.model_size != s.model:
                self.events.put(("status", f"載入 {s.model} 模型中…"))
                self._transcriber = WhisperTranscriber(s.model)
            report = transcribe_batch(
                videos,
                settings,
                transcriber=self._transcriber,
                cancel_event=self.cancel_event,
                on_progress=self._progress_reporter("轉錄中"),
            )
        except Exception:
            log.exception("❌ 發生未預期的錯誤")
        finally:
            self.events.put(("transcribed", report))

    def _progress_reporter(self, verb: str) -> Callable[[int, int, str], None]:
        def report(index: int, total: int, label: str) -> None:
            self.events.put(("progress", (verb, index, total, label)))

        return report

    def _handle_event(self, kind: str, payload: object) -> None:
        match kind, payload:
            case "status", str(text):
                self.status_var.set(text)
            case "progress", (str(verb), int(index), int(total), str(label)):
                self.progress.configure(maximum=total, value=index - 1)
                self.status_var.set(f"{verb}  {index} / {total}   {_shorten(label, 50)}")
            case "downloaded", report:
                self._finish(report, "下載")
                if isinstance(report, StepReport):
                    self.refresh_videos(select=[v.path for v in report.succeeded])
            case "transcribed", report:
                self._finish(report, "轉錄")
                self.refresh_videos(select=[])
                if isinstance(report, StepReport) and report.succeeded:
                    self._open_path(Path(self.gui_state.output_dir))

    def _finish(self, report: object, step: str) -> None:
        self._set_running(False)
        if not isinstance(report, StepReport):
            self.status_var.set("發生錯誤, 請查看執行紀錄")
            return
        self.progress.configure(maximum=max(report.total, 1), value=report.total)
        suffix = " (已停止)" if report.cancelled else ""
        failed = f", 失敗 {len(report.failed)}" if report.failed else ""
        self.status_var.set(f"{step}完成  {len(report.succeeded)} / {report.total}{failed}{suffix}")

    def _stop(self) -> None:
        self.cancel_event.set()
        self.stop_button.configure(state="disabled")
        self.status_var.set("將在目前這部影片完成後停止…")

    def _on_close(self) -> None:
        if self._is_busy() and not messagebox.askyesno("仍在執行", "工作尚未完成, 確定要關閉嗎?"):
            return
        self._sync_state()
        self.gui_state.save()
        self.root.destroy()

    def _on_cookie_source_changed(self) -> None:
        state = "normal" if self.cookie_source_var.get() == COOKIE_FILE_CHOICE else "disabled"
        self.cookie_entry.configure(state=state)
        self.cookie_button.configure(state=state)

    # ── 小工具 ──

    def _is_busy(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def _sync_state(self) -> None:
        """把介面欄位寫回 self.gui_state。"""
        s = self.gui_state
        s.urls = self.urls_text.get("1.0", "end").strip()
        s.model = self.model_var.get()
        s.language = self._language_code(self.language_var.get())
        s.max_height = int(self.height_var.get().removesuffix("p"))
        s.translate = self.translate_var.get()
        s.include_timestamps = self.timestamps_var.get()
        s.export_subtitles = self.subtitles_var.get()
        s.output_dir = self.output_dir_var.get().strip() or "transcripts"
        s.video_dir = self.video_dir_var.get().strip() or "videos"
        s.cookie_source = self.cookie_source_var.get()
        s.cookie_file = self.cookie_file_var.get().strip()
        s.sleep_min = max(0.0, _to_float(self.sleep_min_var))
        s.sleep_max = max(s.sleep_min, _to_float(self.sleep_max_var))

    def _set_running(self, running: bool, total: int = 0) -> None:
        state = "disabled" if running else "normal"
        self.download_button.configure(state=state)
        self.transcribe_button.configure(state=state)
        self.stop_button.configure(state="normal" if running else "disabled")
        if running:
            self.progress.configure(maximum=max(total, 1), value=0)
            self.status_var.set("準備中…")

    def _poll_queues(self) -> None:
        lines = []
        while not self.messages.empty():
            lines.append(self.messages.get_nowait())
        if lines:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", "\n".join(lines) + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        while not self.events.empty():
            self._handle_event(*self.events.get_nowait())
        self.after(100, self._poll_queues)

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _pick_dir(self, var: tk.StringVar, on_change: Callable[[], None]) -> None:
        if chosen := filedialog.askdirectory(initialdir=var.get() or str(PROJECT_ROOT)):
            var.set(chosen)
            on_change()

    def _pick_cookie(self) -> None:
        chosen = filedialog.askopenfilename(
            filetypes=[("cookies.txt", "*.txt"), ("所有檔案", "*.*")]
        )
        if chosen:
            self.cookie_file_var.set(chosen)

    def _open_dir(self, var: tk.StringVar) -> None:
        self._open_path(Path(var.get()))

    @staticmethod
    def _open_path(path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(path.resolve())  # 只在 Windows 使用

    @staticmethod
    def _language_label(code: str) -> str:
        return f"{code} - {LANGUAGES.get(code, code)}"

    @staticmethod
    def _language_code(label: str) -> str:
        return label.split(" - ", 1)[0]


# ── 模組層級工具 ─────────────────────────────────────────────


def _to_float(var: tk.DoubleVar) -> float:
    try:
        return float(var.get())
    except (tk.TclError, ValueError):
        return 0.0


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _use_cjk_font() -> None:
    """sv-ttk 預設 Segoe UI, 中文會退回其他字型; 改用微軟正黑體讓中英文一致。"""
    for name in font.names():
        if name.startswith("SunValley") or name in {"TkDefaultFont", "TkTextFont", "TkMenuFont"}:
            font.nametofont(name).configure(family=UI_FONT)


def _set_title_bar_theme(root: tk.Tk, *, dark: bool) -> None:
    """Windows 10 / 11 標題列跟著深色模式。"""
    with contextlib.suppress(AttributeError, OSError):
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1 if dark else 0)
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (新 / 舊版 Windows)
            result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
            if result == 0:
                break
        # 微調視窗大小強迫標題列重繪 (不會閃爍)
        width, height = root.winfo_width(), root.winfo_height()
        if width > 1:
            root.geometry(f"{width + 1}x{height}")
            root.geometry(f"{width}x{height}")


def _enable_high_dpi() -> None:
    """高解析度螢幕文字不模糊。"""
    with contextlib.suppress(AttributeError, OSError):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)


def setup_logging(sink: queue.Queue[str]) -> None:
    handler = QueueLogHandler(sink)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # pythonw 沒有主控台, 第三方套件的輸出 (例如模型下載進度) 也導到介面
    stream = QueueStream(sink)
    sys.stdout = stream
    sys.stderr = stream


def main() -> None:
    os.chdir(PROJECT_ROOT)  # 相對路徑一律以專案資料夾為準
    _enable_high_dpi()
    root = tk.Tk()
    root.title("ytv2t - YouTube 影片轉文字")
    root.minsize(1000, 820)
    height = min(940, root.winfo_screenheight() - 80)
    root.geometry(f"1120x{height}")
    app = App(root)
    setup_logging(app.messages)
    log.info("👋 先在左邊貼網址按「下載影片」, 再從右邊清單選取影片按「轉錄」。")
    root.mainloop()


if __name__ == "__main__":
    main()
