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


class FakeSoup:
    """Stand-in for a parsed guide page; no icon sprites to learn here."""

    def select(self, _selector: str) -> list[Any]:
        return []


class FakeClient:
    """Stands in for IFixitRequestClient.get_soup."""

    def __init__(self, path: str | None = None, *, fail: bool = False) -> None:
        self.path = path
        self.fail = fail
        self.calls = 0

    def get_soup(self, request_path: str) -> tuple[Any, list[str]]:
        self.calls += 1
        # get_url() concatenates main_url + path, so a leading "/" is mandatory
        assert request_path.startswith("/"), request_path
        if self.fail:
            raise RuntimeError("network down")
        # a redirect chain ending at the canonical path
        return FakeSoup(), ["Guide/-/1", self.path or request_path]


def _make_scraper(
    processor: Processor, client: FakeClient | None = None
) -> ScraperGuide:
    context = SimpleNamespace(
        client=client or FakeClient(),
        configuration=processor.configuration,
        processor=processor,
        metadata=SimpleNamespace(),
        env=FakeEnv(),
    )
    return ScraperGuide(cast(Any, context))


SLUG = "Guide/Battery+Disconnect/107830"


def test_link_uses_resolved_slug_path() -> None:
    processor = _make_processor()
    scraper = _make_scraper(processor, FakeClient(path=SLUG))

    link = scraper.get_guide_link_from_props(
        guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
    )

    assert link == urllib.parse.quote(SLUG)


def test_guide_page_is_fetched_only_once() -> None:
    processor = _make_processor()
    client = FakeClient(path=SLUG)
    scraper = _make_scraper(processor, client)

    for _ in range(5):
        scraper.get_guide_link_from_props(
            guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
        )

    assert client.calls == 1


def test_unredirected_url_is_never_emitted() -> None:
    """``Guide/-/<id>`` is not an entry path; it must never become a link."""
    processor = _make_processor()
    # no redirect happened: the chain ends on the requested path
    scraper = _make_scraper(processor, FakeClient(path="Guide/-/107830"))

    link = scraper.get_guide_link_from_props(
        guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
    )

    assert "Guide/-/" not in link
    assert link.startswith("home/unavailable_offline#url=")


def test_fetch_failure_yields_a_valid_link() -> None:
    processor = _make_processor()
    scraper = _make_scraper(processor, FakeClient(fail=True))

    link = scraper.get_guide_link_from_props(
        guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
    )

    assert link.startswith("home/unavailable_offline#url=")


def test_placeholder_uses_the_path_the_link_used() -> None:
    processor = _make_processor()
    scraper = _make_scraper(processor, FakeClient(path=SLUG))

    link = scraper.get_guide_link_from_props(
        guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
    )
    scraper.add_item_redirect("107830", {"guidetitle": "Battery Disconnect"}, "missing")

    calls = cast(RecordingCreator, processor.creator).item_calls
    # The entry is stored literally; the link is the quoted form of it.
    assert calls[0]["path"] == SLUG
    assert link == urllib.parse.quote(SLUG)


def test_skipped_guide_points_at_not_scrapped() -> None:
    processor = _make_processor()
    processor.configuration.guides = {"999"}
    scraper = _make_scraper(processor, FakeClient(path=SLUG))

    link = scraper.get_guide_link_from_props(
        guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
    )

    assert link.startswith("home/not_scrapped#url=")


def test_api_guide_object_fills_title_and_locale_of_guide_requested_on_cli() -> None:
    processor = _make_processor()
    processor.configuration.guides = {"107830"}  # pyright: ignore[reportAttributeAccessIssue]
    scraper = _make_scraper(processor, FakeClient(path=SLUG))
    scraper.build_expected_items()

    # The API returns ``guideid`` as an int, while --guides values are strings.
    scraper.get_guide_link_from_obj(
        {
            "guideid": 107830,
            "locale": "fr",
            "title": "Débrancher la batterie",
        }
    )

    assert (
        scraper.expected_items_keys["107830"]["guidetitle"] == "Débrancher la batterie"
    )
    assert scraper.expected_items_keys["107830"]["locale"] == "fr"


def test_guide_page_cache_and_unresolved_ids_handle_int_and_str() -> None:
    processor = _make_processor()
    client = FakeClient(path=SLUG)
    scraper = _make_scraper(processor, client)

    scraper.get_guide_link_from_props(
        guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
    )
    scraper._fetch_guide_page(cast(Any, 107830))  # pyright: ignore[reportPrivateUsage]

    assert client.calls == 1

    failing_scraper = _make_scraper(_make_processor(), FakeClient(fail=True))
    failing_scraper._fetch_guide_page(cast(Any, 107830))  # pyright: ignore[reportPrivateUsage]
    failing_scraper._fetch_guide_page("107831")  # pyright: ignore[reportPrivateUsage]
    failing_scraper.finalize()

    assert failing_scraper.unresolved_guideinfo == {"107830", "107831"}


def test_missing_or_errored_guide_linked_later_gets_placeholder_in_finalize() -> None:
    steam_slug = "Guide/Steam+Deck+Fan+Replacement/148903"
    processor = _make_processor()
    processor.configuration.guides = {"148903"}  # pyright: ignore[reportAttributeAccessIssue]
    scraper = _make_scraper(processor, FakeClient(path=steam_slug))
    scraper.build_expected_items()

    # Guide fails before any category links to it: add_item_redirect defers.
    item = scraper.items_queue.get(block=False)
    scraper.missing_items_keys.add(item["key"])
    scraper.add_item_missing_redirect(item["key"], item["data"])
    creator = cast(RecordingCreator, processor.creator)
    assert creator.item_calls == []

    # Later, a device page links to the guide.
    link = scraper.get_guide_link_from_props(
        guideid="148903", guidetitle="Steam Deck Fan Replacement", guidelocale="en"
    )
    assert link == urllib.parse.quote(steam_slug)

    # finalize() writes the placeholder for the late-recorded link path.
    scraper.finalize()

    assert len(creator.item_calls) == 1
    assert creator.item_calls[0]["path"] == steam_slug
    assert "home/missing#url=" in creator.item_calls[0]["content"]


def test_failed_guide_already_redirected_does_not_emit_duplicate_in_finalize() -> None:
    processor = _make_processor()
    scraper = _make_scraper(processor, FakeClient(path=SLUG))

    scraper.get_guide_link_from_props(
        guideid="107830", guidetitle="Battery Disconnect", guidelocale="en"
    )
    scraper.error_items_keys.add("107830")
    scraper.add_item_error_redirect("107830", {"guidetitle": "Battery Disconnect"})
    scraper.finalize()

    creator = cast(RecordingCreator, processor.creator)
    assert [c["path"] for c in creator.item_calls] == [SLUG]


def test_failed_guide_linked_under_multiple_paths_gets_all_placeholders() -> None:
    processor = _make_processor()
    scraper = _make_scraper(processor, FakeClient(path=SLUG))

    scraper.record_item_link("107830", "Guide/Old+Slug/107830")
    scraper.record_item_link("107830", SLUG)
    scraper.error_items_keys.add("107830")
    scraper.add_item_error_redirect("107830", {"guidetitle": "Battery Disconnect"})
    scraper.finalize()

    creator = cast(RecordingCreator, processor.creator)
    assert sorted(c["path"] for c in creator.item_calls) == sorted(
        ["Guide/Old+Slug/107830", SLUG]
    )
