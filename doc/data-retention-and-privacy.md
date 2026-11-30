# Local data retention and privacy

OSINT Beast stores data in SQLite by default and can use MySQL when configured. It does not encrypt or automatically expire database contents. CLI tool-run helpers mark their check inputs as sensitive and redact them before persistence. The standalone API and browser background service currently mark Holehe email input as sensitive; other username input is not automatically redacted by those interfaces. Successful result output is deliberately preserved, including the queried identifier, because it can be essential to interpreting an OSINT finding. Direct database writes may store values as supplied. Treat the database and every copy as sensitive.

## What is stored

Tool runs record the tool name, input metadata, status, UTC timestamps, and result or error information. A process interruption or database-write failure can leave a run requiring reconciliation. Successful results are also stored in `ToolResults`; failed and timed-out checks store errors in run history, not in `ToolResults`. Other structured records saved through the database are retained there as well.

Values remaining after configured redaction are stored as plain text. Direct database writes can bypass application redaction. Saved run-history views redact query metadata and matching error text at read time, including for legacy records; they do not redact successful result output. Saved-results views preserve successful output, which may contain the queried identifier or other sensitive information. Read-time redaction does not alter stored values.

The saved-results view displays a bounded number of rows and truncates displayed result text at 16,384 characters by default; this does not change the stored output. Run-history JSON exports redact `input`, `result`, and `error` fields by default and require explicit consent to include stored values. On POSIX, export files are created with owner-only permissions. Sensitive exports are disabled on Windows because file permissions inherit from the destination directory. Exports do not overwrite existing files.

## Database location and retention

In a source checkout, the default SQLite database is `osintbeast.db` in the repository root. For an installed package, it is stored in the per-user data directory: `%APPDATA%\osintbeast` on Windows, `~/Library/Application Support/osintbeast` on macOS, or `$XDG_DATA_HOME/osintbeast` on Linux (falling back to `~/.local/share/osintbeast`). Set `OSINTBEAST_DB_PATH` to choose another SQLite location. When `OSINTBEAST_DATABASE_URL` is configured, MySQL is used instead. See [Database](DATABASE.md) for details.

There is no automatic expiration or pruning. Records remain until removed or the database is deleted. To remove run history and saved tool results from a SQLite database, stop OSINT Beast and use a SQLite client that commits changes:

```sql
BEGIN;
DELETE FROM ToolRunRequests;
DELETE FROM ToolRunIdempotency;
DELETE FROM ToolRunExecutions;
DELETE FROM ToolRuns;
DELETE FROM ToolResults;
COMMIT;
VACUUM;
```

These statements logically clear run history and saved tool results, not other structured records. `COMMIT` makes deletions permanent but is not secure erasure. With SQLite's `secure_delete` setting off, sensitive values may remain recoverable in unused database pages. `VACUUM` rebuilds the live database after commit, but does not securely erase storage, sidecar files, snapshots, or backups.

To remove all local data in a SQLite database, stop the application and delete the database file and associated `-wal`, `-shm`, or `-journal` sidecar files. Never remove SQLite files while the application is running. Deleting files may not securely erase their contents from storage devices, filesystem snapshots, or backups. For MySQL, use database-administrator procedures appropriate to the server and backup policy.

## Restrict database and backup access

On POSIX, OSINT Beast restricts SQLite database and sidecar file permissions to owner-only when opening the database. Keep the database in a private directory on encrypted storage, and protect backup copies separately.

- **Linux/macOS:** Restrict the containing directory (substitute the actual path):

  ```sh
  chmod 700 /path/to/private-osintbeast-directory
  ```

- **Windows:** In File Explorer, review the database and backup directory **Properties → Security** settings. Remove broad access where appropriate and grant access only to intended accounts. Review inherited directory permissions.

OSINT Beast does not provide automatic backups. Treat backups as equally sensitive, store them in a similarly restricted and encrypted location, and protect cloud-synced or removable copies. For consistent backup and restore procedures, see [Operations](OPERATIONS.md).

## Viewing, exporting, and sharing safely

- View results only in a private terminal on a trusted device. Terminal recording, screen sharing, shell/session logging, and screenshots may capture displayed input and results.
- Avoid running checks with sensitive inputs on shared accounts, shared machines, or environments that retain terminal output.
- Default JSON exports redact input, result, and error text. Opting in includes stored values, which may contain sensitive information even when the input was redacted. Successful result output is preserved and may contain the target identifier.
- On POSIX, exports use owner-only permissions. On Windows, sensitive exports are disabled because owner-only file permissions cannot be guaranteed by the export routine.
- If export cleanup fails, the CLI warns about a remaining temporary file; protect or remove it.
- If extracting data with another database client, export only the fields needed and apply the same access controls as the database.
- Before sharing output in an issue, report, screenshot, or message, remove personal data, credentials, identifiers, and other information recipients do not need.
- Checks contact third-party services. Do not submit inputs unless authorized and aware that external requests may disclose them.

See [Security](SECURITY.md), [User Guide](USER-GUIDE.md), and [Operations](OPERATIONS.md).
