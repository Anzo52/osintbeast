# Security and responsible use

OSINT Beast coordinates third-party OSINT tools and stores their outputs. It does not make an assessment lawful, accurate, or authorized by itself. You are responsible for authorization, target selection, compliance with applicable law and provider terms, and protection of collected information.

## Authorized use

Use checks only against accounts, identifiers, and systems you own or are explicitly authorized to assess. Integrations may send usernames or email addresses to third-party services. Understand the requests and provider terms before running a check.

A successful run means the integration completed according to its execution contract. It does not prove every site was reachable, results are complete, or a reported match identifies the correct person.

## Sensitive inputs

The interactive CLI displays target input while typing. Direct CLI commands accept targets as command-line arguments, which may appear in shell history or process listings. Terminal scrollback, session recording, and screen sharing may also capture inputs and results.

Some synchronous runs use spawned child processes and pass input through process IPC rather than command-line arguments. The child discards standard output/error and disables Python logging in that child. This is execution isolation, not input redaction. OSINT Beast stores and displays submitted inputs, results, and errors as supplied. This does not prevent tools from explicitly writing files or sending network traffic. Background runs use a separate worker and durable outcome spool.

The browser interface stores a pending idempotency key, tool name, and salted input fingerprint in tab session storage. Session storage is not a secret vault. Avoid shared devices and clear sessions when appropriate.

## Authentication tokens

The browser UI uses `OSINTBEAST_OPERATOR_TOKEN` and `OSINTBEAST_VIEWER_TOKEN`. The standalone API uses `OSINTBEAST_API_TOKENS`, a JSON object mapping tokens to roles. The Flask compatibility API uses `OSINTBEAST_API_TOKEN`.

The application validates token format and, where applicable, token separation and role values. It does not estimate entropy. Generate tokens with a cryptographically secure random generator, such as Python's `secrets` module. Keep them private. Never commit credentials, include them in URLs, or expose them in logs or screenshots.

## Network exposure

The browser interface and standalone API bind to loopback addresses only. They are experimental local interfaces, not internet-facing services. Do not expose them through a reverse proxy, tunnel, port forward, or public interface. Remote access requires a separate design for HTTPS, authentication, authorization, CSRF protections, resource limits, and operational monitoring.

## Database and output

The database and run spool contain inputs, results, and errors as supplied. They are not encrypted or redacted by the application. Backups, exports, logs, screenshots, terminal scrollback, and recordings must be treated as sensitive copies.

Restrict filesystem access, encrypt storage and backups where appropriate, retain only what is needed, and review output before sharing. See [Data retention and privacy](data-retention-and-privacy.md) and [Operations](OPERATIONS.md).

## Reporting a vulnerability

Do not publish credentials, live target identifiers, private results, or exploit details in a public issue. Use GitHub's private vulnerability reporting feature if enabled. Otherwise contact the repository maintainer privately before publicly disclosing sensitive details.
