#!/usr/bin/env python3
"""
Embed Channel Videos with Gemini
===============================
Generates vector embeddings for videos in `my_videos.json` using Google's
`gemini-embedding-2` model. Specifically embeds combined video titles and AI summaries,
sends batched API requests (50 per batch), and saves the resulting embedding matrix
into a NumPy binary file (.npy).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from agentic.logging_setup import configure_logging
from shared.jsonio import write_json_atomic
from shared.paths import REPO_ROOT

logger = logging.getLogger("phantom.metadata.embed_videos")

DEFAULT_INPUT_PATH = REPO_ROOT / "metadata" / "recommendations" / "my_videos.json"
DEFAULT_OUTPUT_PATH = REPO_ROOT / "metadata" / "recommendations" / "my_videos_embeddings.npy"
MODEL_NAME = "gemini-embedding-2"
DEFAULT_BATCH_SIZE = 100  # batchEmbedContents maximum
DEFAULT_DELAY_SECONDS = 0.0  # 429s are handled by the Retry-After backoff in fetch_embeddings_batch
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_DELAY_SECONDS = 30.0


def mask_api_key(key: str) -> str:
    """Masks an API key for safe logging (e.g. '...ABCD')."""
    if not key:
        return "EMPTY"
    if len(key) <= 8:
        return "***"
    return f"...{key[-6:]}"


def resolve_api_key(api_key: Optional[str] = None) -> str:
    """
    Resolves and returns the Gemini API key.

    Sources checked in order:
    1. Explicit `api_key` argument.
    2. GEMINI_API_KEY_1 environment variable.
    3. GEMINI_API_KEY / GOOGLE_API_KEY fallback.
    """
    key = api_key or os.getenv("GEMINI_API_KEY_1") or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not key:
        raise ValueError(
            "No Gemini API key found: set GEMINI_API_KEY_1 (or GEMINI_API_KEY / GOOGLE_API_KEY) in the environment or .env file."
        )
    return key.strip()


def build_embedding_text(video: Dict[str, Any]) -> str:
    """Combines title and AI summary into a single formatted string for semantic embedding."""
    title = (video.get("title") or "").strip()
    summary = (video.get("ai_summary") or "").strip()

    if title and summary:
        return f"Title: {title}\nSummary: {summary}"
    elif summary:
        return f"Summary: {summary}"
    elif title:
        return f"Title: {title}"
    return "Untitled Video"


def fetch_embeddings_batch(
    texts: List[str],
    api_key: Optional[str] = None,
    model: str = MODEL_NAME,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_delay: float = DEFAULT_RETRY_DELAY_SECONDS,
) -> List[List[float]]:
    """
    Fetches text embeddings for a single batch using Google's Gemini API with retry logic.
    """
    resolved_key = resolve_api_key(api_key=api_key)
    masked_key = mask_api_key(resolved_key)

    requests_list = [
        {
            "model": f"models/{model}",
            "content": {"parts": [{"text": txt}]},
        }
        for txt in texts
    ]

    payload = {"requests": requests_list}
    req_data = json.dumps(payload).encode("utf-8")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"
    req = urllib.request.Request(
        url,
        data=req_data,
        headers={"Content-Type": "application/json", "x-goog-api-key": resolved_key},
        method="POST",
    )

    for attempt in range(1, max_retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                res_data = json.loads(response.read().decode("utf-8"))
            if "embeddings" not in res_data:
                raise KeyError(f"API response missing 'embeddings' field: {res_data}")
            return [item["values"] for item in res_data["embeddings"]]

        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8", errors="replace") if e.fp else ""
            # Only rate limits and server errors can pass on their own; a bad key or request never will
            retriable = e.code == 429 or e.code >= 500
            if not retriable or attempt == max_retries:
                raise RuntimeError(
                    f"Gemini Embedding API failed with HTTP {e.code} ({e.reason}) using key {masked_key}: {error_body[:300]}"
                ) from e
            wait = _retry_after_seconds(e) or retry_delay
            logger.warning("HTTP %d on attempt %d/%d (API key %s). Retrying in %.0fs...", e.code, attempt, max_retries, masked_key, wait)
            time.sleep(wait)

        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == max_retries:
                raise
            logger.warning("Network error on attempt %d/%d (API key %s): %s. Retrying in %.0fs...", attempt, max_retries, masked_key, e, retry_delay)
            time.sleep(retry_delay)

    raise RuntimeError("Failed to retrieve embeddings after maximum retries.")


def _retry_after_seconds(error: urllib.error.HTTPError) -> Optional[float]:
    """The wait the server asked for in a Retry-After header, in seconds (None if absent or a date)."""
    try:
        return max(0.0, float(error.headers.get("Retry-After", "")))
    except (TypeError, ValueError):
        return None


def video_ids_path_for(embeddings_path: Path) -> Path:
    """Sidecar JSON describing the rows of the embeddings file (video IDs, text hashes, file checksum)."""
    return embeddings_path.with_name(embeddings_path.stem + "_video_ids.json")


def text_hash(text: str) -> str:
    """Identifies an embedding input; it changes when the text or the model does."""
    return hashlib.sha256(f"{MODEL_NAME}\n{text}".encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_embedding_cache(embeddings_path: Path) -> Optional[Dict[str, Any]]:
    """The saved embeddings as {"matrix", "video_ids", "hashes"}, or None if missing or not trustworthy.

    Untrustworthy means: no sidecar, an old-format sidecar without text hashes, or a sidecar that
    doesn't match the .npy file (e.g. a crash between the two writes).
    """
    sidecar_path = video_ids_path_for(embeddings_path)
    if not embeddings_path.is_file() or not sidecar_path.is_file():
        return None
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        matrix = np.load(embeddings_path)
        if not isinstance(sidecar, dict) or sidecar.get("npy_sha256") != _file_sha256(embeddings_path):
            return None
        ids, hashes = sidecar["video_ids"], sidecar["text_hashes"]
    except (OSError, ValueError, KeyError):
        return None
    if matrix.ndim != 2 or not (len(ids) == len(hashes) == matrix.shape[0]):
        return None
    return {"matrix": matrix, "video_ids": ids, "hashes": hashes}


def embeddings_are_current(videos: List[Dict[str, Any]], embeddings_path: Path) -> bool:
    """True when the saved embeddings hold exactly these videos with their current title and summary."""
    cache = load_embedding_cache(embeddings_path)
    return (
        cache is not None
        and cache["video_ids"] == [v.get("video_id") for v in videos]
        and cache["hashes"] == [text_hash(build_embedding_text(v)) for v in videos]
    )


def save_embeddings(matrix: np.ndarray, videos: List[Dict[str, Any]], texts: List[str], output_path: Path) -> None:
    """Writes the .npy and its sidecar atomically (the .npy first; the sidecar vouches for it by checksum)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_name(f".{output_path.stem}.tmp.npy")
    np.save(tmp, matrix)
    os.replace(tmp, output_path)
    write_json_atomic(
        video_ids_path_for(output_path),
        {
            "model": MODEL_NAME,
            "video_ids": [v.get("video_id") for v in videos],
            "text_hashes": [text_hash(t) for t in texts],
            "npy_sha256": _file_sha256(output_path),
        },
        indent=None,
    )


def generate_video_embeddings(
    input_path: Path = DEFAULT_INPUT_PATH,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    batch_size: int = DEFAULT_BATCH_SIZE,
    delay_seconds: float = DEFAULT_DELAY_SECONDS,
    api_key: Optional[str] = None,
) -> np.ndarray:
    """Embeds the videos' title + summary and saves the matrix, only calling the API for new or changed text.

    Rows already saved with the same text hash are reused, so an unchanged channel costs no API calls.
    """
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    logger.info("Loading video metadata from %s...", input_path)
    with open(input_path, "r", encoding="utf-8") as f:
        videos: List[Dict[str, Any]] = json.load(f)

    if not videos:
        logger.warning("No videos found in %s.", input_path)
        return np.empty((0, 0), dtype=np.float32)

    texts = [build_embedding_text(v) for v in videos]
    hashes = [text_hash(t) for t in texts]

    cache = load_embedding_cache(output_path)
    saved: Dict[str, np.ndarray] = dict(zip(cache["hashes"], cache["matrix"])) if cache else {}
    missing = list(dict.fromkeys(h for h in hashes if h not in saved))  # unique, in order
    text_for_hash = dict(zip(hashes, texts))
    logger.info("%d of %d video(s) need embedding (the rest are unchanged).", len(missing), len(videos))

    if missing:
        resolved_key = resolve_api_key(api_key=api_key)
        logger.info("Using Gemini API key (%s) for embeddings generation.", mask_api_key(resolved_key))
        total_batches = (len(missing) + batch_size - 1) // batch_size
        logger.info("Requesting embeddings using '%s' in %d batch(es) of up to %d items...", MODEL_NAME, total_batches, batch_size)
        for batch_idx in range(total_batches):
            if batch_idx > 0 and delay_seconds > 0:
                logger.info("Waiting %.1fs before next batch to respect Gemini API rate limits...", delay_seconds)
                time.sleep(delay_seconds)
            batch_hashes = missing[batch_idx * batch_size:(batch_idx + 1) * batch_size]
            logger.info("[%d/%d] Embedding %d item(s)...", batch_idx + 1, total_batches, len(batch_hashes))
            vectors = fetch_embeddings_batch(
                texts=[text_for_hash[h] for h in batch_hashes], api_key=resolved_key, model=MODEL_NAME
            )
            if len(vectors) != len(batch_hashes):
                raise RuntimeError(f"Gemini returned {len(vectors)} embeddings for {len(batch_hashes)} texts.")
            saved.update(zip(batch_hashes, (np.array(v, dtype=np.float32) for v in vectors)))

    embeddings_matrix = np.array([saved[h] for h in hashes], dtype=np.float32)
    save_embeddings(embeddings_matrix, videos, texts, output_path)
    logger.info(
        "Saved embeddings matrix %s (%.2f KB) to %s",
        embeddings_matrix.shape, output_path.stat().st_size / 1024, output_path,
    )
    return embeddings_matrix


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate gemini-embedding-2 embeddings for video summaries in my_videos.json and save to a .npy file."
    )
    parser.add_argument(
        "--input", "-i",
        default=str(DEFAULT_INPUT_PATH),
        help=f"Path to input videos JSON (default: {DEFAULT_INPUT_PATH}).",
    )
    parser.add_argument(
        "--output", "-o",
        default=str(DEFAULT_OUTPUT_PATH),
        help=f"Path to output .npy file (default: {DEFAULT_OUTPUT_PATH}).",
    )
    parser.add_argument(
        "--batch-size", "-b",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"Batch size for Gemini API requests (default: {DEFAULT_BATCH_SIZE}).",
    )
    parser.add_argument(
        "--delay", "-d",
        type=float,
        default=DEFAULT_DELAY_SECONDS,
        help=f"Delay in seconds between batch requests to respect rate limits (default: {DEFAULT_DELAY_SECONDS}s).",
    )
    parser.add_argument(
        "--api-key", "-k",
        default=None,
        help="Gemini API key (default: GEMINI_API_KEY_1 in .env).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview formatted texts without calling the Gemini API.",
    )

    args = parser.parse_args()
    configure_logging()
    input_file = Path(args.input).resolve()
    output_file = Path(args.output).resolve()

    if args.dry_run:
        with open(input_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        print(f"Loaded {len(data)} videos from {input_file}.\nSample formatted texts:")
        for idx, item in enumerate(data[:3], 1):
            print(f"\n--- Video #{idx} ({item.get('video_id')}) ---")
            print(build_embedding_text(item))
        return

    try:
        generate_video_embeddings(
            input_path=input_file,
            output_path=output_file,
            batch_size=args.batch_size,
            delay_seconds=args.delay,
            api_key=args.api_key,
        )
    except Exception as e:
        logger.error("Failed to generate and save video embeddings: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
