"""ANSI escape codes for coloured terminal output. The plain colour names are the bright variants.

Every code is an empty string when stdout isn't a terminal (output piped or saved to a file)
or NO_COLOR is set, so colour never leaks into files. FORCE_COLOR turns it back on.
"""

import os
import sys


def color_enabled(stream=None) -> bool:
    if os.environ.get("FORCE_COLOR"):
        return True
    if os.environ.get("NO_COLOR"):
        return False
    stream = stream or sys.stdout
    return hasattr(stream, "isatty") and stream.isatty()


_ON = color_enabled()


def _c(code: str) -> str:
    return code if _ON else ""


RESET = _c("\033[0m")
BOLD = _c("\033[1m")
DIM = _c("\033[2m")
ITALIC = _c("\033[3m")
UNDERLINE = _c("\033[4m")

RED = _c("\033[91m")
GREEN = _c("\033[92m")
YELLOW = _c("\033[93m")
BLUE = _c("\033[94m")
MAGENTA = _c("\033[95m")
CYAN = _c("\033[96m")
WHITE = _c("\033[97m")
GRAY = _c("\033[90m")
ORANGE = _c("\033[38;5;208m")

# The normal-intensity variants
DARK_RED = _c("\033[31m")
DARK_GREEN = _c("\033[32m")
DARK_YELLOW = _c("\033[33m")
DARK_BLUE = _c("\033[34m")
PURPLE = _c("\033[35m")
DARK_CYAN = _c("\033[36m")
