import json
import re
import shutil
import tempfile
from pathlib import Path

try:
    import yt_dlp
except Exception:
    yt_dlp = None

try:
    from faster_whisper import WhisperModel
except Exception:
    WhisperModel = None

# Cache loaded Whisper model in memory so subsequent videos transcribe fast
_WHISPER_MODEL_CACHE: dict[str, object] = {}


def is_video_url(text: str) -> bool:
    pattern = r"^https?://(www\.)?(instagram\.com/(reel|reels|p|tv)/|youtube\.com/|youtu\.be/|tiktok\.com/|x\.com/|twitter\.com/|facebook\.com/)"
    return bool(re.match(pattern, text.strip(), re.IGNORECASE))


def _get_whisper_model(model_size: str = "base"):
    if WhisperModel is None:
        raise RuntimeError(
            "Whisper transcription library not installed.\n"
            "Run: pip install faster-whisper"
        )
    if model_size not in _WHISPER_MODEL_CACHE:
        # int8 runs very fast on standard Windows CPUs
        _WHISPER_MODEL_CACHE[model_size] = WhisperModel(model_size, device="cpu", compute_type="int8")
    return _WHISPER_MODEL_CACHE[model_size]


def _format_timestamp(seconds: float) -> str:
    mins = int(seconds // 60)
    secs = int(seconds % 60)
    return f"{mins:02d}:{secs:02d}"


def transcribe_audio_file(audio_path: Path, model_size: str = "base") -> tuple[str, str]:
    """
    Transcribes an audio/video file using faster-whisper.
    Returns (timestamped_transcript, clean_paragraph_transcript).
    """
    model = _get_whisper_model(model_size)
    segments, info = model.transcribe(str(audio_path), beam_size=5)

    timestamped_lines = []
    plain_parts = []

    for seg in segments:
        text = seg.text.strip()
        if not text:
            continue
        start_ts = _format_timestamp(seg.start)
        end_ts = _format_timestamp(seg.end)
        timestamped_lines.append(f"[{start_ts} -> {end_ts}] {text}")
        plain_parts.append(text)

    return "\n".join(timestamped_lines), " ".join(plain_parts)


def extract_from_video_url(url: str, model_size: str = "base", include_timestamps: bool = True) -> dict:
    """
    Downloads audio + caption/metadata from an Instagram Reel, YouTube video, or social link,
    transcribes spoken audio, and returns AI-ready Markdown + metadata.
    """
    if yt_dlp is None:
        raise RuntimeError("yt-dlp is not installed.\nRun: pip install yt-dlp")

    url = url.strip()
    temp_dir = Path(tempfile.mkdtemp(prefix="filebundler_vid_"))

    try:
        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": str(temp_dir / "media.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        }

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

        title = info.get("title") or "Social Video / Reel"
        uploader = info.get("uploader") or info.get("channel") or "Unknown Creator"
        description = (info.get("description") or "").strip()
        duration = info.get("duration") or 0
        webpage_url = info.get("webpage_url") or url

        # Locate downloaded media file
        downloaded_files = [p for p in temp_dir.iterdir() if p.is_file()]
        if not downloaded_files:
            raise RuntimeError("Could not download media audio. Ensure the Reel/video is public.")

        media_file = downloaded_files[0]
        ts_transcript, clean_transcript = transcribe_audio_file(media_file, model_size=model_size)

        md_sections = [
            f"# VIDEO / REEL AI EXTRACT: {title}",
            f"- **Source URL:** {webpage_url}",
            f"- **Creator:** {uploader}",
            f"- **Duration:** {_format_timestamp(duration)}",
            ""
        ]

        if description:
            md_sections.extend([
                "## CAPTION / DESCRIPTION",
                description,
                ""
            ])

        md_sections.extend([
            "## SPOKEN TRANSCRIPT (CLEAN)",
            clean_transcript or "[No speech detected in audio]",
            ""
        ])

        if include_timestamps and ts_transcript:
            md_sections.extend([
                "## TIMESTAMPED TRANSCRIPT",
                "```text",
                ts_transcript,
                "```",
                ""
            ])

        final_md = "\n".join(md_sections)
        return {
            "title": title,
            "content": final_md,
            "word_count": len(final_md.split()),
            "est_tokens": len(final_md) // 4
        }
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def extract_from_local_video(video_path: str, model_size: str = "base", include_timestamps: bool = True) -> dict:
    """
    Transcribes a local video file (.mp4, .mkv, .mov, .webm, .mp3, .wav) directly into AI Markdown.
    """
    path = Path(video_path).resolve()
    if not path.exists() or not path.is_file():
        raise ValueError(f"Video file not found: {video_path}")

    ts_transcript, clean_transcript = transcribe_audio_file(path, model_size=model_size)

    md_sections = [
        f"# LOCAL VIDEO AI EXTRACT: {path.name}",
        f"- **File Path:** `{path}`",
        "",
        "## SPOKEN TRANSCRIPT (CLEAN)",
        clean_transcript or "[No speech detected in video]",
        ""
    ]

    if include_timestamps and ts_transcript:
        md_sections.extend([
            "## TIMESTAMPED TRANSCRIPT",
            "```text",
            ts_transcript,
            "```",
            ""
        ])

    final_md = "\n".join(md_sections)
    return {
        "title": path.stem,
        "content": final_md,
        "word_count": len(final_md.split()),
        "est_tokens": len(final_md) // 4
    }


def build_video_chunks_json(source_label: str, markdown_text: str, chunk_words: int = 400, overlap_words: int = 40) -> str:
    """Splits extracted video/reel transcript into overlapping JSON chunks for RAG / Traccy."""
    words = markdown_text.split()
    records = []
    step = max(1, chunk_words - overlap_words)

    for idx, start in enumerate(range(0, len(words), step), start=1):
        slice_words = words[start:start + chunk_words]
        chunk_text = " ".join(slice_words)
        records.append({
            "id": f"vid_chunk_{idx:04d}",
            "source": source_label,
            "file_type": "video_transcript",
            "word_count": len(slice_words),
            "est_tokens": len(chunk_text) // 4,
            "text": chunk_text
        })
        if start + chunk_words >= len(words):
            break

    return json.dumps(records, indent=2, ensure_ascii=False)