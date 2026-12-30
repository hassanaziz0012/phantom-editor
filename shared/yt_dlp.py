"""The yt-dlp command every YouTube call starts with."""

from __future__ import annotations

import socket
from typing import List


def has_public_ipv6() -> bool:
    """True if this machine would reach the internet from a public IPv6 address (sends nothing)."""
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as sock:
            sock.connect(("2001:4860:4860::8888", 53))
            return sock.getsockname()[0].startswith(("2", "3"))  # 2000::/3; Tailscale and link-local start with "f"
    except OSError:
        return False


def yt_dlp_command() -> List[str]:
    """yt-dlp with Node as its JavaScript runtime, over IPv6 when there is one.

    YouTube blocks this connection's IPv4 address ("Sign in to confirm you're not a bot"), and arch prefers
    IPv4. This isn't in yt-dlp's own config because `yt-dlp -U` needs GitHub, which is IPv4 only.
    """
    return ["yt-dlp", "--js-runtimes", "node"] + (["--force-ipv6"] if has_public_ipv6() else [])
