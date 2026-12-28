#!/usr/bin/python3
"""
The Phantom window and tray icon. Runs on the SYSTEM Python (PyGObject + WebKitGTK), not in the
repo's venv, so it imports only the standard library and gi.

  phantom_shell.py [route]      open the window (at a page route such as "#/videos")
  phantom_shell.py --tray       start in the tray only (login autostart)
  phantom_shell.py --quit       close the running window and tray
  phantom_shell.py --status     say whether the engine and the window are running
  --dev                         allow the web inspector

Closing the window destroys the web view, so its web process exits and gives the memory back.
"""

import html
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

PORT = int(os.environ.get("PHANTOM_APP_PORT") or 8765)
ORIGIN = f"http://127.0.0.1:{PORT}"
APP_ID = os.environ.get("PHANTOM_APP_ID") or "dev.phantom.App"
SERVICE = "phantom-app.service"
SHELL_DIR = Path(__file__).resolve().parent
CONFIG_DIR = Path(os.environ.get("PHANTOM_APP_CONFIG_DIR") or Path.home() / ".config" / "phantom").expanduser()
SIZE_FILE = CONFIG_DIR / "window.json"
DARK = "#0e1213"
TRAY_EVERY = 120
START_WAIT = 20

PAGE = """<!doctype html><meta charset="utf-8"><title>Phantom</title>
<style>html,body{height:100%%;margin:0;background:%s;color:#e8e6e1;font:15px/1.6 system-ui,sans-serif}
body{display:grid;place-items:center}main{max-width:34rem;padding:2rem}h1{font-size:1.3rem}
code{background:#22282b;padding:.15em .4em;border-radius:4px;user-select:all}a{color:#f2cb57}</style>
<main><h1>%s</h1>%s</main>"""


def page(title: str, body: str) -> str:
    return PAGE % (DARK, html.escape(title), body)


ERROR_BODY = f"""<p>The Phantom engine did not answer on port {PORT}.</p>
<p>Start it: <code>systemctl --user restart phantom-app</code></p>
<p>See why it stopped: <code>journalctl --user -u phantom-app -n 50</code></p>
<p>Not set up yet: <code>phantom app install</code></p>
<p><a href="{ORIGIN}/">Try again</a></p>"""


def route_url(route: str) -> str:
    """A page route ("videos", "/videos", "#/videos/name") as an address on the engine."""
    route = (route or "").strip()
    if not route or route == "/":
        return ORIGIN + "/"
    if route.startswith("/#"):
        route = route[1:]
    if not route.startswith("#"):
        route = "#/" + route.lstrip("/")
    return f"{ORIGIN}/{route}"


def may_load(uri: str) -> bool:
    """Whether the window itself may show this address."""
    if uri in ("about:blank", ""):
        return True
    if uri.startswith("blob:"):
        uri = uri[5:]
    parts = urlsplit(uri)
    return parts.scheme == "http" and parts.netloc == f"127.0.0.1:{PORT}"


def open_outside(uri: str) -> None:
    # Web and mail links only: xdg-open on a file or custom scheme could start a program.
    if urlsplit(uri).scheme in ("http", "https", "mailto"):
        subprocess.Popen(["xdg-open", uri], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


def fetch_state(timeout: float = 3) -> dict | None:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a web proxy
        with opener.open(f"{ORIGIN}/api/state", timeout=timeout) as response:
            return json.load(response)
    except (OSError, ValueError, urllib.error.URLError):
        return None


def engine_up(timeout: float = 2) -> bool:
    return fetch_state(timeout) is not None


def start_engine(wait: float = START_WAIT) -> bool:
    if engine_up():
        return True
    try:
        if subprocess.run(["systemctl", "--user", "start", SERVICE], capture_output=True, timeout=15).returncode:
            return False
    except (OSError, subprocess.TimeoutExpired):
        return False
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if engine_up(1):
            return True
        time.sleep(0.5)
    return False


def load_size() -> tuple[int, int, bool]:
    try:
        saved = json.loads(SIZE_FILE.read_text())
        return max(640, int(saved["width"])), max(480, int(saved["height"])), bool(saved.get("maximized"))
    except (OSError, ValueError, KeyError, TypeError):
        return 1280, 820, False


def save_size(width: int, height: int, maximized: bool) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SIZE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"width": width, "height": height, "maximized": maximized}))
        os.replace(tmp, SIZE_FILE)
    except OSError:
        pass


def print_status() -> int:
    state = fetch_state()
    if state:
        machine = state.get("machine", {})
        print(f"Engine: running on {ORIGIN} ({machine.get('role', '?')}, {machine.get('name', '?')})")
        if peer := machine.get("peer"):
            print(f"{peer.get('name')}: {'online' if peer.get('online') else 'offline'}, "
                  f"last sync {peer.get('last_sync') or 'never'}, {peer.get('conflicts', 0)} conflict(s)")
            for label, key in (("Problem", "problem"), ("Conflict", "conflict_files"), ("Deleted", "deleted")):
                values = peer.get(key) or []
                for value in [values] if isinstance(values, str) else values:
                    print(f"  {label}: {value}")
        print(f"Today: {state.get('counts', {}).get('today', 0)}")
    else:
        print(f"Engine: not running (systemctl --user status {SERVICE})")
    return 0 if state else 1


# The tray and the window are two processes: the tray never loads WebKit, so with the window
# closed all of the web engine's memory is back. Each is single-instance (a Gtk.Application).

def load_gtk():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gio, GLib, Gtk
    return gi, Gdk, Gio, GLib, Gtk


def indicator_library(gi):
    for name in ("AyatanaAppIndicator3", "AppIndicator3"):
        try:
            gi.require_version(name, "0.1")
            return getattr(__import__("gi.repository", fromlist=[name]), name)
        except (ValueError, ImportError, AttributeError):
            continue
    return None


def spawn(*args: str) -> None:
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *args], stdin=subprocess.DEVNULL,
                     start_new_session=True)


def run_tray(argv: list[str]) -> int:
    gi, _Gdk, Gio, GLib, Gtk = load_gtk()
    library = indicator_library(gi)
    if not library:
        return 0  # no tray on this desktop: nothing needs to stay running

    class Tray(Gtk.Application):
        def __init__(self):
            super().__init__(application_id=f"{APP_ID}.Tray", flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
            self.indicator = self.count_item = None

        def do_command_line(self, command_line):
            if "--quit" in command_line.get_arguments()[1:]:
                self.quit()
            elif not self.indicator:
                self.make()
                self.hold()
            return 0

        def make(self) -> None:
            menu = Gtk.Menu()
            opened = Gtk.MenuItem(label="Open")
            opened.connect("activate", lambda _i: spawn())
            self.count_item = Gtk.MenuItem(label="Today")
            self.count_item.connect("activate", lambda _i: spawn("#/"))
            quit_item = Gtk.MenuItem(label="Quit")
            quit_item.connect("activate", lambda _i: (spawn("--quit-window"), self.quit()))
            for item in (opened, self.count_item, quit_item):
                menu.append(item)
            menu.show_all()
            category = library.IndicatorCategory.APPLICATION_STATUS
            self.indicator = library.Indicator.new("phantom", "phantom", category)
            if (SHELL_DIR / "phantom.svg").is_file():
                self.indicator.set_icon_theme_path(str(SHELL_DIR))
            self.indicator.set_title("Phantom")
            self.indicator.set_status(library.IndicatorStatus.ACTIVE)
            self.indicator.set_menu(menu)
            self.update_count()
            GLib.timeout_add_seconds(TRAY_EVERY, self.update_count)

        def update_count(self) -> bool:
            def work():
                state = fetch_state()
                count = state.get("counts", {}).get("today") if state else None
                text = "Today: engine off" if count is None else \
                    "Today: nothing waiting" if not count else f"Today: {count} waiting"
                GLib.idle_add(lambda: self.count_item.set_label(text) and False)

            threading.Thread(target=work, daemon=True).start()
            return True

    return Tray().run([sys.argv[0], *argv])


def run_window(argv: list[str]) -> int:
    gi, Gdk, Gio, GLib, Gtk = load_gtk()
    gi.require_version("WebKit2", "4.1")
    from gi.repository import WebKit2

    dark = Gdk.RGBA()
    dark.parse(DARK)

    class Shell(Gtk.Application):
        def __init__(self):
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
            self.window = self.view = None
            self.dev = False
            self.size = load_size()

        def do_startup(self):
            Gtk.Application.do_startup(self)
            GLib.set_prgname("phantom")
            settings = Gtk.Settings.get_default()
            if settings:
                settings.set_property("gtk-application-prefer-dark-theme", True)
            css = Gtk.CssProvider()
            css.load_from_data(f"window.phantom {{ background: {DARK}; }}".encode())
            Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css,
                                                     Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        def do_command_line(self, command_line):
            args = command_line.get_arguments()[1:]
            if "--quit-window" in args:
                self.close_window()
                return 0
            self.dev = self.dev or "--dev" in args
            route = next((a for a in args if not a.startswith("--")), "")
            first = not self.window
            self.open(route)
            if first:
                spawn("--tray")  # does nothing when the tray is already there
            return 0

        # --- window ------------------------------------------------------------------------

        def open(self, route: str = "") -> None:
            """Only ever called because he asked: this is the one place the window is raised."""
            if self.window:
                if route:
                    self.view.load_uri(route_url(route))
                self.window.present()
                return
            width, height, maximized = self.size
            window = Gtk.ApplicationWindow(application=self, title="Phantom")
            window.get_style_context().add_class("phantom")
            window.set_default_size(width, height)
            window.set_icon_name("phantom")
            if maximized:
                window.maximize()
            view = self.make_view()
            window.add(view)
            window.connect("delete-event", lambda *_: (self.close_window(), True)[1])
            window.connect("configure-event", self.remember_size)
            window.connect("window-state-event", self.remember_state)
            self.window, self.view = window, view
            view.load_html(page("Starting Phantom", ""), None)
            window.show_all()
            window.present()
            threading.Thread(target=self.connect_engine, args=(view, route_url(route)), daemon=True).start()

        def connect_engine(self, view, url: str) -> None:
            up = start_engine()

            def show():
                if view is self.view:  # not closed in the meantime
                    if up:
                        view.load_uri(url)
                    else:
                        view.load_html(page("Phantom is not running", ERROR_BODY), None)
                return False

            GLib.idle_add(show)

        def make_view(self):
            context = WebKit2.WebContext.new_ephemeral() if os.environ.get("PHANTOM_SHELL_EPHEMERAL") \
                else WebKit2.WebContext.get_default()
            # One view, never navigating away: keep no spare processes or page caches around.
            context.set_cache_model(WebKit2.CacheModel.DOCUMENT_VIEWER)
            view = WebKit2.WebView.new_with_context(context)
            view.set_background_color(dark)
            settings = view.get_settings()
            settings.set_enable_developer_extras(self.dev)
            settings.set_enable_page_cache(False)
            settings.set_javascript_can_access_clipboard(True)
            settings.set_media_playback_requires_user_gesture(True)
            # Hardware video decoding is left to GStreamer (gst-plugin-va); nothing here turns it off.
            view.connect("decide-policy", self.decide_policy)
            view.connect("create", self.create_window)
            view.connect("load-failed", self.load_failed)
            view.connect("permission-request", lambda _view, request: (request.deny(), True)[1])
            view.connect("web-process-terminated", self.web_process_died)
            if not self.dev:
                view.connect("context-menu", lambda *_: True)
            return view

        def decide_policy(self, _view, decision, kind):
            if kind == WebKit2.PolicyDecisionType.RESPONSE:
                return False
            action = decision.get_navigation_action()
            uri = action.get_request().get_uri()
            new_window = kind == WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION
            if may_load(uri) and not new_window:
                return False
            decision.ignore()
            # A page that redirects by itself must not open the browser; a click or target=_blank may.
            if new_window or action.is_user_gesture():
                open_outside(uri)
            return True

        def create_window(self, _view, action):
            """window.open(): no second web view, the address goes to the browser."""
            open_outside(action.get_request().get_uri())
            return None

        def load_failed(self, view, _event, uri, error):
            if may_load(uri) and not error.matches(WebKit2.NetworkError.quark(), WebKit2.NetworkError.CANCELLED):
                view.load_html(page("Phantom is not running", ERROR_BODY), None)
                return True
            return False

        def web_process_died(self, view, _reason):
            if view is self.view:
                view.load_html(page("The page stopped", f'<p><a href="{ORIGIN}/">Load it again</a></p>'), None)

        def remember_size(self, window, _event):
            if not window.is_maximized():
                width, height = window.get_size()
                self.size = (width, height, False)
            return False

        def remember_state(self, _window, event):
            maximized = bool(event.new_window_state & Gdk.WindowState.MAXIMIZED)
            self.size = (self.size[0], self.size[1], maximized)
            return False

        def close_window(self) -> None:
            if not self.window:
                return
            save_size(*self.size)
            window, view = self.window, self.view
            self.window = self.view = None
            view.try_close()
            window.remove(view)
            view.destroy()
            window.destroy()

    return Shell().run([sys.argv[0], *argv])


def main() -> int:
    argv = sys.argv[1:]
    if "--status" in argv:
        return print_status()
    if "--help" in argv or "-h" in argv:
        print(__doc__.strip())
        return 0
    try:
        if "--tray" in argv:
            return run_tray(argv)
        if "--quit" in argv:
            run_tray(["--quit"])
            return run_window(["--quit-window"])
        return run_window(argv)
    except (ImportError, ValueError) as e:
        print(f"The window needs PyGObject and WebKitGTK ({e}).\n"
              "Install: sudo pacman -S --needed python-gobject webkit2gtk-4.1", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
