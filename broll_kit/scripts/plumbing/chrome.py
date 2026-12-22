"""Which Chrome build the kit's own Playwright scripts launch."""
import glob, os, re


def chrome_path(pw):
    """None = Playwright's own browser. When that build isn't downloaded (playwright was updated), the newest
    headless shell already in its cache; BROLL_CHROME overrides both."""
    if os.environ.get('BROLL_CHROME'):
        return os.environ['BROLL_CHROME']
    if os.path.exists(pw.chromium.executable_path):
        return None
    have = glob.glob(os.path.expanduser('~/.cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell'))
    return max(have, key=lambda p: int(re.search(r'shell-(\d+)', p).group(1))) if have else None
