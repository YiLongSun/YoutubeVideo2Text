"""批次流程, 分成兩個步驟:

1. download_batch:   網址 -> 下載 mp4 (已下載過的直接重用)
2. transcribe_batch: 本機影片 -> Whisper 轉錄 -> 輸出 Markdown

run_batch 則是兩步一次跑完 (命令列與 Colab 使用)。
下載函式由呼叫端注入 (本機版用 download_local, Colab 版用 download_colab.ipynb),
核心流程因此與執行環境無關。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ytv2t.config import TranscribeSettings
from ytv2t.transcriber import WhisperTranscriber
from ytv2t.writers import write_outputs
from ytv2t.youtube import DownloadError, VideoInfo

log = logging.getLogger(__name__)

Downloader = Callable[[str], VideoInfo]
# 進度回呼: (目前第幾個, 總數, 說明文字); 給 GUI 更新進度條用
ProgressCallback = Callable[[int, int, str], None]


@dataclass(slots=True)
class StepReport[R]:
    """單一步驟的結果。"""

    total: int
    succeeded: list[R] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)  # (項目, 原因)
    cancelled: bool = False


DownloadReport = StepReport[VideoInfo]  # succeeded: 下載好的影片
TranscribeReport = StepReport[Path]  # succeeded: 產出的 Markdown


def parse_urls(raw: str) -> list[str]:
    """解析多行網址: 忽略空行與 # 註解, 去除重複並保留順序。"""
    urls = (line.strip() for line in raw.splitlines())
    valid = (u for u in urls if u.startswith("http"))
    return list(dict.fromkeys(valid))


# ── 步驟 1: 下載 ─────────────────────────────────────────────


def download_batch(
    urls: Sequence[str],
    download: Downloader,
    cancel_event: threading.Event | None = None,
    on_progress: ProgressCallback | None = None,
) -> DownloadReport:
    """依序下載每個網址為 mp4; 單一影片失敗不會中斷整批。"""

    def work(url: str) -> VideoInfo:
        video = download(url)
        log.info("   🎞️  《%s》 -> %s", video.title, video.path)
        return video

    report = _run_step(urls, work, lambda url: url, "下載", cancel_event, on_progress)
    log.info("\n📥 下載完成: %d/%d 成功", len(report.succeeded), report.total)
    _log_failures(report)
    return report


# ── 步驟 2: 轉錄 ─────────────────────────────────────────────


def transcribe_batch(
    videos: Sequence[VideoInfo],
    settings: TranscribeSettings,
    transcriber: WhisperTranscriber | None = None,
    cancel_event: threading.Event | None = None,
    on_progress: ProgressCallback | None = None,
) -> TranscribeReport:
    """轉錄本機影片並輸出 Markdown; 單一影片失敗不會中斷整批。"""
    if not videos:
        return TranscribeReport(total=0)
    model = transcriber or WhisperTranscriber(settings.model_size)

    def work(video: VideoInfo) -> Path:
        transcript = model.transcribe(
            video.path, language=settings.language, translate=settings.translate
        )
        written = write_outputs(video, transcript, settings)
        for path in written:
            log.info("   💾 %s", path)
        return written[0]

    report = _run_step(videos, work, lambda v: v.title, "轉錄", cancel_event, on_progress)
    log.info("\n🎉 轉錄完成: %d/%d 成功", len(report.succeeded), report.total)
    _log_failures(report)
    log.info("📁 輸出目錄: %s", settings.output_dir.resolve())
    return report


# ── 兩步一次跑完 ─────────────────────────────────────────────


def run_batch(
    urls: Sequence[str],
    download: Downloader,
    settings: TranscribeSettings,
    transcriber: WhisperTranscriber | None = None,
    cancel_event: threading.Event | None = None,
    on_progress: ProgressCallback | None = None,
) -> TranscribeReport:
    """先全部下載, 再全部轉錄。"""
    downloads = download_batch(urls, download, cancel_event, on_progress)
    if downloads.cancelled:
        return TranscribeReport(total=len(urls), failed=downloads.failed, cancelled=True)
    report = transcribe_batch(downloads.succeeded, settings, transcriber, cancel_event, on_progress)
    report.total = len(urls)
    report.failed = downloads.failed + report.failed
    return report


# ── 內部工具 ─────────────────────────────────────────────────


def _run_step[T, R](
    items: Sequence[T],
    work: Callable[[T], R],
    describe: Callable[[T], str],
    step_name: str,
    cancel_event: threading.Event | None,
    on_progress: ProgressCallback | None,
) -> StepReport[R]:
    """共用迴圈: 取消檢查, 進度回報, 單項失敗只記錄不中斷。"""
    report: StepReport[R] = StepReport(total=len(items))
    for index, item in enumerate(items, 1):
        if cancel_event and cancel_event.is_set():
            report.cancelled = True
            log.info("⏹️  已停止, 剩餘 %d 個未處理", report.total - index + 1)
            break

        label = describe(item)
        log.info("\n%s\n[%s %d/%d] %s", "=" * 60, step_name, index, report.total, label)
        if on_progress:
            on_progress(index, report.total, label)
        try:
            report.succeeded.append(work(item))
        except DownloadError as exc:
            log.error("   ❌ 下載失敗: %s", exc)
            report.failed.append((label, "下載失敗"))
        except Exception as exc:  # 單項失敗只記錄, 繼續下一個
            log.exception("   ❌ %s失敗: %s", step_name, exc)
            report.failed.append((label, str(exc)))
    return report


def _log_failures(report: StepReport) -> None:
    for item, reason in report.failed:
        log.info("   ❌ %s (%s)", item, reason)
