# Manager releases

The native manager can install a newer stable GitHub Release in the current Linux account. A branch push alone does not trigger distribution. The public key in linux/release.pub ships in /opt/oryon. Keep the corresponding private key outside the repository and back it up offline. Replacing that key requires updating the trusted public key on existing installations through a separate trusted channel.

## Prepare a release on Windows

1. Set VERSION in oryon/__init__.py to a new three-part version. Test the exact commit on Linux and push it. Start from a clean checkout with no local changes or untracked assets.
2. Run the local packaging script using PowerShell, Python and Git for Windows with OpenSSL. The default signing key lives at $HOME/.oryon-signing/release.key. Supply -KeyFile and -OpenSSL to change the paths.
3. Check the script verified the signature and inspect the archive. Test installation and rollback in a disposable machine running an older version. Do not reuse a version number.
4. Create a draft on the official repository with both files and publish only after reviewing the release notes, tag and artifacts.

~~~powershell
./tools/package-release.ps1
$version = python -c "from oryon import VERSION; print(VERSION)"
$dir = "build/releases/v$version"
gh release create "v$version" "$dir/oryon.pyz" "$dir/oryon.pyz.sig" --target (git rev-parse HEAD) --generate-notes --draft
~~~

## Recovery

The app checks the detached signature, embedded version, archive integrity and an offline startup test before switching the active version. Restarting the manager picks up the change. Running Minecraft services remain separate. In Update Center, Roll back selects the previous version and disables automatic updates. If the desktop cannot open, use a terminal to move the active pointer aside, then reopen the manager.

~~~sh
cd "$HOME/.local/share/oryon/updates" && mv -i active active.disabled
oryon gui
~~~

This process updates only the application. Debian packages, the launcher, the boot video and Java require separate maintenance. The live preview loses its updates when powered off.
