#!/usr/bin/env python3
"""
Script to send a YouTube video promotion broadcast to a segment using Resend.
"""

import os
import sys
import argparse
import html
import re
from pathlib import Path
import resend

from emails.resend_response import resend_field
from shared import colors
from youtube_api.video_id import is_valid_yt_url, video_id_or_none


# Determine paths
SCRIPT_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = SCRIPT_DIR / "templates"
DEFAULT_TEMPLATE_PATH = TEMPLATES_DIR / "youtube_promotion.html"

# Broadcast statuses meaning Resend has accepted the send
SENT_STATUSES = {"sent", "queued", "sending"}


def load_and_render_template(
    template_path: Path,
    video_title: str,
    video_description: str,
    video_url: str,
) -> str:
    """Load HTML template and substitute video details."""
    if not template_path.exists():
        raise FileNotFoundError(f"Template file not found at: {template_path}")

    with open(template_path, "r", encoding="utf-8") as f:
        content = f.read()

    video_id = video_id_or_none(video_url) or ""
    thumbnail_url = f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg" if video_id else ""

    # Escape every substituted value (text and attribute contexts) so characters
    # like & < > " in a title cannot break the HTML. Line breaks in the description
    # become <br> (after escaping, so they are the only markup we add).
    description_html = html.escape(video_description.replace("\r\n", "\n"), quote=True).replace("\n", "<br>\n")
    values = {
        "videoTitle": html.escape(video_title, quote=True),
        "videoDescription": description_html,
        "videoUrl": html.escape(video_url, quote=True),
        "videoId": html.escape(video_id, quote=True),
        "thumbnailUrl": html.escape(thumbnail_url, quote=True),
    }

    # One pass, so a value that itself contains "${videoUrl}" is never substituted again.
    return re.sub(r"\$\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), content)


def send_broadcast(
    subject: str,
    html_content: str,
    name: str | None = None,
    api_key: str | None = None,
    segment_id: str | None = None,
    from_email: str | None = None,
):
    """Send a broadcast using the official Resend Python SDK."""
    api_key = api_key or os.getenv("RESEND_API_KEY")
    segment_id = segment_id or os.getenv("RESEND_GENERAL_AUDIENCE_ID")
    from_email = from_email or os.getenv("RESEND_FROM_EMAIL")

    if not api_key:
        raise ValueError("Missing RESEND_API_KEY environment variable.")
    if not segment_id:
        raise ValueError(
            "No Resend segment specified. Set RESEND_GENERAL_AUDIENCE_ID or pass --segment-id; "
            "refusing to guess an audience."
        )
    if not from_email:
        raise ValueError(
            "Missing RESEND_FROM_EMAIL environment variable (e.g., 'Hassan <newsletter@yourdomain.com>')."
        )

    resend.api_key = api_key

    # Resend restricts `name` to a maximum of 70 characters
    broadcast_name = (name or subject or "").strip()[:70]

    params: resend.Broadcasts.CreateParams = {
        "name": broadcast_name,
        "segment_id": segment_id,
        "from": from_email,
        "subject": subject,
        "html": html_content,
    }

    # Creating is not retried here: a failed create leaves at most an unsent draft, and a
    # second create could never be told apart from the first.
    broadcast = resend.Broadcasts.create(params)
    broadcast_id = resend_field(broadcast, "id")

    if not broadcast_id:
        raise RuntimeError(f"Resend did not return a broadcast id, so nothing was sent. Response: {broadcast}")

    send_existing_broadcast(broadcast_id)
    return broadcast


class BroadcastOutcomeUnknown(RuntimeError):
    """The send call failed and Resend could not say whether the broadcast went out."""

    def __init__(self, broadcast_id: str, detail: str):
        super().__init__(detail)
        self.broadcast_id = broadcast_id


def broadcast_was_sent(broadcast_id: str) -> bool | None:
    """Ask Resend whether a broadcast has gone out: True, False (still a draft), None if unknown."""
    try:
        status = resend_field(resend.Broadcasts.get(broadcast_id), "status")
    except Exception:
        return None
    if status in SENT_STATUSES:
        return True
    if status == "draft":
        return False
    return None


def send_existing_broadcast(broadcast_id: str) -> None:
    """
    Send an already-created broadcast. If the call errors or times out, Resend is asked for the
    broadcast's status: sent means success, still a draft means the SAME broadcast is sent again
    (never a second one), anything else raises BroadcastOutcomeUnknown with the ID.
    """
    try:
        resend.Broadcasts.send({"broadcast_id": broadcast_id})
        return
    except Exception as first_err:
        sent = broadcast_was_sent(broadcast_id)
        if sent:
            return
        if sent is None:
            raise BroadcastOutcomeUnknown(broadcast_id, f"Send failed ({first_err}) and the broadcast status is unknown.") from first_err
    try:
        resend.Broadcasts.send({"broadcast_id": broadcast_id})
    except Exception as second_err:
        if broadcast_was_sent(broadcast_id):
            return
        raise BroadcastOutcomeUnknown(broadcast_id, f"Retrying the send failed too ({second_err}).") from second_err


def main():
    parser = argparse.ArgumentParser(
        description="Send a YouTube video promotion broadcast via Resend."
    )
    parser.add_argument(
        "--title",
        "-t",
        required=True,
        help="Title of the YouTube video",
    )
    parser.add_argument(
        "--name",
        "-n",
        default=None,
        help="Optional internal name for the broadcast (defaults to title truncated to 70 chars)",
    )
    parser.add_argument(
        "--description",
        "-d",
        required=True,
        help="Description / summary of the YouTube video",
    )
    parser.add_argument(
        "--url",
        "-u",
        required=True,
        help="URL link to watch on YouTube",
    )
    parser.add_argument(
        "--template",
        type=Path,
        default=DEFAULT_TEMPLATE_PATH,
        help="Path to HTML template file (default: emails/templates/youtube_promotion.html)",
    )
    parser.add_argument(
        "--segment-id",
        "--audience-id",
        "-s",
        "-a",
        dest="segment_id",
        type=str,
        default=None,
        help="Optional Resend segment ID (defaults to RESEND_GENERAL_AUDIENCE_ID env var; sending is refused if neither is set)",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Send broadcast to tester segment (RESEND_TESTER_SEGMENT_ID) instead of main segment",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Render template and print details without sending email",
    )

    args = parser.parse_args()

    if not is_valid_yt_url(args.url):
        print(
            f"{colors.RED}Error: --url must be a YouTube video link (youtube.com/watch?v=..., youtu.be/..., /shorts/...), got {args.url!r}.{colors.RESET}",
            file=sys.stderr,
        )
        sys.exit(1)

    subject = args.title
    try:
        html_content = load_and_render_template(
            template_path=args.template,
            video_title=args.title,
            video_description=args.description,
            video_url=args.url,
        )
    except Exception as err:
        print(f"{colors.RED}Error loading template: {err}{colors.RESET}", file=sys.stderr)
        sys.exit(1)

    print("=" * 50)
    print(f"Subject: {subject}")
    print("=" * 50)
    print("HTML Preview:\n")
    print(html_content)
    print("=" * 50)

    if args.test:
        target_segment_id = os.getenv("RESEND_TESTER_SEGMENT_ID") or os.getenv("RESEND_TESTER_AUDIENCE_ID")
        if not target_segment_id:
            print(
                f"{colors.RED}Error: Missing RESEND_TESTER_SEGMENT_ID (or RESEND_TESTER_AUDIENCE_ID) environment variable.{colors.RESET}",
                file=sys.stderr,
            )
            sys.exit(1)
    else:
        target_segment_id = args.segment_id

    if args.dry_run:
        if args.test:
            print(f"[DRY RUN] Test broadcast to segment ({target_segment_id}) not sent.")
        else:
            print("[DRY RUN] Broadcast not sent.")
        return

    if args.test:
        print(f"Sending test broadcast to segment ({target_segment_id}) via Resend...")
    else:
        print("Sending broadcast via Resend...")

    try:
        result = send_broadcast(
            subject=subject,
            name=args.name or subject,
            html_content=html_content,
            segment_id=target_segment_id,
        )
        if args.test:
            print(f"{colors.GREEN}Test broadcast sent successfully!{colors.RESET}")
        else:
            print(f"{colors.GREEN}Broadcast sent successfully!{colors.RESET}")
        print(f"Response: {result}")
    except BroadcastOutcomeUnknown as err:
        print(f"{colors.RED}Error: {err}{colors.RESET}", file=sys.stderr)
        print(
            f"The broadcast may or may not have been sent. Broadcast ID: {err.broadcast_id}\n"
            "Check its status in the Resend dashboard (Broadcasts) before retrying; do NOT create a new broadcast.",
            file=sys.stderr,
        )
        sys.exit(1)
    except Exception as err:
        if args.test:
            print(f"{colors.RED}Error sending test broadcast: {err}{colors.RESET}", file=sys.stderr)
        else:
            print(f"{colors.RED}Error sending broadcast: {err}{colors.RESET}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

