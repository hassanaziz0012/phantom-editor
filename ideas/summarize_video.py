#!/usr/bin/env python3
"""
YouTube Video Summarizer
========================
Downloads audio from a YouTube video via yt-dlp, transcribes it using Groq Cloud
via phantom transcribe-cloud, analyzes and summarizes the transcript with OpenRouter
(using nvidia/nemotron-3-super-120b-a12b:free).
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from agentic.ask_browserllm import load_prompt
from agentic.ask_openrouter import ask_openrouter
from agentic.logging_setup import configure_logging
from shared.commands import python_module
from video_editing.utils import parse_srt_to_text
from youtube_api.utils import extract_video_id


logger = logging.getLogger("phantom.ideas.summarizer")

DEFAULT_MODEL = "nvidia/nemotron-3-super-120b-a12b:free"


class VideoSummaryResponse(BaseModel):
    """Structured response schema for YouTube video summary and takeaways."""

    summary: str = Field(
        ...,
        description="A concise summary highlighting the overall overview of the YouTube video.",
    )
    takeaways: List[str] = Field(
        ...,
        description="A list of key takeaways, main lessons, or actionable insights from the YouTube video.",
    )


def download_youtube_audio(video_url: str, output_dir: Path) -> Tuple[Path, Dict[str, Any]]:
    """
    Downloads the audio track of a YouTube video into output_dir using yt-dlp.

    The audio is saved as 16 kHz mono FLAC, the format transcribe_cloud sends to
    Groq anyway: full-rate stereo FLAC is ~5x larger, which pushes most videos
    over Groq's upload limit and into the slower split-and-re-encode path.

    Returns:
        (path to the downloaded audio file, yt-dlp's info dict for the video).
        Reading the info from the same call saves a second yt-dlp run.
    """
    logger.info("Downloading audio via yt-dlp for %s...", video_url)
    output_template = str(output_dir / "audio.%(ext)s")

    cmd = [
        "yt-dlp",
        "--no-playlist",
        "-x",
        "--audio-format", "flac",
        "--postprocessor-args", "ExtractAudio:-ar 16000 -ac 1",
        "--dump-json", "--no-simulate",
        "-o", output_template,
        video_url,
    ]

    try:
        res = subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as e:
        err_msg = e.stderr.decode("utf-8", errors="replace") if e.stderr else str(e)
        logger.error("yt-dlp audio extraction failed: %s", err_msg)
        raise RuntimeError(f"yt-dlp failed to download audio: {err_msg}")

    try:
        info = json.loads(res.stdout.decode("utf-8", errors="replace").strip().splitlines()[-1])
    except (IndexError, ValueError):
        info = {}

    # Search for downloaded audio file
    for ext in (".flac", ".m4a", ".mp3", ".wav", ".opus", ".ogg"):
        candidate = output_dir / f"audio{ext}"
        if candidate.is_file() and candidate.stat().st_size > 0:
            logger.info("Audio downloaded successfully: %s (%d bytes)", candidate.name, candidate.stat().st_size)
            return candidate, info

    # Find any audio file in output_dir
    files = [f for f in output_dir.iterdir() if f.is_file() and f.stat().st_size > 0]
    if files:
        logger.info("Found audio file: %s", files[0].name)
        return files[0], info

    raise FileNotFoundError("No audio file found after yt-dlp execution.")


def run_transcription(audio_path: Path, output_srt_path: Path) -> Path:
    """
    Transcribes the audio with video_editing.transcribe_cloud (`phantom edit transcribe-cloud`).

    Returns:
        Path to generated SRT subtitles file.
    """
    logger.info("Transcribing audio using Groq Cloud (transcribe_cloud)...")
    cmd = python_module("video_editing.transcribe_cloud", str(audio_path), "--output", str(output_srt_path))

    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        logger.error("Transcription process failed with exit code %d", e.returncode)
        raise RuntimeError(f"transcribe-cloud failed with exit code {e.returncode}")

    if not output_srt_path.exists() or output_srt_path.stat().st_size == 0:
        raise FileNotFoundError(f"Transcript SRT file was not generated at {output_srt_path}")

    logger.info("Transcription completed: %s", output_srt_path)
    return output_srt_path


def summarize_transcript(
    transcript: str,
    video_title: str = "",
    model: str = DEFAULT_MODEL,
) -> VideoSummaryResponse:
    """
    Sends the video transcript to OpenRouter and receives structured summary & takeaways.
    """
    logger.info("Generating summary via OpenRouter (%s)...", model)
    system_prompt = load_prompt("summarize_yt_video")

    user_prompt = f"Video Title: {video_title}\n\nTranscript:\n{transcript}" if video_title else f"Transcript:\n{transcript}"

    result = ask_openrouter(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        schema=VideoSummaryResponse,
        model=model,
        schema_name="video_summary",
        temperature=0.2,
        strict=True,
    )

    if isinstance(result, VideoSummaryResponse):
        return result
    elif isinstance(result, dict):
        return VideoSummaryResponse.model_validate(result)
    else:
        raise ValueError(f"Unexpected response format from ask_openrouter: {type(result)}")


# ── Cache ──────────────────────────────────────────────────────────────────────
# ~/.cache/phantom/summaries/<video_id>.json = {"transcript": str, "title": str,
#   "summaries": {model: {"summary": str, "takeaways": [str]}}}
# A video's audio never changes, so its transcript (the slow, paid part) is kept for good and the
# summary is kept per model.

def summary_cache_path(video_id: str) -> Path:
    return Path.home() / ".cache" / "phantom" / "summaries" / f"{video_id}.json"


def load_summary_cache(video_id: str) -> Dict[str, Any]:
    try:
        data = json.loads(summary_cache_path(video_id).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_summary_cache(video_id: str, cache: Dict[str, Any]) -> None:
    path = summary_cache_path(video_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
    except OSError as e:   # the cache is only a speed-up
        logger.warning("Couldn't write the summary cache for %s: %s", video_id, e)


def summarize_video(
    video_input: str,
    model: str = DEFAULT_MODEL,
    title: Optional[str] = None,
    fresh: bool = False,
) -> Tuple[VideoSummaryResponse, str]:
    """
    Full pipeline to summarize a YouTube video:
    1. Extracts video ID.
    2. Downloads audio (and the video's title) via yt-dlp to a temp dir.
    3. Transcribes audio via phantom transcribe-cloud.
    4. Generates summary & takeaways via OpenRouter.

    Pass ``title`` if the caller already knows it; otherwise yt-dlp's is used.

    Results are cached (see above): a repeat call skips the download, transcription and LLM call.
    ``fresh=True`` ignores the cache and redoes everything.

    Returns:
        (VideoSummaryResponse, video_id)
    """
    video_id = extract_video_id(video_input)
    video_url = f"https://www.youtube.com/watch?v={video_id}"
    logger.info("Starting summarization for YouTube video: %s (%s)", video_id, video_url)

    cache = {} if fresh else load_summary_cache(video_id)
    hit = (cache.get("summaries") or {}).get(model)
    if hit:
        logger.info("Using the cached summary for %s (%s).", video_id, model)
        return VideoSummaryResponse.model_validate(hit), video_id

    transcript_text = cache.get("transcript") or ""
    if transcript_text:
        logger.info("Using the cached transcript for %s.", video_id)
        title = title or cache.get("title", "")
    else:
        with tempfile.TemporaryDirectory(prefix=f"phantom_yt_{video_id}_") as temp_dir:
            temp_path = Path(temp_dir)

            # 1. Download audio
            audio_file, info = download_youtube_audio(video_url, temp_path)
            title = title or info.get("title", "")

            # 2. Transcribe
            srt_file = temp_path / f"{video_id}.srt"
            run_transcription(audio_file, srt_file)

            # 3. Parse transcript
            transcript_text = parse_srt_to_text(srt_file)
        if not transcript_text:
            raise ValueError("Parsed transcript is empty.")
        cache = {**cache, "transcript": transcript_text, "title": title or ""}
        save_summary_cache(video_id, cache)
    logger.info("Extracted %d characters of transcript text.", len(transcript_text))

    # 4. Summarize via OpenRouter
    summary_result = summarize_transcript(transcript_text, video_title=title, model=model)
    cache.setdefault("summaries", {})[model] = summary_result.model_dump()
    save_summary_cache(video_id, cache)

    return summary_result, video_id


def main():
    parser = argparse.ArgumentParser(
        description="Download, transcribe, and summarize YouTube videos using yt-dlp, Groq Whisper, and OpenRouter."
    )
    parser.add_argument(
        "video",
        help="YouTube video URL or 11-character Video ID (e.g. https://www.youtube.com/watch?v=... or dQw4w9WgXcQ).",
    )
    parser.add_argument(
        "--model", "-m",
        default=DEFAULT_MODEL,
        help=f"OpenRouter model to use (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output raw JSON instead of human-readable formatting.",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Ignore the cached transcript and summary and redo everything.",
    )

    args = parser.parse_args()
    configure_logging()

    try:
        summary_obj, v_id = summarize_video(
            video_input=args.video,
            model=args.model,
            fresh=args.fresh,
        )

        if args.json:
            print(json.dumps(summary_obj.model_dump(), indent=2))
        else:
            print("\n" + "=" * 60)
            print(f"  YOUTUBE VIDEO SUMMARY: {v_id}")
            print("=" * 60 + "\n")
            print("## SUMMARY\n")
            print(summary_obj.summary)
            print("\n## KEY TAKEAWAYS\n")
            for idx, takeaway in enumerate(summary_obj.takeaways, 1):
                print(f"{idx}. {takeaway}")
            print("\n" + "=" * 60 + "\n")

    except Exception as e:
        logger.error("Summarization pipeline failed: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
