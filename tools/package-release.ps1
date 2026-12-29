# Build and sign locally. Publishing remains a separate, explicit action.
param(
    [string]$KeyFile = "$HOME/.oryon-signing/release.key",
    [string]$OpenSSL = "$env:ProgramFiles/Git/usr/bin/openssl.exe"
)
$ErrorActionPreference = "Stop"
Push-Location (Join-Path $PSScriptRoot "..")
try {
    if (-not (Test-Path -LiteralPath $KeyFile -PathType Leaf)) { throw "Missing private release key." }
    $version = python -c "from oryon import VERSION; print(VERSION)"
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') { throw "Invalid version" }
    $out = New-Item -ItemType Directory -Path "build/releases/v$version" -Force
    $package = Join-Path $out.FullName "oryon.pyz"
    if (!$env:ORYON_ENGINE) {
        $env:ORYON_ENGINE = (Resolve-Path -LiteralPath "build/rust8/x86_64-unknown-linux-musl/release/oryon-engine").Path
    }
    python tools/bundle.py release $package
    if ($LASTEXITCODE -ne 0) { throw "Packaging failed" }
    & $OpenSSL pkeyutl -sign -rawin -inkey $KeyFile -in $package -out "$package.sig"
    if ($LASTEXITCODE -ne 0) { throw "Signing failed" }
    & $OpenSSL pkeyutl -verify -rawin -pubin -inkey linux/release.pub -in $package -sigfile "$package.sig"
    if ($LASTEXITCODE -ne 0) { throw "The release signature did not match linux/release.pub" }
    Get-FileHash -LiteralPath $package, "$package.sig"
} finally {
    Pop-Location
}
