# Change Log

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](http://keepachangelog.com/)
and this project adheres to [Semantic Versioning](http://semver.org/).


## [Unreleased]

### Added

- Add MarkDown extraction
- Add `check` command to the text script : verify and fix the translations of text_cache and text_store


### Changed

- Update text plugin
- Fix get_graphs, get_reports et get_csvs us country instead of countries
- Fix date filter
- Fix get_link_data
- Fix analyse


### Removed

- Remove wkhtmltopdf/pdfkit support : wkhtmltopdf is officially deprecated and archived as of early 2023, though it remains installable and functional on modern Ubuntu versions (including 22.04 LTS and 24.04 LTS) via Ubuntu repositories or legacy


## [0.7.0] - 2026/11/22

### Added

- Add docker for webapp
- Add gunicorn support for webapp
- Add auto analyse report
- Add harvest script
- Add mesh search
- Add semantic search
- Add Flask plugin

### Changed

- Update reify
- Fix report links
- Fix and improve in open webui
- Clean code
- Fix and improve in xapian indexing and search
- Improve bsky
- Update translations
- Update pdf and text plugins
- Update youtube

### Removed


## [0.6.1] - 2026/04/12

### Added

- Script for fixing translations
- Add fetchmethod for sources

### Changed

- Update Open WebUI script
- Update analyse plugin
- Update pdf plugin
- More translation


## [0.6.0] - 2026/03/30

### Added

- Add Open WebUI script
- Filter without cat
- Add cache for geolocator
- Add script to check duplicate urls
- Add script to update text for site
- Add selenium download when trafilatura failed to download

### Changed

- Fix text
- Fix youtube
- Update index for Country/City
- Update flask
- Update bsky
- Update text script
- Optimize graphs : analyse, carto, timeline
- Optimize plugin init


## [0.5.0] - 2025/12/21

### Added

- Add shortener urls with stats
- Add directive for City
- Add directive for YtChannel
- Add youtube script

### Changed

- Update xapian indexer
- Update bsky nodes name
- Update bsky story
- Fix bsky script
- Fix text plugin
- Improve exception management
- Fix text integritry

## [0.4.0] - 2025/11/08

### Added

- Add xapian cli search
- Add xapian webapp
- Add directive for IdentList

### Changed

- Update bskystory script and lib
- Fix bung in EventList
- Fix translation timeout
- Update integrity check
- Update carto plugin
- Update analyse plugin


## [0.3.1] - 2025/10/14

### Changed

- Update analyse for idents/orgs
- Update carto
- Update scripts


## [0.3.0] - 2025/10/11

### Added

- Add bluesky script (experimental)
- Add bluesky source
- Add bluesky story
- Add directive for Country
- Add directive for Timeline
- Add directive for EventList
- Add directive for SourceList
- Add directive for Carto

### Changed

- Fix link, relation and quotes sources
- Clean code
- Fix whois pickle
- Fix whois filter bug
- Fix analyse graph text size
- Update roles
- Fix csvs
- Improve idents/orgs analyse
- Fix text translation
- Use wordcloud lib
- Refactor Indexes


## [0.2.2] - 2025/08/30

### Added

- Integrity check of quest

### Changed

- Clean code
- Fix buf in analyses


## [0.2.1] - 2025/08/30

### Added

- Add pickle dump of quest
- Add PDF extraction of local files
- Add click fir cli
- Add pip groups

### Changed

- Update lib for translation
- Fix analyse json download
- Full update processs : nodes are added in quest in directive (reading phase)
- Update xref
- Fix sources
- Fix translator
- Fix local_store
- Fix OsintExternalSourceRole and OsintExternalUrlRole for future definitions.


## [0.2.0] - 2025/08/26

### Added

- Add pickle dump of quest

### Changed

- Update lib for translation
- Fix analyse json download
- Full update processs : nodes are added in quest in directive (reading phase)
- Update xref
- Fix sources
- Fix local_store
- Fix OsintExternalSourceRole and OsintExternalUrlRole for future definitions.


## [0.1.2] - 2025/08/07

### Added

- add ttl for analyse
- add youtube source

### Changed

- fix download json for text and analyse
- fix download json for whois
- use collapse for analyse and text
- clean code


## [0.1.1] - 2025/07/13

### Added

- script for analyse

### Changed

- Change update process of analyses
- Update analyse


## [0.1.0] - 2025/07/05

### Added

- script for importing text

### Changed

- Fix analyse
- Update doc


## [0.0.3] - 2025/06/29

### Changed

- Fix csv download
- Fix analyse


## [0.0.2] - 2025/06/29

### Changed

- Fix many bugs
- Udpated doc
- Add plugins

### Added

- Beta


## [0.0.1] - 2025/05/31

### Added

- Initial import

