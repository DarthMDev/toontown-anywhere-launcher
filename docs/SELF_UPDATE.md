# Launcher self-update

The launcher checks `https://github.com/DarthMDev/toontown-anywhere-launcher/releases/latest/download/latest.json` each time it starts.
If that file names a newer version it downloads the signed installer, installs it and restarts. (The game client already updates itself
on Play; this is for the launcher program.)

## One-time setup (needs the repo owner)

The public key is configured in `src-tauri/tauri.conf.json` as `plugins.updater.pubkey` (key ID `C32B3691A1755D77`).
Use the matching private key from the same generated pair to complete setup:

1. Repository settings > Secrets and variables > Actions: add `TAURI_SIGNING_PRIVATE_KEY` with the whole contents of the private `.key` file.
2. Add `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` if you set a password when generating it.
3. Keep a backup of the private key and its password, outside Git. Use this same pair for subsequent launcher releases.

Tag builds now require the matching signing secret. Manual workflow runs still build without it.

## Releasing

Push a tag `launcher-vX.Y.Z`. The workflow sets the version from the tag, builds and signs Windows, Linux and macOS, and stages the installers
and `.sig` files as workflow artifacts. Once every build succeeds, the `updater-manifest` job uploads them to a **draft** release,
writes `latest.json` into it and only then publishes the release. Runs for the same tag are serialized. Same-tag rebuilds remain supported:
an existing release is drafted during asset replacement, but a failed matrix build leaves it published and available.
A failed or half-finished run therefore never becomes the "latest" release. If the updater is on (a real public key) but nothing was
signed, the release is published as a prerelease (never "latest") and the job fails, so installed launchers keep using the last complete release.
If only some of the three supported platforms have signed updater files, manifest generation fails before uploading or publishing it;
the release stays a draft and the workflow can be retried after fixing the missing files.
Manifest generation considers only bundle/signature pairs staged by the current build, so an old signature left on a retried release
cannot make a missing current signature appear complete.
Only plain `launcher-vX.Y.Z` tags are accepted (no `-rc1` style suffixes). Publishing runs one at a time across all tags, only makes a release "latest" when it is at least as new as the current latest, and stops (re-run the job) if GitHub cannot be asked what the current latest is.
Before the first published updater manifest, a placeholder-key build can still publish without one; it uses the same version guard so an older tag cannot replace a newer latest release.
After any updater manifest has been published, placeholder-key publication is blocked before changing release assets or draft status.
Publication records enrollment in a hidden release-notes marker that survives redrafting. Older public offers are marked before a retry
changes their draft status. Unsigned bootstrap removes any manifest left by a draft that was never published.
Restore the signing configuration instead of rolling it back to the placeholder: installed launchers still need their update channel.

Launchers already installed that have the updater will then update on their next start. Launchers released before the updater existed
(0.1.0) have to be reinstalled by hand once.

## Not covered yet

* macOS Intel (`darwin-x86_64`): only the Apple Silicon runner is built.
* Code signing / notarising of the installers (separate from the updater's own signature).
