import unittest.mock
import urllib.parse
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlparse

import pytest
from jinja2 import Environment, select_autoescape

from ifixit2zim.processor import Processor
from ifixit2zim.scraper_user import ScraperUser


class RecordingCreator:
    def __init__(self) -> None:
        self.item_calls: list[dict[str, Any]] = []

    def add_item_for(self, **kwargs: Any) -> None:
        self.item_calls.append(kwargs)

    def add_redirect(self, **kwargs: Any) -> None:
        self.item_calls.append(kwargs)


def _make_processor() -> Processor:
    configuration = SimpleNamespace(
        main_url=urlparse("https://www.ifixit.com"),
        no_user=False,
        no_cleanup=False,
        users=set(),
        max_items_per_type=0,
    )
    return Processor(
        lock=unittest.mock.MagicMock(),
        configuration=cast(Any, configuration),
        creator=cast(Any, RecordingCreator()),
        imager=cast(Any, SimpleNamespace()),
    )


def _make_user_scraper(processor: Processor) -> ScraperUser:
    context = SimpleNamespace(
        configuration=processor.configuration,
        processor=processor,
        metadata=SimpleNamespace(),
        env=SimpleNamespace(),
    )
    return ScraperUser(cast(Any, context))


def test_user_path_does_not_need_a_network_lookup() -> None:
    processor = _make_processor()
    scraper = _make_user_scraper(processor)

    with unittest.mock.patch.object(
        processor, "normalize_href", side_effect=AssertionError("network used")
    ):
        path = scraper._build_user_path("10", "Matt Barnes")  # pyright: ignore[reportPrivateUsage]

    assert path == "User/10/Matt Barnes"


@pytest.mark.parametrize(
    ("username", "expected_path", "expected_link"),
    [
        ("Matt Barnes", "User/10/Matt Barnes", "User/10/Matt%20Barnes"),
        # Stored paths keep the names as iFixit returns them, while links are
        # percent-encoded (like guide links) so they resolve back to the entry.
        ("duckiputz+fb", "User/10/duckiputz+fb", "User/10/duckiputz%2Bfb"),
        ("Samsung s9+", "User/10/Samsung s9+", "User/10/Samsung%20s9%2B"),
        ("J'mel Henneman", "User/10/J'mel Henneman", "User/10/J%27mel%20Henneman"),
        ("100% legit", "User/10/100% legit", "User/10/100%25%20legit"),
        # A slash would add a path segment, so it must not leak into the path.
        ("a/b", "User/10/a b", "User/10/a%20b"),
    ],
)
def test_user_link_matches_stored_path(
    username: str, expected_path: str, expected_link: str
) -> None:
    processor = _make_processor()
    scraper = _make_user_scraper(processor)

    with unittest.mock.patch.object(
        processor, "normalize_href", side_effect=AssertionError("network used")
    ):
        link = scraper.get_user_link_from_props(userid="10", usertitle=username)
        path = scraper._build_user_path("10", username)  # pyright: ignore[reportPrivateUsage]

    assert path == expected_path
    assert link == expected_link
    assert urllib.parse.unquote(link) == path
    assert scraper.item_links["10"] == {expected_path}


def test_user_link_encodes_characters_that_break_urls() -> None:
    processor = _make_processor()
    scraper = _make_user_scraper(processor)

    link = scraper.get_user_link_from_props(userid="10", usertitle="a?b#c'd&e%f")

    assert "?" not in link
    assert "#" not in link
    assert "'" not in link
    assert "&" not in link
    assert urllib.parse.unquote(link) == "User/10/a?b#c'd&e%f"


def test_user_link_survives_jinja_autoescape() -> None:
    processor = _make_processor()
    scraper = _make_user_scraper(processor)
    env = Environment(autoescape=select_autoescape())
    env.filters["get_user_link_from_obj"] = scraper.get_user_link_from_obj
    template = env.from_string(
        '<a href="../../{{ user | get_user_link_from_obj }}">link</a>'
    )

    rendered = template.render(user={"userid": 1085110, "username": "J'mel Henneman"})

    assert rendered == '<a href="../../User/1085110/J%27mel%20Henneman">link</a>'


class FakeTemplate:
    def render(self, **_kwargs: Any) -> str:
        return "<html></html>"


def _make_rendering_user_scraper(
    processor: Processor, users: set[str] | None = None
) -> ScraperUser:
    processor.configuration.users = users or set()  # pyright: ignore[reportAttributeAccessIssue]
    processor.configuration.lang_code = "en"  # pyright: ignore[reportAttributeAccessIssue]
    scraper = _make_user_scraper(processor)
    scraper.user_template = cast(Any, FakeTemplate())
    return scraper


def test_api_user_object_fills_title_of_user_requested_on_cli() -> None:
    processor = _make_processor()
    scraper = _make_rendering_user_scraper(processor, users={"10"})
    scraper.build_expected_items()

    # The API returns ``userid`` as an int, while --user values are strings.
    scraper.get_user_link_from_obj({"userid": 10, "username": "Matt Barnes"})

    assert scraper.expected_items_keys["10"]["usertitle"] == "Matt Barnes"


def test_alternate_user_titles_are_merged_across_id_types() -> None:
    processor = _make_processor()
    scraper = _make_rendering_user_scraper(processor)

    # Linked first from an API object (int id), then from an HTML link with an
    # older username (str id parsed from the URL).
    scraper.get_user_link_from_obj({"userid": 10, "username": "Matt Barnes"})
    scraper.get_user_link_from_props(userid="10", usertitle="Old Name")

    item = scraper.items_queue.get(block=False)
    scraper.process_one_item(
        item["key"],
        item["data"],
        {"userid": 10, "username": "Matt Barnes"},
    )
    scraper.finalize()

    creator = cast(RecordingCreator, processor.creator)
    assert {
        "path": "User/10/Old Name",
        "target_path": "User/10/Matt Barnes",
    } in creator.item_calls


def test_alternate_title_seen_after_processing_gets_redirect_in_finalize() -> None:
    processor = _make_processor()
    scraper = _make_rendering_user_scraper(processor)

    scraper.get_user_link_from_obj({"userid": 4097219, "username": "Maria Parker"})
    item = scraper.items_queue.get(block=False)
    scraper.process_one_item(
        item["key"],
        item["data"],
        {"userid": 4097219, "username": "Maria Parker"},
    )

    # Another user profile or later pass links to this user under an older name.
    scraper.get_user_link_from_props(userid="4097219", usertitle="Maria Old")
    scraper.finalize()

    creator = cast(RecordingCreator, processor.creator)
    assert {
        "path": "User/4097219/Maria Old",
        "target_path": "User/4097219/Maria Parker",
    } in creator.item_calls


def test_renamed_user_first_linked_with_old_name_gets_redirect() -> None:
    processor = _make_processor()
    scraper = _make_rendering_user_scraper(processor)

    # First (and only) link comes from a guide whose author data still has the old name.
    scraper.get_user_link_from_obj({"userid": 4559332, "username": "LP."})
    # Also linked later under the new canonical name: must not emit a self-redirect.
    scraper.get_user_link_from_obj({"userid": 4559332, "username": "Lemon"})

    item = scraper.items_queue.get(block=False)
    scraper.process_one_item(
        item["key"],
        item["data"],
        {"userid": 4559332, "username": "Lemon"},
    )
    scraper.finalize()

    creator = cast(RecordingCreator, processor.creator)
    redirects = [c for c in creator.item_calls if "target_path" in c]
    assert redirects == [
        {
            "path": "User/4559332/LP.",
            "target_path": "User/4559332/Lemon",
        }
    ]


def test_duplicate_alternate_titles_emit_single_redirect() -> None:
    processor = _make_processor()
    scraper = _make_rendering_user_scraper(processor)

    scraper.get_user_link_from_obj({"userid": 10, "username": "Matt Barnes"})
    scraper.get_user_link_from_props(userid="10", usertitle="Old Name")
    scraper.get_user_link_from_props(userid="10", usertitle="Old Name")
    # Slashes collapse to spaces, so "a/b" and "a b" map to the same path.
    scraper.get_user_link_from_props(userid="10", usertitle="a/b")
    scraper.get_user_link_from_props(userid="10", usertitle="a b")

    item = scraper.items_queue.get(block=False)
    scraper.process_one_item(
        item["key"],
        item["data"],
        {"userid": 10, "username": "Matt Barnes"},
    )
    scraper.finalize()

    creator = cast(RecordingCreator, processor.creator)
    redirects = [c for c in creator.item_calls if "target_path" in c]
    assert redirects == [
        {"path": "User/10/Old Name", "target_path": "User/10/Matt Barnes"},
        {"path": "User/10/a b", "target_path": "User/10/Matt Barnes"},
    ]


@pytest.mark.parametrize(
    ("raw_href", "normalized", "rel_prefix", "expected_href", "expected_path"),
    [
        (
            "https://www.ifixit.com/User/5197141/Haider+Syed",
            "/User/5197141/Haider+Syed",
            "../",
            "../User/5197141/Haider%20Syed",
            "User/5197141/Haider Syed",
        ),
        (
            "https://de.ifixit.com/User/4097219/Maria+Parker?pk_vid=6f0e57ae9e101a3d1718029023f1efec",
            "/User/4097219/Maria+Parker?pk_vid=6f0e57ae9e101a3d1718029023f1efec",
            "../../",
            "../../User/4097219/Maria%20Parker",
            "User/4097219/Maria Parker",
        ),
        (
            "https://www.ifixit.com/User/1162242/Adam+O%27Camb?pk_vid=123#bio",
            "/User/1162242/Adam+O'Camb?pk_vid=123",
            "../../",
            "../../User/1162242/Adam%20O%27Camb#bio",
            "User/1162242/Adam O'Camb",
        ),
    ],
)
def test_html_user_href_decodes_pluses_and_strips_query_string(
    raw_href: str,
    normalized: str,
    rel_prefix: str,
    expected_href: str,
    expected_path: str,
) -> None:
    processor = _make_processor()
    scraper = _make_rendering_user_scraper(processor)
    processor.get_user_link_from_props = scraper.get_user_link_from_props

    with unittest.mock.patch.object(
        processor, "normalize_href", return_value=normalized
    ):
        rewritten = processor._process_href_regex(raw_href, rel_prefix)  # pyright: ignore[reportPrivateUsage]

    assert rewritten == expected_href
    userid = expected_path.split("/")[1]
    assert scraper.item_links[userid] == {expected_path}


def test_failed_user_linked_later_gets_placeholder_in_finalize() -> None:
    processor = _make_processor()
    scraper = _make_rendering_user_scraper(processor, users={"10"})
    scraper.context.env = SimpleNamespace(  # pyright: ignore[reportAttributeAccessIssue]
        get_template=lambda _name: FakeTemplate()  # pyright: ignore[reportUnknownLambdaType]
    )
    scraper.build_expected_items()

    # Fails while still at UNKNOWN_TITLE: add_item_redirect cannot write yet.
    item = scraper.items_queue.get(block=False)
    scraper.missing_items_keys.add(item["key"])
    scraper.add_item_missing_redirect(item["key"], item["data"])
    creator = cast(RecordingCreator, processor.creator)
    assert creator.item_calls == []

    # Later linked from another page; finalize() emits the placeholder.
    scraper.get_user_link_from_props(userid="10", usertitle="Matt Barnes")
    scraper.finalize()

    assert [c["path"] for c in creator.item_calls] == ["User/10/Matt Barnes"]
