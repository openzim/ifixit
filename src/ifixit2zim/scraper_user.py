import urllib.parse
from typing import Any

from ifixit2zim.constants import UNKNOWN_TITLE, USER_LABELS
from ifixit2zim.context import Context
from ifixit2zim.exceptions import UnexpectedDataKindExceptionError
from ifixit2zim.scraper_generic import ScraperGeneric
from ifixit2zim.shared import logger
from ifixit2zim.utils import build_dynamic_page_link


class ScraperUser(ScraperGeneric):
    def __init__(self, context: Context) -> None:
        super().__init__(context)
        self.user_id_to_titles: dict[str, set[str]] = {}
        self.user_id_to_normal_path: dict[str, str] = {}

    def setup(self) -> None:
        self.user_template = self.env.get_template("user.html")

    def get_items_name(self) -> str:
        return "user"

    def _add_user_to_scrape(
        self,
        userid: str,
        usertitle: str,
        is_expected: bool,  # noqa: FBT001
    ) -> None:
        # The API returns ids as int while links and --user values give strings:
        # use one type so every title of a user ends up under the same key.
        userid = str(userid)
        self.add_item_to_scrape(
            userid,
            {
                "userid": userid,
                "usertitle": usertitle,
            },
            is_expected,
            warn_unexpected=False,
        )
        self.user_id_to_titles.setdefault(userid, set()).add(usertitle)

    def _build_user_path(self, userid: str, usertitle: str) -> str:
        """Local ZIM path of a user, derived from the API data only.

        User paths are ``User/<id>/<name>`` with the name kept as returned by the
        API (spaces are not percent-encoded). This does not need a redirect
        lookup: the id and the name are both known from the API, so the path is
        stable and identical for the entry and for every link to it.
        """
        return f"User/{userid}/{usertitle.replace('/', ' ')}"

    def get_user_link_from_obj(self, user: dict[str, Any]) -> str:
        if "userid" not in user or not user["userid"]:
            raise UnexpectedDataKindExceptionError(
                f"Impossible to extract user id from {user}"
            )
        userid = str(user["userid"])
        usertitle = user["username"]
        if not usertitle:
            usertitle = "User"
        # override unknown title if needed
        if (
            userid in self.expected_items_keys
            and self.expected_items_keys[userid]["usertitle"] == UNKNOWN_TITLE
        ):
            self.expected_items_keys[userid]["usertitle"] = usertitle
        return self.get_user_link_from_props(userid=userid, usertitle=usertitle)

    def get_user_link_from_props(self, userid: str, usertitle: str) -> str:
        raw_user_path = self._build_user_path(userid=userid, usertitle=usertitle)
        if self.configuration.no_user:
            return build_dynamic_page_link("not_scrapped", raw_user_path)
        if self.configuration.users and str(userid) not in self.configuration.users:
            return build_dynamic_page_link("not_scrapped", raw_user_path)
        self.record_item_link(userid, raw_user_path)
        self._add_user_to_scrape(userid, usertitle, False)
        return urllib.parse.quote(raw_user_path)

    def build_expected_items(self) -> None:
        if self.configuration.no_user:
            logger.info("No user required")
            return
        if self.configuration.users:
            logger.info("Adding required users as expected")
            for userid in self.configuration.users:
                self._add_user_to_scrape(userid, UNKNOWN_TITLE, True)
            return
        # WE DO NOT BUILD A LIST OF EXPECTED USERS, THE LIST IS WAY TOO BIG WITH LOTS
        # OF USERS WHICH DID NOT CONTRIBUTED AND ARE HENCE NOT NEEDED IN THE ARCHIVE
        # logger.info("Downloading list of user")
        # limit = 200
        # offset = 0
        # while True:
        #     users = get_api_content("/users", limit=limit, offset=offset)
        #     if len(users) == 0:
        #         break
        #     for user in users:
        #         userid = user["userid"]
        #         self._add_user_to_scrape(userid, True)
        #     offset += limit
        # logger.info("{} user found".format(len(self.expected_items_keys)))

    def get_one_item_content(
        self,
        item_key: str,
        item_data: dict[str, Any],  # noqa: ARG002
    ) -> Any:
        userid = item_key
        user_content = self.client.get_api_content(f"/users/{userid}")
        # other content is available in other endpoints, but not retrieved for now
        # (badges: not easy to process ; guides: does not seems to work properly)
        return user_content

    def add_item_redirect(
        self,
        item_key: str,  # noqa: ARG002
        item_data: dict[str, Any],
        redirect_kind: str,
    ) -> None:
        userid = item_data["userid"]
        usertitle = item_data["usertitle"]
        if usertitle == UNKNOWN_TITLE:
            logger.warning(f"Cannot add redirect for user {userid} in error")
            return
        path = self._build_user_path(userid, usertitle)
        self.add_dynamic_html_redirect(
            path=path,
            kind=redirect_kind,
            value=path,
            title=usertitle,
        )

    def process_one_item(
        self,
        item_key: str,  # noqa: ARG002
        item_data: dict[str, Any],
        item_content: Any,
    ) -> None:
        userid = str(item_data["userid"])
        user_content = item_content

        user_rendered = self.user_template.render(
            user=user_content,
            label=USER_LABELS[self.configuration.lang_code],
            metadata=self.metadata,
        )

        username = user_content["username"] or "User"
        normal_path = self._build_user_path(
            userid=str(user_content["userid"]),
            usertitle=username,
        )
        self.user_id_to_normal_path[userid] = normal_path
        if not self.claim_path(normal_path, userid):
            return
        self.processor.add_html_item(
            path=normal_path,
            title=username,
            content=user_rendered,
            is_front=False,
        )

    def finalize(self) -> None:
        """Add redirects from any alternate user titles seen to each user's entry.

        Done here rather than in ``process_one_item`` so titles encountered on
        pages scraped after a user (such as other user profiles or later passes)
        still get redirects.
        """
        for userid, normal_path in self.user_id_to_normal_path.items():
            for other_user_title in sorted(self.user_id_to_titles.get(userid, ())):
                if other_user_title == UNKNOWN_TITLE:
                    continue
                alternate_path = self._build_user_path(
                    userid=userid,
                    usertitle=other_user_title,
                )
                if (
                    alternate_path == normal_path
                    or alternate_path in self.emitted_paths
                ):
                    continue
                self.emitted_paths[alternate_path] = userid
                logger.debug(
                    "Adding user redirect for alternate user path from "
                    f"{alternate_path} to {normal_path}"
                )
                self.processor.add_redirect(
                    path=alternate_path,
                    target_path=normal_path,
                )
        super().finalize()
