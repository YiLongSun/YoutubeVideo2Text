"""ytv2t 本機版主程式 (命令列)。

一般使用請雙擊「YTV2T.bat」開啟圖形介面; 這支適合批次 / 自動化:

    uv run ytv2t_local.py https://www.youtube.com/watch?v=XXXX https://youtu.be/YYYY
    uv run ytv2t_local.py --urls-file urls.txt --model turbo --language auto
    uv run ytv2t_local.py --download-only https://youtu.be/YYYY   # 只下載 mp4
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

import download_local
from ytv2t.config import (
    DEFAULT_LANGUAGE,
    DEFAULT_MAX_HEIGHT,
    DEFAULT_MODEL,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_VIDEO_DIR,
    LANGUAGES,
    MAX_HEIGHTS,
    WHISPER_MODELS,
    TranscribeSettings,
    normalize_language,
)
from ytv2t.pipeline import (
    DownloadReport,
    TranscribeReport,
    download_batch,
    parse_urls,
    run_batch,
)

log = logging.getLogger("ytv2t")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="YouTube 影片批次轉文字 (輸出 Markdown)")
    parser.add_argument("urls", nargs="*", help="YouTube 網址 (可多個)")
    parser.add_argument("--urls-file", type=Path, help="網址清單檔, 一行一個, # 開頭為註解")
    parser.add_argument("--model", default=DEFAULT_MODEL, choices=WHISPER_MODELS)
    parser.add_argument("--language", default=DEFAULT_LANGUAGE, choices=list(LANGUAGES))
    parser.add_argument("--download-only", action="store_true", help="只下載 mp4, 不轉錄")
    parser.add_argument("--translate", action="store_true", help="翻譯成英文")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--video-dir", type=Path, default=DEFAULT_VIDEO_DIR)
    parser.add_argument("--max-height", type=int, default=DEFAULT_MAX_HEIGHT, choices=MAX_HEIGHTS)
    parser.add_argument("--no-timestamps", action="store_true", help="Markdown 不附時間軸")
    parser.add_argument("--subtitles", action="store_true", help="另外輸出 .srt / .vtt")
    parser.add_argument("--sleep-min", type=float, default=5.0, help="每部影片下載前最少等待秒數")
    parser.add_argument("--sleep-max", type=float, default=10.0, help="每部影片下載前最多等待秒數")
    cookies = parser.add_mutually_exclusive_group()
    cookies.add_argument("--cookies-from-browser", help="firefox / chrome / edge / brave")
    cookies.add_argument("--cookie-file", type=Path, help="Netscape 格式 cookies.txt")
    return parser


def collect_urls(args: argparse.Namespace) -> list[str]:
    raw = "\n".join(args.urls)
    if args.urls_file:
        raw += "\n" + args.urls_file.read_text(encoding="utf-8")
    return parse_urls(raw)


def main(argv: list[str] | None = None) -> DownloadReport | TranscribeReport | None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    os.chdir(download_local.PROJECT_ROOT)  # 相對路徑一律以專案資料夾為準

    args = build_parser().parse_args(argv)
    urls = collect_urls(args)
    if not urls:
        log.error("❌ 沒有有效的網址")
        return None

    settings = TranscribeSettings(
        model_size=args.model,
        language=normalize_language(args.language),
        translate=args.translate,
        output_dir=args.output_dir,
        include_timestamps=not args.no_timestamps,
        export_subtitles=args.subtitles,
    )
    download_local.prepare_environment()
    options = download_local.build_options(
        args.video_dir,
        max_height=args.max_height,
        sleep_min=args.sleep_min,
        sleep_max=args.sleep_max,
        cookies_from_browser=args.cookies_from_browser,
        cookie_file=args.cookie_file,
    )

    downloader = download_local.make_downloader(options)
    if args.download_only:
        log.info("📥 ytv2t | 只下載 | 共 %d 個網址", len(urls))
        return download_batch(urls, downloader)

    log.info("🎬 ytv2t | model=%s language=%s | 共 %d 個網址", args.model, args.language, len(urls))
    return run_batch(urls, downloader, settings)


if __name__ == "__main__":
    main()
