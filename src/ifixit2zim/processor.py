import datetime as dt
import re
import threading
import urllib.parse
from collections.abc import Callable
from typing import Any, cast

import backoff
import requests
from zimscraperlib.zim.creator import Creator

from ifixit2zim.constants import (
    DEFAULT_DEVICE_IMAGE_URL,
    DEFAULT_GUIDE_IMAGE_URL,
    DEFAULT_USER_IMAGE_URLS,
    DEFAULT_WIKI_IMAGE_URL,
    NOT_YET_AVAILABLE,
    UNAVAILABLE_OFFLINE,
    Configuration,
)
from ifixit2zim.exceptions import ImageUrlNotFoundError
from ifixit2zim.imager import Imager
from ifixit2zim.shared import logger
from ifixit2zim.utils import (
    append_fragment_to_link,
    backoff_hdlr,
    build_dynamic_page_link,
)


@backoff.on_exception(
    backoff.expo,
    requests.exceptions.RequestException,
    max_time=16,
    on_backoff=backoff_hdlr,
)
def _request_final_url(href: str) -> str:
    """Final URL reached after redirections, retrying transient network errors."""
    with requests.get(href, stream=True, timeout=10) as response:
        return response.url


class Processor:
    def __init__(
        self,
        lock: threading.Lock,
        configuration: Configuration,
        creator: Creator,
        imager: Imager,
    ) -> None:
        self.null_categories: set[str] = set()
        self.ifixit_external_content: set[str] = set()
        self.final_hrefs: dict[str, str] = {}
        self.sprite_cache: dict[str, str] = {}
        self.lock = lock
        self.configuration = configuration
        self.creator = creator
        self.imager = imager

    @property
    def get_guide_link_from_props(self) -> Callable[..., str]:
        return self._get_guide_link_from_props

    @get_guide_link_from_props.setter
    def get_guide_link_from_props(
        self, get_guide_link_from_props: Callable[..., str]
    ) -> None:
        self._get_guide_link_from_props = get_guide_link_from_props

    @property
    def get_category_link_from_props(self) -> Callable[..., str]:
        return self._get_category_link_from_props

    @get_category_link_from_props.setter
    def get_category_link_from_props(
        self, get_category_link_from_props: Callable[..., str]
    ) -> None:
        self._get_category_link_from_props = get_category_link_from_props

    @property
    def get_info_link_from_props(self) -> Callable[..., str]:
        return self._get_info_link_from_props

    @get_info_link_from_props.setter
    def get_info_link_from_props(
        self, get_info_link_from_props: Callable[..., str]
    ) -> None:
        self._get_info_link_from_props = get_info_link_from_props

    @property
    def get_user_link_from_props(self) -> Callable[..., str]:
        return self._get_user_link_from_props

    @get_user_link_from_props.setter
    def get_user_link_from_props(
        self, get_user_link_from_props: Callable[..., str]
    ) -> None:
        self._get_user_link_from_props = get_user_link_from_props

    @property
    def get_wiki_link_from_props(self) -> Callable[..., str]:
        return self._get_wiki_link_from_props

    @get_wiki_link_from_props.setter
    def get_wiki_link_from_props(
        self, get_wiki_link_from_props: Callable[..., str]
    ) -> None:
        self._get_wiki_link_from_props = get_wiki_link_from_props

    @property
    def get_item_link_from_props(self) -> Callable[..., str]:
        return self._get_item_link_from_props

    @get_item_link_from_props.setter
    def get_item_link_from_props(
        self, get_item_link_from_props: Callable[..., str]
    ) -> None:
        self._get_item_link_from_props = get_item_link_from_props

    _get_guide_link_from_props: Callable[..., str]
    _get_category_link_from_props: Callable[..., str]
    _get_info_link_from_props: Callable[..., str]
    _get_user_link_from_props: Callable[..., str]
    _get_wiki_link_from_props: Callable[..., str]
    _get_item_link_from_props: Callable[..., str]

    # no-qa flag is mandatory because this is used in a Jinja filter and arg names are
    # never passed by Jinja
    def guides_in_progress(
        self,
        guides: list[dict[str, Any]],
        in_progress: bool = True,  # noqa: FBT001, FBT002
    ) -> list[dict[str, Any]]:
        if in_progress:
            return [guide for guide in guides if "GUIDE_IN_PROGRESS" in guide["flags"]]
        return [guide for guide in guides if "GUIDE_IN_PROGRESS" not in guide["flags"]]

    def category_count_parts(self, category: dict[str, Any]) -> int:
        if "parts" not in category:
            return 0
        if "total" not in category["parts"]:
            return 0
        return category["parts"]["total"]

    def category_count_tools(self, category: dict[str, Any]) -> int:
        if "tools" not in category:
            return 0
        return len(category["tools"])

    def get_image_path(self, image_url: str | None) -> str | None:
        if not image_url:
            return None
        return self.imager.defer(url=image_url)

    def _get_image_url_search(
        self,
        obj: dict[str, Any],
        *,
        for_guide: bool,
        for_device: bool,
        for_wiki: bool,
        for_user: bool,
    ) -> str:
        if "standard" in obj:
            return obj["standard"]
        if "medium" in obj:
            return obj["medium"]
        if "large" in obj:
            return obj["large"]
        if "original" in obj:
            return obj["original"]
        if for_guide:
            return DEFAULT_GUIDE_IMAGE_URL
        if for_device:
            return DEFAULT_DEVICE_IMAGE_URL
        if for_wiki:
            return DEFAULT_WIKI_IMAGE_URL
        if for_user and "userid" in obj:
            idx = int(obj["userid"]) % len(DEFAULT_USER_IMAGE_URLS)
            return DEFAULT_USER_IMAGE_URLS[idx]
        raise ImageUrlNotFoundError(f"Unable to find image URL in object {obj}")

    def get_image_url(
        self,
        obj: dict[str, Any],
        *,
        for_guide: bool = False,
        for_device: bool = False,
        for_wiki: bool = False,
        for_user: bool = False,
    ) -> str:
        if obj.get("image"):
            return self._get_image_url_search(
                obj["image"],
                for_guide=for_guide,
                for_device=for_device,
                for_wiki=for_wiki,
                for_user=for_user,
            )
        return self._get_image_url_search(
            obj,
            for_guide=for_guide,
            for_device=for_device,
            for_wiki=for_wiki,
            for_user=for_user,
        )

    guide_regex_full = re.compile(
        r"href=\"https://\w*\.ifixit\.\w*/Guide/.*/(?P<guide_id>\d*)\""
    )
    guide_regex_rel = re.compile(r"href=\"/Guide/.*/(?P<guide_id>\d*).*?\"")

    # Patterns cross tag attributes (which may span lines) but never cross a
    # closing `>`: a blanket re.DOTALL would let them swallow following tags.
    gbl_image_regex = (
        r"<img(?P<image_before>[^>]*?)"
        r"src\s*=\s*[\"'](?P<image_url>[^\"']*?)[\"']"
    )
    gbl_href_regex = r"href\s*=\s*\"(?P<href_url>.*?)\""
    gbl_youtube_regex = (
        r"<div(?P<part1>(?:(?!<div)[\s\S])+?)youtube-player"
        r"(?P<part2>[\s\S]+?)src=[\\\"']+(?P<youtubesrc>[\s\S]+?)\""
        r"(?P<part3>[\s\S]+?)</div>"
    )
    gbl_bgd_image_regex = (
        r"background-image:url\((?P<quote1>&quot;|\"|')"
        r"(?P<bgdimgurl>.*?)(?P<quote2>&quot;|\"|')\)"
    )
    gbl_video_regex = r"<video(?P<videostuff>[\s\S]*?)</video>"
    gbl_iframe_regex = (
        r"<iframe[^>]*?src\s*=\s*[\"'](?P<iframe_url>[^\"']*?)[\"']"
        r"[^>]*>[\s\S]*?</iframe>"
    )
    # Next.js icon sprite reference, e.g. <use href="/_next/charge/icons/...#id">.
    # These are sprite fragments, not navigable pages, so they must never be
    # rewritten to the external-content placeholder; they are inlined instead.
    gbl_use_regex = (
        r"<use(?P<use_before>[^>]*?)\s+href\s*=\s*[\"']"
        r"(?P<use_url>[^\"']*_next/charge/icons/[^\"']*)[\"']"
        r"(?P<use_after>[^>]*?)/?>"
    )
    gbl_regex = re.compile(
        f"{gbl_image_regex}|{gbl_href_regex}|{gbl_youtube_regex}|{gbl_bgd_image_regex}"
        f"|{gbl_video_regex}|{gbl_iframe_regex}|{gbl_use_regex}"
    )

    href_anchor_regex = r"^(?P<anchor>#.*)$"
    href_object_kind_regex = (
        r"^(?:https*://[\w\.]*(?:ifixit)[\w\.]*)*/"
        r"((?:(?P<wiki>Wiki)/(?P<wikititle>[^/?#]+))"
        r"|(?:(?P<troubleshooting>Troubleshooting)/"
        r"(?P<troubleshootingcategory>[^/?#]+)/"
        r"(?P<troubleshootingtitle>[^/?#]+)/"
        r"(?P<troubleshootingid>\d+))"
        r"|(?:(?P<troubleshootingindex>Troubleshooting)/"
        r"(?P<troubleshootingindexcategory>[^/?#]+))"
        r"|(?:(?P<item>Item)/(?P<itemtitle>[^/?#]+))"
        r"|(?:(?P<kind>"
        + "|".join(NOT_YET_AVAILABLE + UNAVAILABLE_OFFLINE)
        + r")(?:/.+)?)"
        r"|(?:(?P<guide>Guide|Anleitung|Guía|Guida|Tutoriel|Teardown)/"
        r"(?P<guidetitle>.+)/(?P<guideid>\d+)(?P<guideafter>#.*)?.*)"
        r"|(?:(?P<device>Device|Topic)/(?P<devicetitle>[\w%_\.-]+)"
        r"(?P<deviceafter>#.*)?.*)"
        r"|(?P<user>User)/(?P<userid>\d*)/(?P<usertitle>[\w%_\.+'-]+)"
        r"(?P<userafter>#.*)?.*"
        r"|(?:(?P<info>Info)/(?P<infotitle>[\w%_\.-]+)(?P<infoafter>#.*)?.*))$"
    )
    href_regex = re.compile(
        f"{href_anchor_regex}|{href_object_kind_regex}", flags=re.IGNORECASE
    )

    def _process_external_url(self, url: str, rel_prefix: str) -> str:
        if "ifixit" in url:
            self.ifixit_external_content.add(url)
        return build_dynamic_page_link("external_content", url, rel_prefix)

    def _process_unrecognized_href(self, url: str, rel_prefix: str) -> str:
        return self._process_external_url(url, rel_prefix)

    def _process_href_regex_dynamics(self, href: str, rel_prefix: str) -> str | None:
        if "Guide/login/register" in href or "Guide/new" in href:
            return build_dynamic_page_link("unavailable_offline", href, rel_prefix)
        return None

    def _process_href_regex_nomatch(
        self, href: str, rel_prefix: str, match: re.Match[str] | None
    ) -> str | None:
        if match:
            return None
        return self._process_unrecognized_href(href, rel_prefix)

    def _process_href_regex_anchor(self, match: re.Match[str]) -> str | None:
        if not match.group("anchor"):
            return None
        return f"{match.group('anchor')}"

    def _process_href_regex_guide(
        self, rel_prefix: str, match: re.Match[str]
    ) -> str | None:
        if not match.group("guide"):
            return None
        link = self.get_guide_link_from_props(
            guideid=match.group("guideid"),
            guidetitle=urllib.parse.unquote_plus(match.group("guidetitle")),
        )
        return f"{rel_prefix}{link}{match.group('guideafter') or ''}"

    def _process_href_regex_device(
        self, rel_prefix: str, match: re.Match[str]
    ) -> str | None:
        if not match.group("device"):
            return None
        link = self.get_category_link_from_props(
            category_title=urllib.parse.unquote_plus(match.group("devicetitle"))
        )
        return f"{rel_prefix}{link}{match.group('deviceafter') or ''}"

    def _process_href_regex_info(
        self, rel_prefix: str, match: re.Match[str]
    ) -> str | None:
        if not match.group("info"):
            return None
        link = self.get_info_link_from_props(
            info_title=urllib.parse.unquote_plus(match.group("infotitle"))
        )
        return f"{rel_prefix}{link}{match.group('infoafter') or ''}"

    def _process_href_regex_user(
        self, rel_prefix: str, match: re.Match[str]
    ) -> str | None:
        if not match.group("user"):
            return None
        # _process_href_regex quotes "+" into "%2B" before matching so spaces
        # and other characters match href_regex; decode first, then turn
        # iFixit's "+" space-encoding into spaces.
        usertitle = urllib.parse.unquote(match.group("usertitle")).replace("+", " ")
        link = self.get_user_link_from_props(
            userid=match.group("userid"),
            usertitle=usertitle,
        )
        return f"{rel_prefix}{link}{match.group('userafter') or ''}"

    def _process_href_regex_wiki(
        self, href: str, rel_prefix: str, match: re.Match[str]
    ) -> str | None:
        if not match.group("wiki"):
            return None
        link = self.get_wiki_link_from_props(wiki_path=href)
        return f"{rel_prefix}{link}"

    def _process_href_regex_troubleshooting(
        self, href: str, rel_prefix: str, match: re.Match[str]
    ) -> str | None:
        if not match.group("troubleshooting"):
            return None
        link = self.get_wiki_link_from_props(wiki_path=href)
        return f"{rel_prefix}{link}"

    def _process_href_regex_troubleshooting_index(
        self, href: str, rel_prefix: str, match: re.Match[str]
    ) -> str | None:
        if not match.group("troubleshootingindex"):
            return None
        link = self.get_wiki_link_from_props(wiki_path=href)
        return f"{rel_prefix}{link}"

    def _process_href_regex_item(
        self, href: str, rel_prefix: str, match: re.Match[str]
    ) -> str | None:
        if not match.group("item"):
            return None
        link = self.get_item_link_from_props(item_path=href)
        return f"{rel_prefix}{link}"

    def _process_href_regex_kind(
        self, href: str, rel_prefix: str, match: re.Match[str]
    ) -> str | None:
        if not match.group("kind"):
            return None
        if match.group("kind").lower() in NOT_YET_AVAILABLE:
            return build_dynamic_page_link("not_yet_available", href, rel_prefix)
        if match.group("kind").lower() in UNAVAILABLE_OFFLINE:
            return build_dynamic_page_link("unavailable_offline", href, rel_prefix)
        raise Exception(
            f"Unsupported kind '{match.group('kind')}' in _process_href_regex"
        )

    def normalize_href(self, href: str) -> str:
        if href in self.final_hrefs:
            return self.final_hrefs[href]
        try:
            logger.debug(f"Normalizing href {href}")
            # final_href = requests.head(href).headers.get("Location")
            # if final_href is None:
            #     logger.debug(f"Failed to HEAD {href}, falling back to GET")
            final_href = _request_final_url(href)
            # parse final href and remove scheme + netloc + slash
            parsed_final_href = urllib.parse.urlparse(final_href)
            parsed_href = urllib.parse.urlparse(href)
            chars_to_remove = len(parsed_final_href.scheme + "://")

            # remove domain if redirect is on same domain (almost always)
            if parsed_final_href.netloc == parsed_href.netloc:
                chars_to_remove += len(parsed_final_href.netloc)

            final_href = final_href[chars_to_remove:]
            final_href = urllib.parse.unquote(final_href)
        except Exception:
            # Network failures are expected for some missing items. Fall back to the
            # path part of the URL so callers always get a path-shaped value (leading
            # slash, no scheme/host) and cannot mangle it when stripping the slash.
            logger.debug(f"Failed to normalize href {href}, falling back to its path")
            final_href = urllib.parse.unquote(urllib.parse.urlparse(href).path)
        self.final_hrefs[href] = final_href
        logger.debug(f"Result is {final_href}")
        return final_href

    def _process_href_regex(self, href: str, rel_prefix: str) -> str:
        fragment = ""
        if not href.startswith("#"):
            href, fragment = urllib.parse.urldefrag(href)
        if href.startswith("/"):
            href = self.configuration.main_url.geturl() + href
        if href.startswith("http") and "ifixit.com/" in href:
            href = self.normalize_href(href)
            if href.startswith("/"):
                path, sep, query = href.partition("?")
                href = urllib.parse.quote(path) + (f"{sep}{query}" if sep else "")
            else:
                href = urllib.parse.quote(href)
        match = self.href_regex.search(href)
        strict_match = cast(re.Match[str], match)
        res = (
            self._process_href_regex_dynamics(href=href, rel_prefix=rel_prefix)
            or self._process_href_regex_nomatch(
                href=href, rel_prefix=rel_prefix, match=match
            )
            or self._process_href_regex_anchor(match=strict_match)
            or self._process_href_regex_guide(rel_prefix=rel_prefix, match=strict_match)
            or self._process_href_regex_device(
                rel_prefix=rel_prefix, match=strict_match
            )
            or self._process_href_regex_info(rel_prefix=rel_prefix, match=strict_match)
            or self._process_href_regex_user(rel_prefix=rel_prefix, match=strict_match)
            or self._process_href_regex_wiki(
                href=href, rel_prefix=rel_prefix, match=strict_match
            )
            or self._process_href_regex_troubleshooting(
                href=href, rel_prefix=rel_prefix, match=strict_match
            )
            or self._process_href_regex_troubleshooting_index(
                href=href, rel_prefix=rel_prefix, match=strict_match
            )
            or self._process_href_regex_item(
                href=href, rel_prefix=rel_prefix, match=strict_match
            )
            or self._process_href_regex_kind(
                href=href, rel_prefix=rel_prefix, match=strict_match
            )
        )
        if res is None:
            raise Exception("Unsupported match in _process_href_regex")
        return append_fragment_to_link(res, fragment)

    def _process_youtube(self, match: re.Match[str], rel_prefix: str) -> str:
        return (
            f'<a href="'
            f"{self._process_external_url(match.group('youtubesrc'), rel_prefix)}"
            f'">'
            f"<div{self.cleanup_rendered_content(match.group('part1'), rel_prefix)}"
            "youtube-player"
            f"{self.cleanup_rendered_content(match.group('part2'), rel_prefix)}"
            f"{self.cleanup_rendered_content(match.group('part3'), rel_prefix)}"
            "</div></a>"
        )

    def _process_bgdimgurl(self, match: re.Match[str], rel_prefix: str) -> str:
        return (
            f"background-image:url({match.group('quote1')}{rel_prefix}"
            f"{self.get_image_path(match.group('bgdimgurl'))}"
            f"{match.group('quote2')})"
        )

    def _process_video(self) -> str:
        return "<p>Video not scrapped</p>"

    def _process_iframe(self, match: re.Match[str], rel_prefix: str) -> str:
        return (
            f'<a href="'
            f"{self._process_external_url(match.group('iframe_url'), rel_prefix)}"
            f'">External content</a>'
        )

    def inline_sprite(self, url: str, sprite_id: str) -> str:
        """Inline content of a Next.js icon sprite fragment"""
        sprite_url = urllib.parse.urljoin(self.configuration.main_url.geturl(), url)
        cache_key = f"{sprite_url}#{sprite_id}"
        if cache_key not in self.sprite_cache:
            self.sprite_cache[cache_key] = self._extract_symbol(sprite_url, sprite_id)
        return self.sprite_cache[cache_key]

    def _extract_symbol(self, sprite_url: str, sprite_id: str) -> str:
        """Markup for one sprite fragment, including its viewBox when present."""
        try:
            response = requests.get(sprite_url, timeout=10)
            response.raise_for_status()
            content = response.text
        except Exception as exc:
            logger.warning(f"Unable to fetch icon sprite {sprite_url}: {exc}")
            return ""
        match = re.search(
            r'<symbol[^>]*id="' + re.escape(sprite_id) + r'"[^>]*>(.*?)</symbol>',
            content,
            re.DOTALL,
        )
        if match:
            body = match.group(1).strip()
            viewbox = re.search(
                r'<symbol[^>]*id="'
                + re.escape(sprite_id)
                + r'"[^>]*?\bviewBox="([^"]+)"',
                content,
            )
            if viewbox:
                return (
                    '<svg viewBox="'
                    f'{viewbox.group(1)}" width="1em" height="1em" '
                    f'fill="currentColor">{body}</svg>'
                )
            return f'<svg width="1em" height="1em" fill="currentColor">{body}</svg>'
        inner = re.search(r"<svg[^>]*>(.*)</svg>", content, re.DOTALL)
        return inner.group(1).strip() if inner else ""

    def _process_use(self, match: re.Match[str]) -> str:
        """Replace a Next.js sprite reference by the icon markup itself."""
        use_url = match.group("use_url")
        sprite_id = urllib.parse.urldefrag(use_url).fragment
        inlined = self.inline_sprite(use_url, sprite_id) if sprite_id else ""
        if not inlined:
            # Unresolvable icon: emit nothing rather than a broken reference.
            return ""
        return inlined

    def _process_gbl_regex(self, match: re.Match[str], rel_prefix: str) -> str:
        if match.group("image_url"):
            return (
                f"<img{match.group('image_before')}"
                f'src="{rel_prefix}'
                f"{self.get_image_path(match.group('image_url'))}"
                '"'
            )
        if match.group("href_url"):
            href = self._process_href_regex(match.group("href_url"), rel_prefix)
            return f'href="{href}"'
        if match.group("youtubesrc"):
            return self._process_youtube(match=match, rel_prefix=rel_prefix)
        if match.group("bgdimgurl"):
            return self._process_bgdimgurl(match=match, rel_prefix=rel_prefix)
        if match.group("videostuff"):
            return self._process_video()
        if match.group("use_url"):
            return self._process_use(match)
        if match.group("iframe_url"):
            return self._process_iframe(match=match, rel_prefix=rel_prefix)
        raise Exception("Unsupported match in cleanup_rendered_content")

    def cleanup_rendered_content(self, content: str, rel_prefix: str = "../") -> str:
        if self.configuration.no_cleanup:
            return content
        return re.sub(
            self.gbl_regex,
            lambda match: self._process_gbl_regex(match=match, rel_prefix=rel_prefix),
            content,
        )

    def convert_title_to_filename(self, title: str) -> str:
        return re.sub(r"\s", "_", title)

    def add_html_item(
        self, path: str, title: str, content: str, *, is_front: bool = True
    ) -> None:
        with self.lock:
            logger.debug(f"Adding item in ZIM at path '{path}'")
            self.creator.add_item_for(
                path=path,
                title=title,
                content=content,
                mimetype="text/html",
                is_front=is_front,
            )

    def add_redirect(self, path: str, target_path: str) -> None:
        with self.lock:
            logger.debug(f"Adding redirect in ZIM from '{path}' to '{target_path}'")
            self.creator.add_redirect(
                path=path,
                target_path=target_path,
            )

    def get_item_comments_count(self, item: dict[str, Any]) -> int:
        if "comments" not in item:
            return 0
        total = 0
        for comment in item["comments"]:
            total += 1
            if "replies" in comment:
                total += len(comment["replies"])
        return total

    def get_guide_total_comments_count(self, guide: dict[str, Any]) -> int:
        total = self.get_item_comments_count(guide)
        for step in guide["steps"]:
            total += self.get_item_comments_count(step)
        return total

    def get_timestamp_day_rendered(self, timestamp: float) -> str:
        if timestamp:
            return dt.datetime.strftime(
                dt.datetime.fromtimestamp(timestamp, tz=dt.UTC),
                "%d/%m/%y",
            )
        return ""

    def get_user_display_name(self, user: dict[str, Any]) -> str:
        if user["username"] and len(user["username"]) > 0:
            return user["username"]
        if user["unique_username"] and len(user["unique_username"]) > 0:
            return f"@{user['unique_username']}"
        return "Anonymous"
