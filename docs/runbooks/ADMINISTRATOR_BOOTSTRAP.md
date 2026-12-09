# Initial administrator bootstrap

Run only after migration. Use `make bootstrap ORG_KEY=YOUR-ORG-KEY ORG_NAME='Your Organization' ADMIN_EMAIL=admin@example.invalid`. The command prompts on the terminal for a password and never accepts one as a command-line argument. Use a unique password of 14–256 characters with uppercase, lowercase, a digit, and a symbol. Supply the actual organization key and name explicitly. The command creates the organization if absent, ensures the six role policies and 24 permission codes, creates one active Administrator, and writes an actorless `admin.bootstrap` audit event in the same transaction.

Provisioning is safe to repeat: an existing email in that organization causes an error without changing its password. A mismatched organization key/name also errors. Use the authenticated administrative reset endpoint for later password changes, which revokes active sessions. Store credentials in an approved password manager; neither bootstrap output nor logs should contain them.

Synthetic seed users have random unrecoverable passwords and `.invalid` email domains. They are data for UI and security tests, not demonstration credentials. To authenticate in a synthetic organization, bootstrap a separate administrator there with a prompted secret; do not enable seed mode in production.
