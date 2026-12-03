import datetime as dt
import io
import json
import pathlib
import shutil
import threading
from collections.abc import Callable
from typing import Any, NoReturn, cast

from bs4 import BeautifulSoup
from jinja2 import Environment, FileSystemLoader, select_autoescape
from schedule import every
from zimscraperlib.image.transformation import resize_image
from zimscraperlib.inputs import compute_descriptions, handle_user_provided_file
from zimscraperlib.zim.creator import Creator
from zimscraperlib.zim.metadata import (
    CreatorMetadata,
    DateMetadata,
    DefaultIllustrationMetadata,
    DescriptionMetadata,
    LanguageMetadata,
    LongDescriptionMetadata,
    NameMetadata,
    PublisherMetadata,
    StandardMetadataList,
    TagsMetadata,
    TitleMetadata,
)

from ifixit2zim.constants import (
    DEFAULT_HOMEPAGE,
    ROOT_DIR,
    TITLE,
    Configuration,
)
from ifixit2zim.context import Context
from ifixit2zim.exceptions import CategoryHomePageContentError
from ifixit2zim.executor import Executor
from ifixit2zim.imager import Imager
from ifixit2zim.models import IFixitMetadata
from ifixit2zim.processor import Processor
from ifixit2zim.scraper_category import ScraperCategory
from ifixit2zim.scraper_generic import ScraperGeneric
from ifixit2zim.scraper_guide import ScraperGuide
from ifixit2zim.scraper_homepage import ScraperHomepage
from ifixit2zim.scraper_info import ScraperInfo
from ifixit2zim.scraper_item import ScraperItem
from ifixit2zim.scraper_user import ScraperUser
from ifixit2zim.scraper_wiki import ScraperWiki
from ifixit2zim.shared import logger
from ifixit2zim.utils import (
    IFixitRequestClient,
    get_kiwix_storage_client,
    quote_path_value,
)

LOCALE_LOCK = threading.Lock()


def _raise_helper(msg: str) -> NoReturn:
    raise Exception(msg)


class IFixit2Zim:
    def __init__(self, **kwargs: Any) -> None:
        self.configuration = Configuration(**kwargs)
        for option in self.configuration.required:
            if getattr(self.configuration, option) is None:
                raise ValueError(f"Missing parameter `{option}`")

        self.lock = threading.Lock()

        self.client = IFixitRequestClient(configuration=self.configuration)

        self.scrapers: list[ScraperGeneric] = []

    @property
    def build_path(self) -> pathlib.Path:
        return self.configuration.build_path

    def cleanup(self) -> None:
        """Remove temp files and release resources before exiting"""
        if not self.configuration.keep_build_dir:
            logger.debug(f"Removing {self.build_path}")
            shutil.rmtree(self.build_path, ignore_errors=True)

    def sanitize_inputs(self) -> None:
        """input & metadata sanitation"""
        logger.debug("Checking user-provided metadata")

        if not self.configuration.name:
            is_selection = (
                self.configuration.categories
                or self.configuration.guides
                or self.configuration.infos
                or self.configuration.no_category
                or self.configuration.no_guide
                or self.configuration.no_info
            )
            self.configuration.name = "ifixit_{lang}_{selection}".format(
                lang=self.configuration.language.iso_639_1,
                selection="selection" if is_selection else "all",
            )

        period = dt.datetime.now(tz=dt.UTC).strftime("%Y-%m")
        if self.configuration.fname:
            # make sure we were given a filename and not a path
            self.configuration.fpath = pathlib.Path(
                self.configuration.fname.format(period=period)
            )
            if pathlib.Path(self.configuration.fpath.name) != self.configuration.fpath:
                raise ValueError(
                    f"filename is not a filename: {self.configuration.fname}"
                )
        else:
            self.configuration.fpath = pathlib.Path(
                f"{self.configuration.name}_{period}.zim"
            )

        if not self.configuration.title:
            # Try to grab title in selected language, otherwise use title in English
            # Logic is a bit complex because we need the title for the selected
            # language in the selected language, or fallback to the title for the
            # selected language in English.
            if (
                self.configuration.lang_code in TITLE
                and f"title_{self.configuration.lang_code}"
                in TITLE[self.configuration.lang_code]
            ):
                self.configuration.title = TITLE[self.configuration.lang_code][
                    f"title_{self.configuration.lang_code}"
                ]
            else:
                self.configuration.title = TITLE["en"][
                    f"title_{self.configuration.lang_code}"
                ]
        self.configuration.title = self.configuration.title.strip()

        (
            self.configuration.description,
            self.configuration.long_description,
        ) = compute_descriptions(
            self.metadata.description,
            self.configuration.description,
            self.configuration.long_description,
        )

        self.configuration.author = self.configuration.author.strip()

        self.configuration.publisher = self.configuration.publisher.strip()

        self.configuration.tag = list(
            {
                *self.configuration.tag,
                "_category:iFixit",
                "iFixit",
                "_videos:yes",
                "_pictures:yes",
            }
        )

        logger.debug(
            "Configuration after sanitization:\n"
            f"name: {self.configuration.name}\n"
            f"fname: {self.configuration.fname}\n"
            f"author: {self.configuration.author}\n"
            f"publisher: {self.configuration.publisher}"
        )

    def add_assets(self) -> None:
        """download and add site-wide assets, identified in metadata step"""
        logger.info("Adding assets")

        # recursively add our assets, at a path identical to position in repo
        assets_root = pathlib.Path(ROOT_DIR.joinpath("assets"))
        for fpath in assets_root.glob("**/*"):
            if not fpath.is_file():
                continue
            path = str(fpath.relative_to(ROOT_DIR))

            logger.debug(f"> {path}")
            with self.lock:
                self.creator.add_item_for(path=path, fpath=fpath)

        for size, name in (
            (32, "favicon.png"),
            (32, "favicon.ico"),
            (180, "apple-touch-icon.png"),
        ):
            dst = io.BytesIO()
            resize_image(
                src=self.illustration_fpath,
                dst=dst,
                width=size,
                height=size,
                method="thumbnail",
            )
            with self.lock:
                self.creator.add_item_for(
                    path=name,
                    content=dst.getvalue(),
                    mimetype="image/png",
                    is_front=False,
                )

    def setup(self) -> None:
        # order matters are there are references between them

        # images handled on a different queue.
        # mostly network I/O to retrieve and/or upload image.
        # if not in S3 bucket, convert/optimize webp image
        # svg images, stored but not optimized

        self.img_executor = Executor(
            queue_size=100,
            nb_workers=50,
            prefix="IMG-T-",
        )

        self.illustration_fpath = handle_user_provided_file(
            source=self.configuration.icon,
            in_dir=self.configuration.build_path,
            nocopy=True,
        ) or ROOT_DIR.joinpath("assets", "illustration.png")

        dst = io.BytesIO()
        resize_image(
            src=self.illustration_fpath,
            dst=dst,
            width=48,
            height=48,
            method="thumbnail",
        )

        self.creator = Creator(
            filename=self.configuration.output_path / self.configuration.fpath,
            main_path=DEFAULT_HOMEPAGE,
            workaround_nocancel=False,
        ).config_metadata(
            std_metadata=StandardMetadataList(
                Title=TitleMetadata(self.configuration.title),
                Description=DescriptionMetadata(self.configuration.description),
                LongDescription=(
                    LongDescriptionMetadata(self.configuration.long_description)
                    if self.configuration.long_description
                    and self.configuration.long_description.strip()
                    else None
                ),
                Creator=CreatorMetadata(self.configuration.author),
                Publisher=PublisherMetadata(self.configuration.publisher),
                Name=NameMetadata(self.configuration.name),
                Language=LanguageMetadata(
                    cast(str, self.configuration.language.iso_639_3)
                ),
                Tags=TagsMetadata(
                    ";".join(self.configuration.tag),
                ),
                Date=DateMetadata(dt.datetime.now(tz=dt.UTC).date()),
                Illustration_48x48_at_1=DefaultIllustrationMetadata(dst.getvalue()),
            )
        )

        self.imager = Imager(
            lock=self.lock,
            creator=self.creator,
            img_executor=self.img_executor,
            configuration=self.configuration,
            client=self.client,
        )

        # jinja2 environment setup
        self.env = Environment(
            loader=FileSystemLoader(ROOT_DIR.joinpath("templates")),
            autoescape=select_autoescape(),
        )
        # expose the language globally so that templates always emit the right
        # lang="..." attribute, whatever the rendering call site passes
        self.env.globals["lang"] = self.configuration.language.iso_639_1  # pyright: ignore[reportArgumentType]

        self.processor = Processor(
            lock=self.lock,
            configuration=self.configuration,
            creator=self.creator,
            imager=self.imager,
        )

        context = Context(
            lock=self.lock,
            configuration=self.configuration,
            creator=self.creator,
            client=self.client,
            metadata=self.metadata,
            env=self.env,
            processor=self.processor,
        )

        self.scraper_homepage = ScraperHomepage(context=context)
        self.scraper_guide = ScraperGuide(context=context)
        self.scraper_category = ScraperCategory(context=context)
        self.scraper_info = ScraperInfo(context=context)
        self.scraper_wiki = ScraperWiki(context=context)
        self.scraper_user = ScraperUser(context=context)
        self.scraper_item = ScraperItem(context=context)
        self.scraper_guide.item_reference_recorder = (
            self.scraper_item.record_guide_reference
        )

        self.scrapers.extend(
            [
                self.scraper_homepage,
                # Guides are processed before categories so category tool links
                # can reuse the product URL -> Item page mapping from guides.
                self.scraper_guide,
                self.scraper_category,
                self.scraper_info,
                self.scraper_wiki,
                self.scraper_user,
                self.scraper_item,
            ]
        )

        self.processor.get_guide_link_from_props = (
            self.scraper_guide.get_guide_link_from_props
        )
        self.processor.get_category_link_from_props = (
            self.scraper_category.get_category_link_from_props
        )
        self.processor.get_info_link_from_props = (
            self.scraper_info.get_info_link_from_props
        )
        self.processor.get_wiki_link_from_props = (
            self.scraper_wiki.get_wiki_link_from_props
        )
        self.processor.get_user_link_from_props = (
            self.scraper_user.get_user_link_from_props
        )
        self.processor.get_item_link_from_props = (
            self.scraper_item.get_item_link_from_props
        )

        filters = cast(dict[str, Callable[..., Any]], self.env.filters)
        globals_ = cast(dict[str, Callable[..., Any]], self.env.globals)
        filters["get_category_link_from_obj"] = (
            self.scraper_category.get_category_link_from_obj
        )
        filters["get_category_link_from_props"] = (
            self.scraper_category.get_category_link_from_props
        )
        filters["get_guide_link_from_obj"] = self.scraper_guide.get_guide_link_from_obj
        filters["get_guide_link_from_props"] = (
            self.scraper_guide.get_guide_link_from_props
        )
        filters["get_info_link_from_obj"] = self.scraper_info.get_info_link_from_obj
        filters["get_info_link_from_props"] = self.scraper_info.get_info_link_from_props
        filters["get_wiki_link_from_obj"] = self.scraper_wiki.get_wiki_link_from_obj
        filters["get_wiki_link_from_props"] = self.scraper_wiki.get_wiki_link_from_props
        filters["get_troubleshooting_index_path"] = (
            self.scraper_wiki.get_troubleshooting_index_path
        )
        filters["get_user_link_from_obj"] = self.scraper_user.get_user_link_from_obj
        filters["get_user_link_from_props"] = self.scraper_user.get_user_link_from_props
        filters["get_item_link_from_obj"] = self.scraper_item.get_item_link_from_obj
        filters["get_item_link_from_product"] = (
            self.scraper_item.get_item_link_from_product
        )
        filters["get_item_link_from_props"] = self.scraper_item.get_item_link_from_props
        filters["guides_in_progress"] = self.processor.guides_in_progress
        filters["category_count_parts"] = self.processor.category_count_parts
        filters["category_count_tools"] = self.processor.category_count_tools
        filters["get_image_path"] = self.processor.get_image_path
        filters["get_image_url"] = self.processor.get_image_url
        filters["cleanup_rendered_content"] = self.processor.cleanup_rendered_content
        filters["urlencode_path"] = quote_path_value
        filters["get_timestamp_day_rendered"] = (
            self.processor.get_timestamp_day_rendered
        )
        filters["get_item_comments_count"] = self.processor.get_item_comments_count
        filters["get_guide_total_comments_count"] = (
            self.processor.get_guide_total_comments_count
        )
        filters["get_user_display_name"] = self.processor.get_user_display_name
        globals_["raise"] = _raise_helper
        globals_["str"] = str

        for scraper in self.scrapers:
            scraper.setup()

    def run(self) -> int | None:
        # first report => creates a file with appropriate structure
        self.report_progress()

        s3_storage = (
            get_kiwix_storage_client(self.configuration.s3_url_with_credentials)
            if self.configuration.s3_url_with_credentials
            else None
        )
        s3_msg = (
            f"\n"
            f"  using cache: {s3_storage.url.netloc} "
            f"with bucket: {s3_storage.bucket_name}"
            if s3_storage
            else ""
        )
        del s3_storage

        logger.info(
            f"Starting scraper with:\n"
            f"  language: {self.configuration.language.english}"
            f" ({self.configuration.domain})\n"
            f"  output: {self.configuration.output_path}\n"
            f"  build: {self.build_path}\n"
            f"{s3_msg}"
        )

        self.metadata = self.get_online_metadata()
        logger.debug(
            f"Additional metadata scrapped online:\n"
            f"title: {self.metadata.title}\n"
            f"description: {self.metadata.description}\n"
            f"stats: {self.metadata.stats}\n"
        )
        self.sanitize_inputs()

        logger.debug("Starting Zim creation")
        self.setup()
        self.creator.start()

        try:
            self.add_assets()

            for scraper in self.scrapers:
                scraper.build_expected_items()
                self.report_progress()

            # set a timer to report progress only every 10 seconds, not need to do it
            # after every item scrapped
            every(10).seconds.do(self.report_progress)  # pyright: ignore[reportUnknownMemberType]

            while True:
                for scraper in self.scrapers:
                    scraper.scrape_items()
                needs_rerun = False
                if self.configuration.max_items_per_type <= 0:
                    for scraper in self.scrapers:
                        if not scraper.items_queue.empty():
                            needs_rerun = True
                if not needs_rerun:
                    break

            for scraper in self.scrapers:
                scraper.finalize()

            # Items still queued have no ZIM entry (limit reached or added to an
            # already-processed scraper). Redirect their links to home/not_scrapped
            # instead of leaving dangling links in the ZIM.
            for scraper in self.scrapers:
                scraper.add_redirects_for_unscrapped_items()

            logger.info("Awaiting images")
            self.img_executor.shutdown()

            self.report_progress()

            stats = "Stats: "
            for scraper in self.scrapers:
                stats += (
                    f"{len(scraper.expected_items_keys)} {scraper.get_items_name()}, "
                )
            for scraper in self.scrapers:
                stats += (
                    f"{len(scraper.missing_items_keys)} missing"
                    f" {scraper.get_items_name()}, "
                )
            for scraper in self.scrapers:
                stats += (
                    f"{len(scraper.error_items_keys)} {scraper.get_items_name()}"
                    " in error, "
                )
            stats += f"{len(self.imager.handled)} images"

            logger.info(stats)

            logger.info("Null categories:")
            for key in self.processor.null_categories:
                logger.info(f"\t{key}")

            logger.info("IFIXIT_EXTERNAL URLS:")
            for exturl in sorted(self.processor.ifixit_external_content):
                logger.info(f"\t{exturl}")

        except Exception as exc:
            # request Creator not to create a ZIM file on finish
            self.creator.can_finish = False
            if isinstance(exc, KeyboardInterrupt):
                logger.error("KeyboardInterrupt, exiting.")
            else:
                logger.error("Interrupting process due to error", exc_info=exc)
            self.imager.abort()
            self.img_executor.shutdown(wait=False)
            return 1
        else:
            if self.creator.can_finish:
                logger.info("Finishing ZIM file")
                with self.lock:
                    self.creator.finish()
                logger.info(
                    f"Finished Zim {self.creator.filename.name} "
                    f"in {self.creator.filename.parent}"
                )
        finally:
            logger.info("Cleaning up")
            with self.lock:
                self.cleanup()

        logger.info("Scraper has finished normally")

    def report_progress(self) -> None:
        if not self.configuration.stats_path:
            return
        done = 0
        total = 0
        for scraper in self.scrapers:
            scraper_total = len(scraper.expected_items_keys) + len(
                scraper.unexpected_items_keys
            )
            scraper_remains = scraper.items_queue.qsize()
            scraper_done = scraper_total - scraper_remains
            total += scraper_total
            done += scraper_done
        progress = {
            "done": done,
            "total": total,
        }
        with open(self.configuration.stats_path, "w") as outfile:
            json.dump(progress, outfile, indent=2)

    def get_online_metadata(self) -> IFixitMetadata:
        """metadata from online website, looking at homepage source code"""
        logger.info("Fetching website metadata")

        soup, _ = self.client.get_soup("/")

        stats: list[dict[str, Any]]
        try:
            stats = self._extract_stats_from_page(soup)
        except CategoryHomePageContentError as exc:
            logger.warning(f"Unable to extract website stats: {exc}")
            stats = []

        return IFixitMetadata(
            title=soup.find("title").string,  # pyright: ignore[reportAttributeAccessIssue, reportOptionalMemberAccess, reportArgumentType]
            description=soup.find("meta", attrs={"name": "description"}).attrs.get(  # pyright: ignore[reportAttributeAccessIssue, reportOptionalMemberAccess, reportArgumentType]
                "content"
            ),
            stats=stats,
            current_year=dt.datetime.now(tz=dt.UTC).year,
        )

    def _extract_stats_from_page(self, soup: BeautifulSoup) -> list[dict[str, Any]]:
        results = soup.find_all("div", {"data-name": "KPIDisplay"})
        if len(results) == 0:
            raise CategoryHomePageContentError("No KPIs found")
        if len(results) > 1:
            raise CategoryHomePageContentError("Too many KPIs found")
        kpi = results[0].get("data-props")
        if kpi is None:
            raise CategoryHomePageContentError("KPIs not found in data-props")
        kpi = cast(str, kpi)

        try:
            kpi_d = json.loads(kpi)
        except json.decoder.JSONDecodeError as e:
            raise CategoryHomePageContentError(
                f"Failed to decode stats from '{kpi}' to integer"
            ) from e

        if "stats" not in kpi_d:
            raise CategoryHomePageContentError(f"Stats not found in KPIs '{kpi}'")

        stats = kpi_d["stats"]

        if len(stats) == 0:
            raise CategoryHomePageContentError("Stats array is empty")
        for stat in stats:
            if "value" not in stat:
                raise CategoryHomePageContentError(
                    f"No value found in stat '{json.dumps(stat)}'"
                )
            if "label" not in stat:
                raise CategoryHomePageContentError(
                    f"No label found in stat '{json.dumps(stat)}'"
                )

        return stats
