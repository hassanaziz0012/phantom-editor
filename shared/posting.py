"""Text and media argument handling shared by the posting commands (X, Substack, LinkedIn, dev.to)."""

import sys
from pathlib import Path
from typing import Iterable, List, Optional

from shared.media import is_video_file
from shared.terminal import edit_text

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})


def read_post_text(
    *texts: Optional[str],
    file: Optional[str] = None,
    read_stdin: bool = True,
    editor_prefix: Optional[str] = None,
) -> str:
    """
    The post text: the file given with -f if any, else the first non-empty text argument, else piped
    stdin, else (only if ``editor_prefix`` is given) whatever is saved in $EDITOR. Text arguments are
    always text, never paths. Raises FileNotFoundError for a missing -f file. Returns "" if there is none.
    """
    if file:
        path = Path(file).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {file}")
        return path.read_text(encoding="utf-8").strip()
    for text in texts:
        if text and text.strip():
            return text.strip()
    if read_stdin and not sys.stdin.isatty():
        return sys.stdin.read().strip()
    if editor_prefix:
        return edit_text(prefix=editor_prefix).strip()
    return ""


def validate_media(paths: Optional[Iterable[str | Path]], kind: str = "image") -> List[Path]:
    """
    Resolved paths of local image (``kind="image"``) or video files, checked before any upload starts.
    Raises FileNotFoundError for a missing file and ValueError for the wrong file type.
    """
    resolved = []
    for raw in paths or []:
        path = Path(raw).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"{kind.capitalize()} file not found: {path}")
        ok = is_video_file(path) if kind == "video" else path.suffix.lower() in IMAGE_EXTENSIONS
        if not ok:
            raise ValueError(f"Not a supported {kind} file: {path.name}")
        resolved.append(path)
    return resolved
