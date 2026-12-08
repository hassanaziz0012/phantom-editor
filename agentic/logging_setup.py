"""One place for the command-line tools to turn on log output (libraries never do it on import)."""

import logging


def configure_logging(level: int = logging.INFO) -> None:
    """Send log records to stderr as `HH:MM:SS [LEVEL] message`. Call from a CLI's main(), not on import."""
    logging.basicConfig(level=level, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
