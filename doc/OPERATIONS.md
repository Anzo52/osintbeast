# Operations: backup, restore, and upgrades

OSINT Beast supports local SQLite and MySQL storage. The interactive CLI is designed for supported Python platforms. The background-run browser service is intended for Linux single-host deployments using local storage. Do not treat the local HTTP interfaces as production network services.

## Deployment modes

Use a dedicated Python environment and install only the optional integrations required. See [Installation](INSTALLATION.md) for source setup and platform support.

### Source checkout

```bash
git pull --ff-only
python -m pip install -r requirements.txt
python src/main.py
```

A source checkout defaults to `<checkout>/osintbeast.db`. Tool downloads default to `tools/` under the current working directory unless another destination is selected.

### Installed package

Install the project into a dedicated environment. The console command is `osintbeast`; the module entry point is `python -m main`. Unless overridden, the database is stored in the per-user data directory documented in [Database](DATABASE.md).

## Background service requirements

The `BackgroundRuns` service and browser UI target Linux, single-host deployments. Keep the database and outcome spool on the same host and use local storage that supports atomic rename, durable fsync, and restrictive permissions. The default spool directory is `osintbeast-run-spool` beside the configured database path; `OSINTBEAST_RUN_SPOOL_DIR` can select another durable local location.

Concurrency limits apply per service instance, not across multiple processes or hosts. Execution may be repeated after lease recovery; this is at-least-once execution, not exactly-once. Do not use a shared network filesystem or multiple hosts as a distributed coordination mechanism.

## Idempotency fingerprint secret

The synchronous idempotency helper uses HMAC-SHA256 request fingerprints. Configure `OSINTBEAST_IDEMPOTENCY_SECRET` as a private random secret of at least 32 bytes before using that helper. Generate a value with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Keep the same secret across restarts and across processes that share the same database. Changing or losing the secret changes request fingerprints, so previously stored idempotency keys will no longer match their original requests. Plan rotation alongside cleanup or migration of affected idempotency records. Store the value outside the repository and do not commit it.

## Back up SQLite

The database may contain sensitive inputs, results, and errors in plain text. Restrict access to backups as carefully as the live database. For a consistent SQLite backup, stop the application and use the same Python environment and `OSINTBEAST_DB_PATH` configuration used by the application.

```bash
python -c "import sqlite3; from data.utils.database import DB_FILE; source=sqlite3.connect(DB_FILE); destination=sqlite3.connect('osintbeast-backup.db'); source.backup(destination); destination.close(); source.close()"
```

Check the backup:

```bash
python -c "import sqlite3; print(sqlite3.connect('osintbeast-backup.db').execute('PRAGMA integrity_check').fetchone()[0])"
```

The expected output is `ok`. Move the backup to protected storage and periodically verify that backups can be opened. Back up downloaded tool directories separately if they need to be retained.

## Restore SQLite

Stop OSINT Beast first. Preserve the current database, then restore from the verified backup using the same environment and database path configuration:

```bash
python -c "import shutil; from pathlib import Path; from data.utils.database import DB_FILE; p=Path(DB_FILE); shutil.copy2(p, str(p)+'.before-restore') if p.exists() else None"
python -c "import sqlite3; from pathlib import Path; from data.utils.database import DB_FILE; Path(DB_FILE).parent.mkdir(parents=True, exist_ok=True); s=sqlite3.connect('osintbeast-backup.db'); d=sqlite3.connect(DB_FILE); s.backup(d); d.close(); s.close()"
```

Run the integrity check against the restored database before resuming. Replace the backup filename with its actual path when needed.

## Back up and restore MySQL

Use the database vendor's supported backup and restore utilities. The database must be backed up consistently with its transaction and storage-engine settings. Do not use SQLite backup commands for MySQL. Verify the restored database before pointing OSINT Beast at it.

## Upgrade and schema initialization

Before upgrading, make and verify a backup. Update the code or install the new trusted package in the same environment, preserve the backend configuration, and run database initialization:

```bash
git pull --ff-only
python -m pip install -r requirements.txt
osintbeast init-db
```

SQLite initialization is repeatable and transactional. MySQL DDL commits implicitly, so partial table creation may remain if a later statement fails. Initialization creates missing schema objects but is not a general-purpose migration framework: it does not repair incompatible existing tables, alter all existing columns, or migrate data between backends. There is no general-purpose versioned migration or automatic downgrade system.

Keep the verified pre-upgrade backup until the upgraded application can read and use the data you need. If initialization or normal operations report schema errors, stop using that database and preserve it unchanged. Restore the pre-upgrade backup and return to the prior application version while investigating. Do not experiment on the only copy.

## Privacy and deletion

Database records, spool files, backups, exports, and logs may contain sensitive data. Read [Data retention and privacy](data-retention-and-privacy.md) for retention behavior, cleanup order, redaction limits, and deletion caveats. Read [Security](SECURITY.md) before exposing or automating any interface.
