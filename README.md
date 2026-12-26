# CyrNava

**v0.1.2 · local knowledge workspace · native Ubuntu desktop**

CyrNava organizes cybersecurity learning and documentation into nested folders and rich-text notes. SQLite stores your documents and templates. Your screenshots live alongside the database. Editing, search, saving and recovery work offline without an account. Optional Google Drive publication sends only the saved content you select and confirm.

[Fresh installation](#fresh-installation) · [Update](#update-an-existing-installation) · [Backups and rollback](#backups-and-rollback) · [Google Drive](#optional-google-drive-setup) · [Release notes](docs/native-release-notes-v0.1.2.md)

## Fresh installation

Use **Ubuntu 26.04 LTS x86_64 with GNOME Wayland** as your normal user. Read the [native prerequisites and AppArmor guide](docs/native-installation.md) first. Internet access, curl, system CPython 3.14 with venv, build tools and the listed system libraries are required. The scripts use Node 24 and npm 11 for the build and can fetch a verified private copy. The installer builds locally and retrieves pinned providers directly from upstream.

The canonical repository is [xCerillion/CyrNava](https://github.com/xCerillion/CyrNava). The [immutable v0.1.1 release](https://github.com/xCerillion/CyrNava/releases/tag/v0.1.1) predates the account rename. Its two published scripts still request the former location. Do not reuse those scripts. Existing installations can continue working offline.

Use one procedure below after [v0.1.2 is published](https://github.com/xCerillion/CyrNava/releases/tag/v0.1.2). Start in a fresh terminal as your normal user. Never run the scripts with sudo. Keep the versioned script hash from a trusted copy of these instructions.

Each script verifies the current GitHub owner and repository IDs and the latest stable immutable release. It checks the source asset URL, size, SHA-256 and source inventory. Only the exact archived v0.1.1 ZIP can carry its historical repository identity. GitHub and the reviewed publisher remain the trust anchors.

```bash
set -eu
umask 077
work=$(mktemp -d)
cd "$work"
curl -fL --proto '=https' --proto-redir '=https' --max-time 120 -o install.sh https://github.com/xCerillion/CyrNava/releases/download/v0.1.2/install.sh
printf '%s  %s\n' d98627967d41aac9dd9df7a823466aed524f2756c4d8882200bb6cae0274471c install.sh | sha256sum --check -
bash ./install.sh
```

1. Let setup finish. Save the printed **Verified source and recovery tools** directory privately. A clean installation includes all features in one pass. An existing program, workspace or desktop entry is preserved and blocks installation.
2. Review the generated application-specific AppArmor profile. An administrator must separately approve the exact command printed by setup on a new machine. Existing or partially loaded policies require review. Never disable the sandbox. The installer does not change global policy.
3. After enforcement is confirmed, run the printed `cyrnava-native --check` command. On **PASS**, press **Super**, search **CyrNava** and open it. The first native start creates the private workspace. Create a note, wait for **Saved**, then close and reopen to check it. No Google connection is required.

## Update an existing installation

For an existing supported source-online desktop release, finish all edits and uploads, wait for **Saved**, then close every CyrNava window. Preserve a separate verified stopped-profile backup before upgrading. Keep the previous release and your system keyring. For v0.1.0 or v0.1.1, download the corrected v0.1.2 updater directly in a fresh terminal. Do not reuse a saved v0.1.1 script or edit any installed files.

```bash
set -eu
umask 077
work=$(mktemp -d)
cd "$work"
curl -fL --proto '=https' --proto-redir '=https' --max-time 120 -o update.sh https://github.com/xCerillion/CyrNava/releases/download/v0.1.2/update.sh
printf '%s  %s\n' af883dd51dd80e75450df36e6bf89e7eb3dbae59d73d518421d5c64e9fe3d524 update.sh | sha256sum --check -
bash ./update.sh
```

The updater reports the installed and published versions. An identical verified release exits without rebuilding or touching the installed program or workspace. A supported upgrade verifies the installed program and dependencies, confirms the application is stopped, creates a private backup and checkpoint, and switches the existing launcher to the new release only after validation. No workspace import or schema change is needed. Stop on an incompatible install, busy lock or unresolved journal.

After success, run the printed check. Open **Super → CyrNava** and verify the sidebar version, active workspace, notes, folders, screenshots and preferences before editing. Use the same Ubuntu account and XDG paths.

## Backups and rollback

The native profile at `$XDG_DATA_HOME/cyrnava/native` holds all workspace generations, SQLite databases, assets, preferences, draft storage and Drive pairing data. Keep the entire tree together with `$XDG_STATE_HOME/io.github._74Cerillion.CyrNava/drive` if present. Defaults are `$HOME/.local/share` and `$HOME/.local/state` respectively. Before activation the updater verifies a separate copy in the application's XDG state `backups` directory plus a checkpoint inside the installation. Keep backups private, preferably with an offline copy on another trusted volume. They are unencrypted. Keep Secret Service intact. [Portable backups](BACKUP_RESTORE.md) omit some desktop state.

- **Interrupted download** — if activation never started, check connectivity and free space and rerun the same script.
- **Interrupted transaction** — leave the application closed. Keep all journals, releases and backups. From the verified source directory printed by the script, run the recovery command below only when `transaction.json` exists and the interruption has been reviewed.
- **Completed upgrade** — to select the prior compatible program, first close CyrNava and make another verified backup of current data. Use the rollback command once. It preserves the current workspace and does not rewind the database or Drive content.

```bash
program="${XDG_DATA_HOME:-$HOME/.local/share}/cyrnava-application"
# Choose only the applicable command after review. Remove its leading comment marker.
# bash ./install_cyrnava.sh recover --root "$program"
# bash ./install_cyrnava.sh rollback --root "$program"
```

Stop if a guard refuses recovery. Never remove a retained release, lock or journal to force an update. See [native maintenance](docs/native-installation.md#manual-source-updates-recovery-and-uninstall).

## Optional Google Drive setup

CyrNava exports a private Markdown reading copy with associated screenshots, portable relative references and private Drive links. Your saved local workspace remains authoritative. Drive exports cannot replace complete local backups. The application has no embedded Google registration or account. If your maintainer supplied a trusted Desktop client registration and enabled your account, start at step 6.

1. **Create a project.** Sign in to [Google Cloud Console](https://console.cloud.google.com/). Choose **Menu → IAM & Admin → Create a Project**, enter a descriptive name, select the organization or location if required, and click **Create**. Select that project in the top bar. [Google project guide](https://developers.google.com/workspace/guides/create-project)
2. **Enable Drive.** Go to **APIs & Services → Library**, search for **Google Drive API**, open it and click **Enable**. Confirm the selected project. [Enable APIs](https://developers.google.com/workspace/guides/enable-apis)
3. **Configure consent.** Open **Google Auth Platform → Branding → Get started** if prompted. Supply an app name and support email. Click **Next**. Choose **External** for personal Google accounts or **Internal** only for an eligible organization. Enter the contact email, review Google's policy and complete **Continue → Create**. For External apps in Testing, open **Audience → Test users → Add users**, enter each eligible Google account email, including your own, and **Save**. Organization restrictions still apply. [Branding and audience](https://developers.google.com/workspace/guides/configure-oauth-consent)
4. **Limit access.** Open **Google Auth Platform → Data Access → Add or remove scopes**. Search for `https://www.googleapis.com/auth/drive.file`, select only that Drive scope, then **Update → Save**. Avoid full Drive access. [Google's scope guidance](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)
5. **Create the client.** Open **Clients → Create client → Application type → Desktop app**. Name it, click **Create**, then **Download JSON** in the creation dialog. Store that file privately. A web client, service account or saved token file will be rejected. [Desktop credentials](https://developers.google.com/workspace/guides/create-credentials#desktop-app) · [Download JSON](https://support.google.com/cloud/answer/15544987?hl=en)
6. **Import in CyrNava.** Ensure GNOME Keyring / Secret Service is unlocked and `secret-tool` from `libsecret-tools` is available. Choose **Google Drive… → Advanced Configuration → Import desktop client JSON…**. Select the downloaded file and click **Open**. Keep it out of Git, shared folders and support reports.
7. **Connect.** Click **Connect Google Drive**, choose the eligible account in the system browser and review consent. Return to CyrNava and check the verified identity. Enter your Google password only on Google's site. CyrNava handles tokens automatically. Access tokens stay in memory and refresh authorization is stored through Secret Service. Connecting does not export anything.
8. **Publish.** Wait for **Saved**. Choose **Individual note** and a note, **Folder** and a folder including descendants, or **Entire workspace**. Click **Preview**, review counts, account and destination, then **Export now… → Yes**. Click **Open in Drive** to view **My Drive → CyrNava Exports**.
9. **Update.** Edit locally, wait for **Saved**, preview the same scope, check the updates and confirm. Markdown keeps its Drive ID. Unchanged content is skipped. Use one publisher. A simultaneous remote edit after verification can be overwritten. Detected conflicts are preserved and require review. Remote renames and moves are deferred. Local deletions and removed screenshots leave previously published copies in Drive.
10. **Manage access.** Choose **Switch account…** to authorize another account or **Disconnect** to revoke access. To change registrations, disconnect first. If authorization expires, unlock the keyring and click **Check connection**. Reconnect if required. External apps in Testing using Drive may need fresh authorization [after seven days](https://developers.google.com/identity/protocols/oauth2#expiration). If consent is blocked, verify the selected project, audience, eligible email and organization policy. After interruption, preview the affected scope again. Preserve the existing export state.

## Rebranding and existing installations

The application is now **CyrNava**, formerly ENGAGE. The repository is [xCerillion/CyrNava](https://github.com/xCerillion/CyrNava); recommended local folder: `CyrNava`. See [the local migration guide](docs/migrate-to-cyrnava.md) before moving an existing checkout. `migrate_to_cyrnava.sh` supports dry run, verified backups, HTTPS/SSH remote preservation and safe re-execution. It refuses uncommitted changes and never pushes.

Existing `engage/engage.sqlite3`, image files, browser keys (`engage.*`), program/state directories and `org.engage.*.desktop` filenames deliberately remain stable compatibility identifiers. This preserves notes, templates, drafts, appearance and existing icons without copying or deleting a live profile. Desktop/menu **display names** become CyrNava when reinstalled. New environment variables use `CYRNAVA_API_PORT`, `CYRNAVA_E2E_RELEASE` and `CYRNAVA_SUPERVISOR_SECRET`; their `ENGAGE_*` counterparts remain compatibility aliases. No schema or document migration is required for rebranding.

## Features

- Optional manual Google Drive publication of saved Markdown and linked screenshots.
- Two-pane workspace with nested folders, notes, rename, move and confirmed deletion.
- Keyboard tree navigation and a dedicated BlockNote editor supporting headings, paragraphs, lists, checkboxes, quotes, inline formatting and plain code blocks.
- Persistent clipboard screenshots and PNG/JPEG/WebP uploads.
- Debounced autosave, visible status, stale-revision protection and deliberate conflict recovery.
- Local SQLite/filesystem persistence and verified offline backup/restore.
- Collapsible navigation with a browser-local preference, preserving the open editor and pending edits.
- Five built-in pentesting note templates plus reusable custom templates with independent screenshot copies.
- Light, Dark, System and CyrNava appearance across the workspace, editor, menus and dialogs.
- Global search across saved titles, headings, code and rich text, with safe result navigation.

## Appearance

Use **Appearance** in the toolbar above the note to choose **Light**, **Dark**, **System**, or **CyrNava**. CyrNava uses the supplied original emblem, near-black writing surfaces, metallic lettering and blue/violet controls. The control stays available with navigation collapsed. System remains the default and follows live OS color-scheme changes; an explicit choice overrides the OS. Switching does not reload the note, alter document formatting, or trigger autosave.

The standard preference is browser-local under `engage.appearance.v1` (`light`, `dark`, or Mantine's `auto` for System). The additional `cyrnava.theme.v1` key records the branded skin without replacing the previous standard preference. It survives reload/restart at the same browser profile and origin, including port. Invalid/missing values fall back to System. If localStorage is blocked, changing appearance still works for the current page, but persistence is unavailable. It is a browser preference, so it is not part of a SQLite backup. User-applied document colors remain intentional formatting; appearance does not rewrite them.

The release includes a small local startup script to reduce initial light flashes. No backend, data migration, external service or additional package is required. Update an installed desktop copy using the reviewed update script; editing this checkout does not update the installed application automatically.

## Navigation and templates

Use **Hide navigation** above the editor to give the note more space; **Show navigation** stays available in the same place. The button supports keyboard activation and remembers the preference for this browser origin. Collapsing does not reload the note or trigger a save. Autosave continues normally. If browser storage is unavailable, the control still works for the current page.

**New note** still defaults to **Blank note**. Choose a template under **Starting content** for General Penetration Testing, Enumeration, Exploitation, Privilege Escalation, or HTB / TryHackMe Lab notes. The selected folder is used exactly as for a blank note. Templates contain headings, empty paragraphs and, where appropriate, empty code blocks; CyrNava never executes their contents.

To reuse your own structure, open the source note, choose **Save as template**, enter a name and save. Pending uploads and edits must save successfully first. The template captures that confirmed revision, including its formatting and independent image snapshots. Creating another note gives it new block IDs and new owned image files. Later edits or deletion of the source note, template, or another generated note do not change the others.

**Manage templates** lists all templates and allows custom rename/delete with deletion confirmation. Built-ins cannot be renamed or deleted. To change a custom template's content, create a new template from an edited note, then optionally delete the old one. Names need not be unique. A custom template supports up to **50 MiB total copied images**; existing per-image and document limits still apply. Failures stay visible and do not create partial notes/templates.

Custom templates are private application data in the existing external SQLite database, included in offline backup/restore. Templates were introduced in schema 4; current startup adds the schema-5 search index without rewriting existing notes or assets. Before upgrading an everyday profile, stop CyrNava and take a backup using [BACKUP_RESTORE.md](BACKUP_RESTORE.md). Older application code cannot open schema 5: keep a pre-upgrade backup if rollback may be needed.

## Full-text search

Use **Search all notes...** near the top of the navigation pane. Results update after a 300 ms pause and show ranked titles, folder paths and text previews. Use ↑/↓ and Enter to open a result, or click it; Escape or **Clear search** resets the query. Search covers saved titles, headings, code and rich-text content across every folder. Results retain the backend relevance order and highlight matching text safely.

Opening another result waits for pending uploads and saves. A failed save or unresolved draft recovery keeps the current note open. Selecting the already-open result preserves its live editor. Search failures have their own **Retry search** control. Successful saves and library changes refresh the active query; unconfirmed typing is not searchable yet. Queries are held only in page memory and clear on reload.

The local `GET /api/search` API uses SQLite FTS5. See the [user/API, upgrade and offline rebuild guide](docs/search.md).

Stop every backend and retain a verified pre-upgrade backup before first startup: this code upgrades the external database to **schema 5**. Previous application code refuses that schema. No new packages or remote services are required; Python’s SQLite runtime must include FTS5.

## Screenshots

These are real browser captures of an isolated synthetic workspace; no personal notes or operational evidence were used.

![Main workspace](docs/screenshots/workspace.png)

| Hierarchical library | Formatted documentation |
| --- | --- |
| ![Nested folders](docs/screenshots/hierarchy.png) | ![Headings, lists and code](docs/screenshots/rich-text.png) |

![Persisted synthetic images](docs/screenshots/images.png)

## Architecture

React and TypeScript implement selection, dialogs and save state. A dedicated adapter isolates BlockNote APIs. Vite builds the frontend; FastAPI validates local HTTP requests. SQLite owns durable documents, relationships and revisions; an application-owned asset directory stores validated raster images. The supported release launcher serves the built frontend and API from one loopback origin.

Read [architecture and execution flows](docs/architecture.md) and [dependency/license review](docs/dependencies-and-licenses.md).

## Historical browser/developer prerequisites

The Ubuntu 24.04 / Python 3.12 browser workflow below is retained for development
and historical support. It is not the current native desktop installation path.
Use [native installation and manual updates](docs/native-installation.md) for
Ubuntu 26.04 / Python 3.14 and GNOME menu launch.

Target setup: Ubuntu 24.04, Python **3.12**, Node **24.19.0** (`.nvmrc`), npm **11.6.2**, Git. Verification used Linux with Python 3.12.14 and Node 24.19.0; it did not use a fresh Ubuntu VM. Other OSes are unverified; profile locking uses Linux `fcntl`.

```bash
sudo apt update
sudo apt install -y git curl ca-certificates python3.12 python3.12-venv
```

Install Node separately. If using **nvm** (a shell-based Node version manager, not an apt package), follow its [official installation instructions](https://github.com/nvm-sh/nvm#installing-and-updating), then reopen your terminal. An existing matching Node/npm installation also works.

## Historical browser/developer installation

From a fresh terminal:

```bash
git clone https://github.com/xCerillion/CyrNava.git CyrNava
cd CyrNava
nvm install
nvm use
npm install --global npm@11.6.2
python3.12 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
cd frontend
npm ci
npm run build
cd ..
```

Skip the three nvm/npm setup commands if those versions are already installed. Dependencies are isolated in `backend/.venv` and `frontend/node_modules`. Installation/browser setup downloads packages; normal operation needs no internet. Python dependencies are fully pinned in `requirements.txt`; npm uses `package-lock.json`.

## Historical browser desktop launcher (Ubuntu)

For everyday use, prepare a launcher once from the source checkout. This builds the frontend and installs a private Python environment. Node/npm are needed only for this installation and later source rebuilds; the desktop launch does not use npm, nvm or Vite.

```bash
sudo apt update
sudo apt install -y git curl ca-certificates python3.12 python3.12-venv xdg-utils xdg-user-dirs zenity firefox
```

Install Node **24.19.0** and npm **11.6.2** for the one-time build. If using nvm, follow its official install instructions, reopen the terminal, then:

```bash
nvm install
nvm use
npm install --global npm@11.6.2
python3.12 desktop/install.py
```

Run from the repository root of a source checkout that contains `desktop/install.py`; a clone of a branch or tag from before P2-M01 cannot install the launcher. The installer creates `$XDG_DATA_HOME/engage-application/` (normally `~/.local/share/engage-application/`) for program files, a per-user Python environment, and menu entries; logs are in `$XDG_STATE_HOME/engage-launcher/` (normally `~/.local/state/engage-launcher/`). Your existing database and screenshots stay in `$XDG_DATA_HOME/engage/` (normally `~/.local/share/engage/`). It does not copy, move, initialize or delete that profile. If you normally use a custom `XDG_DATA_HOME`, set the same value for installation; the launcher records it so graphical startup uses that profile.

CyrNava appears in the application menu and, if an existing XDG Desktop folder is detected, as a desktop icon. GNOME may show **Allow Launching** when you first click the desktop icon; review and approve the entry in the file manager if prompted. This is a desktop trust decision. No OS security setting is disabled. The supplied original CyrNava emblem is now the default icon; the known old placeholder is replaced on reinstall, while custom icons remain preserved. Use `--icon /absolute/path/approved.png` to override a configured custom icon explicitly (SVG is also supported). In Ubuntu's application menu, find CyrNava and choose **Add to Favorites / Pin to Dash** to pin its branded launcher. The opened window is still Firefox and retains Firefox's window identity.

The initial install downloads pinned dependencies and builds static files. Keep network available until it reports success. If startup fails, CyrNava shows an error; choose **Open diagnostic logs** in the app menu or inspect the two log files above. Normal desktop launches open Firefox and automatically stop the owned backend after the last CyrNava tab's lease ends and a 5-second grace elapses. Heartbeats run every 5 seconds and expire after 20 seconds; startup registration has 60 seconds. The **Stop CyrNava** action remains a fallback. Wait for **Saved** and image uploads before closing. Stop a running development server first if it already owns the configured port. A different local port can be selected during install with `--port 18000`.

To update, wait for Saved, choose Stop CyrNava and run `python3.12 desktop/install.py` again from the updated checkout. It builds a new version under the application directory, checks it with a temporary profile, then updates the menu entry. Old application releases remain for rollback; they contain no user data. Re-running the installer does not duplicate launchers or reset the profile. There is no automatic update. To remove the launcher, delete its `org.engage.Workspace.desktop` and `org.engage.Stop.desktop` entries from the application directory and Desktop folder, then remove `engage-application/` and `engage-launcher/` under the same XDG locations. **Do not remove `engage/`** unless you separately intend to delete your notes and images. Back up first.

See [desktop launcher details and troubleshooting](docs/desktop-launcher.md).

### Developer/server mode

Developers can continue to run the two-server Vite workflow below. It is not needed for normal graphical launch.

### Local release mode (one server)

After building, from the repository root:

```bash
cd backend
.venv/bin/python -m app
```

Open **http://127.0.0.1:8000**. FastAPI serves the bundled frontend and API; Vite is not running. Stop with Ctrl+C. For another port use `.venv/bin/python -m app --port 8010`. This launcher always binds `127.0.0.1`. It is for local use, not public internet hosting. Rebuild after frontend source changes.

### Development (two terminals)

```bash
# Terminal 1, from the repository root
cd backend
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --no-access-log
```

```bash
# Terminal 2, from the repository root
cd frontend
npm run dev
```

Open **http://127.0.0.1:5173**. Vite forwards `/api` to FastAPI. Start each service once. If a port is occupied, inspect `ss -ltnp 'sport = :8000'` (or `:5173`); an existing CyrNava server may already be running. Stop the identified server in its terminal before restarting. Do not kill an unidentified process. Alternate dev ports: set `CYRNAVA_API_PORT=8010 npm run dev -- --port 5185` and start Uvicorn with `--port 8010`.

## Usage

1. Select **Workspace root**, then **New folder**. Select a folder before creating a child folder or note. Selecting a note makes new items its siblings.
2. Select **New note**, enter a title and edit. Click notes in the tree to reopen them. Folder arrows expand/collapse; labels select.
3. Type `/` for formatting, or shortcuts such as `# ` for H1 and `## ` for H2. Code blocks display text and never execute it.
4. Paste a screenshot with **Ctrl+V**, or type **/image**, choose Image, then **Upload image**. Static PNG, JPEG and WebP only: 10 MiB, 8192 pixels per side, 20 million pixels total. File drag-and-drop and external image URLs are disabled.
5. Use **Rename**, **Move**, or **Delete** on the selected tree item. Moving supports Workspace root. Folder deletion shows descendant counts and requires confirmation; cancellation removes nothing.
6. Wait for uploads to finish and **Saved** before closing. **Unsaved Changes**, **Saving…**, and **Save Error** describe pending/failed work. Retry a failed save; a conflict requires review and retaining the downloaded recovery JSON before explicitly reopening saved content. Save errors block note switching and management transitions.

With tree focus: Up/Down traverse visible items; Right expands/enters; Left collapses/returns to parent; Home/End select focus endpoints; Enter opens/toggles; F2 renames; Delete asks for confirmation. Escape cancels an idle dialog. Editor keys stay inside the editor. The skip link goes directly to the main editor area. **Refresh library** retrieves changes from other tabs; there is no continuous synchronization.

## Local data storage

For the native application use the [complete native profile](#backups-and-rollback). The following paths apply to the browser/developer workflow.

- Absolute `$XDG_DATA_HOME`: `$XDG_DATA_HOME/engage/engage.sqlite3` and `$XDG_DATA_HOME/engage/assets/`.
- Otherwise: `~/.local/share/engage/engage.sqlite3` and adjacent `assets/`.

Relative XDG values are ignored. Runtime data inside this checkout is rejected. New directories/files use 0700/0600 permissions. Library folders are SQLite records, not disk directories. The browser remembers a preferred note ID and per-tab recovery copies of unconfirmed edits. SQLite remains authoritative. Changing port/origin or clearing browser storage does not delete saved notes, but can make recovery drafts unavailable. Notes, assets and browser drafts are **unencrypted**. Localhost does not protect against other software running as your user.

## Backup and restore

Read [BACKUP_RESTORE.md](BACKUP_RESTORE.md) before handling real data. Wait for Saved and uploads, stop **all** backends, choose private absolute paths outside Git with existing parents, then from `backend/`:

```bash
.venv/bin/python -m app.backup backup --destination /private/backups/new-workspace.engage-backup
.venv/bin/python -m app.backup restore --source /private/backups/new-workspace.engage-backup --data-dir /private/restored/engage
XDG_DATA_HOME=/private/restored .venv/bin/python -m app
```

These example paths must be replaced with your private locations. Existing destinations are refused. Restore into a new profile and verify its notes/images. Backups and recovery downloads contain private unencrypted data; never commit them.

## Testing

From `backend/`:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
.venv/bin/python -m pip check
```

From `frontend/`:

```bash
npm run lint
npm test
npm run build
npx playwright install chromium
npm run test:e2e
npm run test:release
```

On minimal Ubuntu, `npx playwright install --with-deps chromium` also installs browser system libraries. Browser installation is development tooling, not an application runtime dependency. Tests create temporary profiles, launch their own loopback servers and clean up. They never target your personal profile. Build before browser tests. Synthetic scale checks use `.venv/bin/python -m benchmarks.search` from `backend/`; run `--help` for its bounded workload options.

## Known limitations

Unsaved title/document edits have browser-local recovery snapshots when storage is available; failures are reported. Reopening offers recovery with the original base revision, preserving conflict checks. Browser storage deletion/private browsing/storage failure can still lose drafts, and in-flight image files must be reselected if closed before upload completes. There is no automatic merge, at-rest encryption, live backup or multi-user editing. Removed image blocks retain owned files until note deletion. Image normalization removes metadata and recompresses JPEG: CyrNava is not forensic-original evidence storage. Cross-note image blocks must be re-uploaded. Screen readers and full WCAG conformance are unverified. Existing large-bundle and Starlette/HTTPX deprecation warnings remain.

## License

CyrNava's original code is [MIT licensed](LICENSE), Copyright (c) 2026 74Cerillion.
Third-party code retains its own terms, including BlockNote MPL-2.0 and the Inter
font OFL. See [frontend notices](frontend/public/third-party-notices.txt) and the
current [source-first dependency assessment](docs/native-source-obligations.md).
Downloading dependencies directly from upstream does not relicense them as MIT.
No BlockNote XL package is used.

## Development

See [testing](#testing), [architecture](docs/architecture.md) and the [changelog](CHANGELOG.md). The current native source-first release is described in the [release notes](docs/native-release-notes-v0.1.2.md).
