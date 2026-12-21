# macOS: "Toontown Anywhere is damaged and can't be opened"

## Why it happens

The macOS build was not code-signed at all (the CI log has no signing step: `Bundling Toontown Anywhere.app` goes straight to the dmg).
Apple Silicon Macs refuse to run code without a valid signature, and a downloaded app that has no valid signature at all is reported by
Gatekeeper as "damaged" rather than "from an unidentified developer". Opening it from the dmg or after copying it to Applications does not help.

## What this change does

`src-tauri/tauri.conf.json` now sets `bundle.macOS.signingIdentity` to `"-"`, which makes Tauri **ad-hoc sign** the app (the free,
no-account signature). The "damaged" message goes away. Because ad-hoc signing is not a Developer ID signature, macOS still asks
for one-time confirmation the first time the app is opened:

* Control-click (right-click) the app, choose **Open**, then **Open** again; or
* System Settings > Privacy & Security > scroll down > **Open Anyway**.

For a build that was already downloaded and still says "damaged", this works without waiting for a new release:

```
xattr -dr com.apple.quarantine "/Applications/Toontown Anywhere.app"
```

## The complete fix (needs an Apple Developer account, 99 USD a year)

Sign with a Developer ID Application certificate and notarize, so macOS opens the app with no prompt at all. In CI that means adding the
certificate and the notarization credentials as repository secrets and passing them to the `tauri build` step
(`APPLE_CERTIFICATE`, `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_PASSWORD`, `APPLE_TEAM_ID`). When
`APPLE_SIGNING_IDENTITY` is set it takes the place of the ad-hoc `"-"` in the config.

## Not verified

This was written without a Mac. The cause is read from the CI log and from how Gatekeeper treats unsigned Apple Silicon apps; the
change itself has not been built or opened on a Mac. Please check the next macOS build with `codesign -dv --verbose=2 "Toontown Anywhere.app"`
(it should report `Signature=adhoc`) and by opening a downloaded copy.
