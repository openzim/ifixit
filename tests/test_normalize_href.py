import threading
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlparse

import pytest

import ifixit2zim.processor as processor_module
from ifixit2zim.processor import Processor
from ifixit2zim.scraper_category import ScraperCategory
from ifixit2zim.scraper_guide import ScraperGuide
from ifixit2zim.scraper_info import ScraperInfo
from ifixit2zim.scraper_user import ScraperUser


def _make_configuration() -> Any:
    return SimpleNamespace(main_url=urlparse("https://www.ifixit.com"))


def _make_processor() -> Processor:
    return Processor(
        lock=threading.Lock(),
        configuration=_make_configuration(),
        creator=cast(Any, SimpleNamespace()),
        imager=cast(Any, SimpleNamespace()),
    )


def test_normalize_href_returns_path_when_request_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processor = _make_processor()

    def fail(_href: str) -> str:
        raise RuntimeError("network is down")

    monkeypatch.setattr(processor_module, "_request_final_url", fail)

    assert processor.normalize_href(
        "https://www.ifixit.com/Device/GE Refrigerator PSB42"
    ) == ("/Device/GE Refrigerator PSB42")


@pytest.mark.parametrize(
    ("scraper_class", "build_method", "args", "expected"),
    [
        (
            ScraperCategory,
            "_build_category_path",
            ("GE Refrigerator PSB42",),
            "https://www.ifixit.com/Device/GE Refrigerator PSB42",
        ),
        (
            ScraperGuide,
            "_build_guide_path",
            ("123", "Some Guide"),
            "https://www.ifixit.com/Guide/-/123",
        ),
        (
            ScraperUser,
            "_build_user_path",
            ("42", "Some User"),
            "https://www.ifixit.com/User/42/Some User",
        ),
        (
            ScraperInfo,
            "_build_info_path",
            ("Some Info",),
            "https://www.ifixit.com/Info/Some Info",
        ),
    ],
)
def test_build_paths_do_not_strip_first_character_of_absolute_fallback(
    monkeypatch: pytest.MonkeyPatch,
    scraper_class: type[Any],
    build_method: str,
    args: tuple[str, ...],
    expected: str,
) -> None:
    processor = _make_processor()

    monkeypatch.setattr(processor, "normalize_href", lambda href: href)  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    context = SimpleNamespace(
        configuration=_make_configuration(),
        processor=processor,
    )
    scraper = scraper_class(cast(Any, context))

    built = cast(str, getattr(scraper, build_method)(*args))

    assert built == expected
