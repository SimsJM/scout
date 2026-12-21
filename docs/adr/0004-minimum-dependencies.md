# Keep dependencies to a minimum

Scout sits between an Agent and the Owner's accounts, so every package it installs is code the Owner has to trust and keep updated. At runtime it uses three: `mcp`, `camoucat` (Camoufox's new package name) and `pypdf`. Everything else is the standard library or already comes with those three.

Two choices follow from this:

- **The Public Suffix List is vendored** as a data file, with an update script and a small lookup of our own, instead of using `tldextract`. The list goes out of date unless someone runs the script.
- **Page text comes from the rendered page**, instead of from an extraction library such as `trafilatura`. The Agent reads what a person would see, though the text may be less tidy.

A pull request that adds a dependency must say why the standard library won't do.

PLAN.md: D13.
