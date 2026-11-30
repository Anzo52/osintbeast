# Running checks

The current CLI workflow, supported tool integrations, input validation, run history, and JSON export behavior are documented in the [User Guide](../USER-GUIDE.md).

Before running a check:

1. Confirm that you are authorized to assess the target.
2. Understand that the integration may send the supplied email address or username to third-party services.
3. Use the interactive CLI's hidden-input prompt when target confidentiality matters. Avoid direct CLI arguments for sensitive targets because they may appear in shell history or process listings.
4. Review results before sharing them. Successful result output may retain the target identifier even when input metadata is redacted.

See [Security](../SECURITY.md) and [Data retention and privacy](../data-retention-and-privacy.md) for handling requirements.
