# OSINT Beast documentation

This directory contains the authoritative project documentation. The repository wiki under `doc/wiki/` is a navigational layer and should link to these guides rather than maintain competing copies of detailed instructions.

| Need | Guide |
| --- | --- |
| Install OSINT Beast and configure dependencies | [Installation](INSTALLATION.md) |
| Use the CLI, registry, integrations, run history, and exports | [User guide](USER-GUIDE.md) |
| Run the browser interface or understand HTTP APIs | [Web interface and APIs](WEB-INTERFACE.md) |
| Configure SQLite or MySQL | [Database](DATABASE.md) |
| Understand authorization, tokens, and security boundaries | [Security](SECURITY.md) |
| Understand stored data, redaction, retention, and deletion | [Data retention and privacy](data-retention-and-privacy.md) |
| Back up, restore, upgrade, or troubleshoot | [Operations](OPERATIONS.md) |
| Contribute code and run tests | [Development](DEVELOPMENT.md) |
| See planned work | [Roadmap](ROADMAP.md) |

## Conventions

- The root [README](../README.md) is a short overview and quick start.
- Detailed operational behavior belongs in the relevant guide above.
- Wiki pages provide navigation and concise conceptual explanations. Link to authoritative guides instead of copying long instructions.
- The implementation and tests are authoritative when documentation conflicts with behavior. Report discrepancies rather than relying on stale examples.
- Examples use placeholders for credentials. Never commit real tokens, passwords, API keys, personal targets, or database contents.

The repository-backed wiki is stored in `doc/wiki/`. It is distinct from GitHub's separately hosted Wiki feature.
