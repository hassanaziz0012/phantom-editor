"""
Pieces of Studio's analytics cards (yta_web/get_cards and the tables inside them) that
more than one module needs: video_analytics.py, insights.py and analytics.py.
"""

from datetime import datetime

CARD_FAIL_PAGE = "ANALYTICS_CARD_FAILURE_MODE_FAIL_PAGE"


def since_publish_period(video_id: str) -> dict:
    """The card timePeriod for a video's whole life, from its publish moment."""
    return {
        "timePeriodType": "ANALYTICS_TIME_PERIOD_TYPE_SINCE_PUBLISH",
        "referencePoint": "TIME_PERIOD_REFERENCE_POINT_SINCE_PUBLISH",
        "entity": {"videoId": video_id},
    }


def timezone_offset_secs() -> int:
    """The local UTC offset, which Studio uses for "last 28 days" style periods."""
    return int(datetime.now().astimezone().utcoffset().total_seconds())


def date_id_to_iso(date_id: int) -> str:
    """Studio's day number (20261108) as 2026-11-08."""
    return f"{date_id // 10000}-{date_id // 100 % 100:02}-{date_id % 100:02}"


def blank_undefined(values: list, column: dict) -> list:
    """``values`` with the cells a column lists in undefinedValueIndices set to None."""
    values = list(values)
    for i in column.get("undefinedValueIndices", []):
        if i < len(values):
            values[i] = None
    return values
