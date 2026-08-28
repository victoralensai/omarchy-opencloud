# Security policy

Please report security issues privately through the repository host's security
advisory feature once the project is published. Do not include real OpenCloud
configuration files, credentials, account identifiers, or synchronized file
names in a public issue.

The plugin has no network client and intentionally ignores credential sections.
Configuration, local-socket, log, JSON-output, collection, and display-field
sizes are bounded at both the helper and shell boundaries. Helper-controlled UI
labels are rendered as plain text. Its local IPC status output includes account
host names and local file paths; treat captured output as personal data when
attaching diagnostics.
