import re
import urllib.parse
from typing import Any

from ifixit2zim.constants import CATEGORY_LABELS, URLS
from ifixit2zim.context import Context
from ifixit2zim.exceptions import UnexpectedDataKindExceptionError
from ifixit2zim.scraper_generic import ScraperGeneric
from ifixit2zim.shared import logger
from ifixit2zim.utils import build_dynamic_page_link


class ScraperCategory(ScraperGeneric):
    def __init__(self, context: Context) -> None:
        super().__init__(context)

    def setup(self) -> None:
        self.category_template = self.env.get_template("category.html")

    def get_items_name(self) -> str:
        return "category"

    def _add_category_to_scrape(
        self,
        category_key: str,
        category_title: str,
        is_expected: bool,  # noqa: FBT001
    ) -> None:
        self.add_item_to_scrape(
            category_key,
            {
                "category_title": category_title,
            },
            is_expected,
        )

    def _get_category_key_from_title(self, category_title: str) -> str:
        return self.processor.convert_title_to_filename(category_title.lower())

    @staticmethod
    def _is_wiki_path(path: str) -> bool:
        return path.lower().startswith(("wiki/", "troubleshooting/"))

    def _build_category_path(self, category_title: str) -> str:
        normalized_title = re.sub(r"\s", " ", category_title.replace("/", " "))
        href = self.configuration.main_url.geturl() + f"/Device/{normalized_title}"
        final_href = self.processor.normalize_href(href)
        return final_href.removeprefix("/")

    def get_category_link_from_obj(self, category: dict[str, Any]) -> str:
        if "title" not in category or not category["title"]:
            raise UnexpectedDataKindExceptionError(
                f"Impossible to extract category title from {category}"
            )
        category_title = category["title"]
        return self.get_category_link_from_props(category_title=category_title)

    def get_category_link_from_props(self, category_title: str) -> str:
        raw_category_path = self._build_category_path(category_title)
        if not raw_category_path.startswith("Device/"):
            if self._is_wiki_path(raw_category_path):
                return self.processor.get_wiki_link_from_props(f"/{raw_category_path}")
            return build_dynamic_page_link("unavailable_offline", raw_category_path)
        category_path = urllib.parse.quote(raw_category_path)
        if self.configuration.no_category:
            return build_dynamic_page_link("not_scrapped", raw_category_path)
        category_key = self._get_category_key_from_title(category_title)
        if self.configuration.categories:
            is_not_included = True
            for other_category in self.configuration.categories:
                other_category_key = self._get_category_key_from_title(other_category)
                if other_category_key == category_key:
                    is_not_included = False
            if is_not_included:
                return build_dynamic_page_link("not_scrapped", raw_category_path)
        self.record_item_link(category_key, raw_category_path)
        self._add_category_to_scrape(category_key, category_title, False)
        return category_path

    def _process_categories(self, categories: dict[str, Any]) -> None:
        for category, value in categories.items():
            category_key = self._get_category_key_from_title(category)
            self._add_category_to_scrape(category_key, category, True)
            if value:
                self._process_categories(value)

    def build_expected_items(self) -> None:
        if self.configuration.no_category:
            logger.info("No category required")
            return
        if self.configuration.categories:
            logger.info("Adding required categories as expected")
            for category in self.configuration.categories:
                category_key = self._get_category_key_from_title(category)
                self._add_category_to_scrape(category_key, category, True)
            return
        logger.info("Downloading list of categories")
        categories = self.client.get_api_content("/categories", includeStubs=True)
        if categories is None:
            logger.warning("No categories found.")
        else:
            self._process_categories(categories)
            logger.info(f"{len(self.expected_items_keys)} categories found")

    def get_one_item_content(
        self,
        item_key: str,
        item_data: dict[str, Any],  # noqa: ARG002
    ) -> Any:
        categoryid = item_key

        category_content = self.client.get_api_content(
            f"/wikis/CATEGORY/{categoryid}", langid=self.configuration.lang_code
        )

        if category_content and category_content["revisionid"] > 0:
            return category_content

        logger.warning("Falling back to category in EN")
        category_content = self.client.get_api_content(
            f"/wikis/CATEGORY/{categoryid}", langid="en"
        )

        if category_content and category_content["revisionid"] > 0:
            return category_content

        for lang in URLS.keys():
            logger.warning(f"Falling back to category in {lang}")
            category_content = self.client.get_api_content(
                f"/wikis/CATEGORY/{categoryid}", langid=lang
            )

            if category_content and category_content["revisionid"] > 0:
                return category_content

        logger.warning(f"Impossible to get category content: {item_key}")
        self.processor.null_categories.add(item_key)

        return None

    def add_item_redirect(
        self,
        item_key: str,  # noqa: ARG002
        item_data: dict[str, Any],
        redirect_kind: str,
    ) -> None:
        path = self._build_category_path(item_data["category_title"])
        if not path.startswith("Device/"):
            return
        self.add_dynamic_html_redirect(
            path=path,
            kind=redirect_kind,
            value=path,
            title=item_data["category_title"],
        )

    def process_one_item(
        self,
        item_key: str,
        item_data: dict[str, Any],  # noqa: ARG002
        item_content: Any,
    ) -> None:
        category_content = item_content
        category_path = self._build_category_path(
            category_title=category_content["title"]
        )
        if not category_path.startswith("Device/"):
            logger.debug(
                f"Skipping category '{category_content['title']}': "
                f"resolved to non-Device path '{category_path}'"
            )
            if self._is_wiki_path(category_path):
                self.processor.get_wiki_link_from_props(f"/{category_path}")
            return
        if not self.claim_path(category_path, item_key):
            return

        category_rendered = self.category_template.render(
            category=category_content,
            label=CATEGORY_LABELS[self.configuration.lang_code],
            metadata=self.metadata,
            lang=self.configuration.lang_code,
        )

        self.processor.add_html_item(
            path=category_path,
            title=category_content["display_title"],
            content=category_rendered,
        )
