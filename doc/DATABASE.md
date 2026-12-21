# Database configuration and persistence

OSINT Beast supports SQLite and MySQL through a shared storage interface. SQLite is the default. MySQL requires the optional driver extra.

## SQLite

In a source checkout, the default database is `osintbeast.db` in the repository root, independent of the current working directory.

For an installed package, the default location is per-user:

- Windows: `%APPDATA%\osintbeast\osintbeast.db` (or `~/AppData/Roaming/osintbeast/osintbeast.db` if `APPDATA` is unset)
- macOS: `~/Library/Application Support/osintbeast/osintbeast.db`
- Linux: `$XDG_DATA_HOME/osintbeast/osintbeast.db`, falling back to `~/.local/share/osintbeast/osintbeast.db`

Override the path with `OSINTBEAST_DB_PATH`. The path is expanded and resolved to an absolute path. Relative overrides are resolved against the process working directory.

## MySQL

Install the optional driver:

```bash
python -m pip install -e ".[mysql]"
```

Set `OSINTBEAST_DATABASE_URL` to a SQLAlchemy-compatible MySQL URL:

```text
mysql://USER:PASSWORD@HOST:3306/DATABASE?charset=utf8mb4
```

The application accepts `mysql://` and `mysql+pymysql://` URLs and uses PyMySQL. The target database must already exist. The configured account needs permission to create tables and indexes and to read/write application tables. URL-encode special characters in credentials. Use a protected secret source; avoid committing credentials or placing production passwords in shell history.

When `OSINTBEAST_DATABASE_URL` is set, it takes precedence over `OSINTBEAST_DB_PATH`. MySQL support is implemented through the storage interface; it is not a distributed database coordinator or a guarantee of multi-host background execution.

The MySQL schema uses InnoDB, foreign keys, unique constraints, and indexes. The schema relies on enforced CHECK constraints; use MySQL 8.0.16 or newer. MariaDB and older MySQL releases are not currently covered by the documented support target.

## Initialize schema

Use **Initialize Database** in the menu or run `osintbeast init-db`.

Initialization is repeatable and creates missing schema objects. SQLite initialization is transactional. MySQL DDL commits implicitly, so a later failure may leave earlier tables created. Initialization does not repair incompatible existing table definitions, add every missing constraint to pre-existing tables, or migrate data between SQLite and MySQL. Back up before schema changes.

## Persistence model and query boundary

The storage interface supports structured OSINT records, tool catalog metadata, saved results, synchronous tool runs, and background-run execution state. Background runs use separate execution and idempotency records to coordinate attempts and durable request mapping.

The database is not encrypted or redacted by OSINT Beast. Submitted inputs, results, and errors are stored as supplied. Treat it as sensitive plain-text data.

The opt-in [normalized result contract](DEVELOPMENT.md#normalized-results) reads existing integration output without changing database schemas or historical records. It is not automatically persisted; existing run and saved-result formats remain unchanged. Normalize full result text rather than a capped listing. Raw output and references in normalized results can also be sensitive.

The lower-level `query_database` helper is read-only. It is not a general-purpose write interface. Do not expose arbitrary SQL or database connections through web routes. Use parameterized, purpose-specific persistence operations.

OSINT Beast does not automatically expire records. See [Data retention and privacy](data-retention-and-privacy.md) for cleanup procedures and limitations, and [Operations](OPERATIONS.md) for backup and restore.
