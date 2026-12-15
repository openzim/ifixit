import unittest.mock
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlparse

from ifixit2zim.processor import Processor
from ifixit2zim.scraper_category import ScraperCategory
from ifixit2zim.scraper_wiki import ScraperWiki


class RecordingCreator:
    def __init__(self) -> None:
        self.item_calls: list[dict[str, Any]] = []

    def add_item_for(self, **kwargs: Any) -> None:
        self.item_calls.append(kwargs)

    def add_redirect(self, **kwargs: Any) -> None:
        self.item_calls.append(kwargs)


class FakeTemplate:
    def render(self, **_kwargs: Any) -> str:
        return "<html>category</html>"


def _make_scrapers() -> tuple[Processor, ScraperCategory, ScraperWiki]:
    configuration = SimpleNamespace(
        main_url=urlparse("https://www.ifixit.com"),
        no_category=False,
        categories=set(),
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
        configuration=configuration,
        processor=processor,
        metadata=SimpleNamespace(),
        env=SimpleNamespace(),
    )
    category_scraper = ScraperCategory(cast(Any, context))
    category_scraper.category_template = cast(Any, FakeTemplate())
    wiki_scraper = ScraperWiki(cast(Any, context))
    processor.get_wiki_link_from_props = wiki_scraper.get_wiki_link_from_props
    return processor, category_scraper, wiki_scraper


TROUBLESHOOTING_PATH = "Troubleshooting/JBL_Bluetooth_Speaker/Crackling/640326"


def test_category_redirecting_to_troubleshooting_is_delegated_to_wiki_scraper() -> None:
    processor, category_scraper, wiki_scraper = _make_scrapers()

    with unittest.mock.patch.object(
        processor, "normalize_href", return_value=f"/{TROUBLESHOOTING_PATH}"
    ):
        link = category_scraper.get_category_link_from_props(
            "JBL Bluetooth Speaker Crackling"
        )

    assert link == TROUBLESHOOTING_PATH
    assert category_scraper.items_queue.empty()
    assert wiki_scraper.items_queue.get(block=False)["key"] == TROUBLESHOOTING_PATH


def test_category_process_skips_non_device_path_and_queues_wiki() -> None:
    processor, category_scraper, wiki_scraper = _make_scrapers()

    with unittest.mock.patch.object(
        processor, "normalize_href", return_value=f"/{TROUBLESHOOTING_PATH}"
    ):
        category_scraper.process_one_item(
            "jbl_bluetooth_speaker_crackling",
            {"category_title": "JBL Bluetooth Speaker Crackling"},
            {
                "title": "JBL Bluetooth Speaker Crackling",
                "display_title": "JBL Bluetooth Speaker Crackling",
            },
        )

    creator = cast(RecordingCreator, processor.creator)
    assert creator.item_calls == []
    assert wiki_scraper.items_queue.get(block=False)["key"] == TROUBLESHOOTING_PATH


def test_category_redirecting_to_other_non_device_path_points_to_unavailable() -> None:
    processor, category_scraper, wiki_scraper = _make_scrapers()

    with unittest.mock.patch.object(
        processor, "normalize_href", return_value="/Store/Parts"
    ):
        link = category_scraper.get_category_link_from_props("Some Store Category")
        category_scraper.process_one_item(
            "some_store_category",
            {"category_title": "Some Store Category"},
            {
                "title": "Some Store Category",
                "display_title": "Some Store Category",
            },
        )

    assert link == "home/unavailable_offline#url=Store%2FParts"
    assert category_scraper.items_queue.empty()
    assert wiki_scraper.items_queue.empty()
    assert cast(RecordingCreator, processor.creator).item_calls == []


def test_category_missing_redirect_skipped_for_non_device_path() -> None:
    processor, category_scraper, _wiki_scraper = _make_scrapers()

    with unittest.mock.patch.object(
        processor, "normalize_href", return_value=f"/{TROUBLESHOOTING_PATH}"
    ):
        category_scraper.add_item_redirect(
            "jbl_bluetooth_speaker_crackling",
            {"category_title": "JBL Bluetooth Speaker Crackling"},
            "missing",
        )

    assert cast(RecordingCreator, processor.creator).item_calls == []


def test_normal_device_category_is_rendered_and_written() -> None:
    processor, category_scraper, wiki_scraper = _make_scrapers()

    with unittest.mock.patch.object(
        processor, "normalize_href", return_value="/Device/JBL_Bluetooth_Speaker"
    ):
        category_scraper.process_one_item(
            "jbl_bluetooth_speaker",
            {"category_title": "JBL Bluetooth Speaker"},
            {
                "title": "JBL Bluetooth Speaker",
                "display_title": "JBL Bluetooth Speaker",
            },
        )

    creator = cast(RecordingCreator, processor.creator)
    assert [c["path"] for c in creator.item_calls] == ["Device/JBL_Bluetooth_Speaker"]
    assert wiki_scraper.items_queue.empty()


def test_category_path_normalizes_unicode_whitespace() -> None:
    processor, category_scraper, _wiki_scraper = _make_scrapers()
    seen_hrefs: list[str] = []

    def fake_normalize(href: str) -> str:
        seen_hrefs.append(href)
        return "/Device/iRobot_Braava_Jet_244"

    with unittest.mock.patch.object(
        processor, "normalize_href", side_effect=fake_normalize
    ):
        link = category_scraper.get_category_link_from_props(
            "iRobot Braava Jet\u00a0244"
        )

    assert seen_hrefs == ["https://www.ifixit.com/Device/iRobot Braava Jet 244"]
    assert link == "Device/iRobot_Braava_Jet_244"
