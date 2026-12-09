"""設定值與常數。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Whisper 模型: 越大越準, 也越慢。turbo = large-v3-turbo (準度接近 large, 速度快很多)
WHISPER_MODELS: tuple[str, ...] = ("tiny", "base", "small", "medium", "large", "turbo")
DEFAULT_MODEL = "medium"

# 語言代碼 -> 顯示名稱; "auto" 代表交給 Whisper 自動偵測
LANGUAGES: dict[str, str] = {
    "zh": "中文",
    "en": "英文",
    "ja": "日文",
    "ko": "韓文",
    "auto": "自動偵測",
}
DEFAULT_LANGUAGE = "zh"

# 影片最高解析度 (只影響保存的 mp4 大小, 不影響轉錄品質)
MAX_HEIGHTS: tuple[int, ...] = (360, 480, 720, 1080, 1440, 2160)
DEFAULT_MAX_HEIGHT = 1080

DEFAULT_OUTPUT_DIR = Path("transcripts")
DEFAULT_VIDEO_DIR = Path("videos")


@dataclass(frozen=True, slots=True)
class TranscribeSettings:
    """轉錄與輸出相關設定。"""

    model_size: str = DEFAULT_MODEL
    language: str | None = DEFAULT_LANGUAGE  # None = 自動偵測
    translate: bool = False  # True: 翻譯成英文
    output_dir: Path = DEFAULT_OUTPUT_DIR
    include_timestamps: bool = True  # Markdown 是否附上可點擊的時間軸
    export_subtitles: bool = False  # 是否另外輸出 .srt / .vtt 字幕

    def __post_init__(self) -> None:
        if self.model_size not in WHISPER_MODELS:
            raise ValueError(f"無效的模型: {self.model_size}, 可選: {', '.join(WHISPER_MODELS)}")


def normalize_language(code: str | None) -> str | None:
    """把 'auto' 或空字串轉成 None (讓 Whisper 自動偵測)。"""
    if not code or code.strip().lower() == "auto":
        return None
    return code.strip().lower()
