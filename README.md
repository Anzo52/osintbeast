# OSINT Beast

OSINT Beast is a Python framework for organizing authorized open-source intelligence (OSINT) workflows. It combines a registry of third-party tools, first-party integrations, and local persistence for structured records and run history.

The project is under active development. Start with the [documentation index](doc/README.md).

## Current capabilities

- Browse a registry of supported and planned tools.
- Download registered repositories and install supported Python integrations.
- Run Holehe, Maigret, Helix OSINT, and Sherlock through first-party integrations.
- Store structured records, tool results, and run history in SQLite or MySQL.
- Filter and inspect run history and export selected runs to JSON.
- Use an authenticated, loopback-only browser interface with bounded background runs.
- Use a separate loopback-only bearer-token HTTP API.
- Normalize existing integration output through an opt-in versioned Python result contract.

A registry entry does not necessarily mean a tool can be run from OSINT Beast. Amass and Sublist3r are registered for discovery/download but do not have first-party run integrations. See [the user guide](doc/USER-GUIDE.md#tool-registry-and-integrations).

## Quick start

Requires Python 3.10 or later.

```bash
git clone https://github.com/Anzo52/osintbeast.git
cd osintbeast
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python src/main.py
```

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`. The interactive CLI and local SQLite storage are designed for supported Python platforms. The background-run browser service has narrower deployment requirements; see [Installation](doc/INSTALLATION.md#platform-support).

Initialize the database from the menu before using database-backed features. Optional username integrations are installed as extras:

```bash
python -m pip install -e ".[maigret]"
python -m pip install -e ".[helix]"
python -m pip install -e ".[sherlock]"
```

See [Installation](doc/INSTALLATION.md) for complete setup instructions.

## Documentation

- [Documentation index](doc/README.md)
- [Installation and configuration](doc/INSTALLATION.md)
- [User guide](doc/USER-GUIDE.md)
- [Browser interface and HTTP APIs](doc/WEB-INTERFACE.md)
- [Database configuration](doc/DATABASE.md)
- [Security and responsible use](doc/SECURITY.md)
- [Data retention and privacy](doc/data-retention-and-privacy.md)
- [Operations, backup, restore, and upgrades](doc/OPERATIONS.md)
- [Development and testing](doc/DEVELOPMENT.md)
- [Roadmap](doc/ROADMAP.md)
- [Documentation audit](doc/DOCUMENTATION-AUDIT.md)
- [Wiki home](doc/wiki/Home.md)

## Project status and responsible use

OSINT Beast currently orchestrates third-party tools. Its planned direction is a browser-first, modular research workspace with native capabilities and external adapters. The [result contract](doc/DEVELOPMENT.md#normalized-results) is available to Python consumers; CLI, browser, API and exports still use their existing output formats. See the [roadmap](doc/ROADMAP.md). It is not yet a turnkey intelligence platform. A successful run does not prove that every external service was reachable, that results are complete, or that an identity match is correct.

Use the tools only for targets and data you are authorized to assess. Checks may disclose supplied identifiers to third-party services, and stored output may contain personal or sensitive information. Read [Security](doc/SECURITY.md) and [Data retention and privacy](doc/data-retention-and-privacy.md) before running checks or sharing results.

## License

GNU General Public License v3.0. See [LICENSE](LICENSE).
