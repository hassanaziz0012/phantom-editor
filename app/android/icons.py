"""Makes the app's icons (res/drawable/i_*.xml) from Material Symbols Rounded, only the ones in use.

    npm pack @material-symbols/svg-400 && tar -xzf material-symbols-svg-400-*.tgz
    python3 icons.py package/rounded
"""
import re
import sys
from pathlib import Path

OUT = Path(__file__).parent / "app/src/main/res/drawable"
ICONS = {   # ours: theirs
    "today": "home", "today_fill": "home-fill", "videos": "video_library", "videos_fill": "video_library-fill", "shorts": "mobile", "shorts_fill": "mobile-fill",
    "ideas": "lightbulb", "ideas_fill": "lightbulb-fill", "channel": "bar_chart", "channel_fill": "bar_chart-fill", "jobs": "bolt", "jobs_fill": "bolt-fill", "settings": "settings",
    "commands": "terminal", "back": "arrow_back", "close": "close", "check": "check", "add": "add", "minus": "remove", "more": "more_vert", "search": "search", "down": "keyboard_arrow_down", "right": "chevron_right",
    "play": "play_arrow-fill", "pause": "pause-fill", "back10": "replay_10", "forward10": "forward_10", "sound": "volume_up", "mute": "volume_off", "full": "fullscreen", "full_exit": "fullscreen_exit",
    "undo": "undo", "refresh": "refresh", "edit": "edit", "copy": "content_copy", "delete": "delete", "link": "link", "out": "open_in_new", "image": "image", "photo_add": "add_photo_alternate", "upload": "upload",
    "warn": "warning-fill", "info": "info", "ask": "help-fill", "offline": "cloud_off", "pc": "desktop_windows", "phone": "mobile", "recording": "videocam-fill", "cut": "content_cut", "text": "notes", "read": "auto_stories", "file": "description", "folder": "folder",
    "clock": "schedule", "calendar": "calendar_month", "people": "group", "eye": "visibility", "click": "ads_click", "trash_clock": "auto_delete", "keep": "bookmark", "keep_fill": "bookmark-fill", "maybe": "question_mark", "up": "trending_up", "fell": "trending_down", "comment": "chat_bubble",
    "robot": "smart_toy", "stop": "stop-fill", "tune": "tune", "notify": "notifications", "theme": "contrast", "list": "view_agenda", "deck": "style", "wide": "fit_width", "bigger": "text_increase", "smaller": "text_decrease", "light": "highlight", "sort": "swap_vert", "send": "send-fill", "mistake": "flag-fill", "repeat": "repeat", "film": "movie",
}

def main() -> None:
    src = Path(sys.argv[1])
    OUT.mkdir(parents=True, exist_ok=True)
    for ours, theirs in ICONS.items():
        d = re.search(r'\bd="([^"]+)"', (src / f"{theirs}.svg").read_text())[1]
        mirror = ' android:autoMirrored="true"' if ours in ("back", "right", "undo", "send") else ""
        (OUT / f"i_{ours}.xml").write_text(
            f'<vector xmlns:android="http://schemas.android.com/apk/res/android" android:width="24dp" android:height="24dp" android:viewportWidth="960" android:viewportHeight="960" android:tint="?android:attr/textColorPrimary"{mirror}>\n'
            f'    <group android:translateY="960"><path android:fillColor="#FF000000" android:pathData="{d}" /></group>\n</vector>\n')


if __name__ == "__main__":
    main()
