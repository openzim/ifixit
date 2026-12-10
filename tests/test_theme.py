import re
from html.parser import HTMLParser

from jinja2 import Environment, FileSystemLoader, select_autoescape
from scripts.update_assets import ASSET_PREFIXES

from ifixit2zim.constants import ROOT_DIR

THEME_CSS = ROOT_DIR / "assets" / "theme.css"
DARK_MEDIA_QUERY = "@media screen and (prefers-color-scheme: dark)"


class _StylesheetCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "link" and values.get("rel") == "stylesheet" and values.get("href"):
            self.hrefs.append(str(values["href"]))


def _top_level_blocks(css: str) -> list[str]:
    """Preludes of the top-level blocks of a stylesheet, comments removed."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    preludes: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(css):
        if char == "{":
            if depth == 0:
                preludes.append(css[start:index].strip())
            depth += 1
        elif char == "}":
            depth -= 1
            assert depth >= 0, "unbalanced braces in theme.css"
            if depth == 0:
                start = index + 1
    assert depth == 0, "unbalanced braces in theme.css"
    assert not css[start:].strip(), "unexpected content after the last block"
    return preludes


def test_theme_is_loaded_after_every_other_stylesheet():
    env = Environment(
        loader=FileSystemLoader(ROOT_DIR / "templates"),
        autoescape=select_autoescape(),
    )
    page = env.from_string(
        '{% extends "base.html" %}{% block specific_head %}'
        '<link type="text/css" href="assets/page.css" rel="stylesheet">'
        "{% endblock %}"
    )
    collector = _StylesheetCollector()
    collector.feed(page.render(rel_prefix="", metadata={"current_year": 2026}))

    assert "assets/page.css" in collector.hrefs
    assert collector.hrefs[-1] == "assets/theme.css"


def test_theme_only_applies_in_dark_mode():
    # Light mode must stay exactly as upstream: nothing may live outside the query
    assert _top_level_blocks(THEME_CSS.read_text()) == [DARK_MEDIA_QUERY]


def test_theme_is_not_managed_by_update_assets():
    # update_assets.py replaces and deletes files matching these prefixes
    assert not any(THEME_CSS.name.startswith(prefix) for prefix in ASSET_PREFIXES)
