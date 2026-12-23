"""Write latest.json for the launcher's self-update and upload it to the release.

    python tools/make_latest_json.py <owner/repo> <tag> [--require-all-platforms] [--artifacts-dir <path>]
        (tag like launcher-v0.2.0; needs the gh command and GH_TOKEN)

For each platform it pairs the updater file with its signature (the .sig next to it that the build made when the signing key was set):
    windows-x86_64   the NSIS installer   *-setup.exe
    linux-x86_64     the AppImage         *_amd64.AppImage
    linux-aarch64    the AppImage         *_aarch64.AppImage
    darwin-aarch64   the app archive      *.app.tar.gz
A platform with no signature is left out. With none at all nothing is uploaded and the script exits with status 3 (signing was off);
the workflow decides what to do with the release. --require-all-platforms rejects a partial signed set before uploading,
so a release cannot replace the shared update channel while leaving a supported platform behind.
--artifacts-dir restricts pairs to files staged by this build, excluding leftovers from earlier attempts.
--check-unsigned-bootstrap checks for prior updater enrollment without changing any release.
Publication records enrollment in the release notes, independently of later draft-status changes.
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
parser.add_argument("--publication-notes", type=Path)
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--check-unsigned-bootstrap", action="store_true")
mode.add_argument("--remember-published-manifest", action="store_true")
mode.add_argument("--prepare-draft", action="store_true")
mode.add_argument("--remove-bootstrap-manifest", action="store_true")
args = parser.parse_args()
repo, tag = args.repo, args.tag
ENROLLED = "<!-- launcher-updater-published -->"


def gh(*args, text=True):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=text).stdout


def manifest_asset(release):
    return next((a for a in release["assets"] if a["name"] == "latest.json"), None)


def enrolled_notes(release):
    body = release.get("body") or ""
    return body if ENROLLED in body else body.rstrip() + "\n\n" + ENROLLED + "\n"


def require_unsigned_bootstrap(releases):
    for release in releases:
        # The marker survives redrafting or replacement of the manifest. Also
        # recognize public offers created before enrollment markers were added.
        if ENROLLED in (release.get("body") or "") or (not release.get("draft") and manifest_asset(release)):
            sys.exit("release %s has published updater enrollment; restore signing before publishing an unsigned launcher" % release["tag_name"])


# The release is still a draft here, and GitHub's "release by tag" endpoint only returns published releases, so find it in the full list.
pages = json.loads(gh("api", "--paginate", "--slurp", "repos/%s/releases" % repo))
releases = [r for page in pages for r in page]
if args.check_unsigned_bootstrap:
    require_unsigned_bootstrap(releases)
    sys.exit(0)
matches = [r for r in releases if r["tag_name"] == tag]
if args.remember_published_manifest or args.prepare_draft:
    if len(matches) > 1:
        sys.exit("ambiguous release for " + tag)
    if matches:
        release = matches[0]
        if not release.get("draft") and manifest_asset(release) and ENROLLED not in (release.get("body") or ""):
            # Record a legacy public offer before the workflow changes it to a draft.
            gh("api", "--method", "PATCH", "repos/%s/releases/%d" % (repo, release["id"]),
               "--raw-field", "body=" + enrolled_notes(release))
        if args.prepare_draft:
            gh("api", "--method", "PATCH", "repos/%s/releases/%d" % (repo, release["id"]),
               "--field", "draft=true")
    elif args.prepare_draft:
        # GitHub permits another draft for an already-published tag. Do not
        # use a failed create as the test for whether the release exists.
        gh("api", "--method", "POST", "repos/%s/releases" % repo,
           "--raw-field", "tag_name=" + tag, "--field", "draft=true",
           "--raw-field", "name=Toontown: Anywhere Launcher " + tag,
           "--raw-field", "body=Native Disney-style launcher for Windows, macOS, and Linux.")
    sys.exit(0)
if len(matches) != 1:
    sys.exit("expected exactly one release for %s, found %d" % (tag, len(matches)))
rel = matches[0]
if args.remove_bootstrap_manifest:
    require_unsigned_bootstrap(releases)
    if not rel.get("draft"):
        sys.exit("bootstrap cleanup requires a draft release")
    asset = manifest_asset(rel)
    if asset:
        gh("api", "--method", "DELETE", "repos/%s/releases/assets/%d" % (repo, asset["id"]))
    sys.exit(0)
def release_asset_name(name):
    # GitHub Releases normalizes spaces in uploaded asset filenames to dots.
    return name.replace(" ", ".")


assets = {a["name"]: a for a in rel["assets"]}
if args.artifacts_dir is not None:
    if not args.artifacts_dir.is_dir():
        sys.exit("staged artifacts directory does not exist: %s" % args.artifacts_dir)
    staged = {release_asset_name(p.name) for p in args.artifacts_dir.rglob("*") if p.is_file()}
    assets = {name: asset for name, asset in assets.items() if release_asset_name(name) in staged}
version = tag.split("launcher-v", 1)[-1].lstrip("v")
targets = [
    ("windows-x86_64", "-setup.exe"),
    ("linux-x86_64", "_amd64.AppImage"),
    ("linux-aarch64", "_aarch64.AppImage"),
    ("darwin-aarch64", ".app.tar.gz"),
]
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
    "notes": (rel.get("body") or "").replace(ENROLLED, "").rstrip(),
    "pub_date": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "platforms": platforms,
}
with open("latest.json", "w", encoding="utf-8") as output:
    output.write(json.dumps(manifest, indent=2) + "\n")
subprocess.run(["gh", "release", "upload", tag, "latest.json", "--repo", repo, "--clobber"], check=True)
if args.publication_notes is not None:
    # The workflow sends these notes and draft=false in the same release edit,
    # so an unpublished draft is never marked enrolled by manifest upload alone.
    args.publication_notes.write_text(enrolled_notes(rel), encoding="utf-8")
print("uploaded latest.json for", version, "with", ", ".join(platforms))
