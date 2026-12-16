# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## Fixed

- Percent-encode user links like guide links (`safe="/"`) so characters such as `'`,
  spaces, and `%` in usernames are not unresolved by zimcheck (#174)
- Decode `+` as space and strip query strings on HTML user links, and emit
  alternate-title user redirects in `ScraperUser.finalize()` against each user's
  canonical path so renamed and late-referenced users do not leave dangling links (#175)
- Emit missing/error placeholder pages in `ScraperGeneric.finalize()` for all
  recorded link paths (covering items linked after failing) and retry transient
  HTTP 429/5xx and network errors in `IFixitRequestClient.get_api_content()` (#176)
- Do not render categories whose `/Device/<title>` redirects outside `Device/`
  (such as troubleshooting pages); delegate `Wiki/` and `Troubleshooting/` targets
  to `ScraperWiki` instead (#177)
- Normalize Unicode whitespace (such as non-breaking spaces) to plain spaces in
  category titles before building `Device/` paths (#178)

## [0.4.0] - 2026-12-14

### Added

- Add `scripts/update_assets.py` to discover, download and localize hashed
  upstream CSS assets and update template references (#122)
- Scrape and render WIKI-namespace pages (troubleshooting tips and related wiki
  pages), troubleshooting index pages, and localize links to them (#123)
- Scrape and render parts/tools pages using items wiki (#17)
- Add an integration test suite that scrapes a small part of iFixit, checks the ZIM
  with zimcheck and runs in the Tests workflow and every day (#121)
- Add `--api-key` flag to authenticate iFixit API requests with a Bearer token (#127)
- Add favicon.ico, favicon.png and apple-touch-icon.png to the ZIM and link them from all pages (#90)
- Include related problems sections in device troubleshooting pages (#135)
- Adopt the `offliner-definition.json` file describing the scraper configuration to the
  Zimfarm (#113, #117, #119, #120)

### Changed

- Replace the `--scrape-only-first-items` boolean flag with `--max-items-per-type`, which
  takes the maximum number of items to scrape per type (0 means no limit) (#123)
- Migrate to Python 3.14 and current dependencies (#122)
- Upgrade zimscraperlib to 5.6.0 and other dependencies, Docker image to Debian Trixie (#173)
- Add strict type annotations and ruff/pyright checks (#122)
- Update bundled CSS assets to match the current iFixit frontend and remove
  obsolete assets (#122)
- Adopt the new iFixit category page layout with an author byline, section
  headings, featured guide tags, troubleshooting/related page cards, and
  documents/tools sections (#123)
- Replace the KPI-stats footer with a minimal footer showing only the
  copyright and licensing notice (#123)
- Rename the HTTP utility class to `IFixitRequestClient` (#122)
- Adhere to openZIM's python bootstrap convention (#130)
- Only install necessary apt packages needed by zimscraperlib at runtime (#95)
- Do not show guides flagged as prerequisite-only, in progress or for deletion
  review in search suggestions (#103)
- Use zimscraperlib `Deduplicator` to deduplicate images (#60)

### Fixed

- Add retries to avoid 429 too many requests errors (#109)
- Do not abort when the homepage no longer exposes KPI/stats data (#122)
- Render homepage collection guides and download their images (#123)
- Format dates without requiring an installed `en_GB` locale (#122)
- Normalize `s3+https://` optimization-cache URLs before handing them to KiwixStorage client (#131)
- Pass dynamic values to generated pages through magic anchors instead of query
  strings so that they are preserved by all ZIM readers (#107)
- Redirect links to placeholder pages through a small HTML redirect page so the
  original URL is preserved, since a ZIM redirect target cannot carry it (#106)
- Redirect links to items left unscrapped because of `--max-items-per-type` to the
  not-scrapped page, avoiding dangling links in the ZIM (#137)
- Compute the relative asset prefix of info pages from their actual path so
  link to assets work correctly (#138)
- Fall back to the URL path when redirect normalization fails, and use `removeprefix`
  to fix the scraper path builders (#144)
- Use string user and guide ids everywhere in the user and guide scrapers, so that
  entries linked both from API data (int id) and from HTML links or `--user`/`--guides`
  (string id) are merged, cached, and get their redirects (#170)
- Rewrite multi-line `<img>`, `<iframe>`, `<video>` and YouTube embed markup, so
  their images are downloaded and embedded in the ZIM instead of being left as
  absolute URLs (#145)
- Fix dangling links by making guides and user ZIM paths match how entries are stored (#146)
- Deduplicate info pages by resolved ZIM paths (#153)
- Inline Next.js icon sprites into ZIM instead of routing them to external content (#152)
- Percent-encode page path values so characters like `"` cannot terminate HTML attributes
  or the processor's `href` regex (#159)
- Use `--icon` for the ZIM illustration and favicons when provided (#90)
- Use configured language iso 639-1 code as HTML `lang` attribute (#163)
- Add `long_description` to the offliner definition so it can be set in Zimfarm and is
  mapped to the `LongDescription` ZIM metadata (#105)

## [0.3.1] - 2024-03-02

### Fixed

- Fix ZIM Title still not ok
- Fix crash when using the stats report (#100)

## [0.3.0] - 2024-03-02

### Changed

- Migrate to Python 3.12
- Upgrade Python dependencies, including zimscraperlib 3.3.1 (#92)
- Adopt Python bootstrap conventions
- ZIM Title is not sourced from online website anymore to match 30 chars limit
- Description and Long Description are set and match openZIM convention
- User pages are not part of search / suggestion results anymore (#85)

### Fixed

- iFixit API is returning "null" when listing category (#93)

## [0.2.4] - 2023-01-05

### Fixed

- Adapt to changes in upstream iFixit main page HTML content

## [0.2.3] - 2022-10-20

### Fixed

- Do not process unrecognized href, i.e. pointing outside iFixit

## [0.2.2] - 2022-10-04

### Fixed

- Fixed URL normalization on articles redirecting outside domain (help.ifixit.com)

## [0.2.1] - 2022-06-02

### Fixed

- Report more clearly in the log when no ZIM is produced on-purpose + produce the ZIM even if some error occured
- Remove unused log about number of images scrapped
- Fix issue with unquoted normalized URLs before regex matching
- Some users have changed their username
- Some users have a quote in their username
- Ignore irelevant info pages
- Some users do not have a username
- URLs of missing items are not encoded properly
- Issues with the "Load more comments" button in guides

## [0.2.0] - 2022-05-04

### Added

- Render tools and parts on guides / categories
- Render comments on guides
- Scrape user pages (only the ones linked as an author or in a comment)
- Use a nice looking URL scheme (instead of the previous technical one)
- Report about scraper progression (usefull for ZimFarm monitoring)
- Add a nice page for missing / error items to avoid dead links
- Add a nice looking page for external URLs
- Handle URL-encoded category titles found in links
- Handle unapproved category translations
- Handle most unscrapped iFixit URLs appropriately (redirect to a nice page)
- Detect duplicate images and replace them with a redirect
- Documentation for PyPi installation

### Fixed
- Fix issue about items being scrapped twice due to int / str difference
- Fix issue about ANCHOR links

## [0.1.0] - 2022-04-17

### Added

- initial version
