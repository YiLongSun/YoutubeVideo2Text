"""
ytv2t - YouTube 影片批次轉文字
    1. CPU-only
    2. 編輯下方「使用者設定」區塊填入網址與參數
"""

# ── 標準函式庫 ────────────────────────────────────────────────
import logging
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

# ── 第三方套件 ────────────────────────────────────────────────
import whisper
import yt_dlp
import zhconv


# =============================================================
# 使用者設定（修改這裡）
# =============================================================

URLS = """
https://www.youtube.com/watch?v=0-4mm0e2h44

https://www.youtube.com/watch?v=KcK8WurGpEQ
""".strip()

# Whisper 模型大小：tiny / base / small / medium / large
# 繁體中文建議 medium，準確度與速度的最佳平衡點
MODEL_SIZE = "medium"

# 語言代碼：zh=中文, en=英文, ja=日文
LANGUAGE = "zh"

# 輸出格式：txt / srt / vtt / all
OUTPUT_FMT = "txt"

# 輸出目錄
OUTPUT_DIR = "transcripts"


# =============================================================
# 常數（不需修改）
# =============================================================

DEVICE            = "cpu"
CHINESE_LANG      = "zh"
CHINESE_TRAD      = "zh-tw"
VALID_MODELS      = {"tiny", "base", "small", "medium", "large"}
VALID_FORMATS     = {"txt", "srt", "vtt", "all"}


# =============================================================
# Logging
# =============================================================

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger(__name__)


# =============================================================
# FFmpeg
# =============================================================

def find_ffmpeg_dir() -> str | None:
    """
    ffmpeg 所在目錄（yt-dlp 的 ffmpeg_location 需要目錄，不是 binary 路徑）。

    搜尋優先順序：
      1. 執行檔同目錄的 bin/
      2. 系統 PATH
      3. None → 讓 yt-dlp 自行尋找，找不到才報錯
    """
    base      = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    local_bin = base / "bin"
    binary    = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"

    if (local_bin / binary).exists():
        return str(local_bin)

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return str(Path(system_ffmpeg).parent)

    return None


# =============================================================
# 工具函式
# =============================================================

def parse_urls(raw: str) -> list[str]:
    """
    解析多行網址字串，忽略空行與 # 開頭的備註行。

    Args:
        raw: 多行網址文字

    Returns:
        乾淨的 URL 列表
    """
    return [
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not line.strip().startswith("#") and line.strip().startswith("http")
    ]


def safe_filename(title: str, max_len: int = 80) -> str:
    """移除檔名非法字元並限制長度。"""
    cleaned = re.sub(r'[\\/:*?"<>|]', "_", title)
    return cleaned[:max_len].rstrip()


def format_timestamp(seconds: float, *, vtt: bool = False) -> str:
    """秒數轉 SRT / VTT 時間戳格式。"""
    hours   = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs    = seconds % 60

    if vtt:
        return f"{hours:02d}:{minutes:02d}:{secs:06.3f}"

    millis = int((secs - int(secs)) * 1000)
    return f"{hours:02d}:{minutes:02d}:{int(secs):02d},{millis:03d}"


def write_srt(result: dict, path: str) -> None:
    """將轉錄結果寫入 SRT 字幕檔。"""
    with open(path, "w", encoding="utf-8") as f:
        for i, seg in enumerate(result.get("segments", []), 1):
            f.write(f"{i}\n")
            f.write(f"{format_timestamp(seg['start'])} --> {format_timestamp(seg['end'])}\n")
            f.write(f"{seg['text'].strip()}\n\n")


def write_vtt(result: dict, path: str) -> None:
    """將轉錄結果寫入 VTT 字幕檔。"""
    with open(path, "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n")
        for seg in result.get("segments", []):
            f.write(f"{format_timestamp(seg['start'], vtt=True)} --> {format_timestamp(seg['end'], vtt=True)}\n")
            f.write(f"{seg['text'].strip()}\n\n")


def to_traditional_chinese(result: dict) -> dict:
    """Whisper 輸出的簡體中文轉換為繁體中文（原地修改）。"""
    result["text"] = zhconv.convert(result["text"], CHINESE_TRAD)
    for seg in result.get("segments", []):
        seg["text"] = zhconv.convert(seg["text"], CHINESE_TRAD)
    return result


# =============================================================
# 核心類別
# =============================================================

class VideoTranscriber:
    """
    協調「下載 → 轉錄 → 儲存」批次流程。

    設計原則：
    - FFmpeg 路徑與 Whisper 模型在 __init__ 初始化，避免模組層級的 I/O 副作用
    - 單一影片失敗不中斷整個批次，由 run_batch 統一回報結果
    """

    def __init__(self, model_size: str = "base") -> None:
        self.model_size = model_size
        self.device     = DEVICE
        self.ffmpeg_dir = find_ffmpeg_dir()

        if self.ffmpeg_dir:
            log.info(f"🔧 FFmpeg：{self.ffmpeg_dir}")
        else:
            log.warning("⚠️  找不到 FFmpeg，請安裝後再執行（Mac: brew install ffmpeg）")

        log.info(f"🖥️  執行裝置：{self.device}")
        self._load_model()

    def _load_model(self) -> None:
        log.info(f"📥 載入 Whisper {self.model_size} 模型…")
        self.model = whisper.load_model(self.model_size, device=self.device)
        log.info("✅ 模型就緒\n")

    # ── 下載 ──────────────────────────────────────────────────

    def download_audio(self, url: str, work_dir: str) -> tuple[str | None, str]:
        """
        下載音訊並轉為 MP3。

        Returns:
            (audio_path, title)，下載失敗時 audio_path 為 None
        """
        log.info(f"📥 下載：{url}")

        ydl_opts: dict = {
            "format": "bestaudio/best",
            "outtmpl": os.path.join(work_dir, "audio.%(ext)s"),
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "128",
            }],
            "quiet": True,
            "no_warnings": True,
        }

        if self.ffmpeg_dir:
            ydl_opts["ffmpeg_location"] = self.ffmpeg_dir

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info     = ydl.extract_info(url, download=True)
                title    = info.get("title", "video")
                duration = info.get("duration", "?")
                log.info(f"   ✅ 《{title}》({duration} 秒)")
                return os.path.join(work_dir, "audio.mp3"), title
        except Exception as exc:
            log.error(f"   ❌ 下載失敗：{exc}", exc_info=True)
            return None, "unknown"

    # ── 轉錄 ──────────────────────────────────────────────────

    def transcribe(
        self,
        audio_path: str,
        language: str | None = None,
        translate: bool = False,
    ) -> dict | None:
        """
        轉錄音訊，中文結果自動轉繁體。

        Args:
            audio_path: 音訊檔路徑
            language:   語言代碼，None 表示自動偵測
            translate:  True 時輸出英文翻譯，忽略 language

        Returns:
            Whisper 轉錄結果，失敗時回傳 None
        """
        path = Path(audio_path)
        if not path.exists():
            log.error(f"❌ 音訊檔不存在：{audio_path}")
            return None

        log.info(f"🎤 轉錄中（{path.stat().st_size / 1024 / 1024:.1f} MB）…")

        options: dict = {
            "fp16": False,  # CPU 必須關閉 fp16
            "language": language,
            "task": "translate" if translate else "transcribe",
            "verbose": False,
        }
        # language=None 時讓 Whisper 自動偵測，不傳入此 key
        options = {k: v for k, v in options.items() if v is not None}

        try:
            start         = datetime.now()
            result        = self.model.transcribe(audio_path, **options)
            elapsed       = (datetime.now() - start).total_seconds()
            detected_lang = result.get("language", "")

            if not translate and detected_lang == CHINESE_LANG:
                result = to_traditional_chinese(result)

            log.info(f"   ✅ {elapsed:.0f} 秒，{len(result['text'])} 字，語言：{detected_lang}")
            return result

        except Exception as exc:
            log.error(f"   ❌ 轉錄失敗：{exc}", exc_info=True)
            return None

    # ── 儲存 ──────────────────────────────────────────────────

    def save_result(self, result: dict, title: str, output_dir: str, fmt: str) -> None:
        """轉錄結果寫入 txt / srt / vtt，或全部三種（fmt='all'）。"""
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        ts   = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = os.path.join(output_dir, f"{safe_filename(title)}_{ts}")

        writers = {
            "txt": lambda: Path(f"{base}.txt").write_text(result["text"], encoding="utf-8"),
            "srt": lambda: write_srt(result, f"{base}.srt"),
            "vtt": lambda: write_vtt(result, f"{base}.vtt"),
        }

        for ext in (writers.keys() if fmt == "all" else [fmt]):
            writers[ext]()
            log.info(f"   💾 {ext.upper()}：{base}.{ext}")

    # ── 批次處理 ──────────────────────────────────────────────

    def run_batch(
        self,
        urls: list[str],
        language: str | None,
        translate: bool,
        fmt: str,
        output_dir: str,
    ) -> None:
        """依序處理每個 URL，單一失敗不中斷整體批次。"""
        total   = len(urls)
        success = 0

        for idx, url in enumerate(urls, 1):
            log.info(f"\n{'='*60}")
            log.info(f"[{idx}/{total}] 處理中")

            # TemporaryDirectory 離開 with 區塊即自動刪除，不留暫存音訊
            with tempfile.TemporaryDirectory(prefix="whisper_") as work_dir:
                audio_path, title = self.download_audio(url, work_dir)
                if audio_path is None:
                    continue

                result = self.transcribe(audio_path, language=language, translate=translate)
                if result is None:
                    continue

                self.save_result(result, title, output_dir, fmt)
                success += 1

        log.info(f"\n{'='*60}")
        log.info(f"🎉 批次完成：{success}/{total} 成功")
        log.info(f"📁 輸出目錄：{os.path.abspath(output_dir)}")


# =============================================================
# 主程式
# =============================================================

def main() -> None:
    # 確保工作目錄為執行檔所在位置（Nuitka 打包後雙擊執行時需要）
    os.chdir(Path(sys.executable if getattr(sys, "frozen", False) else __file__).parent)

    # 驗證設定
    if MODEL_SIZE not in VALID_MODELS:
        log.error(f"❌ 無效的 MODEL_SIZE：{MODEL_SIZE}，可選：{VALID_MODELS}")
        sys.exit(1)
    if OUTPUT_FMT not in VALID_FORMATS:
        log.error(f"❌ 無效的 OUTPUT_FMT：{OUTPUT_FMT}，可選：{VALID_FORMATS}")
        sys.exit(1)

    urls = parse_urls(URLS)
    if not urls:
        log.error("❌ 找不到有效的網址，請確認 URLS 是否填寫正確。")
        sys.exit(1)

    log.info("\n" + "=" * 60)
    log.info("🎬 ytv2t - YouTube 影片批次轉文字")
    log.info("=" * 60)
    log.info(f"⚙️  model={MODEL_SIZE}  language={LANGUAGE}  format={OUTPUT_FMT}")
    log.info(f"📋 共 {len(urls)} 個網址")

    transcriber = VideoTranscriber(model_size=MODEL_SIZE)
    transcriber.run_batch(
        urls=urls,
        language=LANGUAGE or None,
        translate=False,
        fmt=OUTPUT_FMT,
        output_dir=OUTPUT_DIR,
    )


if __name__ == "__main__":
    main()
