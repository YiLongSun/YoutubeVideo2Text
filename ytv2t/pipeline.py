"""批次流程: 下載 -> 轉錄 -> 輸出 Markdown。

下載函式由呼叫端注入 (本機版用 download_local.download_video,
Colab 版用 download_colab.ipynb 裡的 download_video), 核心流程因此與環境無關。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ytv2t.config import TranscribeSettings
from ytv2t.transcriber import WhisperTranscriber
from ytv2t.writers import write_outputs
from ytv2t.youtube import DownloadError, VideoInfo

log = logging.getLogger(__name__)

Downloader = Callable[[str], VideoInfo]
# 進度回呼: (目前第幾部, 總數, 網址); 給 GUI 更新進度條用
ProgressCallback = Callable[[int, int, str], None]


@dataclass(slots=True)
class BatchReport:
    total: int
    succeeded: list[Path] = field(default_factory=list)  # 產出的 Markdown
    failed: list[tuple[str, str]] = field(default_factory=list)  # (網址, 原因)
    cancelled: bool = False


def parse_urls(raw: str) -> list[str]:
    """解析多行網址: 忽略空行與 # 註解, 去除重複並保留順序。"""
    urls = (line.strip() for line in raw.splitlines())
    valid = (u for u in urls if u.startswith("http"))
    return list(dict.fromkeys(valid))


def run_batch(
    urls: list[str],
    download: Downloader,
    settings: TranscribeSettings,
    transcriber: WhisperTranscriber | None = None,
    cancel_event: threading.Event | None = None,
    on_progress: ProgressCallback | None = None,
) -> BatchReport:
    """依序處理每個網址; 單一影片失敗不會中斷整批。"""
    report = BatchReport(total=len(urls))
    transcriber = transcriber or WhisperTranscriber(settings.model_size)

    for index, url in enumerate(urls, 1):
        if cancel_event and cancel_event.is_set():
            report.cancelled = True
            log.info("⏹️  已取消, 剩餘 %d 部未處理", report.total - index + 1)
            break

        log.info("\n%s\n[%d/%d] %s", "=" * 60, index, report.total, url)
        if on_progress:
            on_progress(index, report.total, url)
        try:
            markdown = _process_one(url, download, transcriber, settings)
        except DownloadError as exc:
            log.error("   ❌ 下載失敗: %s", exc)
            report.failed.append((url, "下載失敗"))
        except Exception as exc:  # 單支失敗只記錄, 繼續下一支
            log.exception("   ❌ 處理失敗: %s", exc)
            report.failed.append((url, str(exc)))
        else:
            report.succeeded.append(markdown)

    _log_summary(report, settings.output_dir)
    return report


def _process_one(
    url: str, download: Downloader, transcriber: WhisperTranscriber, settings: TranscribeSettings
) -> Path:
    log.info("📥 下載影片…")
    video = download(url)
    log.info("   🎞️  《%s》 -> %s", video.title, video.path)

    transcript = transcriber.transcribe(
        video.path, language=settings.language, translate=settings.translate
    )
    written = write_outputs(video, transcript, settings)
    for path in written:
        log.info("   💾 %s", path)
    return written[0]


def _log_summary(report: BatchReport, output_dir: Path) -> None:
    log.info("\n%s", "=" * 60)
    log.info("🎉 批次完成: %d/%d 成功", len(report.succeeded), report.total)
    for url, reason in report.failed:
        log.info("   ❌ %s (%s)", url, reason)
    log.info("📁 輸出目錄: %s", output_dir.resolve())
