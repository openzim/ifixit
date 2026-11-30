import threading
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlparse

from ifixit2zim.processor import Processor


class RecordingImager:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def defer(self, url: str) -> str:
        self.urls.append(url)
        return f"img/{len(self.urls)}"


def _make_processor() -> tuple[Processor, RecordingImager]:
    imager = RecordingImager()
    configuration = cast(
        Any,
        SimpleNamespace(
            main_url=urlparse("https://www.ifixit.com"),
            no_cleanup=False,
        ),
    )
    processor = Processor(
        lock=threading.Lock(),
        configuration=configuration,
        creator=cast(Any, SimpleNamespace()),
        imager=cast(Any, imager),
    )
    return processor, imager


def test_multiline_image_is_rewritten_and_deferred() -> None:
    processor, imager = _make_processor()

    result = processor.cleanup_rendered_content(
        '<img\n  class="thumb"\n  src="https://cdn.ifixit.com/a.jpg">',
        "../",
    )

    assert imager.urls == ["https://cdn.ifixit.com/a.jpg"]
    assert 'src="../img/1"' in result


def test_single_quoted_image_src_is_rewritten() -> None:
    processor, imager = _make_processor()

    result = processor.cleanup_rendered_content(
        "<img class='thumb' src='https://cdn.ifixit.com/a.jpg'>",
        "../",
    )

    assert imager.urls == ["https://cdn.ifixit.com/a.jpg"]
    assert 'src="../img/1"' in result


def test_image_without_src_does_not_swallow_following_html() -> None:
    processor, imager = _make_processor()

    result = processor.cleanup_rendered_content(
        '<img class="a">\n<p>keep me</p>\n'
        '<img class="b" src="https://cdn.ifixit.com/a.jpg">',
        "../",
    )

    assert result.count("<img") == 2
    assert "<p>keep me</p>" in result
    assert imager.urls == ["https://cdn.ifixit.com/a.jpg"]


def test_multiline_iframe_becomes_external_link() -> None:
    processor, _ = _make_processor()

    result = processor.cleanup_rendered_content(
        '<iframe\n  class="embed"\n  src="https://example.com/embed">\n</iframe>',
        "../",
    )

    assert "<iframe" not in result
    assert (
        'href="../home/external_content#url=https%3A%2F%2Fexample.com%2Fembed"'
        in result
    )


def test_adjacent_videos_are_handled_separately() -> None:
    processor, _ = _make_processor()

    result = processor.cleanup_rendered_content(
        "<video a>1</video>\n<video b>2</video>", "../"
    )

    assert result.count("<p>Video not scrapped</p>") == 2


def test_multiline_youtube_embed_is_rewritten() -> None:
    processor, _ = _make_processor()

    result = processor.cleanup_rendered_content(
        '<div class="oembed">\n'
        '<div\n  class="youtube-player"\n  data-src="https://youtube.com/embed/x">\n'
        "</div>\n</div>",
        "../",
    )

    assert "youtube-player" in result
    assert (
        "../home/external_content#url=https%3A%2F%2Fyoutube.com%2Fembed%2Fx" in result
    )
