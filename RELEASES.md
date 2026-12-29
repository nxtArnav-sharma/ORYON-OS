# Manager releases

The native manager can install a newer stable GitHub Release in the current Linux account. A branch push alone does not trigger distribution. The public key in linux/release.pub ships in /opt/oryon. Keep the corresponding private key outside the repository and back it up offline. Replacing that key requires updating the trusted public key on existing installations through a separate trusted channel.

## Prepare a release on Windows

1. Set VERSION in oryon/__init__.py to a new three-part version. Test the exact commit on Linux and push it. Start from a clean checkout with no local changes or untracked assets.
2. Build the Linux engine from that commit, or download the matching oryon-engine-linux-amd64 artifact from the Native engine workflow. For a local build with rustup and rust-lld on Windows, use the commands below. Inspect the engine version on Debian and verify that the signed candidate matches the tested binary.
3. Run the local packaging script using PowerShell, Python and Git for Windows with OpenSSL. The default signing key lives at $HOME/.oryon-signing/release.key. Supply -KeyFile and -OpenSSL to change the paths.
4. Check the script verified the signature and inspect the archive. Test installation and rollback in a disposable machine running an older version. Do not reuse a version number.
5. Create a draft on the official repository with both files and publish only after reviewing the release notes, tag and artifacts.

~~~powershell
rustup target add x86_64-unknown-linux-musl
$env:CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER="rust-lld"
$env:RUSTFLAGS="-C link-self-contained=yes --remap-path-prefix=$HOME=/build/user"
cargo build --manifest-path native/Cargo.toml --target-dir build/rust8 --locked --release --target x86_64-unknown-linux-musl
if ($LASTEXITCODE) { throw "Engine build failed" }
python tools/native_notices.py
git diff --exit-code -- native/LICENSES.txt
if ($LASTEXITCODE) { throw "Review updated third-party notices" }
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

Set ORYON_ENGINE to an absolute binary path to override the local build location. The signed desktop includes the engine, its digest, Cargo.lock and third-party notices. Tests and source-only previews can run without a compiled helper. See [the 0.8 guide](P8.md) for the independent login configuration and recovery steps.
