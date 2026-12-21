"""Write latest.json for the launcher's self-update and upload it to the release.

    python tools/make_latest_json.py <owner/repo> <tag> [--require-all-platforms]
        (tag like launcher-v0.2.0; needs the gh command and GH_TOKEN)

For each platform it pairs the updater file with its signature (the .sig next to it that the build made when the signing key was set):
    windows-x86_64   the NSIS installer   *-setup.exe
    linux-x86_64     the AppImage         *.AppImage
    darwin-aarch64   the app archive      *.app.tar.gz
A platform with no signature is left out. With none at all nothing is uploaded and the script exits with status 3 (signing was off);
the workflow decides what to do with the release. --require-all-platforms rejects a partial signed set before uploading,
so a release cannot replace the shared update channel while leaving a supported platform behind.
Any other failure exits non-zero and leaves the draft release unpublished."""
import datetime
import json
import subprocess
import sys
import urllib.parse

repo, tag = sys.argv[1], sys.argv[2]


def gh(*args, text=True):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=text).stdout


# The release is still a draft here, and GitHub's "release by tag" endpoint only returns published releases, so find it in the full list.
pages = json.loads(gh("api", "--paginate", "--slurp", "repos/%s/releases" % repo))
matches = [r for page in pages for r in page if r["tag_name"] == tag]
if len(matches) != 1:
    sys.exit("expected exactly one release for %s, found %d" % (tag, len(matches)))
rel = matches[0]
assets = {a["name"]: a for a in rel["assets"]}
version = tag.split("launcher-v", 1)[-1].lstrip("v")
targets = [("windows-x86_64", "-setup.exe"), ("linux-x86_64", ".AppImage"), ("darwin-aarch64", ".app.tar.gz")]
platforms = {}
for key, suffix in targets:
    for name in sorted(assets):
        if name.endswith(suffix) and name + ".sig" in assets:
            # read the signature by asset id (works for a draft), and build the public URL from the tag: a draft's own download URLs
            # contain a temporary "untagged-..." name that stops working once the release is published
            sig = gh("api", "-H", "Accept: application/octet-stream", "repos/%s/releases/assets/%d" % (repo, assets[name + ".sig"]["id"])).strip()
            url = "https://github.com/%s/releases/download/%s/%s" % (repo, urllib.parse.quote(tag), urllib.parse.quote(name))
            platforms[key] = {"signature": sig, "url": url}
            break
if not platforms:
    print("no signed updater files in", tag, "- no latest.json written (is TAURI_SIGNING_PRIVATE_KEY set?)")
    sys.exit(3)
if "--require-all-platforms" in sys.argv[3:]:
    missing = sorted(key for key, _ in targets if key not in platforms)
    if missing:
        sys.exit("missing signed updater files for %s; no latest.json uploaded" % ", ".join(missing))
manifest = {
    "version": version,
    "notes": rel.get("body") or "",
    "pub_date": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "platforms": platforms,
}
with open("latest.json", "w", encoding="utf-8") as output:
    output.write(json.dumps(manifest, indent=2) + "\n")
subprocess.run(["gh", "release", "upload", tag, "latest.json", "--repo", repo, "--clobber"], check=True)
print("uploaded latest.json for", version, "with", ", ".join(platforms))
