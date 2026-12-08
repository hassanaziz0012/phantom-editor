"""Parsing and formatting of timestamps like ``90``, ``01:30`` or ``00:01:30,500``."""


def parse_timestamp(text: str) -> float:
    """
    Seconds for ``SS``, ``MM:SS`` or ``HH:MM:SS``, with an optional fraction on the
    seconds written with ``.`` or SRT's ``,``. An empty string is 0.
    """
    text = text.strip().replace(",", ".")
    if not text:
        return 0.0
    *head, seconds = text.split(":")
    if len(head) > 2:
        raise ValueError(f"Invalid timestamp: '{text}'. Expected SS, MM:SS or HH:MM:SS")
    if any("." in part for part in head):
        raise ValueError(f"Only the seconds may have a fraction: '{text}'")
    total = 0.0
    for part in head:
        total = total * 60 + int(part)
    return total * 60 + float(seconds)


def format_timestamp(seconds: float, decimals: int = 0) -> str:
    """``MM:SS``, or ``HH:MM:SS`` from one hour up, with ``decimals`` digits of fractional seconds."""
    seconds = max(0.0, seconds)
    if decimals:
        # Round first so 59.97 at one decimal carries into the minute ("01:00.0", not "00:60.0")
        whole, secs = divmod(round(seconds, decimals), 60)
        hours, minutes = divmod(int(whole), 60)
        secs_str = f"{secs:0{decimals + 3}.{decimals}f}"
    else:
        hours, remainder = divmod(int(round(seconds)), 3600)
        minutes, secs = divmod(remainder, 60)
        secs_str = f"{secs:02d}"
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs_str}"
    return f"{minutes:02d}:{secs_str}"


def format_srt_timestamp(seconds: float, separator: str = ",") -> str:
    """``HH:MM:SS,mmm`` as in SRT files (``HH:MM:SS.mmm`` with ``separator="."``), rounded to the millisecond."""
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    milliseconds = int(round((seconds % 1) * 1000))
    if milliseconds == 1000:
        milliseconds = 0
        secs += 1
        if secs == 60:
            secs = 0
            minutes += 1
            if minutes == 60:
                minutes = 0
                hours += 1
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{milliseconds:03d}"
