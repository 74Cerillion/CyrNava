# CyrNava v0.1.2

This maintenance release moves installation, updates and release verification to [xCerillion/CyrNava](https://github.com/xCerillion/CyrNava) following the maintainer's account rename.

**Download a new script even if you already have v0.1.1.** The original v0.1.1 scripts still contact the former account. Never run a retained copy for a new download.

- For [a fresh installation](https://github.com/xCerillion/CyrNava/blob/v0.1.2/README.md#fresh-installation), use the attached `install.sh` as a regular user on Ubuntu 26.04 LTS x86_64 with GNOME Wayland. Review the required application-specific AppArmor configuration.
- For [an existing native installation](https://github.com/xCerillion/CyrNava/blob/v0.1.2/README.md#update-an-existing-installation), save your work, close CyrNava and verify a separate stopped-profile backup. Download the attached `update.sh` into a new private directory and check its SHA-256 before running it. You do not need to replace files inside the installation. Direct updates from the reviewed source-online v0.1.0 and v0.1.1 builds are supported.
- Both scripts select the latest stable immutable release at execution time and verify GitHub's repository and account IDs, asset location, size, SHA-256 and source inventory. Compare the script with the hash in the versioned instructions. The checks rely on GitHub and the publisher.

The desktop identifier, profile paths, data schema, dependencies and optional Google Drive integration are unchanged. Keep your previous release, verified recovery tools and backups. See [recovery instructions](https://github.com/xCerillion/CyrNava/blob/v0.1.2/docs/native-installation.md#manual-source-updates-recovery-and-uninstall).
