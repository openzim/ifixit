"""Ensure every page sets its own opaque background on <body> (#112).

Readers do not all show pages on white: when a page is embedded in a dark host page,
a transparent body lets the host color show through and the text becomes hard to
read. So pages must set their own background instead of relying on the reader.

There is no browser in the test image, so the stylesheets of each page are read
from the ZIM and the cascade is approximated here, CSS variables included:
- only rules which always apply are considered: those at top level, in `@layer`
  blocks or in `@media all|screen` (not print, dark mode, widths, ...)
- the winning declaration is picked by cascade layer, specificity and source order
  (`!important` and inline `style` attributes are ignored)
This is a heuristic: if it fails while the ZIM looks fine, adapt the test.
"""

import posixpath
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import cssselect2
import tinycss2
from lxml import html
from tinycss2 import color4
from zimscraperlib.zim import Archive

ALWAYS_APPLYING_MEDIA = {"", "all", "screen", "only screen"}
BACKGROUND_PROPERTIES = {"background", "background-color"}
MAX_VAR_DEPTH = 20


@dataclass(frozen=True)
class Declaration:
    name: str
    value: list[Any]  # tinycss2 component values
    # cascade rank: (layer, specificity, source order), compared as a tuple
    rank: tuple[int, tuple[int, int, int], int]


@dataclass(frozen=True)
class Rule:
    selectors: list[Any]  # compiled cssselect2 selectors
    declarations: list[tuple[str, list[Any]]]
    layer: str | None  # None when not in any cascade layer


class StyleCollector:
    """Parse stylesheets once and keep the rules relevant to body backgrounds."""

    def __init__(self, zim_fh: Archive):
        self.zim_fh = zim_fh
        self.sheets: dict[str, list[Rule]] = {}
        self.layer_order: list[str] = []

    def sheet(self, path: str) -> list[Rule]:
        if path not in self.sheets:
            css = bytes(self.zim_fh.get_item(path).content).decode("utf-8", "replace")
            self.sheets[path] = self.parse(css)
        return self.sheets[path]

    def parse(self, css: str) -> list[Rule]:
        rules: list[Rule] = []
        nodes = tinycss2.parse_stylesheet(css, skip_comments=True, skip_whitespace=True)
        self._walk(nodes, None, rules)
        return rules

    def _register_layer(self, name: str) -> None:
        if name not in self.layer_order:
            self.layer_order.append(name)

    def _walk(self, nodes: list[Any], layer: str | None, rules: list[Rule]) -> None:
        for node in nodes:
            if node.type == "qualified-rule":
                self._add_rule(node, layer, rules)
            elif node.type == "at-rule":
                prelude = tinycss2.serialize(node.prelude).strip()
                keyword = node.lower_at_keyword
                if keyword == "layer":
                    names = [part.strip() for part in prelude.split(",") if part]
                    full = [f"{layer}.{n}" if layer else n for n in names]
                    for name in full:
                        self._register_layer(name)
                    if node.content is not None:  # block form: @layer name { ... }
                        inner = full[0] if full else f"{layer or ''}.<anonymous>"
                        self._register_layer(inner)
                        self._walk(self._content(node), inner, rules)
                elif keyword == "media" and prelude.lower() in ALWAYS_APPLYING_MEDIA:
                    self._walk(self._content(node), layer, rules)
                # other at-rules (@media with conditions, @supports, ...) are skipped

    @staticmethod
    def _content(node: Any) -> list[Any]:
        return tinycss2.parse_rule_list(
            node.content or [], skip_comments=True, skip_whitespace=True
        )

    def _add_rule(self, node: Any, layer: str | None, rules: list[Rule]) -> None:
        declarations = [
            (decl.lower_name, decl.value)
            for decl in tinycss2.parse_blocks_contents(
                node.content, skip_comments=True, skip_whitespace=True
            )
            if decl.type == "declaration"
            and (decl.lower_name in BACKGROUND_PROPERTIES or decl.name.startswith("--"))
        ]
        if not declarations:
            return
        try:
            selectors = [
                selector
                for selector in cssselect2.compile_selector_list(node.prelude)
                if selector.pseudo_element is None
            ]
        except cssselect2.SelectorError:
            return  # selector not supported by cssselect2, cannot match it
        rules.append(Rule(selectors, declarations, layer))

    def layer_rank(self, layer: str | None) -> int:
        # rules outside any layer win over every layer, later layers win
        return len(self.layer_order) if layer is None else self.layer_order.index(layer)


def page_rules(collector: StyleCollector, page_path: str, root: Any) -> Iterator[Rule]:
    """Rules of the stylesheets linked or embedded by the page, in document order."""
    for element in root.iter("link", "style"):
        if element.tag == "style":
            yield from collector.parse(element.text or "")
            continue
        rel = (element.get("rel") or "").lower().split()
        media = (element.get("media") or "").strip().lower()
        if "stylesheet" not in rel or media not in ALWAYS_APPLYING_MEDIA:
            continue
        href = (element.get("href") or "").split("#")[0].split("?")[0]
        path = posixpath.normpath(posixpath.join(posixpath.dirname(page_path), href))
        yield from collector.sheet(path)


def winning_declarations(
    collector: StyleCollector, rules: list[Rule], element: Any
) -> dict[str, Declaration]:
    winners: dict[str, Declaration] = {}
    # rules are in the page's document order, so their index is the source order
    for order, rule in enumerate(rules):
        matching = [s.specificity for s in rule.selectors if s.test(element)]
        if not matching:
            continue
        for name, value in rule.declarations:
            rank = (collector.layer_rank(rule.layer), max(matching), order)
            if name not in winners or rank >= winners[name].rank:
                winners[name] = Declaration(name, value, rank)
    return winners


def resolve_vars(
    tokens: list[Any], custom: dict[str, list[Any]], depth: int = 0
) -> list[Any] | None:
    """Replace var() references, None if one cannot be resolved (invalid value)."""
    if depth > MAX_VAR_DEPTH:
        return None
    resolved: list[Any] = []
    for token in tokens:
        if token.type == "function" and token.lower_name == "var":
            args = [t for t in token.arguments if t.type != "whitespace"]
            name = args[0].value if args and args[0].type == "ident" else ""
            commas = [i for i, t in enumerate(token.arguments) if t.type == "literal"]
            fallback = token.arguments[commas[0] + 1 :] if commas else None
            value = custom.get(name, fallback)
            if value is None:
                return None
            substituted = resolve_vars(value, custom, depth + 1)
            if substituted is None:
                return None
            resolved.extend(substituted)
        else:
            resolved.append(token)
    return resolved


def custom_properties(
    winners: dict[str, Declaration], inherited: dict[str, list[Any]]
) -> dict[str, list[Any]]:
    """Custom properties of an element, values of its parent being inherited."""
    custom = dict(inherited)
    custom.update({n: d.value for n, d in winners.items() if n.startswith("--")})
    return custom


def background_color(
    winners: dict[str, Declaration], custom: dict[str, list[Any]]
) -> color4.Color | str | None:
    """Color painted behind the element, None when transparent or unknown."""
    candidates = [winners[n] for n in BACKGROUND_PROPERTIES if n in winners]
    if not candidates:
        return None  # initial value of background-color is transparent
    winner = max(candidates, key=lambda d: d.rank)
    tokens = resolve_vars(winner.value, custom)
    if tokens is None:
        return None  # invalid at computed-value time: transparent
    if winner.name == "background-color":
        return color4.parse_color(tinycss2.serialize(tokens).strip())
    # shorthand: the color is one of its components, transparent when omitted
    for token in tokens:
        if token.type in ("ident", "hash", "function"):
            color = color4.parse_color(token)
            if color is not None:
                return color
    return None


def body_background(
    collector: StyleCollector, page_path: str, content: bytes
) -> color4.Color | str | None:
    root = html.fromstring(content)
    rules = list(page_rules(collector, page_path, root))
    root_wrapper = cssselect2.ElementWrapper.from_html_root(root)
    body = next(e for e in root_wrapper.iter_subtree() if e.local_name == "body")
    root_custom = custom_properties(
        winning_declarations(collector, rules, root_wrapper), {}
    )
    body_winners = winning_declarations(collector, rules, body)
    return background_color(body_winners, custom_properties(body_winners, root_custom))


def _html_pages(zim_fh: Archive) -> Iterator[tuple[str, bytes]]:
    for entry_id in range(zim_fh.entry_count):
        entry = zim_fh.get_entry_by_id(entry_id)
        # assets/ holds no page, only files such as PIE.htc served as text/html
        if entry.is_redirect or entry.path.startswith("assets/"):
            continue
        item = entry.get_item()
        if item.mimetype.startswith("text/html"):
            yield entry.path, bytes(item.content)


def test_zim_pages_have_opaque_body_background(zim_fh: Archive):
    """Ensure every HTML page paints an opaque background on <body>"""

    collector = StyleCollector(zim_fh)
    checked = 0
    failures: list[str] = []
    for path, content in _html_pages(zim_fh):
        color = body_background(collector, path, content)
        checked += 1
        # color4 returns a string for keywords such as currentcolor
        if not isinstance(color, color4.Color) or color.alpha < 1:
            failures.append(f"{path}: {color}")
    assert checked
    assert not failures, (
        f"{len(failures)}/{checked} pages without an opaque body background:\n"
        + "\n".join(failures[:20])
    )
