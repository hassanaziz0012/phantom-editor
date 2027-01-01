"""app/DESIGN.md lists the app's colours, and app/native/ui/theme.slint is what it draws with: they must say the same."""

import re

from tests.app_support import REPO


def test_design_md_has_the_theme_colours():
    theme = {}
    for name, value in re.findall(r"out property <color> ([\w-]+): ([^;]+);", (REPO / "app/native/ui/theme.slint").read_text()):
        colours = re.findall(r"#[0-9a-f]+", value)
        theme[name] = (colours[-1], colours[0])                 # dark, light (one colour serves both)
    rows = re.findall(r"^\| `([\w-]+)` \| `(#[0-9a-f]+)` \| `(#[0-9a-f]+)` \|", (REPO / "app/DESIGN.md").read_text(), re.M)
    assert {name: (dark, light) for name, dark, light in rows} == theme
