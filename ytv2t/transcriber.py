"""Whisper 轉錄: 載入模型, 轉錄音訊 / 影片, 中文自動轉繁體 (台灣)。"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import torch
import whisper
import zhconv

log = logging.getLogger(__name__)

CHINESE = "zh"
TRADITIONAL_CHINESE_TW = "zh-tw"

# 給 Whisper 的提示詞: 引導輸出繁體字並加上標點 (Whisper 中文預設常沒有標點)
_CHINESE_PROMPT = "以下是繁體中文的逐字稿，句子之間有標點符號。"


@dataclass(frozen=True, slots=True)
class Segment:
    start: float
    end: float
    text: str


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    segments: list[Segment]
    language: str
    model_size: str
    device: str
    elapsed_seconds: float


def pick_device() -> str:
    """自動偵測: 有 NVIDIA GPU (CUDA) 就用 GPU, 否則用 CPU。"""
    has_gpu = torch.cuda.is_available() and torch.cuda.device_count() > 0
    return "cuda" if has_gpu else "cpu"


def describe_device(device: str | None = None) -> str:
    """裝置的顯示名稱, 例如 'GPU (NVIDIA GeForce RTX 3090)' 或 'CPU'。"""
    device = device or pick_device()
    if device.startswith("cuda"):
        return f"GPU ({torch.cuda.get_device_name(0)})"
    return "CPU"


class WhisperTranscriber:
    """包裝 Whisper 模型; 建立一次, 批次重複使用。"""

    def __init__(self, model_size: str, device: str | None = None) -> None:
        self.model_size = model_size
        self.device = device or pick_device()
        log.info("📥 載入 Whisper %s 模型, 裝置: %s…", model_size, describe_device(self.device))
        self._model = whisper.load_model(model_size, device=self.device)
        log.info("✅ 模型就緒")

    def transcribe(
        self,
        media_path: Path,
        language: str | None = None,
        translate: bool = False,
    ) -> Transcript:
        """轉錄音訊或影片檔 (mp4 可直接轉, 由 FFmpeg 解碼)。

        Args:
            media_path: 音訊 / 影片路徑
            language:   語言代碼, None 表示自動偵測
            translate:  True 時輸出英文翻譯
        """
        if not media_path.exists():
            raise FileNotFoundError(f"找不到檔案: {media_path}")

        size_mb = media_path.stat().st_size / 1024 / 1024
        hint = "" if self.device.startswith("cuda") else ", CPU 轉錄長影片會比較久"
        log.info("🎤 轉錄中 (%.1f MB)%s…", size_mb, hint)

        options: dict[str, Any] = {
            "fp16": self.device == "cuda",  # CPU 不支援 fp16
            "task": "translate" if translate else "transcribe",
            "verbose": None,  # 不在終端機逐句印出
        }
        if language:
            options["language"] = language
        if language == CHINESE and not translate:
            options["initial_prompt"] = _CHINESE_PROMPT

        started = time.perf_counter()
        result = self._model.transcribe(str(media_path), **options)
        elapsed = time.perf_counter() - started

        transcript = self._to_transcript(result, elapsed, convert_to_traditional=not translate)
        log.info(
            "   ✅ %.0f 秒, %d 字, 語言: %s", elapsed, len(transcript.text), transcript.language
        )
        return transcript

    def _to_transcript(
        self, result: dict[str, Any], elapsed: float, *, convert_to_traditional: bool
    ) -> Transcript:
        language = result.get("language", "")
        to_tw = convert_to_traditional and language == CHINESE

        def clean(text: str) -> str:
            text = text.strip()
            return zhconv.convert(text, TRADITIONAL_CHINESE_TW) if to_tw else text

        segments = [
            Segment(start=seg["start"], end=seg["end"], text=clean(seg["text"]))
            for seg in result.get("segments", [])
        ]
        return Transcript(
            text=clean(result.get("text", "")),
            segments=segments,
            language=language,
            model_size=self.model_size,
            device=self.device,
            elapsed_seconds=elapsed,
        )
