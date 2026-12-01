import threading
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlparse

from ifixit2zim.processor import Processor
from ifixit2zim.scraper_info import ScraperInfo


class _RecordingProcessor(Processor):
    def __init__(self) -> None:
        super().__init__(
            lock=threading.Lock(),
            configuration=cast(Any, SimpleNamespace()),
            creator=cast(Any, SimpleNamespace()),
            imager=cast(Any, SimpleNamespace()),
        )
        self.html_items: list[tuple[str, str]] = []
        self.redirects: list[tuple[str, str, str]] = []

    def normalize_href(self, href: str) -> str:  # noqa: ARG002
        # Simulate both titles redirecting to the same canonical page.
        return "/Info/C/CA Guarantee"

    def add_html_item(
        self,
        path: str,
        title: str,
        content: str,  # noqa: ARG002
        *,
        is_front: bool = True,  # noqa: ARG002
    ) -> None:
        self.html_items.append((path, title))

    def add_dynamic_html_redirect(
        self,
        *,
        path: str,
        kind: str,
        value: str,
        title: str = "",  # noqa: ARG002
    ) -> None:
        self.redirects.append((path, kind, value))


def _make_scraper() -> tuple[ScraperInfo, _RecordingProcessor]:
    processor = _RecordingProcessor()
    configuration = SimpleNamespace(
        main_url=urlparse("https://www.ifixit.com"),
        lang_code="en",
    )
    env = SimpleNamespace(
        get_template=lambda _name: SimpleNamespace(render=lambda **_kwargs: "<html/>")  # pyright: ignore[reportUnknownLambdaType]
    )
    context = SimpleNamespace(
        configuration=configuration,
        processor=processor,
        env=env,
        metadata=SimpleNamespace(),
        client=SimpleNamespace(
            get_api_content=lambda _path: {  # pyright: ignore[reportUnknownLambdaType]
                "title": "Account Deletion",
                "display_title": "Account Deletion",
            }
        ),
    )
    scraper = ScraperInfo(cast(Any, context))
    scraper.setup()
    return scraper, processor


def test_alias_info_redirecting_to_same_path_is_skipped() -> None:
    scraper, processor = _make_scraper()

    scraper.process_one_item(
        "ca_ifixit_guarentee",
        {"info_title": "CA iFixit Guarentee"},
        {"title": "CA iFixit Guarentee", "display_title": "CA iFixit Guarentee"},
    )
    scraper.process_one_item(
        "the_ifixit_guarantee_-_ca",
        {"info_title": "The iFixit Guarantee - CA"},
        {
            "title": "The iFixit Guarantee - CA",
            "display_title": "The iFixit Guarantee - CA",
        },
    )

    assert processor.html_items == [
        ("Info/C/CA Guarantee", "CA iFixit Guarentee"),
    ]


def test_redirect_yields_to_path_already_written_by_real_page() -> None:
    scraper, processor = _make_scraper()

    scraper.process_one_item(
        "the_ifixit_guarantee_-_ca",
        {"info_title": "The iFixit Guarantee - CA"},
        {
            "title": "The iFixit Guarantee - CA",
            "display_title": "The iFixit Guarantee - CA",
        },
    )
    scraper.add_item_redirect(
        "ca_ifixit_guarentee",
        {"info_title": "CA iFixit Guarentee"},
        "missing",
    )

    assert processor.html_items == [
        ("Info/C/CA Guarantee", "The iFixit Guarantee - CA"),
    ]
    assert processor.redirects == []


def test_unscrapped_placeholder_yields_to_path_already_written() -> None:
    """Leftover link placeholders must not overwrite a real page."""
    scraper, processor = _make_scraper()

    scraper.process_one_item(
        "account_deletion",
        {"info_title": "Account Deletion"},
        {"title": "Account Deletion", "display_title": "Account Deletion"},
    )
    scraper.record_item_link("eu_account_deletion", "Info/C/CA Guarantee")
    scraper.items_queue.put({"key": "eu_account_deletion", "data": {}})

    scraper.add_redirects_for_unscrapped_items()

    assert processor.html_items == [
        ("Info/C/CA Guarantee", "Account Deletion"),
    ]
    assert processor.redirects == []


def test_written_item_forgets_its_links() -> None:
    """A successfully scraped item must not leave a placeholder behind."""
    scraper, processor = _make_scraper()

    scraper.record_item_link("account_deletion", "Info/Account_Deletion")
    scraper.scrape_one_item("account_deletion", {"info_title": "Account Deletion"})

    assert scraper.item_links == {}
    assert processor.html_items == [
        ("Info/C/CA Guarantee", "Account Deletion"),
    ]
