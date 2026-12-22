# CyrNava v0.1.1

Native Ubuntu 26.04 LTS x86_64 · GNOME Wayland · source-online release

## What changed

- Optional Google Drive publication is available from the native menu. Import your Desktop OAuth JSON through Advanced Configuration and authorize in the system browser. No registration, account, token or personal identifier is supplied. Access is limited to `drive.file`.
- Preview saved notes, a folder tree or the entire workspace. Confirm to publish Markdown, associated screenshots and private viewing links. Unchanged items are skipped. Same-file updates keep the existing Markdown ID. After interruption, preview again for verification and reconciliation.
- The standalone `install.sh` and `update.sh` entry points verify the latest immutable GitHub source asset. Native installation uses the pinned online dependency closure, desktop launcher and installation-specific AppArmor guard. New users can install directly.
- The updater supports the reviewed v0.1.0 source-online transition. It verifies an independent stopped backup of the native profile, Drive state and activation records in addition to the engine checkpoint. It keeps the previous release and checks the installed identity on repeat runs. Schema 5 is unchanged.

## Before installing or upgrading

Read the [installation, update and Google Drive guide](https://github.com/74Cerillion/CyrNava/blob/v0.1.1/README.md). Download only the application source asset and scripts from the reviewed GitHub release. Verify SHA256SUMS and SOURCE-COMMIT. The publisher and GitHub are the initial trust anchors. No bundled provider archive or independent signature is supplied.

For first installation, have the application-specific policy reviewed before explicit administrative approval. The existing policy attaches to a user-writable launcher. Integrity checks do not independently protect against replacement by the same user. Never disable renderer isolation.

For upgrades, save, close all windows, make a separate verified private backup and keep the old release. Retain the account keyring. Use the recovery tool from this verified source for an interrupted transaction. For binary rollback after successful activation, stop and back up current data again. See [native maintenance](https://github.com/74Cerillion/CyrNava/blob/v0.1.1/docs/native-installation.md#manual-source-updates-recovery-and-uninstall).

## Limits

Editing works offline. Drive setup needs an unlocked Secret Service and libsecret-tools. Manual publication supplements local backups. Detected edits are preserved. Preflight and post-write verification cannot guarantee exclusion of a concurrent Drive edit. Use one publisher. Automatic remote moves, renames and deletions are excluded. Existing remote assets remain after local removal.
