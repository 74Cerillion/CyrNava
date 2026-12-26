# Native Ubuntu installation and manual maintenance

## Current source-first native installation

Start with the [current entry-point instructions](../README.md#fresh-installation).
The project is maintained by Cerillion at [xCerillion/CyrNava](https://github.com/xCerillion/CyrNava).
Use [GitHub Releases](https://github.com/xCerillion/CyrNava/releases) for published
assets. The scripts attached to v0.1.1 predate the rename. Keep those originals
only for provenance. Use the [v0.1.2 scripts](https://github.com/xCerillion/CyrNava/releases/tag/v0.1.2) for new downloads.
The desktop does not poll GitHub. Existing installations need no account,
workspace, AppArmor or launcher migration for this rename.

The updated entry points require GitHub repository ID 1427661036 and owner
ID 282789422 at the canonical API address. Repository redirects are refused.
Only asset downloads may follow HTTPS redirects to approved GitHub content
hosts. Draft, prerelease, mutable or incomplete releases fail verification.
Keep the verified private source directory for recovery.

Supported target: Ubuntu 26.04 x86_64 / GNOME Wayland, ordinary system
`/usr/bin/python3.14`, Node 24.x and npm 11.x for installation/build only,
and the unchanged pinned Qt/PySide/Shiboken/WebEngine 6.11.3 family.
The reviewed development tools are Node 24.19.0 and npm 11.6.2.
No Node/npm server is used at runtime. Optional Google authentication opens the system browser.

### Obtain and review an immutable source version

For exact v0.1.1 maintenance use the reviewed tag and the named
`CyrNava-v0.1.1-source.zip` asset, verified against SHA256SUMS. The scripts
download this asset automatically when v0.1.1 is latest. Its historical
repository field is accepted only for the original SHA-256
`bfb9864640138814e30f40df7f214f5eb64fcbefe2f8ad28d31f7827e847598a`.
For later releases the source metadata must name the canonical repository. Each later use of a
public script selects the latest published stable release. GitHub and the
reviewed publisher supply initial trust. A co-located hash alone cannot
authenticate an untrusted script. Never refresh the inventory to bypass drift.

The public installer can provision a hash-verified private Node 24.19.0
build tool if Node 24 and npm 11 are unavailable. A manual
`bash install.sh --check-prerequisites` checks the existing build tools only.
For an explicitly selected, privately extracted and verified source release,
`bash install.sh --local` and `bash update.sh --local` use the local source engine
with existing build tools. Use the default public mode for normal installation.

Missing Ubuntu prerequisites require separate administrator review. Never
run either entry point as root. Review any missing packages before approving
the appropriate subset of the following commands.

```text
sudo apt-get update
sudo apt-get install --no-install-recommends ca-certificates curl python3.14-venv build-essential desktop-file-utils apparmor apparmor-utils libglib2.0-bin libnss3 libnspr4 libasound2t64 libegl1 libopengl0 libxkbcommon-x11-0 libxcb-cursor0 libxcomposite1 libxdamage1 libxrandr2 libxtst6 libfontconfig1
```

Optional Drive access also requires an unlocked GNOME Keyring / Secret Service.
If needed, separately approve `sudo apt install --no-install-recommends libsecret-tools`.
The scripts never change global dependencies, AppArmor or namespace settings.

### What installation does

The adapter verifies its source inventory and unchanged dependency locks, copies
only consumed sources into a new private working directory, runs locked
`npm ci` with dependency lifecycle scripts disabled, then explicitly builds the
existing frontend with pre/post build hooks disabled. npm package URLs must be
official HTTPS registry URLs with SHA-512 integrity.

The shared native engine creates the final version's private venv. Pip acquires
the exact 19 approved wheels from their pinned official PyPI file URLs over TLS,
using isolated/hash-required/binary-only acquisition without dependency resolution,
mirrors or caches. Every filename, byte count and SHA-256 is checked. Local
installation of that verified closure is followed by pip check, installed-file/
Qt-provider/ELF validation and real authenticated synthetic backend persistence
checks. A small existing native C bootstrap is compiled; Qt/Chromium is not built.

The wheel-free intermediate ZIP is an internal local staging format reused by
the accepted engine. It is not the public release asset. Downloaded wheels,
node_modules, generated frontend, private venv and logs must stay out of the
public source payload. See [dependency scope](native-source-obligations.md).

Default program root is `$XDG_DATA_HOME/cyrnava-application` (normally
`~/.local/share/cyrnava-application`); data stays separately at
`$XDG_DATA_HOME/cyrnava/native`. First install refuses existing profiles or
colliding desktop identities rather than adopting personal data. Previous
source/browser/Flatpak profiles require a separately reviewed migration or
explicit backup import. No data migration is performed by installation.

Preparation has bounded time/storage checks and preserves failed attempts.
The source path uses a separate measured budget; the historical offline package's
5 GiB build floor and its recorded failures are unchanged. Retain sufficient
space for a private environment, build dependencies and a full stopped-profile
checkpoint. Do not delete personal backups to pass a precondition.

### AppArmor and first desktop launch

A successful headless installation is not a renderer or GNOME-launch PASS.
The exact application-specific enforce policy must be reviewed and explicitly
loaded from a normal owner terminal before the native entry can launch. The
installer never loads it or changes Ubuntu's global namespace restrictions.

`packaging/native/policy_setup.py prepare` uses the actual installed manifest
SHA-256 and a fresh output directory to render/check the exact policy without
loading it. Review the generated bytes/profile/digest. A later `load --owner-host`
requires the matching reviewed manifest/policy hashes, another fresh output and
explicit administrator approval. Do not reuse accepted N2/N3/N4 test roots or
policy hashes for another installation. For a normal default installation, run
the following blocks from the reviewed source directory in a normal GNOME
Terminal. Stop if any block fails. These commands are for first installation;
publication does not require reloading the already accepted owner's policy.

Identify the program root and exact installed manifest, then prepare the policy
without loading it:

```bash
CYRNAVA_PROGRAM_ROOT="${XDG_DATA_HOME:-$HOME/.local/share}/cyrnava-application"
CYRNAVA_MANIFEST_SHA256="$(/usr/bin/python3.14 -B -I - "$CYRNAVA_PROGRAM_ROOT" <<'PY'
import hashlib
import json
import sys
from pathlib import Path
root = Path(sys.argv[1])
name = json.loads((root / 'current.json').read_text())['release']
if not isinstance(name, str) or name in {'', '.', '..'} or '/' in name or '\\' in name:
    raise SystemExit('Invalid installed release name; stop')
print(hashlib.sha256((root / 'releases' / name / 'manifest.json').read_bytes()).hexdigest())
PY
)"
CYRNAVA_POLICY_REVIEW="$(mktemp -d /tmp/cyrnava-policy.XXXXXXXX)"
/usr/bin/python3.14 -B -I packaging/native/policy_setup.py prepare \
  --root "$CYRNAVA_PROGRAM_ROOT" --manifest-sha256 "$CYRNAVA_MANIFEST_SHA256" \
  --output "$CYRNAVA_POLICY_REVIEW/prepare"
```

Expected: `status: PREPARED`, `parser: PASS`, `host_policy: NOT MODIFIED`.
The temporary parent is private; its `prepare` and `load` children must be fresh.
If a different program root was deliberately selected, use that actual root.

Read the generated result and policy. The following prints the prepared file
path and opens that exact policy for review (`q` exits the viewer):

```bash
cat "$CYRNAVA_POLICY_REVIEW/prepare/result.json"
CYRNAVA_POLICY_NAME="$(/usr/bin/python3.14 -B -I - "$CYRNAVA_POLICY_REVIEW/prepare/result.json" <<'PY'
import json
import sys
from pathlib import Path
record = json.loads(Path(sys.argv[1]).read_text())
assert record['status'] == 'PREPARED' and record['parser'] == 'PASS'
print(record['profile'])
PY
)"
printf '%s\n' "$CYRNAVA_POLICY_REVIEW/prepare/$CYRNAVA_POLICY_NAME"
less "$CYRNAVA_POLICY_REVIEW/prepare/$CYRNAVA_POLICY_NAME"
```

Check that the profile and program root match this installation and that the
policy grants the reviewed application-specific permissions. Only after that
review, paste the `policy_sha256` you reviewed when prompted below. Loading the
exact policy is a separate privileged action and may request your Ubuntu
password. It does not change global namespace restrictions:

```bash
read -r -p 'Reviewed policy_sha256: ' CYRNAVA_POLICY_SHA256
/usr/bin/python3.14 -B -I packaging/native/policy_setup.py load --owner-host \
  --root "$CYRNAVA_PROGRAM_ROOT" --manifest-sha256 "$CYRNAVA_MANIFEST_SHA256" \
  --policy-sha256 "$CYRNAVA_POLICY_SHA256" --output "$CYRNAVA_POLICY_REVIEW/load"
```

Expected: `status: PASS`, `host_policy: LOAD`, and the same kernel profile in
`enforce` mode. Keep any `operation.private.log` private if a step fails; do not
disable renderer sandboxing or weaken host policy as a workaround.

After the required policy is confirmed, open **CyrNava** in GNOME Applications.
Renderer sandboxing, authenticated local backend, private data and ordinary-user
access remain the established design. No sandbox-disable flags or blanket host
permission changes are supported.

### Manual source updates, recovery and uninstall

Follow the [public update procedure](../README.md#update-an-existing-installation).
Save notes and close all windows before running the verified entry point.

```bash
bash update.sh
```

The updater prepares the new source, frontend and pinned environment separately,
then uses the accepted N3 stopped-client audit/checkpoint/journal/activation engine.
It refuses active locks, changed installed code/providers, incompatible schema or
consumer inputs, trust-mode transitions, changed same-version updates and
insufficient space. In addition to identical consumers, the updater recognizes
the reviewed v0.1.0 to v0.1.1 transition and direct upgrades from either
reviewed build to v0.1.2. Both source contracts and packaged application
inventories are pinned for each transition. Generated build identity must
match. Only the application version in the npm lock changed for v0.1.2.
Other source pairs still require identical frontend inputs. Schema 5, the
local storage contract, Qt, dependencies and bootstrap stay unchanged.
The inventory detects drift. Authenticate the reviewed source independently.

For a source-online upgrade, while the application and profile locks are
held, the updater copies the complete profile, optional Drive state, current
selection, desktop entry, installed receipt and prior manifest to a fresh
private directory under `$XDG_STATE_HOME/io.github._74Cerillion.CyrNava/backups`
(default state root `$HOME/.local/state`). It verifies the files before staging
and rechecks profile and Drive data before activation. The limit per tree
is 4 GiB and 50,000 files. An unsafe file or a busy profile stops the update.
The independent checkpoint in the installation remains available. Keep
the printed paths private. A verified identical release requires no activation.

Before upgrading, close all windows, let saves finish and verify a separate,
private stopped copy of the entire native profile and any Drive state directory.
Keep the installation, previous release and checkpoints in place. Record the
active workspace and origin. A portable notes backup omits Qt preferences and
drafts. If access, checkpoint validation or space checks fail, stop. Do not
reinstall, initialize an empty workspace or replace a database.

After upgrading, verify the active workspace, folders, notes, images, settings
and drafts before editing. Preserve the prior release. For a reviewed compatible
binary rollback close the client, back up current data again, then run
`bash ./install_cyrnava.sh rollback --root ABSOLUTE-ROOT` from the reviewed
newer source. This switches the selected binary and retains current profile data.
Recovery of an interrupted transaction and rollback of a completed update are
separate operations. Never discard a retained release or journal to force a retry.

#### Optional Google Drive publication

Local editing and saving work offline. Choose **Google Drive… → Advanced
Configuration → Import desktop client JSON…** and select a Google Desktop
client. The optional connection requires Ubuntu's Secret Service and
`libsecret-tools`. Keep the registration private. Only the account owner should
connect in the system browser. CyrNava requests `drive.file` and stores the
registration and refresh grant in the keyring. Disconnect before changing clients.

Choose a saved note, folder or workspace, preview and explicitly confirm.
Only confirmed publication sends data. The SQLite workspace remains authoritative.
Same-path Markdown updates keep the file ID. A concurrent edit after verification
can still be overwritten. Use a single writer. Detected edits, renames and moves
remain pending. Deleted local items and unreferenced screenshots remain in Drive.
After an interruption, preview again to reconcile. Preserve the profile's
`drive-pairs` alongside the matching XDG state manifest. Never clear mappings
to force publication. Neither the profile copy nor the checkpoint backs up
Secret Service credentials.

An offline signed-archive installation is not silently switched to source trust.
Use its retained installer or a separately reviewed transition. Same-version
reinstallation is explicit and must retain exact artifact identity; it is not an
integrity-repair bypass.

For interruption, preserve private logs and use the shared engine's explicit
`bash ./install_cyrnava.sh recover --root ABSOLUTE-ROOT` after review. Existing
`bash ./uninstall_cyrnava.sh --root ABSOLUTE-ROOT` removes managed activation only;
data, checkpoints and version payloads remain. Explicit retained reinstall uses
`bash ./install_cyrnava.sh reinstall --root ABSOLUTE-ROOT --reuse-preserved-data`.
Rollback is an explicit compatible-code operation, not database rollback.

Use [Backup and recovery](../BACKUP_RESTORE.md) for portable copies. Imports create
new workspaces and intentionally exclude browser appearance/drafts. Normal updates
and reinstall preserve the selected workspace, origin and existing Qt profile.
The app works offline after dependencies and installation are complete.

## Historical offline signed-package guide

The retained guide below describes the tested offline exported kit, not the
current repository-root `install.sh` / `update.sh`. Its signatures, wheelhouse
and source-delivery requirements do not become extra source-first release gates.

Release preparation, 3 November 2026. No public native release is published yet.
These instructions describe the signed **release** kit, not the unsigned development
candidates. Do not install a candidate into your normal profile.

## Supported configuration and prerequisites

Ubuntu 26.04 LTS x86_64, GNOME Wayland, system `/usr/bin/python3.14` with venv support.
Qt/PySide/Shiboken/WebEngine 6.11.3 and Python application dependencies are carried
as exact hash-locked wheels; installation uses `--no-index`, never startup upgrades.
The recipient needs Python/venv, GnuPG, AppArmor/parser, desktop-file-utils and the
normal Ubuntu Wayland/X11 compatibility, font, EGL/OpenGL, NSS/NSPR and sound libraries.
The provider audit refuses missing native libraries before activation. Node, Git,
a compiler, Flatpak, an SDK and an external browser are not recipient requirements.
Use GNOME Terminal outside a confined editor for the separately reviewed policy step.

Internet is needed to obtain the authenticated release and any missing Ubuntu
packages. Unlike Flatpak there is no runtime remote to add. After prerequisites and
installation, notes, editing, images and backups work offline. The application has
ordinary-user filesystem/network access; local-backend authentication, path/image
checks, private data and Chromium renderer sandboxing remain mandatory.

Capacity checks include expanded payload, private environment, previous release and
a complete stopped-profile checkpoint. Do not delete backups to force an install.

## Authenticate before executing downloaded code

Obtain the maintainer's full primary signing fingerprint through an independently
trusted channel. A key bundled beside a download is not, by itself, trusted.
The publication set must include package ZIP, manifest and detached signature,
installer ZIP, `SHA256SUMS` and its detached signature, public key, source ZIP,
dependency notices and the matching covered-source delivery materials.

In a fresh verification GnuPG home, inspect/import the public key, compare its full
primary fingerprint, verify `SHA256SUMS.asc` over `SHA256SUMS`, then run
`sha256sum --check SHA256SUMS` in that download directory. Extract the now-authenticated
installer kit. Do not execute its shell/Python code before this verification.
The exact signing fingerprint/asset URLs are deliberately absent until owner approval;
there is no working public download or release signature to claim yet.

## Install a signed release

The following is a parameterized release-kit example, not today's candidate command:

```bash
app_root="${XDG_DATA_HOME:-$HOME/.local/share}/cyrnava-application"
sh install.sh install --archive CyrNava-0.1.0-ubuntu-x86_64.zip \
  --manifest manifest.json --signature manifest.json.asc \
  --key maintainer-public.asc --fingerprint FULL_APPROVED_PRIMARY_FINGERPRINT \
  --root "$app_root"
```

Installation is per-user and never calls sudo. It verifies signature/hash/platform,
extracts strictly, installs the offline locked dependency closure in its final version
directory, checks providers/ELF/backend, and creates the normal CyrNava desktop entry.
It refuses existing data on first install rather than silently adopting it.

Before first launch on a new installation root, `policy_setup.py prepare` generates
the exact application attachment for review. Its explicit `load --owner-host` step
requires the reviewed manifest and policy hashes and separate owner approval. Only
that profile is added; global namespace restrictions and other profiles stay intact.
No broad Python allowance, automatic root operation or sandbox-disable flag is used.
The exact root/manifest/policy command must be issued for the actual signed package;
the old disposable N2/N3 commands do not apply to a normal installation.

Then open **CyrNava** in GNOME Applications. The release window/menu name is CyrNava;
development candidates intentionally use a distinct identity/profile. Never point
the development launcher at normal data. Close normally after Saved/uploads finish.

## Manual updates and reinstall

Download and independently authenticate the new full release set first. Save and
close all CyrNava GUI/backend processes, then run the authenticated new kit:

```bash
sh update.sh --archive NEW_RELEASE.zip --manifest manifest.json \
  --signature manifest.json.asc --key maintainer-public.asc \
  --fingerprint SAME_TRUSTED_PRIMARY_FINGERPRINT --root "$app_root"
```

The initial supported boundary is schema 5 and identical application/storage/browser
consumers and dependency family. Changed schema/Qt/application consumers require an
explicitly reviewed compatibility extension; do not bypass a refusal. Updates retain
old binaries, whole-profile checkpoints, selected workspace, origin and Qt storage.
Same-artifact repair requires the explicit `--reinstall` update option. After a
data-preserving uninstall, use `sh install.sh reinstall --root "$app_root"
--reuse-preserved-data` deliberately; it refuses changed preserved data/code.

An interrupted transaction blocks launch. Preserve its output and use the verified
engine's `recover --root "$app_root"` after review. Recovery refuses changed targets
or data. Binary rollback is explicit and only permitted with identical data/Qt
consumers; it is not database rollback and cannot repair incompatible browser data.
Use the application's verified portable backup/recovery instead of guessing at DB files.

## Backup and removal

Use **Backup and recovery** to export a portable backup, verify it and retain a copy
outside the installation. Import creates a new workspace and retains the old one.
Notes/folders/images move; browser appearance preferences and drafts are excluded.
An imported workspace starts with its own appearance state; a normal reinstall
must preserve the preference then selected there. See [backup guide](../BACKUP_RESTORE.md).

`sh uninstall.sh --root "$app_root"` removes only managed activation/menu files.
Data, backups, checkpoints, all version payloads and the exact host policy remain.
This is intentional recovery preservation, not disk reclamation. Any later removal
of data or host policy is a separate exact-path decision. No purge is supplied.

## Maintainer trust and maintenance

Use one owner-controlled release key, protect its private material with a strong
passphrase/offline backup, keep an offline revocation certificate, and test restoration.
Publish the primary fingerprint independently. Key replacement requires explicit
authenticated transition/revocation communication; an update must not substitute
a new key automatically. No key or signing operation is created by N4 tooling.
Ship tested full-package security updates for bundled Qt/Chromium/Python/frontend
dependencies. Ubuntu updates host libraries/interpreter, not private bundled wheels.
No automatic updater, public server or cloud account is required.
