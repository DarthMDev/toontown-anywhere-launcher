"""Write latest.json for the launcher's self-update and upload it to the release.

    python tools/make_latest_json.py <owner/repo> <tag>        (tag like launcher-v0.2.0; needs the gh command and GH_TOKEN)

For each platform it pairs the updater file with its signature (the .sig next to it that the build made when the signing key was set):
    windows-x86_64   the NSIS installer   *-setup.exe
    linux-x86_64     the AppImage         *.AppImage
    darwin-aarch64   the app archive      *.app.tar.gz
A platform with no signature is left out. With none at all nothing is uploaded and the script exits with status 3 (signing was off);
the workflow decides what to do with the release. Any other failure exits non-zero and leaves the draft release unpublished."""
import datetime
import json
import subprocess
import sys

repo, tag = sys.argv[1], sys.argv[2]


def gh(*args, text=True):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=text).stdout


rel = json.loads(gh("api", "repos/%s/releases/tags/%s" % (repo, tag)))
assets = {a["name"]: a["browser_download_url"] for a in rel["assets"]}
version = tag.split("launcher-v", 1)[-1].lstrip("v")
targets = [("windows-x86_64", "-setup.exe"), ("linux-x86_64", ".AppImage"), ("darwin-aarch64", ".app.tar.gz")]
platforms = {}
for key, suffix in targets:
    for name, url in sorted(assets.items()):
        if name.endswith(suffix) and name + ".sig" in assets:
            sig = gh("release", "download", tag, "--repo", repo, "--pattern", name + ".sig", "--output", "-").strip()
            platforms[key] = {"signature": sig, "url": url}
            break
if not platforms:
    print("no signed updater files in", tag, "- no latest.json written (is TAURI_SIGNING_PRIVATE_KEY set?)")
    sys.exit(3)
manifest = {
    "version": version,
    "notes": rel.get("body") or "",
    "pub_date": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "platforms": platforms,
}
open("latest.json", "w", encoding="utf-8").write(json.dumps(manifest, indent=2) + "\n")
subprocess.run(["gh", "release", "upload", tag, "latest.json", "--repo", repo, "--clobber"], check=True)
print("uploaded latest.json for", version, "with", ", ".join(platforms))
