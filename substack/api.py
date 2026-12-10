"""
Substack's internal JSON API for Notes, called from inside the logged-in browser session.

Substack has changed its page HTML more than once, which broke click-driven posting each time. The
requests the web app itself sends are much steadier, so notes are posted with those, using the
session cookies of the Chrome profile (a same-origin `fetch` on a substack.com page).

Endpoints (confirmed against the web app's own JavaScript and by watching the composer's network
traffic without posting; see docs/substack.md):

    POST /api/v1/image                {"image": "data:image/png;base64,..."}   -> {"url", ...}
    POST /api/v1/comment/attachment   {"url": ..., "type": "image" | "link"}   -> {"id" (uuid), ...}
    POST /api/v1/comment/feed         {"bodyJson", "attachmentIds", "tabId", "surface", "replyMinimumRole"}
                                                                               -> the created note

`bodyJson` is a ProseMirror document, the same shape Substack stores for notes: one paragraph per line,
URLs as text carrying a `link` mark.
"""

import base64
import json
import re
from pathlib import Path
from typing import Awaitable, Callable, List, Optional, Tuple

API_BASE = "https://substack.com"
IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}

_URL_RE = re.compile(r"https?://[^\s<>\"']+")
_TRAILING_PUNCT = ".,;:!?'\""

# (method, path, json body or None) -> (HTTP status, response text)
Call = Callable[[str, str, Optional[dict]], Awaitable[Tuple[int, str]]]


class ApiRejected(RuntimeError):
    """Substack answered with an HTTP error, so nothing was posted and the click-driven flow can still run."""


class ApiUncertain(RuntimeError):
    """The note request may or may not have reached Substack (network error, 5xx): never post it a second time."""


def _split_url(match: str) -> Tuple[str, str]:
    """(url, trailing text) with sentence punctuation and an unbalanced ')' left out of the link."""
    url, tail = match, ""
    while url and (url[-1] in _TRAILING_PUNCT or (url[-1] in ")]}" and url.count({")": "(", "]": "[", "}": "{"}[url[-1]]) < url.count(url[-1]))):
        url, tail = url[:-1], url[-1] + tail
    return url, tail


def line_nodes(line: str) -> List[dict]:
    """The ProseMirror text nodes of one line: URLs become link-marked text."""
    nodes: List[dict] = []
    buffer = ""   # plain text waiting for the next link, so adjacent text stays one node

    def flush() -> None:
        nonlocal buffer
        if buffer:
            nodes.append({"type": "text", "text": buffer})
            buffer = ""

    pos = 0
    for m in _URL_RE.finditer(line):
        url, tail = _split_url(m.group(0))
        if not url:
            continue
        buffer += line[pos:m.start()]
        flush()
        nodes.append({"type": "text", "text": url, "marks": [{"type": "link", "attrs": {"href": url}}]})
        buffer = tail
        pos = m.end()
    buffer += line[pos:]
    flush()
    return nodes


def text_to_doc(text: str) -> dict:
    """The note body as a Substack ProseMirror document. Each non-empty line is a paragraph, as in the composer."""
    paragraphs = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.strip():
            paragraphs.append({"type": "paragraph", "content": line_nodes(line.rstrip())})
    return {"type": "doc", "attrs": {"schemaVersion": "v1", "title": None}, "content": paragraphs or [{"type": "paragraph"}]}


def first_url(text: str) -> Optional[str]:
    """The first link in the text, which is the one the composer turns into a preview card."""
    for m in _URL_RE.finditer(text):
        url, _ = _split_url(m.group(0))
        if url:
            return url
    return None


def image_data_url(path: Path) -> str:
    mime = IMAGE_MIME.get(Path(path).suffix.lower())
    if not mime:
        raise ValueError(f"Not a supported image type: {Path(path).name}")
    return f"data:{mime};base64,{base64.b64encode(Path(path).read_bytes()).decode()}"


def build_note_request(doc: dict, attachment_ids: List[str]) -> dict:
    """The JSON body of POST /api/v1/comment/feed, with the composer's defaults."""
    return {
        "bodyJson": doc,
        "attachmentIds": attachment_ids,
        "tabId": "for-you",
        "surface": "feed",
        "replyMinimumRole": "everyone",
    }


def _json(text: str) -> dict:
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


async def _ok(call: Call, path: str, body: dict, what: str) -> dict:
    """POST that must succeed with a JSON object; anything else means the API changed (nothing posted yet)."""
    try:
        status, text = await call("POST", path, body)
    except Exception as e:
        raise ApiRejected(f"{what}: {e}") from e
    data = _json(text)
    if not 200 <= status < 300 or not data:
        raise ApiRejected(f"{what}: HTTP {status} {text[:200]!r}")
    return data


async def upload_image(call: Call, path: Path) -> str:
    """Uploads a local image and returns the attachment ID to put in attachmentIds."""
    uploaded = await _ok(call, "/api/v1/image", {"image": image_data_url(path)}, f"uploading {Path(path).name}")
    if not uploaded.get("url"):
        raise ApiRejected(f"uploading {Path(path).name}: no url in {uploaded}")
    attachment = await _ok(call, "/api/v1/comment/attachment", {"url": uploaded["url"], "type": "image"},
                           f"attaching {Path(path).name}")
    if not attachment.get("id"):
        raise ApiRejected(f"attaching {Path(path).name}: no id in {attachment}")
    return attachment["id"]


async def link_attachment(call: Call, url: str) -> Optional[str]:
    """The preview-card attachment ID for a URL, or None (a note without the card is still a fine note)."""
    try:
        return (await _ok(call, "/api/v1/comment/attachment", {"url": url, "type": "link"}, "link preview")).get("id")
    except ApiRejected:
        return None


def note_id(response: dict) -> Optional[str]:
    """The new note's ID from the create response (the note itself, or wrapped in "comment")."""
    for data in (response, response.get("comment") if isinstance(response.get("comment"), dict) else None):
        if data and data.get("id") is not None:
            return str(data["id"])
    return None


def note_url(handle: str, comment_id: str) -> str:
    return f"https://substack.com/@{handle}/note/c-{comment_id}"


async def create_note(call: Call, text: str, images: Optional[List[Path]] = None) -> dict:
    """Uploads the images, then creates the note. Returns the create response.

    Raises ApiRejected if Substack refused something before the note existed (the caller may fall back to the
    page), and ApiUncertain if the create request itself may have gone through (the caller must not retry it).
    """
    attachment_ids = [await upload_image(call, p) for p in images or []]
    if not attachment_ids and (url := first_url(text)):
        if link_id := await link_attachment(call, url):
            attachment_ids.append(link_id)

    body = build_note_request(text_to_doc(text), attachment_ids)
    try:
        status, response = await call("POST", "/api/v1/comment/feed", body)
    except Exception as e:
        raise ApiUncertain(f"the note request failed in flight ({e})") from e
    if status >= 500:
        raise ApiUncertain(f"Substack answered HTTP {status} to the note request: {response[:200]!r}")
    if not 200 <= status < 300:
        raise ApiRejected(f"posting the note: HTTP {status} {response[:200]!r}")
    return _json(response)
