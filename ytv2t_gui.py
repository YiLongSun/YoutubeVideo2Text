"""ytv2t 本機版圖形介面 (tkinter)。

雙擊專案資料夾的「YTV2T.bat」(或桌面捷徑) 即可開啟。
"""

from __future__ import annotations

import json
import logging
import os
import queue
import sys
import threading
import tkinter as tk
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import ClassVar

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
from ytv2t.pipeline import BatchReport, parse_urls, run_batch
from ytv2t.transcriber import WhisperTranscriber

PROJECT_ROOT = download_local.PROJECT_ROOT
SETTINGS_FILE = PROJECT_ROOT / "gui_settings.json"
COOKIE_FILE_CHOICE = "cookies.txt 檔案"
COOKIE_CHOICES = [*download_local.COOKIE_BROWSERS, COOKIE_FILE_CHOICE]

log = logging.getLogger("ytv2t")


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
    PAD: ClassVar[dict[str, int]] = {"padx": 6, "pady": 4}

    def __init__(self, root: tk.Tk) -> None:
        super().__init__(root, padding=10)
        self.root = root
        self.gui_state = GuiState.load()
        self.messages: queue.Queue[str] = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.finished: queue.Queue[BatchReport | None] = queue.Queue()  # 背景執行緒 -> 主執行緒
        self._transcriber: WhisperTranscriber | None = None  # 同模型重複使用, 不必重載

        self._build_vars()
        self._build_layout()
        self._on_cookie_source_changed()
        self.pack(fill="both", expand=True)
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._drain_messages)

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

    def _build_layout(self) -> None:
        self.columnconfigure(0, weight=1)

        ttk.Label(self, text="YouTube 網址 (一行一個, # 開頭為註解)").grid(
            row=0, column=0, sticky="w"
        )
        self.urls_text = scrolledtext.ScrolledText(
            self, height=6, wrap="none", font=("Consolas", 10)
        )
        self.urls_text.insert("1.0", self.gui_state.urls)
        self.urls_text.grid(row=1, column=0, sticky="nsew", pady=(2, 8))

        self._build_transcribe_frame().grid(row=2, column=0, sticky="ew", pady=4)
        self._build_folder_frame().grid(row=3, column=0, sticky="ew", pady=4)
        self._build_antiblock_frame().grid(row=4, column=0, sticky="ew", pady=4)
        self._build_buttons().grid(row=5, column=0, sticky="ew", pady=8)

        self.progress = ttk.Progressbar(self, mode="indeterminate")
        self.progress.grid(row=6, column=0, sticky="ew")
        self.log_text = scrolledtext.ScrolledText(
            self, height=14, state="disabled", font=("Consolas", 9)
        )
        self.log_text.grid(row=7, column=0, sticky="nsew", pady=(6, 0))
        self.rowconfigure(7, weight=1)

    def _build_transcribe_frame(self) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(self, text="轉錄設定", padding=6)
        ttk.Label(frame, text="模型").grid(row=0, column=0, **self.PAD)
        ttk.Combobox(
            frame, textvariable=self.model_var, values=WHISPER_MODELS, state="readonly", width=10
        ).grid(row=0, column=1, **self.PAD)
        ttk.Label(frame, text="語言").grid(row=0, column=2, **self.PAD)
        ttk.Combobox(
            frame,
            textvariable=self.language_var,
            values=[self._language_label(code) for code in LANGUAGES],
            state="readonly",
            width=14,
        ).grid(row=0, column=3, **self.PAD)
        ttk.Label(frame, text="影片解析度上限").grid(row=0, column=4, **self.PAD)
        ttk.Combobox(
            frame,
            textvariable=self.height_var,
            values=[f"{h}p" for h in MAX_HEIGHTS],
            state="readonly",
            width=8,
        ).grid(row=0, column=5, **self.PAD)

        ttk.Checkbutton(frame, text="Markdown 附時間軸", variable=self.timestamps_var).grid(
            row=1, column=0, columnspan=2, sticky="w", **self.PAD
        )
        ttk.Checkbutton(frame, text="另存 SRT / VTT 字幕", variable=self.subtitles_var).grid(
            row=1, column=2, columnspan=2, sticky="w", **self.PAD
        )
        ttk.Checkbutton(frame, text="翻譯成英文", variable=self.translate_var).grid(
            row=1, column=4, columnspan=2, sticky="w", **self.PAD
        )
        ttk.Label(
            frame,
            text=(
                "提示: medium 為中文準度 / 速度平衡; turbo 更準但 CPU 上較慢;"
                " tiny / base 適合快速試跑"
            ),
            foreground="gray",
        ).grid(row=2, column=0, columnspan=6, sticky="w", **self.PAD)
        return frame

    def _build_folder_frame(self) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(self, text="資料夾", padding=6)
        frame.columnconfigure(1, weight=1)
        for row, (label, var) in enumerate(
            [("Markdown 輸出", self.output_dir_var), ("影片 (mp4) 保存", self.video_dir_var)]
        ):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", **self.PAD)
            ttk.Entry(frame, textvariable=var).grid(row=row, column=1, sticky="ew", **self.PAD)
            ttk.Button(frame, text="選擇…", command=lambda v=var: self._pick_dir(v)).grid(
                row=row, column=2, **self.PAD
            )
            ttk.Button(frame, text="開啟", command=lambda v=var: self._open_dir(v)).grid(
                row=row, column=3, **self.PAD
            )
        return frame

    def _build_antiblock_frame(self) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(self, text="防止被 YouTube 封鎖", padding=6)
        frame.columnconfigure(3, weight=1)
        ttk.Label(frame, text="每部影片間隔 (秒)").grid(row=0, column=0, sticky="w", **self.PAD)
        spin_opts = {"from_": 0, "to": 120, "increment": 1, "width": 5}
        ttk.Spinbox(frame, textvariable=self.sleep_min_var, **spin_opts).grid(row=0, column=1)
        ttk.Label(frame, text="~").grid(row=0, column=2, sticky="w")
        ttk.Spinbox(frame, textvariable=self.sleep_max_var, **spin_opts).grid(
            row=0, column=3, sticky="w"
        )

        ttk.Label(frame, text="Cookies 來源").grid(row=1, column=0, sticky="w", **self.PAD)
        combo = ttk.Combobox(
            frame,
            textvariable=self.cookie_source_var,
            values=COOKIE_CHOICES,
            state="readonly",
            width=16,
        )
        combo.grid(row=1, column=1, columnspan=3, sticky="w", **self.PAD)
        combo.bind("<<ComboboxSelected>>", lambda _e: self._on_cookie_source_changed())

        self.cookie_entry = ttk.Entry(frame, textvariable=self.cookie_file_var)
        self.cookie_entry.grid(row=2, column=0, columnspan=4, sticky="ew", **self.PAD)
        self.cookie_button = ttk.Button(frame, text="選擇 cookies.txt…", command=self._pick_cookie)
        self.cookie_button.grid(row=2, column=4, **self.PAD)

        ttk.Label(
            frame,
            text=(
                "已下載過的影片會直接重用, 不再連 YouTube。被擋時才用 cookies, 且建議用小帳號;\n"
                "Chrome / Edge 新版會加密 cookies, 讀取常失敗, 建議用 Firefox 或 cookies.txt。"
            ),
            foreground="gray",
        ).grid(row=3, column=0, columnspan=5, sticky="w", **self.PAD)
        return frame

    def _build_buttons(self) -> ttk.Frame:
        frame = ttk.Frame(self)
        self.start_button = ttk.Button(frame, text="▶ 開始", command=self._start)
        self.start_button.pack(side="left", padx=4)
        self.stop_button = ttk.Button(
            frame, text="⏹ 停止 (本部完成後)", command=self._stop, state="disabled"
        )
        self.stop_button.pack(side="left", padx=4)
        ttk.Button(frame, text="清除紀錄", command=self._clear_log).pack(side="right", padx=4)
        return frame

    # ── 事件 ──

    def _start(self) -> None:
        self._sync_state()
        urls = parse_urls(self.gui_state.urls)
        if not urls:
            messagebox.showwarning("沒有網址", "請至少輸入一個 YouTube 網址")
            return
        if (
            self.gui_state.cookie_source == COOKIE_FILE_CHOICE
            and not Path(self.gui_state.cookie_file).is_file()
        ):
            messagebox.showwarning("找不到 cookies.txt", "請選擇有效的 cookies.txt 檔案")
            return

        self.gui_state.save()
        self.cancel_event.clear()
        self._set_running(True)
        self.worker = threading.Thread(target=self._run, args=(urls,), daemon=True)
        self.worker.start()

    def _run(self, urls: list[str]) -> None:
        """背景執行緒: 跑完整個批次 (不可直接操作 tk 元件)。"""
        report: BatchReport | None = None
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
            download_local.prepare_environment()
            browser = download_local.COOKIE_BROWSERS.get(s.cookie_source)
            options = download_local.build_options(
                Path(s.video_dir),
                max_height=s.max_height,
                sleep_min=s.sleep_min,
                sleep_max=s.sleep_max,
                cookies_from_browser=browser,
                cookie_file=Path(s.cookie_file) if s.cookie_source == COOKIE_FILE_CHOICE else None,
            )
            if self._transcriber is None or self._transcriber.model_size != s.model:
                self._transcriber = WhisperTranscriber(s.model)
            report = run_batch(
                urls,
                download_local.make_downloader(options),
                settings,
                transcriber=self._transcriber,
                cancel_event=self.cancel_event,
            )
        except Exception:
            log.exception("❌ 發生未預期的錯誤")
        finally:
            self.finished.put(report)

    def _on_finished(self, report: BatchReport | None) -> None:
        self._set_running(False)
        if report and report.succeeded:
            self._open_path(Path(self.gui_state.output_dir))

    def _stop(self) -> None:
        self.cancel_event.set()
        self.stop_button.configure(state="disabled")
        log.info("⏹️  將在目前這部影片處理完後停止…")

    def _on_close(self) -> None:
        busy = self.worker is not None and self.worker.is_alive()
        if busy and not messagebox.askyesno("仍在執行", "轉錄尚未完成, 確定要關閉嗎?"):
            return
        self._sync_state()
        self.gui_state.save()
        self.root.destroy()

    def _on_cookie_source_changed(self) -> None:
        enabled = self.cookie_source_var.get() == COOKIE_FILE_CHOICE
        state = "normal" if enabled else "disabled"
        self.cookie_entry.configure(state=state)
        self.cookie_button.configure(state=state)

    # ── 小工具 ──

    def _sync_state(self) -> None:
        """把介面欄位寫回 self.state。"""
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
        s.sleep_min = max(0.0, float(self.sleep_min_var.get() or 0))
        s.sleep_max = max(s.sleep_min, float(self.sleep_max_var.get() or 0))

    def _set_running(self, running: bool) -> None:
        self.start_button.configure(state="disabled" if running else "normal")
        self.stop_button.configure(state="normal" if running else "disabled")
        if running:
            self.progress.start(12)
        else:
            self.progress.stop()

    def _drain_messages(self) -> None:
        lines = []
        while not self.messages.empty():
            lines.append(self.messages.get_nowait())
        if lines:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", "\n".join(lines) + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        while not self.finished.empty():
            self._on_finished(self.finished.get_nowait())
        self.after(100, self._drain_messages)

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _pick_dir(self, var: tk.StringVar) -> None:
        if chosen := filedialog.askdirectory(initialdir=var.get() or str(PROJECT_ROOT)):
            var.set(chosen)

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
    root = tk.Tk()
    root.title("ytv2t - YouTube 影片轉文字")
    root.geometry("860x820")
    root.minsize(760, 640)
    app = App(root)
    setup_logging(app.messages)
    log.info("👋 輸入網址後按「開始」。第一次使用某個模型時會先下載模型檔。")
    root.mainloop()


if __name__ == "__main__":
    main()
