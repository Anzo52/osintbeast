# Documentation audit and overhaul notes

Audit baseline: repository `main` at commit `3a76da6f06d5c9d22ed63661df740fb381689515` (30 November 2026).

## Scope

Reviewed the repository Markdown inventory, README, `doc/` guides, repository-backed wiki pages, project metadata, CLI entry point, tool registry, database/storage modules, synchronous and background run services, and HTTP entry points. Implementation and tests are the source of truth for documented behavior.

## Findings addressed

| Finding | Previous state | Action |
| --- | --- | --- |
| Conflicting deployment descriptions | README called deployment Linux-only while CLI/package behavior was broader; operations guide called the project CLI-only and MySQL unsupported | Separate platform support by component; document SQLite, MySQL, and local web interfaces |
| Web documentation drift | README described only one API and omitted the current browser UI; wiki linked to a missing browser-interface anchor | Document `web_ui`, `web_api`, and the separate Flask `web` module without conflating routes or tokens |
| Feature-status ambiguity | Runnable integrations, registry-only tools, and future work were mixed | Distinguish Holehe/Maigret/Helix/Sherlock run actions from Sublist3r/Amass registry entries |
| Duplicate instructions | Wiki pages repeated or linked to stale README sections | Make the README concise, `doc/` guides authoritative, and wiki pages navigational |
| Missing operator/developer guidance | Installation, database, security, web, and development details were scattered | Add focused guides and a central index |
| Roadmap drift | Completed work and future priorities were mixed | Move current capabilities into a completed section and retain only outstanding priorities |

## Documentation architecture

- `README.md`: project overview and quick start.
- `doc/README.md`: documentation index and conventions.
- `doc/INSTALLATION.md`: installation and platform scope.
- `doc/USER-GUIDE.md`: CLI, integrations, checks, run history, exports.
- `doc/WEB-INTERFACE.md`: browser UI, standalone API, Flask API, background service.
- `doc/DATABASE.md`: SQLite/MySQL configuration and persistence.
- `doc/SECURITY.md`: authorized use, sensitive input, tokens, network exposure.
- `doc/data-retention-and-privacy.md`: stored data, redaction, retention, deletion.
- `doc/OPERATIONS.md`: backup, restore, upgrades, and deployment operations.
- `doc/DEVELOPMENT.md`: architecture, tests, contribution guidance.
- `doc/ROADMAP.md`: remaining priorities.
- `doc/wiki/`: concise navigation and conceptual overview.

## Validation checklist

- [ ] Run the project's test suite and Ruff checks.
- [x] Check every relative Markdown link and heading anchor across the new guide set; the only path flagged by the local checker was the root LICENSE file, which exists in the repository tree.
- [ ] Review command examples against CLI parser and module entry points.
- [ ] Review database and HTTP examples against current code and tests.
- [ ] Confirm that future pages follow the single-source-of-truth convention.
- [ ] Review the resulting pull request before merge.

## Separate GitHub Wiki

The repository has GitHub's Wiki feature enabled, but the separately hosted `Anzo52/osintbeast.wiki` repository was not available through the connected GitHub integration (404). The repository-backed wiki under `doc/wiki/` is updated in this branch. The separately hosted GitHub Wiki should be initialized or imported manually if the maintainer wants it populated.
