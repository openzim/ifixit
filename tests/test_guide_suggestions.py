import unittest.mock
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlparse

import pytest

from ifixit2zim.processor import Processor
from ifixit2zim.scraper_guide import ScraperGuide, is_hidden_guide

SLUG = "Guide/Battery+Disconnect/107830"


class RecordingCreator:
    def __init__(self) -> None:
        self.item_calls: list[dict[str, Any]] = []

    def add_item_for(self, **kwargs: Any) -> None:
        self.item_calls.append(kwargs)


class FakeTemplate:
    def render(self, **_kwargs: Any) -> str:
        return "<p>guide</p>"


class FakeSoup:
    """Stand-in for a parsed page; no icon sprites to discover here."""

    def select(self, selector: str, **kwargs: Any) -> list[Any]:  # noqa: ARG002
        return []


class FakeClient:
    """Stands in for IFixitRequestClient.get_soup, always redirecting to SLUG."""

    def get_soup(self, request_path: str) -> tuple[Any, list[str]]:  # noqa: ARG002
        return FakeSoup(), [SLUG]


def _make_scraper() -> ScraperGuide:
    configuration = SimpleNamespace(
        main_url=urlparse("https://www.ifixit.com"),
        no_guide=False,
        guides=set(),
        max_items_per_type=0,
        lang_code="en",
    )
    processor = Processor(
        lock=unittest.mock.MagicMock(),
        configuration=cast(Any, configuration),
        creator=cast(Any, RecordingCreator()),
        imager=cast(Any, SimpleNamespace()),
    )
    context = SimpleNamespace(
        client=FakeClient(),
        configuration=configuration,
        processor=processor,
        metadata=SimpleNamespace(),
        env=SimpleNamespace(),
    )
    scraper = ScraperGuide(cast(Any, context))
    scraper.guide_template = cast(Any, FakeTemplate())
    return scraper


def _guide(*flagids: str) -> dict[str, Any]:
    return {
        "guideid": "107830",
        "type": "teardown",
        "title": "Battery Disconnect",
        "steps": [],
        "flags": [{"flagid": flagid, "title": flagid} for flagid in flagids],
    }


@pytest.mark.parametrize(
    "flagids, hidden",
    [
        ((), False),
        (("GUIDE_STARRED", "GUIDE_MISSING_IMAGES"), False),
        (("GUIDE_PREREQ_ONLY",), True),
        (("GUIDE_DELETE",), True),
        (("GUIDE_STARRED", "GUIDE_IN_PROGRESS"), True),
    ],
)
def test_is_hidden_guide(flagids: tuple[str, ...], *, hidden: bool) -> None:
    assert is_hidden_guide(_guide(*flagids)) is hidden


def test_guide_without_flags_key_is_not_hidden() -> None:
    assert is_hidden_guide({"guideid": "107830"}) is False


@pytest.mark.parametrize(
    "flagids, is_front",
    [
        (("GUIDE_STARRED",), True),
        (("GUIDE_PREREQ_ONLY",), False),
        (("GUIDE_DELETE",), False),
        (("GUIDE_IN_PROGRESS",), False),
    ],
)
def test_guide_page_is_front_only_when_not_hidden(
    flagids: tuple[str, ...], *, is_front: bool
) -> None:
    """Hidden guides are still added to the ZIM, but not as front articles."""
    scraper = _make_scraper()

    with unittest.mock.patch.object(
        scraper.processor, "normalize_href", return_value=SLUG
    ):
        scraper.process_one_item("107830", {}, _guide(*flagids))

    calls = cast(RecordingCreator, scraper.processor.creator).item_calls
    assert len(calls) == 1
    assert calls[0]["path"] == SLUG
    assert calls[0]["is_front"] is is_front
