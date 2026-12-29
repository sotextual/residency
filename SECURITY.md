# Security

Residency v0.1 is an experimental single-user tool, not a production backup
system and not a sandbox. Register only trusted portable applications. A
launched command has the user's privileges; it can ignore the state convention
and access other files.

Use dedicated, access-controlled hot and cold directories. Keep independent
backups. Hash manifests detect accidental content changes, not malicious users
who can edit both metadata and payload. Symlink/hardlink support, authenticated
remote storage, recovery after power loss and hostile multi-user environments
are outside the current threat model.

For non-sensitive bugs, open a GitHub issue with a synthetic reproduction.
For a security issue involving private paths or data, do not post secrets;
use GitHub's private vulnerability reporting if enabled, or request a private
contact method without publishing exploit details or user data.
