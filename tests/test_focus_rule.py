"""Nothing here may raise the shared Chrome over the user's work: tabs are opened through browser/cdp.py, without
activating them. Headless browsers that Playwright launches itself are free to call new_page()."""

import re
import subprocess

from tests.app_support import REPO

NEW_PAGE = re.compile(r"\.new_page\(")
RAISES = re.compile(r"bring_to_front|bringToFront|activateTarget|ozone-platform[= ]wayland")
OWN_BROWSER = {
    "browser/cdp.py",                       # the helper itself: its fallback when there's no browser to ask
    "broll_kit/scripts/plumbing/layout.py",
    "broll_kit/scripts/plumbing/record.py",
    "broll_kit/scripts/plumbing/shoot.py",
    "tests/test_post_tweet.py",
}


def broken(name: str, text: str) -> list[str]:
    return [f"{name}:{number}: {line.strip()}" for number, line in enumerate(text.splitlines(), 1)
            if RAISES.search(line) or (name not in OWN_BROWSER and NEW_PAGE.search(line))]


def test_no_code_raises_the_shared_chrome():
    listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "*.py", "*.sh", "*.js", "*.mjs", "*.ts", "*.rs", "phantom"],
                            cwd=REPO, capture_output=True, text=True, check=True).stdout.splitlines()
    me = "tests/test_focus_rule.py"
    assert [hit for name in listed if name != me and (REPO / name).is_file() for hit in broken(name, (REPO / name).read_text(errors="replace"))] == []


def test_the_rule_sees_each_way_of_doing_it():
    for line in ("await context.new_page()", "await page.bring_to_front()", 'send("Target.activateTarget")', 'send("Page.bringToFront")',
                 'cmd.append("--ozone-platform=wayland")'):
        assert broken("reddit/x.py", line), line
    assert not broken("reddit/x.py", "page = await new_background_page(context)")
