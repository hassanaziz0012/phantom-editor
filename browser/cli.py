"""The error handling every browser-automation CLI shares: JSON or text errors and exit codes."""

import argparse
import json
import sys
from typing import Any, Awaitable, Callable, Dict, Optional

from browser.cdp import CDP_PORT


def add_browser_options(parser: argparse.ArgumentParser) -> None:
    """--headless, --port and --json, which every scraper takes."""
    parser.add_argument("--headless", action="store_true", help="Run Chrome in headless mode if starting it (default: headful).")
    parser.add_argument("--port", type=int, default=CDP_PORT, help=f"Chrome CDP debugging port (default: {CDP_PORT}).")
    parser.add_argument("--json", action="store_true", help="Suppress all logs and output raw JSON to stdout.")


async def run_cli(
    work: Callable[[], Awaitable[None]],
    *,
    json_mode: bool,
    action: str,
    error_fields: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Awaits ``work()``. On failure, prints ``{"error": ..., **error_fields}`` on stdout with --json (so
    callers can always parse it) or "[!] Error <action>: ..." on stderr, then exits 1.
    Ctrl-C exits 130 quietly.
    """
    try:
        await work()
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as e:
        message = str(e) or type(e).__name__
        if json_mode:
            print(json.dumps({"error": f"Failed to {action}: {message}", **(error_fields or {})}))
        else:
            print(f"[!] Error {action}: {message}", file=sys.stderr)
        sys.exit(1)
