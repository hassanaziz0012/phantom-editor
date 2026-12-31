"""phantom edit drive-desktop: a bad steps file is refused before the mouse moves, and whatever happens during a run the
recording is stopped, the mouse released and the app put back. (No test here touches the real desktop.)"""

import pytest

from video_editing import drive_desktop as dd

SIZE = (1920, 1080)


def test_keys():
    assert dd.key_events("ctrl+c") == ["29:1", "46:1", "46:0", "29:0"]
    assert dd.key_events("ctrl+plus") == ["29:1", "42:1", "13:1", "13:0", "42:0", "29:0"]
    assert dd.key_events("0") == ["11:1", "11:0"] and dd.key_events("f10") == ["68:1", "68:0"] and dd.key_events("m") == ["50:1", "50:0"]
    with pytest.raises(dd.DesktopError):
        dd.key_events("ctrl+banana")


@pytest.mark.parametrize("steps", [
    [], [["jump", 1]], [["click", 5]], [["click", 1920, 5]], [["move", -1, 5]], [["key", "hyper+x"]], [["stop"]],
    [["record", "a.mp4", [0, 0, 100, 100]], ["record", "b.mp4", [0, 0, 100, 100]]], [["record", "a.mp4", [1900, 0, 100, 100]]],
    [["shot", "../a.png"]], [["shot", "a.jpg"]], [["drag", 1, 1, 5000, 1]]])
def test_bad_files_are_refused(steps):
    with pytest.raises(dd.DesktopError):
        dd.check_plan({"window": "x", "steps": steps}, SIZE)


def test_a_good_file():
    dd.check_plan({"window": "Editor", "cover": [[0, 0, 10, 10]], "restore": [["key", "ctrl+0"]],
                   "steps": [["shot", "a.png"], ["record", "a.mp4", [0, 0, 640, 360]], ["click", 5, 5], ["click"], ["scroll", -3], ["stop"]]}, SIZE)


def test_input_needs_a_window():
    with pytest.raises(dd.DesktopError, match="window"):
        dd.check_plan({"steps": [["type", "hi"]]}, SIZE)
    dd.check_plan({"steps": [["shot", "a.png"]]}, SIZE)


@pytest.mark.parametrize("active", [None, "claude | New session"])
def test_nothing_is_sent_to_another_window(monkeypatch, tmp_path, active):
    sent = []
    monkeypatch.setattr(dd, "Pointer", lambda size: type("P", (), {"close": lambda s: None, "click": lambda s, *a: sent.append(a)})())
    monkeypatch.setattr(dd, "ydotool", lambda *a: sent.append(a))
    monkeypatch.setattr(dd, "active_window", lambda: active)
    with pytest.raises(dd.DesktopError, match="does not have the focus"):
        dd.drive({"window": "Text Editor", "steps": [["type", "secret"]], "restore": [["key", "ctrl+0"]]}, None, SIZE, str(tmp_path))
    assert sent == []


def test_bars_follow_the_area():
    assert dd.bars([[100, 100, 50, 50], [500, 500, 10, 10]], (120, 90, 200, 200)) == ["drawbox=x=0:y=10:w=30:h=50:color=0x2b2b2b:t=fill"]


def test_a_crash_still_puts_everything_back(monkeypatch, tmp_path):
    log = []

    class Pointer:
        def __init__(self, size): self.x = self.y = 0
        def move(self, *a): log.append("move")
        def click(self, *a): raise OSError("device gone")
        def close(self): log.append("released")

    class Rec:
        def __init__(self, b, raw, area): self.t0, self.file = 0, raw
        def stop(self): log.append("stopped"); return 1.0
    monkeypatch.setattr(dd, "Pointer", Pointer)
    monkeypatch.setattr(dd, "Recording", Rec)
    monkeypatch.setattr(dd, "ffmpeg", lambda *a: None)
    monkeypatch.setattr(dd, "ydotool", lambda *a: log.append(a[0]))
    with pytest.raises(dd.DesktopError, match="device gone"):
        dd.drive({"steps": [["record", "a.mp4", [0, 0, 64, 64]], ["click", 5, 5], ["type", "never"]], "restore": [["key", "ctrl+0"]]},
                 None, SIZE, str(tmp_path))
    assert log == ["move", "stopped", "key", "released"]
