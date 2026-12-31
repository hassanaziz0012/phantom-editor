#!/usr/bin/python3
"""Drive the real desktop from a steps file and get clean screenshots and recordings of any app (GNOME on Wayland).

    phantom edit drive-desktop steps.json --out <folder> --user-ok
    phantom edit drive-desktop --info            screen size, and whether everything needed is there (touches nothing)

It moves the user's real mouse and types on their real keyboard, so ask the user every time and pass --user-ok only after
a yes. Nobody else can use the computer while it runs. For websites use broll_kit's record.py instead: it needs no desktop.

steps.json (all positions are screen pixels, from the top left):
  {"window":  "Text Editor",           part of the app name or title that must have the focus before every click, key or text
   "cover":   [[x, y, w, h], ...],     solid bars over private spots, in every shot and recording (blur is readable: not offered)
   "steps":   [...],                   run in order
   "restore": [...]}                   always run at the end, also after a crash: put the app back (["key", "ctrl+0"], ...)
Steps:
  ["move", x, y, s]        glide there in s seconds (0.6)      ["click", x, y]   glide (if given) and click; also "doubleclick", "rightclick"
  ["drag", x0, y0, x1, y1, s]                                  ["scroll", n]     n wheel notches down (negative: up)
  ["type", "text", ms]     ms per character (70)               ["key", "ctrl+shift+t"]
  ["wait", s]                                                  ["shot", "name.png", [x, y, w, h]]   the area is optional
  ["record", "name.mp4", [x, y, w, h]]   start recording an area (30 fps, with the pointer)   ["stop"]   end it
Prints when each step starts in the current recording, so scenes can be timed to it. Every recording also gets
<name>.sheet.jpg (12 frames): look at that, not at the video, to check it for private things.

Input stops at once when another window has the focus. Some apps (Electron, Chrome) don't tell which window is active: for
those use "window": "unchecked", and only after a shot taken just before shows the app in front.

How to work: 1. a run with only a "shot" of the whole screen: look at it, see that the app is in front (not the overview or
another window), pick coordinates; 2. zoom the app in (ctrl+plus) for sharper
footage and put the zoom back in "restore"; 3. record small areas that leave out sidebars, names and notifications;
4. look at the sheet; cover what is private and run again, then delete shots that show it.
"""

import argparse
import fcntl
import glob
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import time

RUNTIME = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
SOCKET = os.environ.get("YDOTOOL_SOCKET") or os.path.join(RUNTIME, ".ydotool_socket")
KEYS = dict(esc=1, minus=12, equal=13, plus=13, backspace=14, tab=15, enter=28, ctrl=29, semicolon=39, apostrophe=40, grave=41, shift=42,
            backslash=43, comma=51, period=52, slash=53, alt=56, space=57, capslock=58, home=102, up=103, pageup=104, left=105, right=106,
            end=107, down=108, pagedown=109, insert=110, delete=111, super=125, print=99, bracketleft=26, bracketright=27)
KEYS.update({c: n for row, first in (("1234567890", 2), ("qwertyuiop", 16), ("asdfghjkl", 30), ("zxcvbnm", 44)) for n, c in enumerate(row, first)})
KEYS.update({"f%d" % i: 58 + i for i in range(1, 11)}, f11=87, f12=88)
# step name: (fewest, most) arguments
STEPS = dict(move=(2, 3), click=(0, 2), doubleclick=(0, 2), rightclick=(0, 2), drag=(4, 5), scroll=(1, 1), type=(1, 2), key=(1, 1), wait=(1, 1),
             shot=(1, 2), record=(2, 2), stop=(0, 0))
LEFT, RIGHT = 0x110, 0x111
INPUT = ("click", "doubleclick", "rightclick", "drag", "scroll", "type", "key")


class DesktopError(Exception):
    pass


# ---------------------------------------------------------------- the steps file
def key_events(combo):
    """'ctrl+shift+t' -> ydotool's press / release list."""
    codes = []
    for name in combo.lower().split("+"):
        if name not in KEYS:
            raise DesktopError("unknown key '%s' in '%s' (known: %s)" % (name, combo, " ".join(sorted(KEYS))))
        codes.append(KEYS[name])
    if combo.lower().split("+")[-1] == "plus" and KEYS["shift"] not in codes:
        codes.insert(-1, KEYS["shift"])
    return ["%d:1" % c for c in codes] + ["%d:0" % c for c in reversed(codes)]


def check_plan(plan, size):
    """The whole file is checked before the mouse moves: a typo must not stop it halfway through someone's app."""
    if isinstance(plan, list):
        plan = {"steps": plan}
    unknown = set(plan) - {"window", "cover", "steps", "restore"}
    if unknown:
        raise DesktopError("unknown entries in the steps file: %s" % ", ".join(sorted(unknown)))
    w, h = size

    def area(a, what):
        if len(a) != 4 or a[0] < 0 or a[1] < 0 or a[2] < 2 or a[3] < 2 or a[0] + a[2] > w or a[1] + a[3] > h:
            raise DesktopError("%s: area %s is not inside the %dx%d screen" % (what, a, w, h))
    for a in plan.get("cover", []):
        area(a, "cover")
    for part in ("steps", "restore"):
        recording = False
        for i, st in enumerate(plan.get(part, [])):
            what = "%s[%d] %s" % (part, i, json.dumps(st))
            if not st or st[0] not in STEPS or not STEPS[st[0]][0] <= len(st) - 1 <= STEPS[st[0]][1]:
                raise DesktopError("%s: not a step (see --help)" % what)
            if st[0] in ("click", "doubleclick", "rightclick") and len(st) == 2:
                raise DesktopError("%s: needs x and y, or neither" % what)
            points = {"move": [st[1:3]], "drag": [st[1:3], st[3:5]]}.get(st[0], [st[1:3]] if "click" in st[0] and len(st) == 3 else [])
            if any(not (0 <= x < w and 0 <= y < h) for x, y in points):
                raise DesktopError("%s: outside the %dx%d screen" % (what, w, h))
            if st[0] == "key":
                key_events(st[1])
            if st[0] in ("shot", "record"):
                if os.path.basename(st[1]) != st[1] or not st[1].endswith(".png" if st[0] == "shot" else ".mp4"):
                    raise DesktopError("%s: the name must be a plain file name ending in %s" % (what, ".png" if st[0] == "shot" else ".mp4"))
                if len(st) > 2:
                    area(st[2], what)
            if (st[0] == "record" and recording) or (st[0] == "stop" and not recording) or (st[0] == "record" and part == "restore"):
                raise DesktopError("%s: record and stop must come in pairs, in steps" % what)
            recording = {"record": True, "stop": False}.get(st[0], recording)
    if any(st[0] in INPUT for part in ("steps", "restore") for st in plan.get(part, [])) and not str(plan.get("window") or "").strip():
        raise DesktopError('"window" is missing: name the app that must have the focus before anything is clicked or typed')
    if not plan.get("steps"):
        raise DesktopError("no steps")
    return plan


def bars(cover, area):
    """ffmpeg filters that paint the covered screen areas over a picture of ``area``."""
    out = []
    for x, y, w, h in cover:
        x0, y0 = max(x, area[0]), max(y, area[1])
        x1, y1 = min(x + w, area[0] + area[2]), min(y + h, area[1] + area[3])
        if x1 > x0 and y1 > y0:
            out.append("drawbox=x=%d:y=%d:w=%d:h=%d:color=0x2b2b2b:t=fill" % (x0 - area[0], y0 - area[1], x1 - x0, y1 - y0))
    return out


# ---------------------------------------------------------------- the desktop
def bus():
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio
    os.environ.setdefault("DBUS_SESSION_BUS_ADDRESS", "unix:path=%s/bus" % RUNTIME)
    return Gio.bus_get_sync(Gio.BusType.SESSION)


def call(b, name, path, method, args=None, timeout=8000):
    iface, member = method.rsplit(".", 1)
    r = b.call_sync(name, path, iface, member, args, None, 0, timeout, None)
    return r.unpack() if r else None


def screen(b):
    """(width, height) of the desktop in the pixels GNOME uses for positions (all monitors together)."""
    _, monitors, logical, props = call(b, "org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig",
                                       "org.gnome.Mutter.DisplayConfig.GetCurrentState")
    modes = {m[0][0]: next((md for md in m[1] if md[6].get("is-current")), None) for m in monitors}
    right = bottom = 0
    for x, y, scale, transform, _, outputs, _ in logical:
        mode = modes.get(outputs[0][0])
        if not mode:
            continue
        w, h = (mode[2], mode[1]) if transform % 2 else (mode[1], mode[2])
        if props.get("layout-mode", 1) == 1:    # logical layout: a scaled monitor covers fewer pixels
            w, h = round(w / scale), round(h / scale)
        right, bottom = max(right, x + w), max(bottom, y + h)
    if not right:
        raise DesktopError("GNOME reports no active monitor")
    return right, bottom


def problems(b):
    out = []
    try:
        if call(b, "org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver.GetActive")[0]:
            out.append("the screen is locked: unlock it first")
    except Exception as e:
        out.append("GNOME Shell does not answer (is someone logged in at the desktop?): %s" % e)
    if not os.access("/dev/uinput", os.W_OK):
        out.append("/dev/uinput is not writable: the pointer can't be moved")
    if not shutil.which("ydotool") or not os.path.exists(SOCKET):
        out.append("no ydotool service at %s: start it with `systemctl --user start ydotool`" % SOCKET)
    return out


def active_window():
    """'app | title' of the window with the focus, or None when no app says it has it."""
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        try:
            for j in range(app.get_child_count() if app else 0):
                w = app.get_child_at_index(j)
                if w:
                    w.clear_cache_single()
                if w and w.get_state_set().contains(Atspi.StateType.ACTIVE):
                    return "%s | %s" % (app.get_name(), w.get_name())
        except Exception:    # an app that went away or does not answer
            continue
    return None


class Pointer:
    """A virtual absolute pointer, written straight to /dev/uinput."""
    SET_EV, SET_KEY, SET_REL, SET_ABS, CREATE, DESTROY = 0x40045564, 0x40045565, 0x40045566, 0x40045567, 0x5501, 0x5502

    def __init__(self, size):
        self.f = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        for ev in (1, 2, 3):
            fcntl.ioctl(self.f, self.SET_EV, ev)
        for button in (LEFT, RIGHT):
            fcntl.ioctl(self.f, self.SET_KEY, button)
        fcntl.ioctl(self.f, self.SET_REL, 8)    # the wheel
        for axis in (0, 1):
            fcntl.ioctl(self.f, self.SET_ABS, axis)
        top = [0] * 64
        top[0], top[1] = size[0] - 1, size[1] - 1
        zero = struct.pack("64i", *[0] * 64)
        os.write(self.f, struct.pack("80sHHHHi", b"phantom-pointer", 3, 0x1234, 0x5678, 1, 0) + struct.pack("64i", *top) + zero * 3)
        fcntl.ioctl(self.f, self.CREATE)
        time.sleep(1.2)    # GNOME needs a moment to pick the new device up
        self.x, self.y = size[0] // 2, size[1] // 2
        self.held = set()

    def send(self, *events):
        for t, c, v in (*events, (0, 0, 0)):
            os.write(self.f, struct.pack("llHHi", 0, 0, t, c, v))

    def at(self, x, y):
        self.send((3, 0, int(round(x))), (3, 1, int(round(y))))
        self.x, self.y = x, y

    def move(self, x, y, s=0.6):
        x0, y0, n = self.x, self.y, max(2, int(s * 60))
        for i in range(1, n + 1):
            u = i / n
            u = u * u * (3 - 2 * u)
            self.at(x0 + (x - x0) * u, y0 + (y - y0) * u)
            time.sleep(s / n)

    def button(self, code, down):
        (self.held.add if down else self.held.discard)(code)
        self.send((1, code, int(down)))

    def click(self, code=LEFT, times=1):
        for i in range(times):
            if i:
                time.sleep(0.08)
            self.button(code, True)
            time.sleep(0.06)
            self.button(code, False)

    def scroll(self, notches):
        for _ in range(abs(int(notches))):
            self.send((2, 8, -1 if notches > 0 else 1))
            time.sleep(0.06)

    def close(self):
        for code in list(self.held):
            self.button(code, False)
        fcntl.ioctl(self.f, self.DESTROY)
        os.close(self.f)


def ydotool(*args):
    r = subprocess.run(["ydotool", *args], env=dict(os.environ, YDOTOOL_SOCKET=SOCKET), capture_output=True, text=True)
    if r.returncode:
        raise DesktopError("ydotool failed: %s" % (r.stderr or r.stdout).strip()[-300:])


def ffmpeg(*args):
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)], capture_output=True, text=True)
    if r.returncode:
        raise DesktopError("ffmpeg failed: %s" % r.stderr.strip()[-600:])


def screenshot(raw):
    """GNOME's own full-screen screenshot (Shift+Print), moved out of the user's Screenshots folder."""
    folder = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True).stdout.strip() or os.path.expanduser("~/Pictures")
    pattern = os.path.join(folder, "Screenshots", "*.png")
    before = set(glob.glob(pattern))
    ydotool("key", *key_events("shift+print"))
    size, deadline = -1, time.time() + 6
    while time.time() < deadline:
        time.sleep(0.25)
        new = sorted(set(glob.glob(pattern)) - before)
        if new:
            now = os.path.getsize(new[0])
            if now and now == size:    # written completely
                shutil.move(new[0], raw)
                return
            size = now
    raise DesktopError("no screenshot appeared in %s" % os.path.dirname(pattern))


class Recording:
    """An area recording by GNOME Shell. It ends by itself when this process dies."""
    NAME, PATH = "org.gnome.Shell.Screencast", "/org/gnome/Shell/Screencast"

    def __init__(self, b, raw, area):
        from gi.repository import GLib
        opts = {"framerate": GLib.Variant("i", 30), "draw-cursor": GLib.Variant("b", True)}
        ok, self.file = call(b, self.NAME, self.PATH, self.NAME + ".ScreencastArea", GLib.Variant("(iiiisa{sv})", (*area, raw, opts)))
        if not ok:
            raise DesktopError("GNOME would not start the recording")
        self.bus, self.t0 = b, time.time()

    def stop(self):
        call(self.bus, self.NAME, self.PATH, self.NAME + ".StopScreencast", timeout=15000)
        return time.time() - self.t0


class Session:
    def __init__(self, b, size, out, cover, window):
        self.window = window
        self.b, self.size, self.out, self.cover = b, size, out, cover
        self.rec = self.rec_name = self.rec_area = None
        self.t0 = time.time()
        self.made = []
        self.pointer = Pointer(size)

    def run(self, st):
        op, a, p = st[0], st[1:], self.pointer
        if op in INPUT and self.window != "unchecked":
            now = active_window()
            if not now or self.window.lower() not in now.lower():
                raise DesktopError("'%s' does not have the focus (%s does): nothing was sent" % (self.window, now or "an unknown window"))
        print("  %6.2f  %s" % (time.time() - (self.rec.t0 if self.rec else self.t0), json.dumps(st)), flush=True)
        if op == "move":
            p.move(*a)
        elif op in ("click", "doubleclick", "rightclick"):
            if a:
                p.move(a[0], a[1])
                time.sleep(0.12)
            p.click(RIGHT if op == "rightclick" else LEFT, 2 if op == "doubleclick" else 1)
        elif op == "drag":
            p.move(a[0], a[1])
            p.button(LEFT, True)
            time.sleep(0.1)
            p.move(a[2], a[3], a[4] if len(a) > 4 else 0.8)
            time.sleep(0.1)
            p.button(LEFT, False)
        elif op == "scroll":
            p.scroll(a[0])
        elif op == "type":
            ydotool("type", "-d", str(a[1] if len(a) > 1 else 70), "--", a[0])
        elif op == "key":
            ydotool("key", *key_events(a[0]))
        elif op == "wait":
            time.sleep(a[0])
        elif op == "shot":
            self.shot(a[0], a[1] if len(a) > 1 else [0, 0, *self.size])
        elif op == "record":
            area = [a[1][0], a[1][1], a[1][2] // 2 * 2, a[1][3] // 2 * 2]
            self.rec = Recording(self.b, os.path.join(self.out, ".raw-" + a[0]), area)
            self.rec_name, self.rec_area = a[0], area
            print("  recording %s: times from here are the video's" % a[0])
        elif op == "stop":
            self.stop()

    def shot(self, name, area):
        raw, out = os.path.join(self.out, ".raw-" + name), os.path.join(self.out, name)
        try:
            screenshot(raw)
            w = int(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width", "-of", "csv=p=0", raw],
                                   capture_output=True, text=True, check=True).stdout.strip().strip(","))
            k = w / self.size[0]    # a scaled monitor's screenshot has more pixels than positions
            scaled = lambda r: [round(v * k) for v in r]
            x, y, aw, ah = scaled(area)
            ffmpeg("-i", raw, "-vf", ",".join(["crop=%d:%d:%d:%d" % (aw, ah, x, y)] + bars([scaled(c) for c in self.cover], (x, y, aw, ah))), out)
            self.made.append(out)
        finally:
            if os.path.exists(raw):
                os.remove(raw)

    def stop(self):
        """End the recording: 30 fps, a keyframe a second (HyperFrames needs that), bars drawn in, the raw file deleted."""
        rec, self.rec = self.rec, None
        try:
            length = rec.stop()
            out = os.path.join(self.out, self.rec_name)
            ffmpeg("-i", rec.file, "-vf", ",".join(["fps=30", *bars(self.cover, self.rec_area)]), "-an", "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "14", "-pix_fmt", "yuv420p", "-g", "30", "-movflags", "+faststart", out)
            ffmpeg("-i", out, "-vf", "fps=%.5f,scale=480:-2,tile=4x3" % (12 / max(length, 0.5)), "-frames:v", "1", out[:-4] + ".sheet.jpg")
            self.made += [out, out[:-4] + ".sheet.jpg"]
        finally:
            if os.path.exists(rec.file):
                os.remove(rec.file)

    def close(self, restore):
        """Whatever happened: stop recording, let go of the mouse, put the app back."""
        errors = []
        for what, job in [("stop the recording", self.stop if self.rec else lambda: None)] + [
                ("restore %s" % json.dumps(st), lambda st=st: self.run(st)) for st in restore] + [("release the mouse", self.pointer.close)]:
            try:
                job()
            except Exception as e:
                errors.append("%s: %s" % (what, e))
        return errors


def drive(plan, b, size, out):
    os.makedirs(out, exist_ok=True)
    s, failed = Session(b, size, out, plan.get("cover", []), plan.get("window", "unchecked")), None
    try:
        for st in plan["steps"]:
            s.run(st)
    except (Exception, KeyboardInterrupt) as e:
        failed = "%s: %s" % (json.dumps(st), e or type(e).__name__)
    errors = s.close(plan.get("restore", []))
    for path in s.made:
        print(path)
    if failed:
        errors.insert(0, "stopped at " + failed)
    if errors:
        raise DesktopError("\n    ".join(errors))


def main():
    ap = argparse.ArgumentParser(prog="phantom edit drive-desktop", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("steps", nargs="?", help="the steps file")
    ap.add_argument("--out", help="folder for the shots and recordings")
    ap.add_argument("--user-ok", action="store_true", help="the user has just agreed to hand over mouse and keyboard")
    ap.add_argument("--info", action="store_true")
    a = ap.parse_args()
    signal.signal(signal.SIGTERM, signal.default_int_handler)    # a kill still restores the app
    try:
        b = bus()
        bad = problems(b)
        size = screen(b)
        if a.info:
            print("screen %dx%d; %s" % (*size, "ready" if not bad else "NOT ready: " + "; ".join(bad)))
            return
        if not a.steps or not a.out:
            raise DesktopError("give a steps file and --out (see --help)")
        plan = check_plan(json.load(open(a.steps)), size)
        if not a.user_ok:
            raise DesktopError("the steps are fine, but this takes over the user's mouse and keyboard: ask them, then add --user-ok")
        if bad:
            raise DesktopError("; ".join(bad))
        drive(plan, b, size, a.out)
    except DesktopError as e:
        sys.exit("[!] %s" % e)
    except (OSError, ValueError) as e:
        sys.exit("[!] %s: %s" % (a.steps or "desktop", e))


if __name__ == "__main__":
    main()
