"""
Chrome DevTools Protocol (CDP) helpers shared by the Playwright scrapers (reddit, skool).

The scrapers attach to one persistent, logged-in Chrome on port 9222 instead of
launching their own browser, starting it detached if it isn't running yet.
Chrome is left running afterwards; each scraper only closes its own tab.
"""

import asyncio
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import time
import urllib.request
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any, Dict, Optional

from playwright.async_api import BrowserContext, Page, async_playwright

# The logged-in Chrome profile every browser automation shares. PHANTOM_CDP_PROFILE overrides it.
PROFILE_DIR = Path(os.environ.get("PHANTOM_CDP_PROFILE") or Path.home() / "Desktop" / "browser-profiles" / "p9222").expanduser()
CDP_PORT = 9222

# Tabs a scraper may take over instead of opening a new one (see get_clean_page)
BLANK_PAGE_URLS = ("about:blank", "chrome://newtab/", "chrome://new-tab-page/")

# Tabs get the shared window's size, which can be tiny. Below this, sites cover their own buttons and
# don't load their lists, so the tab is laid out at PAGE_SIZE instead.
MIN_PAGE_SIZE = (1000, 700)
PAGE_SIZE = (1280, 900)

STEALTH_INIT_SCRIPT = """
(() => {
    // 1. Mask navigator.webdriver (undefined, as in a Chrome that isn't automated)
    try {
        Object.defineProperty(navigator, 'webdriver', {
            get: () => undefined,
            configurable: true,
        });
    } catch (_) {}

    // 2. Clean up any CDC/CDP artifact signatures
    for (const key of Object.getOwnPropertyNames(window)) {
        if (key.startsWith('cdc_') || key.startsWith('$cdc_')) {
            delete window[key];
        }
    }

    // 3. Ensure the window.chrome object exists with standard properties
    if (!window.chrome) {
        window.chrome = {};
    }
    if (!window.chrome.app) {
        window.chrome.app = {
            isInstalled: false,
            InstallState: { DISABLED: "disabled", INSTALLED: "installed", NOT_INSTALLED: "not_installed" },
            RunningState: { CANNOT_RUN: "cannot_run", READY_TO_RUN: "ready_to_run", RUNNING: "running" }
        };
    }
    if (!window.chrome.runtime) {
        window.chrome.runtime = {
            id: undefined,
            connect: function() {},
            sendMessage: function() {},
            OnInstalledReason: { CHROME_UPDATE: "chrome_update", INSTALL: "install", SHARED_MODULE_UPDATE: "shared_module_update", UPDATE: "update" },
            OnRestartRequiredReason: { APP_UPDATE: "app_update", OS_UPDATE: "os_update", PERIODIC: "periodic" },
            PlatformArch: { ARM: "arm", ARM64: "arm64", MIPS: "mips", MIPS64: "mips64", X86_32: "x86-32", X86_64: "x86-64" },
            PlatformNaclArch: { ARM: "arm", MIPS: "mips", MIPS64: "mips64", X86_32: "x86-32", X86_64: "x86-64" },
            PlatformOs: { ANDROID: "android", CROS: "cros", LINUX: "linux", MAC: "mac", OPENBSD: "openbsd", WIN: "win" },
            RequestUpdateCheckStatus: { NO_UPDATE: "no_update", THROTTLED: "throttled", UPDATE_AVAILABLE: "update_available" }
        };
    }
    if (!window.chrome.loadTimes) {
        window.chrome.loadTimes = function() {};
    }
    if (!window.chrome.csi) {
        window.chrome.csi = function() {};
    }

    // 4. Fix permissions query for notifications
    if (navigator.permissions && navigator.permissions.query) {
        const originalQuery = navigator.permissions.query.bind(navigator.permissions);
        navigator.permissions.query = (parameters) => {
            if (parameters && parameters.name === 'notifications') {
                return Promise.resolve({
                    state: typeof Notification !== 'undefined' && Notification.permission === 'granted' ? 'granted' : 'prompt',
                    name: 'notifications',
                    onchange: null,
                    addEventListener: () => {},
                    removeEventListener: () => {},
                    dispatchEvent: () => false,
                });
            }
            return originalQuery(parameters);
        };
    }
})();
"""


def find_chrome_executable() -> str:
    """Locates the system Google Chrome binary."""
    for binary in ("google-chrome-stable", "google-chrome", "chromium-browser", "chromium"):
        path = shutil.which(binary)
        if path:
            return path
    raise FileNotFoundError("Google Chrome executable not found on system PATH.")


def cdp_version_info(port: int = CDP_PORT, timeout: float = 1.0) -> Optional[Dict[str, Any]]:
    """Chrome's /json/version response on ``port``, or None if nothing answers there."""
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/json/version",
            headers={"User-Agent": "Playwright-CDP-Client"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")) if resp.status == 200 else None
    except (OSError, ValueError):
        # Nothing listening on the port (yet), or not a CDP endpoint
        return None


def is_cdp_ready(port: int = CDP_PORT) -> bool:
    """Checks if the Chrome CDP endpoint is responding."""
    return cdp_version_info(port) is not None


def profile_lock_pid(profile_path: Path) -> Optional[int]:
    """The PID in the profile's SingletonLock (a symlink to "hostname-PID") if that process is alive, else None."""
    try:
        pid = int(os.readlink(profile_path / "SingletonLock").rsplit("-", 1)[1])
        os.kill(pid, 0)
    except (OSError, ValueError, IndexError):
        # No lock, an unreadable one, or its process is gone
        return None
    return pid


def cleanup_stale_locks(profile_path: Path) -> None:
    """Removes dangling singleton locks if Chrome crashed or was killed. Leaves them if their Chrome is alive."""
    if profile_lock_pid(profile_path) is not None:
        return
    for lock in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        target = profile_path / lock
        try:
            if target.is_symlink() or target.is_file():
                target.unlink(missing_ok=True)
            elif target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
        except OSError:
            pass


@contextmanager
def _launch_lock(profile_path: Path):
    """An exclusive flock per profile, so scrapers starting together launch one Chrome between them."""
    name = hashlib.sha1(str(profile_path).encode()).hexdigest()[:12]
    # Per-user directory, not the shared /tmp, so another account can't pre-create or hijack the lock file
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    lock_dir = Path(runtime_dir) if runtime_dir and os.access(runtime_dir, os.W_OK) else Path.home() / ".cache" / "phantom"
    lock_dir.mkdir(parents=True, exist_ok=True)
    with open(lock_dir / f"phantom-chrome-{name}.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _wait_for_cdp(port: int, attempts: int) -> Optional[Dict[str, Any]]:
    for _ in range(attempts):
        time.sleep(0.25)
        info = cdp_version_info(port)
        if info is not None:
            return info
    return None


def ensure_chrome_cdp(profile_path: Path = PROFILE_DIR, port: int = CDP_PORT, headless: bool = False) -> str:
    """
    Ensures Chrome is running with CDP enabled, auto-launching it if not, and returns
    its WebSocket debugger URL (which avoids Node's legacy url.parse() on http:// URLs).
    """
    info = cdp_version_info(port)
    if info is None:
        profile_path = profile_path.resolve()
        profile_path.mkdir(parents=True, exist_ok=True)
        with _launch_lock(profile_path):
            # Another scraper may have launched Chrome while this one waited for the lock
            info = cdp_version_info(port)
            if info is None:
                info = _launch_chrome(profile_path, port, headless)

    return info.get("webSocketDebuggerUrl") or f"http://127.0.0.1:{port}"


def _launch_chrome(profile_path: Path, port: int, headless: bool) -> Dict[str, Any]:
    pid = profile_lock_pid(profile_path)
    if pid is not None:
        # A live Chrome owns this profile but isn't answering yet (still starting). Never start a second one on it.
        info = _wait_for_cdp(port, 40)
        if info is None:
            raise RuntimeError(
                f"Chrome (pid {pid}) already has {profile_path} open but isn't serving CDP on port {port}. "
                "Close it, or start it with --remote-debugging-port."
            )
        return info
    cleanup_stale_locks(profile_path)

    cmd = [
        find_chrome_executable(),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_path}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-blink-features=AutomationControlled",
        "--password-store=basic",
        # Keep pages running while the window is covered or unfocused (tabs open in the background)
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-background-timer-throttling",
    ]
    if headless:
        cmd.extend(["--headless=new", "--disable-gpu"])
    else:
        # No window at startup: a new window takes the user's focus. Tabs open later in the background.
        cmd.append("--no-startup-window")

    # Launch Chrome as an independent detached background process
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    # Wait for the CDP endpoint to become ready
    info = _wait_for_cdp(port, 40)
    if info is None:
        raise RuntimeError(f"Failed to start Chrome with remote debugging on port {port}")
    return info


async def get_cdp_browser_context(
    playwright,
    profile_path: Path = PROFILE_DIR,
    port: int = CDP_PORT,
    headless: bool = False,
) -> BrowserContext:
    """Connects Playwright to the live Chrome CDP instance and applies stealth scripts."""
    ws_endpoint = ensure_chrome_cdp(profile_path=profile_path, port=port, headless=headless)
    browser = await playwright.chromium.connect_over_cdp(ws_endpoint)

    context = browser.contexts[0] if browser.contexts else await browser.new_context()
    # Context init scripts also cover its existing pages and every page opened later
    await context.add_init_script(STEALTH_INIT_SCRIPT)
    return context


async def new_background_page(context: BrowserContext) -> Page:
    """Open a new tab without activating it, so Chrome never raises its window or steals focus.

    Playwright's `context.new_page()` makes the tab active and Chrome activates its window, which on
    GNOME takes focus from whatever the user is working in. Every tab in the shared profile Chrome
    must be opened through here. The tab is matched by CDP target id because other programs open
    tabs in the same Chrome at the same time. (Same helper as browserllm's providers/browser_utils.py.)
    """
    browser = context.browser
    if browser is None:
        return await context.new_page()

    async def target_id(page: Page) -> Optional[str]:
        try:
            cdp = await context.new_cdp_session(page)
        except Exception:
            return None
        try:
            return (await cdp.send("Target.getTargetInfo"))["targetInfo"]["targetId"]
        except Exception:
            return None
        finally:
            try:
                await cdp.detach()
            except Exception:
                pass

    arrived: "asyncio.Queue[Page]" = asyncio.Queue()
    context.on("page", arrived.put_nowait)
    known = set(context.pages)
    session = await browser.new_browser_cdp_session()
    try:
        result = await session.send("Target.createTarget", {"url": "about:blank", "background": True})
        wanted = result["targetId"]
        candidates = [p for p in context.pages if p not in known]
        deadline = time.monotonic() + 15
        while True:
            for page in candidates:
                known.add(page)
                if await target_id(page) == wanted:
                    return page
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("Chrome opened a background tab but Playwright never saw it.")
            try:
                page = await asyncio.wait_for(arrived.get(), timeout=remaining)
            except asyncio.TimeoutError:
                candidates = []
                continue
            candidates = [page] if page not in known else []
    finally:
        context.remove_listener("page", arrived.put_nowait)
        try:
            await session.detach()
        except Exception:
            pass


async def get_clean_page(context: BrowserContext, reuse_blank: bool = False) -> Page:
    """
    A tab for this scraper: a new one, so concurrent scrapers never share a tab, or
    with ``reuse_blank`` an existing blank tab if there is one.
    """
    if reuse_blank:
        for page in context.pages:
            if page.url in BLANK_PAGE_URLS:
                return page
    return await new_background_page(context)


async def ensure_page_size(page: Page) -> None:
    """
    Lays the tab out at a workable size if the shared Chrome's window is too small. Only this tab is
    affected, until we disconnect; the window itself isn't resized or raised.
    """
    width, height = await page.evaluate("[innerWidth, innerHeight]")
    if width >= MIN_PAGE_SIZE[0] and height >= MIN_PAGE_SIZE[1]:
        return
    # The override lasts as long as this session, so it isn't detached
    cdp = await page.context.new_cdp_session(page)
    await cdp.send("Emulation.setDeviceMetricsOverride", {
        "width": max(width, PAGE_SIZE[0]), "height": max(height, PAGE_SIZE[1]), "deviceScaleFactor": 0, "mobile": False,
    })


@asynccontextmanager
async def scraper_page(
    headless: bool = False,
    port: int = CDP_PORT,
    profile_dir: Optional[Path] = None,
    reuse_blank: bool = False,
):
    """
    Playwright attached to the shared Chrome, yielding one tab for the caller's work. The tab is
    closed afterwards (even on errors) and Chrome is left running.
    """
    async with async_playwright() as playwright:
        context = await get_cdp_browser_context(
            playwright, profile_path=profile_dir or PROFILE_DIR, port=port, headless=headless
        )
        page = await get_clean_page(context, reuse_blank=reuse_blank)
        try:
            await ensure_page_size(page)
            yield page
        finally:
            try:
                await page.close()
            except Exception:
                # The tab or browser is already gone
                pass
