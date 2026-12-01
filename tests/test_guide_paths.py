import unittest.mock
import urllib.parse
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlparse

from ifixit2zim.processor import Processor
from ifixit2zim.scraper_guide import ScraperGuide


class RecordingCreator:
    def __init__(self) -> None:
        self.item_calls: list[dict[str, Any]] = []

    def add_item_for(self, **kwargs: Any) -> None:
        self.item_calls.append(kwargs)

    def add_redirect(self, **kwargs: Any) -> None:
        self.item_calls.append(kwargs)


class FakeTemplate:
    def render(self, **kwargs: Any) -> str:
        return f"redirect to {kwargs['target']}"


class FakeEnv:
    def get_template(self, _name: str) -> FakeTemplate:
        return FakeTemplate()


def _make_processor() -> Processor:
    configuration = SimpleNamespace(
        main_url=urlparse("https://www.ifixit.com"),
        no_guide=False,
        guides=set(),
        no_cleanup=False,
        max_items_per_type=0,
        lang_code="en",
    )
    return Processor(
        lock=unittest.mock.MagicMock(),
        configuration=cast(Any, configuration),
        creator=cast(Any, RecordingCreator()),
        imager=cast(Any, SimpleNamespace()),
    )


def _make_scraper(processor: Processor) -> ScraperGuide:
    context = SimpleNamespace(
        configuration=processor.configuration,
        processor=processor,
        metadata=SimpleNamespace(),
        env=FakeEnv(),
    )
    return ScraperGuide(cast(Any, context))


SLUG = "Guide/Battery+Disconnect/107830"


def test_link_uses_resolved_slug_path() -> None:
    processor = _make_processor()
    scraper = _make_scraper(processor)

    with unittest.mock.patch.object(processor, "normalize_href", return_value=SLUG):
        link = scraper.get_guide_link_from_props(
            guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
        )

    assert link == urllib.parse.quote(SLUG)


def test_path_is_resolved_only_once_per_guide() -> None:
    processor = _make_processor()
    scraper = _make_scraper(processor)

    with unittest.mock.patch.object(
        processor, "normalize_href", return_value=SLUG
    ) as resolver:
        for _ in range(5):
            scraper.get_guide_link_from_props(
                guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
            )

    assert resolver.call_count == 1


def test_unredirected_url_is_never_emitted() -> None:
    """``Guide/-/<id>`` is not an entry path; it must never become a link."""
    processor = _make_processor()
    scraper = _make_scraper(processor)

    with unittest.mock.patch.object(
        processor, "normalize_href", return_value="/Guide/-/107830"
    ):
        link = scraper.get_guide_link_from_props(
            guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
        )

    assert "Guide/-/" not in link
    assert link.startswith("home/unavailable_offline#url=")


def test_failure_yields_a_valid_link_and_is_not_cached() -> None:
    processor = _make_processor()
    scraper = _make_scraper(processor)

    with unittest.mock.patch.object(
        processor, "normalize_href", side_effect=RuntimeError("network down")
    ):
        link = scraper.get_guide_link_from_props(
            guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
        )
    assert link.startswith("home/unavailable_offline#url=")

    # A later attempt must retry rather than inherit the failure.
    with unittest.mock.patch.object(
        processor, "normalize_href", return_value=SLUG
    ) as resolver:
        link2 = scraper.get_guide_link_from_props(
            guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
        )

    assert resolver.call_count == 1
    assert link2 == urllib.parse.quote(SLUG)


def test_placeholder_uses_the_path_the_link_used() -> None:
    processor = _make_processor()
    scraper = _make_scraper(processor)

    with unittest.mock.patch.object(processor, "normalize_href", return_value=SLUG):
        link = scraper.get_guide_link_from_props(
            guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
        )
        scraper.add_item_redirect(
            "107830", {"guidetitle": "Battery Disconnect"}, "missing"
        )

    calls = cast(RecordingCreator, processor.creator).item_calls
    # The entry is stored literally; the link is the quoted form of it.
    assert calls[0]["path"] == SLUG
    assert link == urllib.parse.quote(SLUG)


def test_skipped_guide_points_at_not_scrapped() -> None:
    processor = _make_processor()
    processor.configuration.guides = {"999"}
    scraper = _make_scraper(processor)

    with unittest.mock.patch.object(processor, "normalize_href", return_value=SLUG):
        link = scraper.get_guide_link_from_props(
            guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
        )

    assert link.startswith("home/not_scrapped#url=")
