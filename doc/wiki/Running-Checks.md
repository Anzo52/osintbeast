# Running checks

The current CLI workflow, supported tool integrations, input validation, run history, and JSON export behavior are documented in the [User Guide](../USER-GUIDE.md).

Before running a check:

1. Confirm that you are authorized to assess the target.
2. Understand that the integration may send the supplied email address or username to third-party services.
3. The interactive CLI displays target input while typing. Avoid shared terminals and direct CLI arguments for sensitive targets because they may appear in shell history or process listings.
4. Inputs, results, and errors are stored and displayed as supplied. Review results before sharing them.

See [Security](../SECURITY.md) and [Data retention and privacy](../data-retention-and-privacy.md) for handling requirements.

The opt-in [normalized result contract](../DEVELOPMENT.md#normalized-results) describes reported matches as unverified observations. Existing check output is unchanged.
