import pathlib
import threading
from types import SimpleNamespace
from typing import Any, cast

from zimscraperlib.zim import Archive, Creator

from ifixit2zim.imager import Imager


def test_duplicate_images_are_added_once(tmp_path: pathlib.Path) -> None:
    zim_path = tmp_path / "test.zim"
    with Creator(zim_path, "images/a.webp").config_dev_metadata() as creator:
        imager = Imager(
            img_executor=cast(Any, SimpleNamespace(start=lambda: None)),
            lock=threading.Lock(),
            creator=creator,
            client=cast(Any, SimpleNamespace()),
            configuration=cast(Any, SimpleNamespace()),
        )
        imager.add_image_to_zim("images/a.webp", b"same", "image/webp")
        imager.add_image_to_zim("images/b.webp", b"same", "image/webp")
        imager.add_image_to_zim("images/c.webp", b"other", "image/webp")

        assert set(imager.deduplicator.added_items.values()) == {
            "images/a.webp",
            "images/c.webp",
        }

    zim = Archive(zim_path)
    assert bytes(zim.get_item("images/b.webp").content) == b"same"
    assert bytes(zim.get_item("images/c.webp").content) == b"other"
