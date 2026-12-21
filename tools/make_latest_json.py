"""Write latest.json for the launcher's self-update and upload it to the release.

    python tools/make_latest_json.py <owner/repo> <tag> [--require-all-platforms] [--artifacts-dir <path>]
        (tag like launcher-v0.2.0; needs the gh command and GH_TOKEN)

For each platform it pairs the updater file with its signature (the .sig next to it that the build made when the signing key was set):
    windows-x86_64   the NSIS installer   *-setup.exe
    linux-x86_64     the AppImage         *.AppImage
    darwin-aarch64   the app archive      *.app.tar.gz
A platform with no signature is left out. With none at all nothing is uploaded and the script exits with status 3 (signing was off);
the workflow decides what to do with the release. --require-all-platforms rejects a partial signed set before uploading,
so a release cannot replace the shared update channel while leaving a supported platform behind.
--artifacts-dir restricts pairs to files staged by this build, excluding leftovers from earlier attempts.
--check-unsigned-bootstrap only checks that no published release has an updater manifest, without changing any release.
Any other failure exits non-zero and leaves the draft release unpublished."""
import argparse
import datetime
import json
from pathlib import Path
import subprocess
import sys
import urllib.parse

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("repo")
parser.add_argument("tag")
parser.add_argument("--require-all-platforms", action="store_true")
parser.add_argument("--artifacts-dir", type=Path)
parser.add_argument("--check-unsigned-bootstrap", action="store_true")
args = parser.parse_args()
repo, tag = args.repo, args.tag


def gh(*args, text=True):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=text).stdout


# The release is still a draft here, and GitHub's "release by tag" endpoint only returns published releases, so find it in the full list.
pages = json.loads(gh("api", "--paginate", "--slurp", "repos/%s/releases" % repo))
if args.check_unsigned_bootstrap:
    for page in pages:
        for release in page:
            if not release.get("draft") and any(a["name"] == "latest.json" for a in release["assets"]):
                sys.exit("release %s has a published updater manifest; restore signing before publishing an unsigned launcher" % release["tag_name"])
    sys.exit(0)
matches = [r for page in pages for r in page if r["tag_name"] == tag]
if len(matches) != 1:
    sys.exit("expected exactly one release for %s, found %d" % (tag, len(matches)))
rel = matches[0]
assets = {a["name"]: a for a in rel["assets"]}
if args.artifacts_dir is not None:
    if not args.artifacts_dir.is_dir():
        sys.exit("staged artifacts directory does not exist: %s" % args.artifacts_dir)
    staged = {p.name for p in args.artifacts_dir.rglob("*") if p.is_file()}
    assets = {name: asset for name, asset in assets.items() if name in staged}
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
if args.require_all_platforms:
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
