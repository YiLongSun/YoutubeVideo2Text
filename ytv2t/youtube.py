"""YouTube 下載的共用邏輯 (本機版與 Colab 版共用)。

環境相關的部分 (FFmpeg / deno 位置, cookies 來源, Google Drive) 分別寫在
download_local.py 與 download_colab.ipynb, 這裡只放與環境無關的部分:

- 依網址找出影片 ID, 已下載過就直接重用 (完全不打 YouTube, 最有效的防封鎖手段)
- 組出 yt-dlp 參數: 下載 mp4, 請求間隔, 重試退避
- 把 yt-dlp 的錯誤翻成看得懂的處理建議
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yt_dlp

log = logging.getLogger(__name__)

# 常見 YouTube 網址格式: watch?v=, youtu.be/, shorts/, live/, embed/
_VIDEO_ID_PATTERN = re.compile(
    r"(?:v=|youtu\.be/|/shorts/|/live/|/embed/)(?P<id>[0-9A-Za-z_-]{11})(?![0-9A-Za-z_-])"
)
_INFO_SUFFIX = ".info.json"
# 本機檔名結尾的 [影片ID], 以及 yt-dlp 合併前的暫存分軌 (例如 .f137)
_LOCAL_ID_PATTERN = re.compile(r"\[(?P<id>[0-9A-Za-z_-]{11})\]$")
_PARTIAL_PATTERN = re.compile(r"\.f\d+$")


@dataclass(frozen=True, slots=True)
class VideoInfo:
    """一支已下載 (或已存在) 的影片。"""

    video_id: str
    title: str
    url: str
    path: Path
    channel: str = ""
    upload_date: str = ""  # YYYYMMDD
    duration: float | None = None
    reused: bool = False  # True 表示本機已有檔案, 沒有重新下載


@dataclass(slots=True)
class DownloadOptions:
    """yt-dlp 下載參數 (與執行環境無關的部分)。"""

    video_dir: Path
    max_height: int = 1080
    # 每次 HTTP 請求之間的間隔秒數 (降低被判定為機器人的機率)
    sleep_requests: float = 1.0
    # 每部影片下載前隨機等待 min~max 秒 (yt-dlp 官方 wiki 建議 5~10 秒)
    sleep_min: float = 5.0
    sleep_max: float = 10.0
    cookie_file: Path | None = None  # Netscape 格式 cookies.txt
    cookies_from_browser: str | None = None  # chrome / edge / firefox ...
    ffmpeg_dir: Path | None = None
    deno_path: Path | None = None
    extra_params: dict[str, Any] = field(default_factory=dict)


class DownloadError(RuntimeError):
    """下載失敗, 訊息內含給使用者的處理建議。"""


def extract_video_id(url: str) -> str | None:
    """從網址取出 11 碼影片 ID, 無法辨識時回傳 None。"""
    match = _VIDEO_ID_PATTERN.search(url)
    return match.group("id") if match else None


def find_existing_video(video_dir: Path, video_id: str) -> Path | None:
    """尋找先前下載過的 mp4 (檔名結尾為 [影片ID].mp4)。"""
    if not video_dir.is_dir():
        return None
    for candidate in video_dir.glob("*.mp4"):
        if candidate.stem.endswith(f"[{video_id}]"):
            return candidate
    return None


def build_ydl_params(options: DownloadOptions) -> dict[str, Any]:
    """組出 yt-dlp 的參數 dict。"""
    height = options.max_height
    params: dict[str, Any] = {
        # 優先選 H.264 + AAC (mp4 相容性最好), 沒有再退而求其次, 最後一律合併成 mp4
        "format": (
            f"bv*[height<={height}][ext=mp4][vcodec^=avc1]+ba[ext=m4a]"
            f"/bv*[height<={height}][ext=mp4]+ba[ext=m4a]"
            f"/b[height<={height}][ext=mp4]"
            f"/bv*[height<={height}]+ba/b"
        ),
        "merge_output_format": "mp4",
        # 檔名保留影片 ID, 之後才能用 ID 判斷是否下載過
        "outtmpl": str(options.video_dir / "%(title).80B [%(id)s].%(ext)s"),
        "windowsfilenames": True,
        "noplaylist": True,
        # 另存 info.json, 重用本機影片時可讀回標題 / 頻道等資訊
        "writeinfojson": True,
        "clean_infojson": True,
        # ── 防封鎖: 放慢速度, 失敗時指數退避重試 ──
        "sleep_interval_requests": options.sleep_requests,
        "sleep_interval": options.sleep_min,
        "max_sleep_interval": max(options.sleep_min, options.sleep_max),
        "retries": 5,
        "fragment_retries": 5,
        "extractor_retries": 3,
        "retry_sleep_functions": {
            "http": lambda n: min(2**n, 60),
            "fragment": lambda n: min(2**n, 60),
            "extractor": lambda n: min(5 * 2**n, 120),
        },
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
    }
    if options.cookie_file:
        params["cookiefile"] = str(options.cookie_file)
    elif options.cookies_from_browser:
        params["cookiesfrombrowser"] = (options.cookies_from_browser,)
    if options.ffmpeg_dir:
        params["ffmpeg_location"] = str(options.ffmpeg_dir)
    if options.deno_path:
        params["js_runtimes"] = {"deno": {"path": str(options.deno_path)}}
    params.update(options.extra_params)
    return params


def download_video(url: str, options: DownloadOptions) -> VideoInfo:
    """下載單一影片為 mp4 並保留在 video_dir; 已存在則直接重用。

    Raises:
        DownloadError: 下載失敗 (訊息含處理建議)
    """
    options.video_dir.mkdir(parents=True, exist_ok=True)

    video_id = extract_video_id(url)
    if video_id and (existing := find_existing_video(options.video_dir, video_id)):
        log.info("   ♻️  本機已有影片, 略過下載: %s", existing.name)
        return _video_info_from_local(existing, video_id, url)

    try:
        with yt_dlp.YoutubeDL(build_ydl_params(options)) as ydl:
            info = ydl.extract_info(url, download=True)
            info = ydl.sanitize_info(info)
            path = Path(info["requested_downloads"][0]["filepath"])
    except yt_dlp.utils.DownloadError as exc:
        raise DownloadError(explain_download_error(str(exc))) from exc

    _remove_partial_files(options.video_dir, info["id"])
    return _video_info_from_dict(info, path, url)


def list_local_videos(video_dir: Path) -> list[VideoInfo]:
    """列出資料夾內所有 mp4 (新到舊), 給 GUI 選擇要轉錄的影片。

    檔名含 [影片ID] 的會讀回 info.json (標題, 頻道…); 其他 mp4 也能轉錄, 只是沒有 YouTube 資訊。
    """
    if not video_dir.is_dir():
        return []
    paths = sorted(video_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    videos = []
    for path in paths:
        if _PARTIAL_PATTERN.search(path.stem):
            continue
        if match := _LOCAL_ID_PATTERN.search(path.stem):
            video_id = match.group("id")
            url = f"https://www.youtube.com/watch?v={video_id}"
            videos.append(_video_info_from_local(path, video_id, url))
        else:
            videos.append(VideoInfo(video_id="", title=path.stem, url="", path=path, reused=True))
    return videos


def explain_download_error(message: str) -> str:
    """把 yt-dlp 錯誤訊息加上中文處理建議。"""
    lowered = message.lower()
    if "not a bot" in lowered or "sign in to confirm" in lowered:
        hint = (
            "YouTube 要求驗證 (判定為機器人)。建議: 1) 暫停一段時間再試; "
            "2) 在 cookies 來源選擇瀏覽器或 cookies.txt (建議用小帳號); "
            "3) 執行「更新 yt-dlp.bat」。"
        )
    elif "try again later" in lowered or "429" in lowered or "too many requests" in lowered:
        hint = "請求過於頻繁被限流。請等待 30 分鐘到數小時再試, 並調高下載間隔秒數。"
    elif "requested format is not available" in lowered or "only images are available" in lowered:
        hint = "抓不到影片格式, 通常是 yt-dlp 過舊或 YouTube 改版, 請執行「更新 yt-dlp.bat」。"
    elif "age" in lowered and ("restricted" in lowered or "confirm your age" in lowered):
        hint = "年齡限制影片, 需要提供已登入帳號的 cookies。"
    elif "private video" in lowered or "members-only" in lowered:
        hint = "私人或會員限定影片, 需要有權限帳號的 cookies。"
    elif "could not copy" in lowered and "cookie" in lowered:
        hint = (
            "讀不到瀏覽器 cookies (Chrome / Edge 執行中會鎖住檔案, 新版還會加密)。"
            "請先關閉瀏覽器, 或改用 Firefox / cookies.txt。"
        )
    else:
        hint = "請確認網址正確, 或執行「更新 yt-dlp.bat」後再試。"
    return f"{message.strip()}\n   💡 {hint}"


# ── 內部工具 ─────────────────────────────────────────────────


def _video_info_from_dict(info: dict[str, Any], path: Path, url: str) -> VideoInfo:
    return VideoInfo(
        video_id=info.get("id", ""),
        title=info.get("title") or path.stem,
        url=info.get("webpage_url") or url,
        path=path,
        channel=info.get("channel") or info.get("uploader") or "",
        upload_date=info.get("upload_date") or "",
        duration=info.get("duration"),
    )


def _video_info_from_local(path: Path, video_id: str, url: str) -> VideoInfo:
    """由本機 mp4 + info.json 還原影片資訊; 沒有 info.json 就用檔名。"""
    info_path = path.with_suffix(_INFO_SUFFIX)
    info: dict[str, Any] = {"id": video_id}
    if info_path.exists():
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.warning("   ⚠️  info.json 讀取失敗, 改用檔名當標題")
    if "title" not in info:
        info["title"] = path.stem.removesuffix(f"[{video_id}]").strip()
    return replace(_video_info_from_dict(info, path, url), reused=True)


def _remove_partial_files(video_dir: Path, video_id: str) -> None:
    """清掉合併前的暫存分軌 (例如 .f137.mp4), 只保留最終 mp4。"""
    for leftover in video_dir.glob(f"*[[]{video_id}[]].f*.*"):
        leftover.unlink(missing_ok=True)
