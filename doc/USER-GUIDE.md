# User guide

## Interactive CLI

Start from a source checkout with `python src/main.py`, or run `osintbeast` after package installation. The menu provides database initialization, tool listing, downloading and installation, Holehe email checks, Maigret/Helix/Sherlock username checks, and database browsing.

Initialize the database before using database-backed features.

## Command-line commands

```text
osintbeast --help
osintbeast init-db
osintbeast list-tools
osintbeast download TOOL
osintbeast install TOOL [--path DIRECTORY]
osintbeast check-email EMAIL
osintbeast check-username {maigret,helix,sherlock} USERNAME
osintbeast query {runs,results}
```

The `query` command selects a built-in view; it does not accept arbitrary SQL. Direct `check-email` and `check-username` commands put the target in the command line, where it may appear in shell history or process listings. The interactive menu displays target input while typing. Avoid shared terminals and session recording when confidentiality matters.

Interactive target input is displayed normally. Terminal scrollback, screen sharing, and session recording may capture it.

## Tool registry and integrations

The registry distinguishes discoverable/downloadable tools from tools with first-party run actions.

| Tool | Registered | First-party run action | Notes |
| --- | --- | --- | --- |
| Holehe | Yes | Yes | Email checks; standard dependency |
| Maigret | Yes | Yes | Username checks; install `.[maigret]` |
| Helix | Yes | Yes | Username checks; install `.[helix]` |
| Sherlock | Yes | Yes | Username checks; install `.[sherlock]` |
| Sublist3r | Yes | No | Registry/download support only |
| Amass | Yes | No | Binary discovery/download only; install separately |

Registry presence does not mean a tool can be run from the OSINT Beast menu. Installation status indicates whether a relevant Python distribution or binary is present; it does not guarantee that the tool or all dependencies work.

## Input validation and scan behavior

Email checks use Holehe's email validator. Username validators accept ASCII letters, digits, dots, underscores, and hyphens. Maigret and Sherlock allow up to 100 characters; Helix allows up to 50 and an optional leading `@`.

Coverage and behavior are controlled by upstream projects. The integrations show positive findings by default and omit routine negative site checks. Helix shows confirmed accounts and unconfirmed matches separately. A completed scan does not prove every site responded or that a reported match is accurate. Consult upstream documentation for current coverage and terms. Use only authorized targets.

An opt-in Python [normalized result contract](DEVELOPMENT.md#normalized-results) represents these as unverified tool observations, not verified identities. It does not change the current CLI output or establish coverage of omitted checks.

## Run history and saved results

Use **Query Database** to view recent runs and saved results. Run history supports filtering by tool and status, paging, and inspecting an individual run's result or error. The history menu can export selected run IDs as a UTF-8 JSON array.

Exports include the original `input`, `result`, and `error` fields stored in the database. On POSIX, exports are created with owner-only permissions. Exports do not overwrite an existing file. Review every export before sharing it.

## Troubleshooting

- **Tool unavailable:** Install the relevant optional extra in the same Python environment used to launch OSINT Beast.
- **Database error:** Check the configured path, write permissions, initialization state, and backend dependencies.
- **No results:** A completed check may return no matches; that is not proof an account or profile does not exist.
- **Third-party errors:** Check upstream tool status and dependencies. OSINT Beast cannot guarantee external service availability.

See [Installation](INSTALLATION.md), [Database](DATABASE.md), [Security](SECURITY.md), and [Data retention and privacy](data-retention-and-privacy.md).
