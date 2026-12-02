import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from ifixit2zim.constants import (
    DIFFICULTY_EASY,
    DIFFICULTY_HARD,
    DIFFICULTY_MODERATE,
    DIFFICULTY_VERY_EASY,
    DIFFICULTY_VERY_HARD,
    GUIDE_LABELS,
    HIDDEN_GUIDE_FLAGS,
    UNKNOWN_LOCALE,
    UNKNOWN_TITLE,
)
from ifixit2zim.context import Context
from ifixit2zim.exceptions import UnexpectedDataKindExceptionError
from ifixit2zim.scraper_generic import ScraperGeneric
from ifixit2zim.shared import logger
from ifixit2zim.utils import build_dynamic_page_link


def is_hidden_guide(guide_content: dict[str, Any]) -> bool:
    """Return whether a guide should be excluded from search suggestions.

    The guide API returns each flag as a dict with a ``flagid`` key.
    """
    flags = cast(list[dict[str, Any]], guide_content.get("flags") or [])
    return any(flag.get("flagid") in HIDDEN_GUIDE_FLAGS for flag in flags)


@dataclass(frozen=True)
class IconMarkup:
    """How an icon is placed on the site, learned from the fetched page."""

    css_classes: str  # classes of the element wrapping the icon
    sprite_href: str  # <use href> of the icon sprite, fragment included
    # The <svg> element exactly as the site rendered it, with its sprite reference
    # replaced by the inlined drawing. Kept whole so every attribute the site sets
    # (class, width, height, overflow, aria-*, fill, …) is reproduced rather than
    # re-derived here.
    svg_markup: str
    tag: str = "div"  # wrapping element; <span> for some icon bullets

    @property
    def li_class(self) -> str:
        """Modifier the site puts on the list item itself, if any."""
        return " ".join(
            css_class
            for css_class in self.css_classes.split()
            if css_class.startswith("bullet-line-icon-")
        )


class ScraperGuide(ScraperGeneric):
    def __init__(self, context: Context) -> None:
        super().__init__(context)
        # Injected by IFixit2Zim; optional so the scraper stays standalone.
        self.item_reference_recorder: (
            Callable[[str, str | None, str, str], None] | None
        ) = None
        # guide id -> canonical ZIM path, resolved once per guide
        self.guide_paths: dict[str, str] = {}
        # guides whose path could not be resolved
        self.unresolved_guideinfo: set[str] = set()
        # key -> how its icon is placed, learned from scraped guides. Keys are the
        # API bullet value for step bullets and the badge CSS class for badges.
        self.icon_markup: dict[str, IconMarkup] = {}
        # guide id -> (slug path, parsed page), from a single fetched request
        self.guide_pages: dict[str, tuple[str | None, Any | None]] = {}

    def setup(self) -> None:
        self.guide_template = self.env.get_template("guide.html")

    def _discover_icons(self, soup: Any, guide_content: dict[str, Any]) -> None:
        """Learn from the fetched page how each icon we render is placed.

        Two kinds of keys are recorded in the same store:

        - step bullets, keyed by the API ``bullet`` value: the site renders a plain
          bullet as ``bullet_<colour>`` and an icon bullet as
          ``bullet-line-icon-<kind>``;
        - guide badges, keyed by their ``guide-*`` class (``guide-difficulty-2``, …).
        """
        if soup is None:
            return
        used_bullets = {
            line["bullet"]
            for step in guide_content.get("steps", [])
            for line in step.get("lines", [])
        }
        seen_plain: IconMarkup | None = None

        for holder in soup.select("svg:has(use[href*='/_next/charge/icons/'])"):
            parent = holder.parent
            if parent is None:
                continue
            classes = self._classes_of(parent)
            href = self._use_href(holder)
            if href is None:
                continue
            sprite_path, _, sprite_id = href.partition("#")
            sprite = self.processor.inline_sprite(sprite_path, sprite_id)
            markup = IconMarkup(
                css_classes=classes.strip(),
                sprite_href=href,
                svg_markup=self._clone_svg(holder, sprite),
                tag=parent.name,
            )
            tokens = classes.split()

            # Step bullets: map the rendered class back to the API bullet value.
            if "bullet" in tokens:
                for token in tokens:
                    if token.startswith("bullet-line-icon-"):
                        key = "icon_" + token.removeprefix("bullet-line-icon-").replace(
                            "-", "_"
                        )
                        if key in used_bullets:
                            self.icon_markup[key] = markup
                    elif token.startswith("bullet_"):
                        # every plain colour shares one sprite
                        seen_plain = seen_plain or markup

            # Guide badges: the most specific guide-* class identifies the badge, so
            # per-level ones (guide-difficulty-2, …) each keep their own icon.
            badge_classes = [token for token in tokens if token.startswith("guide-")]
            if badge_classes:
                self.icon_markup.setdefault(max(badge_classes, key=len), markup)

        if seen_plain is not None:
            for value in used_bullets:
                if not value.startswith("icon_"):
                    self.icon_markup.setdefault(value, seen_plain)
        missing = sorted(used_bullets - self.icon_markup.keys())
        if missing:
            logger.debug(
                f"No icon markup found for {', '.join(missing)}; rendering those "
                "without a bullet"
            )

    @staticmethod
    def _classes_of(element: Any) -> str:
        attr: Any = element.get("class", "") if element is not None else ""
        if isinstance(attr, list):
            return " ".join(str(item) for item in cast(list[Any], attr))
        return str(attr)

    @staticmethod
    def _use_href(svg: Any) -> str | None:
        use = svg.select_one("use[href*='/_next/charge/icons/']")
        href = use.get("href") if use is not None else None
        return href if isinstance(href, str) else None

    @staticmethod
    def _clone_svg(svg: Any, inlined: str) -> str:
        """The site's own ``<svg>`` element with its sprite reference inlined.

        Attributes are copied verbatim from the source element so nothing upstream
        (class, sizes, aria, fill, …) has to be enumerated here. They are written from
        the parsed names rather than re-serialised, because HTML parsers lowercase
        attribute names and SVG's ``viewBox`` is case-sensitive.
        """
        if not inlined:
            return ""
        parts = [
            f' {name}="{ScraperGuide._attr_value(value)}"'
            for name, value in svg.attrs.items()
        ]
        return f"<svg{''.join(parts)}>{inlined}</svg>"

    @staticmethod
    def _attr_value(value: Any) -> str:
        """Serialise an attribute, which bs4 exposes as a list for some names."""
        if isinstance(value, list):
            return " ".join(str(item) for item in cast(list[Any], value))
        return str(value)

    def _icons_markup(self) -> dict[str, dict[str, str]]:
        """Render every learned icon once, keyed the same way as ``icon_markup``."""
        icons: dict[str, dict[str, str]] = {}
        for key, icon in self.icon_markup.items():
            icons[key] = {
                "tag": icon.tag,
                "class": icon.css_classes,
                "li_class": icon.li_class,
                "svg": icon.svg_markup,
            }
        return icons

    def get_items_name(self) -> str:
        return "guide"

    def _add_guide_to_scrape(
        self,
        guideid: str,
        guidetitle: str,
        locale: str,
        is_expected: bool,  # noqa: FBT001
    ) -> None:
        self.add_item_to_scrape(
            guideid,
            {
                "guideid": guideid,
                "guidetitle": guidetitle,
                "locale": locale,
            },
            is_expected,
        )

    def _resolve_guide_path(self, guideid: str) -> str | None:
        """Canonical ZIM path of a guide, resolved once and cached."""
        if guideid in self.guide_paths:
            return self.guide_paths[guideid]
        path = self._fetch_guide_page(guideid)[0]
        if path is None:
            return None
        self.guide_paths[guideid] = path
        return path

    def _fetch_guide_page(self, guideid: str) -> tuple[str | None, Any | None]:
        """Final slug path and parsed page of a guide, from a single request.

        ``/Guide/-/<id>`` redirects to the slug path, so one GET yields both the
        canonical path and the markup the step bullets are learned from. The result
        is cached, so a guide costs at most one request however many times it is
        referenced.
        """
        if guideid in self.guide_pages:
            return self.guide_pages[guideid]
        linked_path = self.guide_paths.get(guideid)
        request_path = f"/Guide/-/{guideid}"
        try:
            soup, paths = self.client.get_soup(request_path)
        except Exception as exc:
            logger.warning(f"Unable to fetch guide {guideid}: {exc}")
            self.unresolved_guideinfo.add(guideid)
            self.guide_pages[guideid] = (linked_path, None)
            return self.guide_pages[guideid]

        # Followed redirects end with the canonical path (unquoted, no leading slash).
        unredirected = f"Guide/-/{guideid}"
        path = paths[-1] if paths else unredirected
        if path == unredirected:
            logger.debug(f"Guide {guideid} was not redirected to a slug path")
            if linked_path is None:
                self.unresolved_guideinfo.add(guideid)
            self.guide_pages[guideid] = (linked_path, soup)
            return self.guide_pages[guideid]
        self.guide_pages[guideid] = (linked_path or path, soup)
        return self.guide_pages[guideid]

    def get_guide_link_from_obj(self, guide: dict[str, Any]) -> str:
        if "guideid" not in guide or not guide["guideid"]:
            raise UnexpectedDataKindExceptionError(
                f"Impossible to extract guide id from {guide}"
            )
        if "locale" not in guide or not guide["locale"]:
            raise UnexpectedDataKindExceptionError(
                f"Impossible to extract guide locale from {guide}"
            )
        if "title" not in guide or not guide["title"]:
            raise UnexpectedDataKindExceptionError(
                f"Impossible to extract guide title from {guide}"
            )
        guideid = guide["guideid"]
        locale = guide["locale"]
        title = guide["title"]
        # override unknown locale if needed
        if (
            guideid in self.expected_items_keys
            and self.expected_items_keys[guideid]["locale"] == UNKNOWN_LOCALE
        ):
            self.expected_items_keys[guideid]["locale"] = locale
        # override unknown title if needed
        if (
            guideid in self.expected_items_keys
            and self.expected_items_keys[guideid]["guidetitle"] == UNKNOWN_TITLE
        ):
            self.expected_items_keys[guideid]["guidetitle"] = title
        return self.get_guide_link_from_props(
            guideid=guideid, guidetitle=title, guidelocale=locale
        )

    def get_guide_link_from_props(
        self, guideid: str, guidetitle: str, guidelocale: str = UNKNOWN_LOCALE
    ) -> str:
        path = self._resolve_guide_path(guideid)
        if path is None:
            # Never emit a link to a path we could not confirm exists. The guide
            # does exist upstream, we just could not determine its slug, so point
            # at the "cannot be made available offline" page rather than claiming
            # the content is missing.
            return build_dynamic_page_link("unavailable_offline", f"Guide/{guideid}")
        if self.configuration.no_guide:
            return build_dynamic_page_link("not_scrapped", path)
        if self.configuration.guides and str(guideid) not in self.configuration.guides:
            return build_dynamic_page_link("not_scrapped", path)
        self.record_item_link(guideid, path)
        self._add_guide_to_scrape(guideid, guidetitle, guidelocale, False)
        # Links are percent-encoded: this keeps "'" and "&" out of the HTML
        # attribute (where Jinja escaping or HTML parsing would mangle them) while
        # still resolving to the stored, literal path.
        return urllib.parse.quote(path)

    def get_redirect_path(self, item_key: str, item_data: dict[str, Any]) -> str | None:  # noqa: ARG002
        paths = self.item_links.get(str(item_key))
        if not paths:
            return None
        if len(paths) > 1:
            logger.warning(
                f"Guide {item_key} was linked under {len(paths)} different paths, "
                "using the first one for its placeholder"
            )
        return sorted(paths)[0]

    def build_expected_items(self) -> None:
        if self.configuration.no_guide:
            logger.info("No guide required")
            return
        if self.configuration.guides:
            logger.info("Adding required guides as expected")
            for guide in self.configuration.guides:
                self._add_guide_to_scrape(guide, UNKNOWN_TITLE, UNKNOWN_LOCALE, True)
            return
        logger.info("Downloading list of guides")
        max_items = self.configuration.max_items_per_type
        limit = 200
        offset = 0
        while True:
            if max_items > 0:
                remaining = max_items - len(self.expected_items_keys)
                if remaining <= 0:
                    logger.warning(
                        "Aborting the retrieval of all guides since at most "
                        f"{max_items} items will be scraped"
                    )
                    break
                limit = min(limit, remaining)
            guides = self.client.get_api_content("/guides", limit=limit, offset=offset)
            if not guides or len(guides) == 0:
                break
            for guide in guides:
                # we ignore archived guides since they are not accessible anywayß
                if "GUIDE_ARCHIVED" in guide["flags"]:
                    continue
                if guide["revisionid"] == 0:
                    logger.warning("Found one guide with revisionid=0")
                guideid = guide["guideid"]
                # Unfortunately for now iFixit API always returns "en" as language
                # on this endpoint, so we consider it as unknown for now
                self._add_guide_to_scrape(guideid, UNKNOWN_TITLE, UNKNOWN_LOCALE, True)
            offset += limit
        logger.info(f"{len(self.expected_items_keys)} guides found")

    def get_one_item_content(self, item_key: str, item_data: dict[str, Any]) -> Any:
        guideid = item_key
        guide = item_data
        locale = guide["locale"]
        if locale == UNKNOWN_LOCALE:
            locale = self.configuration.lang_code  # fallback value
        if locale == "ja":
            locale = "jp"  # Unusual iFixit convention

        guide_content = self.client.get_api_content(f"/guides/{guideid}", langid=locale)
        if guide_content is None and locale != "en":
            # guide is most probably available in English anyway
            guide_content = self.client.get_api_content(
                f"/guides/{guideid}", langid="en"
            )

        return guide_content

    def finalize(self) -> None:
        """Report guides whose ZIM path could not be resolved."""
        if not self.unresolved_guideinfo:
            return
        sample_size = 10
        sample = ", ".join(sorted(self.unresolved_guideinfo)[:sample_size])
        truncated = "..." if len(self.unresolved_guideinfo) > sample_size else ""
        logger.warning(
            f"{len(self.unresolved_guideinfo)} guide link(s) could not be resolved "
            f"and point to home/unavailable_offline (guide ids: {sample}{truncated})"
        )

    def add_item_redirect(
        self, item_key: str, item_data: dict[str, Any], redirect_kind: str
    ) -> None:
        guideid = item_key
        guidetitle = item_data["guidetitle"]
        # Write the placeholder where the guide was actually linked. Anything
        # derived here instead would be a guess: the slug only exists behind an
        # iFixit redirect, and /Guide/-/<id> is not a real entry path.
        path = self.get_redirect_path(guideid, item_data)
        if path is None:
            logger.warning(
                f"No placeholder redirect for guide {guideid} ({redirect_kind}): "
                "it was never linked from a scraped page"
            )
            return
        self.add_dynamic_html_redirect(
            path=path,
            kind=redirect_kind,
            value=path,
            title="" if guidetitle == UNKNOWN_TITLE else guidetitle,
        )

    def _record_item_references(
        self, guide_content: dict[str, Any], guide_path: str
    ) -> None:
        recorder = self.item_reference_recorder
        if recorder is None:
            return
        guide_title = str(
            guide_content.get("title") or guide_content.get("subject") or ""
        )
        if not guide_title or not guide_path:
            return
        guide_url = urllib.parse.quote(guide_path)
        for field_name in ("parts", "tools"):
            items = cast(list[dict[str, Any]], guide_content.get(field_name) or [])
            for item in items:
                item_url = item.get("wiki_url")
                if not isinstance(item_url, str) or not item_url:
                    continue
                product_url = item.get("url")
                if not isinstance(product_url, str) or not product_url:
                    product_url = None
                recorder(item_url, product_url, guide_title, guide_url)

    def process_one_item(
        self,
        item_key: str,  # noqa: ARG002
        item_data: dict[str, Any],  # noqa: ARG002
        item_content: Any,
    ) -> None:
        guide_content = item_content

        if guide_content["type"] != "teardown":
            if guide_content["difficulty"] in DIFFICULTY_VERY_EASY:
                guide_content["difficulty_class"] = "difficulty-1"
            elif guide_content["difficulty"] in DIFFICULTY_EASY:
                guide_content["difficulty_class"] = "difficulty-2"
            elif guide_content["difficulty"] in DIFFICULTY_MODERATE:
                guide_content["difficulty_class"] = "difficulty-3"
            elif guide_content["difficulty"] in DIFFICULTY_HARD:
                guide_content["difficulty_class"] = "difficulty-4"
            elif guide_content["difficulty"] in DIFFICULTY_VERY_HARD:
                guide_content["difficulty_class"] = "difficulty-5"
            else:
                raise UnexpectedDataKindExceptionError(
                    "Unknown guide difficulty: '{}' in guide {}".format(
                        guide_content["difficulty"],
                        guide_content["guideid"],
                    )
                )

        for step in guide_content["steps"]:
            if not step["media"]:
                raise UnexpectedDataKindExceptionError(
                    "Missing media attribute in step {} of guide {}".format(
                        step["stepid"], guide_content["guideid"]
                    )
                )
            if step["media"]["type"] not in [
                "image",
                "video",
                "embed",
            ]:
                raise UnexpectedDataKindExceptionError(
                    "Unrecognized media type in step {} of guide {}".format(
                        step["stepid"], guide_content["guideid"]
                    )
                )
            if step["media"]["type"] == "video":
                if "data" not in step["media"] or not step["media"]["data"]:
                    raise UnexpectedDataKindExceptionError(
                        "Missing 'data' in step {} of guide {}".format(
                            step["stepid"], guide_content["guideid"]
                        )
                    )
                if (
                    "image" not in step["media"]["data"]
                    or not step["media"]["data"]["image"]
                ):
                    raise UnexpectedDataKindExceptionError(
                        "Missing outer 'image' in step {} of guide {}".format(
                            step["stepid"], guide_content["guideid"]
                        )
                    )
                if (
                    "image" not in step["media"]["data"]["image"]
                    or not step["media"]["data"]["image"]["image"]
                ):
                    raise UnexpectedDataKindExceptionError(
                        "Missing inner 'image' in step {} of guide {}".format(
                            step["stepid"], guide_content["guideid"]
                        )
                    )
            if step["media"]["type"] == "embed":
                if "data" not in step["media"] or not step["media"]["data"]:
                    raise UnexpectedDataKindExceptionError(
                        "Missing 'data' in step {} of guide {}".format(
                            step["stepid"], guide_content["guideid"]
                        )
                    )
                if (
                    "html" not in step["media"]["data"]
                    or not step["media"]["data"]["html"]
                ):
                    raise UnexpectedDataKindExceptionError(
                        "Missing 'html' in step {} of guide {}".format(
                            step["stepid"], guide_content["guideid"]
                        )
                    )
            for line in step["lines"]:
                if not isinstance(line.get("bullet"), str):
                    raise UnexpectedDataKindExceptionError(
                        "Missing bullet in step {} of guide {}".format(
                            step["stepid"],
                            guide_content["guideid"],
                        )
                    )
        guide_path, guide_soup = self._fetch_guide_page(guide_content["guideid"])
        if guide_path is None:
            # Raised so scrape_items records the guide as errored rather than
            # writing a page at a path no link can point to.
            raise UnexpectedDataKindExceptionError(
                f"Unable to resolve ZIM path for guide {guide_content['guideid']}"
            )
        self._discover_icons(guide_soup, guide_content)
        icons = self._icons_markup()
        guide_rendered = self.guide_template.render(
            guide=guide_content,
            label=GUIDE_LABELS[self.configuration.lang_code],
            metadata=self.metadata,
            bullet_icons=icons,
            badge_icons={
                key: value["svg"]
                for key, value in icons.items()
                if key.startswith("guide-")
            },
        )
        self.processor.add_html_item(
            path=guide_path,
            title=guide_content["title"],
            content=guide_rendered,
            is_front=not is_hidden_guide(guide_content),
        )
        self._record_item_references(guide_content, guide_path)
