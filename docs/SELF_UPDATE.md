# Launcher self-update

The launcher checks `https://github.com/DarthMDev/toontown-anywhere-launcher/releases/latest/download/latest.json` each time it starts.
If that file names a newer version it downloads the signed installer, installs it and restarts. (The game client already updates itself
on Play; this is for the launcher program.)

## One-time setup (needs the repo owner)

1. Make a signing key pair (keep the private key secret; the password may be empty):
   `npx tauri signer generate -w launcher-update.key`
2. Repository settings > Secrets and variables > Actions: add `TAURI_SIGNING_PRIVATE_KEY` (the whole contents of `launcher-update.key`)
   and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` (if you set one).
3. Put the public key (contents of `launcher-update.key.pub`) in `src-tauri/tauri.conf.json` as `plugins.updater.pubkey`, replacing the
   `REPLACE_WITH_PUBLIC_KEY` text. Until this is done the launcher does not register the updater and behaves as before.

## Releasing

Push a tag `launcher-vX.Y.Z`. The workflow sets the version from the tag, builds and signs Windows, Linux and macOS, and stages the installers
and `.sig` files as workflow artifacts. Once every build succeeds, the `updater-manifest` job uploads them to a **draft** release,
writes `latest.json` into it and only then publishes the release. Runs for the same tag are serialized. Same-tag rebuilds remain supported:
an existing release is drafted during asset replacement, but a failed matrix build leaves it published and available.
A failed or half-finished run therefore never becomes the "latest" release. If the updater is on (a real public key) but nothing was
signed, the release is published as a prerelease (never "latest") and the job fails, so installed launchers keep using the last complete release.
If only some of the three supported platforms have signed updater files, manifest generation fails before uploading or publishing it;
the release stays a draft and the workflow can be retried after fixing the missing files.
Only plain `launcher-vX.Y.Z` tags are accepted (no `-rc1` style suffixes). Publishing runs one at a time across all tags, only makes a release "latest" when it is at least as new as the current latest, and stops (re-run the job) if GitHub cannot be asked what the current latest is.
Before a key is set the release is still published without an updater manifest; it uses the same version guard so an older tag cannot replace a newer latest release.

Launchers already installed that have the updater will then update on their next start. Launchers released before the updater existed
(0.1.0) have to be reinstalled by hand once.

## Not covered yet

* macOS Intel (`darwin-x86_64`): only the Apple Silicon runner is built.
* Code signing / notarising of the installers (separate from the updater's own signature).
