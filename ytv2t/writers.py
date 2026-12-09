"""輸出: Markdown 逐字稿 (主要), 以及可選的 SRT / VTT 字幕。"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from ytv2t.config import TranscribeSettings
from ytv2t.transcriber import Segment, Transcript
from ytv2t.youtube import VideoInfo

# 段落切分: 停頓超過這個秒數, 或段落累積超過這個字數就換段
_PARAGRAPH_GAP_SECONDS = 2.0
_PARAGRAPH_MAX_CHARS = 180
_CJK_LANGUAGES = {"zh", "ja"}
_SENTENCE_END = tuple("。！？!?…；;，,、：:」』）)")


def safe_filename(title: str, max_len: int = 80) -> str:
    """移除 Windows 檔名非法字元並限制長度。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", title).strip(" .")
    return cleaned[:max_len].rstrip() or "video"


def format_clock(seconds: float) -> str:
    """秒數 -> 'MM:SS' 或 'H:MM:SS'。"""
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def format_subtitle_time(seconds: float, *, vtt: bool = False) -> str:
    """秒數 -> SRT (00:00:01,500) / VTT (00:00:01.500) 時間戳。"""
    millis_total = round(seconds * 1000)
    hours, rest = divmod(millis_total, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    sep = "." if vtt else ","
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{sep}{millis:03d}"


# ── Markdown ────────────────────────────────────────────────


def render_markdown(
    video: VideoInfo, transcript: Transcript, settings: TranscribeSettings, output_dir: Path
) -> str:
    """產生 Markdown 逐字稿內容。"""
    lines = [f"# {video.title}", "", "| 項目 | 內容 |", "| --- | --- |"]
    for label, value in _metadata_rows(video, transcript, output_dir):
        lines.append(f"| {label} | {value} |")

    lines += ["", "## 逐字稿", ""]
    for paragraph in build_paragraphs(transcript.segments, transcript.language):
        lines += [paragraph, ""]

    if settings.include_timestamps and transcript.segments:
        lines += ["## 時間軸", ""]
        for seg in transcript.segments:
            stamp = format_clock(seg.start)
            link = _timestamp_url(video, seg.start)
            lines.append(f"- [{stamp}]({link}) {seg.text}" if link else f"- `{stamp}` {seg.text}")
        lines.append("")

    return "\n".join(lines)


def build_paragraphs(segments: Iterable[Segment], language: str) -> list[str]:
    """把 Whisper 的短句依停頓與長度合併成段落, 方便閱讀。"""
    is_cjk = language in _CJK_LANGUAGES
    paragraphs: list[str] = []
    current = ""
    last_end: float | None = None

    for seg in segments:
        if not seg.text:
            continue
        long_pause = last_end is not None and seg.start - last_end >= _PARAGRAPH_GAP_SECONDS
        if current and (long_pause or len(current) >= _PARAGRAPH_MAX_CHARS):
            paragraphs.append(current)
            current = ""
        current = _join_sentence(current, seg.text, is_cjk)
        last_end = seg.end

    if current:
        paragraphs.append(current)
    return paragraphs


def _join_sentence(current: str, text: str, is_cjk: bool) -> str:
    if not current:
        return text
    if not is_cjk:
        return f"{current} {text}"
    # 中日文句子間沒有標點時補一個逗號, 避免整段黏在一起
    return current + text if current.endswith(_SENTENCE_END) else f"{current}，{text}"


def _metadata_rows(
    video: VideoInfo, transcript: Transcript, output_dir: Path
) -> list[tuple[str, str]]:
    source = f"[{_escape_table(video.url)}]({video.url})" if video.url else "本機檔案"
    rows = [("影片", source)]
    if video.channel:
        rows.append(("頻道", _escape_table(video.channel)))
    if len(video.upload_date) == 8:
        d = video.upload_date
        rows.append(("上傳日期", f"{d[:4]}-{d[4:6]}-{d[6:]}"))
    if video.duration:
        rows.append(("長度", format_clock(video.duration)))
    rows += [
        ("本機影片", f"`{_relative_path(video.path, output_dir)}`"),
        ("模型", f"Whisper {transcript.model_size} ({transcript.device})"),
        ("語言", transcript.language or "未知"),
        ("轉錄耗時", f"{transcript.elapsed_seconds:.0f} 秒"),
        ("轉錄時間", datetime.now().strftime("%Y-%m-%d %H:%M")),
    ]
    return rows


def _timestamp_url(video: VideoInfo, seconds: float) -> str:
    if not video.video_id:
        return ""
    return f"https://www.youtube.com/watch?v={video.video_id}&t={int(seconds)}s"


def _relative_path(path: Path, start: Path) -> str:
    """Markdown 內用相對路徑記錄影片位置 (不同磁碟機時退回絕對路徑)。"""
    try:
        return Path(os.path.relpath(path.resolve(), start.resolve())).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _escape_table(text: str) -> str:
    return text.replace("|", "\\|")


# ── 字幕 ────────────────────────────────────────────────────


def render_srt(segments: Iterable[Segment]) -> str:
    blocks = [
        f"{i}\n{format_subtitle_time(s.start)} --> {format_subtitle_time(s.end)}\n{s.text}\n"
        for i, s in enumerate(segments, 1)
    ]
    return "\n".join(blocks)


def render_vtt(segments: Iterable[Segment]) -> str:
    blocks = [
        f"{format_subtitle_time(s.start, vtt=True)} --> "
        f"{format_subtitle_time(s.end, vtt=True)}\n{s.text}\n"
        for s in segments
    ]
    return "WEBVTT\n\n" + "\n".join(blocks)


# ── 寫檔 ────────────────────────────────────────────────────


def find_transcripts(video: VideoInfo, output_dir: Path) -> list[Path]:
    """找出這部影片已經產生過的 Markdown (檔名為「標題_時間.md」)。"""
    if not output_dir.is_dir():
        return []
    prefix = f"{safe_filename(video.title)}_"
    return sorted(p for p in output_dir.glob("*.md") if p.name.startswith(prefix))


def write_outputs(
    video: VideoInfo, transcript: Transcript, settings: TranscribeSettings
) -> list[Path]:
    """寫出 Markdown (及可選字幕), 回傳寫出的檔案路徑。"""
    output_dir = settings.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = output_dir / f"{safe_filename(video.title)}_{stamp}"

    contents = {".md": render_markdown(video, transcript, settings, output_dir)}
    if settings.export_subtitles:
        contents[".srt"] = render_srt(transcript.segments)
        contents[".vtt"] = render_vtt(transcript.segments)

    written = []
    for suffix, text in contents.items():
        path = base.with_name(base.name + suffix)
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written
