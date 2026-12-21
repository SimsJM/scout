# Changelog

All notable changes to Scout are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and Scout will use [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- The walking skeleton: an MCP server over HTTPS, with a token and a separate browser session for each Agent. Its one tool, `read`, returns a page's text and visible links. For now it opens only homepages.
- The homepage rule, `is_homepage(url)`, with a vendored Public Suffix List.
- A block test, and a Docker image to run it in. Camoufox reached 28 of 29 UK sites from Docker.
- `scripts/review.sh`, which asks two other AI models to review a pull request.
- Decision records 0001 to 0004.

### Security

- The egress proxy: all browser traffic goes through it. It looks each host up once, refuses any address that isn't on the public internet, connects to the address it checked, and logs it. WebRTC and HTTP/3 are off.
- `read` refuses a page if the site redirected to another site's page or to a private address, unless it's that site's homepage.
- Camoufox's telemetry is turned off. It's on by default, and its reports wouldn't go through Scout's egress proxy.
