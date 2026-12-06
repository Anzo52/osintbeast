# OSINT Beast Wiki

This wiki is the navigation and conceptual overview layer. Detailed setup and operational instructions live in the authoritative guides under `doc/`.

## Start here

- [Install and configure OSINT Beast](../INSTALLATION.md)
- [Use the CLI and run supported checks](../USER-GUIDE.md)
- [Browser interface and HTTP APIs](../WEB-INTERFACE.md)
- [SQLite and MySQL configuration](../DATABASE.md)
- [Security and responsible use](../SECURITY.md)
- [Data retention and privacy](../data-retention-and-privacy.md)
- [Backup, restore, and upgrades](../OPERATIONS.md)
- [Contribute and run tests](../DEVELOPMENT.md)
- [Development roadmap](../ROADMAP.md)

## Core concepts

OSINT Beast currently orchestrates third-party OSINT tools. The planned browser-first, native-and-adapter architecture is described in the [roadmap](../ROADMAP.md). It validates inputs, invokes supported integrations, and stores run metadata and results. It does not independently verify the truth of third-party findings.

The tool registry includes runnable integrations and tools that can only be discovered or downloaded. See [Tool registry and integrations](../USER-GUIDE.md#tool-registry-and-integrations).

## Important boundaries

- Use only targets you are authorized to assess.
- Checks may disclose supplied identifiers to third-party services.
- The local database and outputs may contain sensitive information.
- The browser UI and HTTP APIs are loopback-only experimental interfaces, not public services.
- Background execution is single-host and at-least-once under recovery, not distributed or exactly-once.

See [Security](../SECURITY.md) and [Data retention and privacy](../data-retention-and-privacy.md) before using the tools.
