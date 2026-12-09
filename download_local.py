"""本機版 YouTube 下載: 下載 mp4 到 videos/ 並保留, 供主程式呼叫。

主要函式:
    make_downloader(...)  -> 建立 "網址 -> VideoInfo" 的下載函式 (給 ytv2t.pipeline 用)
    download_video(url, ...) -> 直接下載單一影片

與環境相關的處理都在這裡:
    - 找 FFmpeg (專案 bin/ -> 系統 PATH), 並加入 PATH 讓 Whisper 也找得到
    - 找 deno (yt-dlp 解 YouTube JavaScript 挑戰需要), 由 uv 安裝在 .venv 內
    - cookies 來源: 不使用 / 瀏覽器 / cookies.txt
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
from functools import partial
from pathlib import Path

from ytv2t.youtube import DownloadOptions, VideoInfo
from ytv2t.youtube import download_video as _download_with_ytdlp

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent

# GUI 下拉選單用: 顯示名稱 -> yt-dlp 的 cookiesfrombrowser 名稱 (None = 不用 cookies)
COOKIE_BROWSERS: dict[str, str | None] = {
    "不使用 (建議)": None,
    "Firefox": "firefox",
    "Chrome": "chrome",
    "Edge": "edge",
    "Brave": "brave",
}


def find_ffmpeg_dir() -> Path | None:
    """回傳 ffmpeg 所在資料夾 (yt-dlp 的 ffmpeg_location 需要資料夾)。

    搜尋順序: 專案下的 bin/ -> 系統 PATH -> 找不到回傳 None
    """
    binary = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    local_bin = PROJECT_ROOT / "bin"
    if (local_bin / binary).exists():
        return local_bin
    if system_ffmpeg := shutil.which("ffmpeg"):
        return Path(system_ffmpeg).parent
    return None


def find_deno() -> Path | None:
    """找 deno: 優先用 .venv 內 (uv 安裝的), 再找系統 PATH。

    用 pythonw.exe 直接啟動 GUI 時 .venv/Scripts 不在 PATH, 所以要明確指定路徑。
    """
    binary = "deno.exe" if sys.platform == "win32" else "deno"
    venv_deno = Path(sys.executable).parent / binary
    if venv_deno.exists():
        return venv_deno
    if system_deno := shutil.which("deno"):
        return Path(system_deno)
    return None


def prepare_environment() -> Path | None:
    """確認 FFmpeg / deno, 並把 FFmpeg 加進 PATH (Whisper 解碼 mp4 時需要)。"""
    ffmpeg_dir = find_ffmpeg_dir()
    if ffmpeg_dir:
        if str(ffmpeg_dir) not in os.environ.get("PATH", ""):
            os.environ["PATH"] = f"{ffmpeg_dir}{os.pathsep}{os.environ.get('PATH', '')}"
        log.info("🔧 FFmpeg: %s", ffmpeg_dir)
    else:
        log.warning("⚠️  找不到 FFmpeg, 請安裝 (winget install Gyan.FFmpeg) 或放到專案 bin/ 資料夾")

    if deno := find_deno():
        log.info("🔧 deno: %s", deno)
    else:
        log.warning("⚠️  找不到 deno, YouTube 部分影片可能無法下載 (請執行 uv sync)")
    return ffmpeg_dir


def build_options(
    video_dir: Path,
    *,
    max_height: int = 1080,
    sleep_min: float = 5.0,
    sleep_max: float = 10.0,
    cookies_from_browser: str | None = None,
    cookie_file: Path | None = None,
) -> DownloadOptions:
    """建立本機下載參數。cookie_file 優先於 cookies_from_browser。"""
    return DownloadOptions(
        video_dir=video_dir,
        max_height=max_height,
        sleep_min=sleep_min,
        sleep_max=sleep_max,
        cookie_file=cookie_file,
        cookies_from_browser=None if cookie_file else cookies_from_browser,
        ffmpeg_dir=find_ffmpeg_dir(),
        deno_path=find_deno(),
    )


def download_video(url: str, options: DownloadOptions) -> VideoInfo:
    """下載單一影片為 mp4 (已下載過則直接重用, 不會再連 YouTube)。"""
    return _download_with_ytdlp(url, options)


def make_downloader(options: DownloadOptions):
    """回傳只需傳入網址的下載函式, 給 ytv2t.pipeline.run_batch 使用。"""
    return partial(download_video, options=options)


if __name__ == "__main__":
    # 單獨測試下載: uv run download_local.py <網址>
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    prepare_environment()
    for arg in sys.argv[1:]:
        print(download_video(arg, build_options(PROJECT_ROOT / "videos")))
