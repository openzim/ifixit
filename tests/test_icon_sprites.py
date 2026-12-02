import threading
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlparse

import pytest

from ifixit2zim.processor import Processor

SPRITE = (
    '<svg xmlns="http://www.w3.org/2000/svg">'
    '<symbol id="circle-info" viewBox="0 0 512 512" overflow="visible">'
    '<path d="M0 0h512v512H0z"/>'
    "</symbol></svg>"
)

SPRITE_URL = "/_next/charge/icons/v7/duotone/solid/circle-info.svg?v=3#circle-info"
USE_HREF = f'<svg width="16" height="16"><use href="{SPRITE_URL}" /></svg>'


def _make_processor() -> Processor:
    return Processor(
        lock=threading.Lock(),
        configuration=cast(
            Any,
            SimpleNamespace(
                main_url=urlparse("https://www.ifixit.com"), no_cleanup=False
            ),
        ),
        creator=cast(Any, SimpleNamespace()),
        imager=cast(Any, SimpleNamespace()),
    )


def test_sprite_reference_is_inlined_not_routed_to_external_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processor = _make_processor()
    monkeypatch.setattr(
        processor,
        "_extract_symbol",
        lambda _url, _id: '<svg viewBox="0 0 512 512" width="1em" height="1em"/>',  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    )

    out = processor.cleanup_rendered_content(USE_HREF, "../../")

    assert "external_content" not in out
    assert "_next" not in out
    assert 'viewBox="0 0 512 512"' in out
    assert 'width="1em"' in out


def test_unresolvable_sprite_emits_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    processor = _make_processor()
    monkeypatch.setattr(processor, "_extract_symbol", lambda _url, _id: "")  # pyright: ignore[reportUnknownArgumentType, reportUnknownLambdaType]

    out = processor.cleanup_rendered_content(USE_HREF, "../../")

    assert "external_content" not in out
    assert "_next" not in out
    assert "<use" not in out


def test_non_sprite_use_href_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only Next.js icon sprites are special-cased."""
    processor = _make_processor()
    monkeypatch.setattr(
        processor,
        "_extract_symbol",
        lambda _url, _id: pytest.fail("should not fetch"),  # pyright: ignore[reportUnknownArgumentType, reportUnknownLambdaType]
    )

    html = '<svg><use href="#local-symbol"/></svg>'
    assert processor.cleanup_rendered_content(html, "../../") == html


def test_sprite_is_fetched_once_per_url(monkeypatch: pytest.MonkeyPatch) -> None:
    processor = _make_processor()
    calls: list[str] = []

    def fake_fetch(url: str, sprite_id: str) -> str:
        calls.append(f"{url}#{sprite_id}")
        return '<svg viewBox="0 0 512 512" width="1em" height="1em"/>'

    monkeypatch.setattr(processor, "_extract_symbol", fake_fetch)

    content = USE_HREF * 5
    processor.cleanup_rendered_content(content, "../../")

    assert len(calls) == 1


def test_extract_symbol_keeps_viewbox(monkeypatch: pytest.MonkeyPatch) -> None:
    processor = _make_processor()

    class Resp:
        text = SPRITE

        def raise_for_status(self) -> None:
            pass

    monkeypatch.setattr("ifixit2zim.processor.requests.get", lambda *_a, **_kw: Resp())  # pyright: ignore[reportUnknownArgumentType, reportUnknownLambdaType]
    out = processor._extract_symbol(  # pyright: ignore[reportPrivateUsage]
        "https://www.ifixit.com/sprite.svg", "circle-info"
    )

    assert out.startswith("<svg")
    assert 'viewBox="0 0 512 512"' in out
    assert "<path" in out


def test_inlined_icon_is_wrapped_in_svg_so_viewbox_applies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """viewBox is ignored on <g>: the inlined fragment must be an <svg>."""

    class Resp:
        text = SPRITE

        def raise_for_status(self) -> None:
            pass

    monkeypatch.setattr("ifixit2zim.processor.requests.get", lambda *_a, **_kw: Resp())  # pyright: ignore[reportUnknownArgumentType, reportUnknownLambdaType]
    processor = _make_processor()

    out = processor._extract_symbol(  # pyright: ignore[reportPrivateUsage]
        "https://www.ifixit.com/sprite.svg", "circle-info"
    )

    assert out.startswith("<svg")
    assert 'viewBox="0 0 512 512"' in out
    assert 'width="1em"' in out and 'height="1em"' in out
    assert "<g viewBox=" not in out
