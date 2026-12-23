import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest


WORKFLOW = (Path(__file__).resolve().parents[1] / ".github/workflows/launcher-release.yml").read_text()
MANIFEST_SCRIPT = Path(__file__).resolve().parents[1] / "tools/make_latest_json.py"
ENROLLED = "<!-- launcher-updater-published -->"
STEP = WORKFLOW.split("      - name: Upload to the draft GitHub Release\n", 1)[1]
SCRIPT = textwrap.dedent(STEP.split("        run: |\n", 1)[1].split("      - name:", 1)[0])
PUBLISH = textwrap.dedent(WORKFLOW.split("      - name: Write latest.json and publish the release\n", 1)[1].split("        run: |\n", 1)[1])
FAKE_GH = """import json, os, sys
from pathlib import Path
args = sys.argv[1:]
with open('calls.jsonl', 'a') as log:
    log.write(json.dumps(args) + '\\n')
inventory = Path('releases.json')
pages = json.loads(inventory.read_text())
releases = [r for page in pages for r in page]
if args[:2] == ['release', 'upload'] and os.environ.get('UPLOAD_FAILURE'):
    sys.exit(1)
if args[:1] == ['api']:
    if '--method' in args:
        method, endpoint = args[2:4]
        fields = dict(value.split('=', 1) for value in args[5::2])
        if method == 'POST':
            releases.append(dict(id=2, assets=[], **fields))
            pages = [releases]
        else:
            identifier = int(endpoint.rsplit('/', 1)[1])
        if method == 'PATCH':
            if os.environ.get('PATCH_FAILURE'):
                sys.exit(1)
            next(r for r in releases if r['id'] == identifier).update(fields)
        elif method == 'DELETE':
            if os.environ.get('DELETE_FAILURE'):
                sys.exit(1)
            for release in releases:
                release['assets'] = [a for a in release['assets'] if a['id'] != identifier]
        elif method != 'POST':
            raise AssertionError(args)
        for release in releases:
            if release.get('draft') in ('true', 'false'):
                release['draft'] = release['draft'] == 'true'
        inventory.write_text(json.dumps(pages))
        sys.exit(0)
    if '--slurp' in args:
        if os.environ.get('RELEASE_LOOKUP_FAILURE'):
            sys.exit(1)
        print(inventory.read_text())
        sys.exit(0)
    if '/releases/assets/' in args[-1]:
        print('test-signature')
        sys.exit(0)
    status = os.environ.get('LATEST_STATUS', '200')
    if status != '200':
        print('HTTP ' + status, file=sys.stderr)
        sys.exit(1)
    print(os.environ.get('LATEST_TAG', 'launcher-v0.1.0'))
elif args[:2] == ['release', 'create']:
    # GitHub allows a second draft even when this tag already has a release.
    releases.append(dict(id=max(r['id'] for r in releases) + 1, tag_name=args[2], draft=True, body='', assets=[]))
    inventory.write_text(json.dumps([releases]))
elif args[:2] == ['release', 'edit']:
    release = next(r for r in releases if r['tag_name'] == args[2])
    if '--draft=true' in args:
        release['draft'] = True
    if '--draft=false' in args:
        release['draft'] = False
    if '--notes-file' in args:
        release['body'] = Path(args[args.index('--notes-file') + 1]).read_text()
    inventory.write_text(json.dumps(pages))
"""


@unittest.skipUnless(shutil.which("bash"), "release upload step requires Bash")
class StagedReleaseTests(unittest.TestCase):
    def upload(self, existing=False, fail_upload=False, placeholder=False, enrolled=False, prior_draft=False, fail_lookup=False, ever_published=False, fail_record=False, return_history=False, duplicate=False):
        with tempfile.TemporaryDirectory(prefix="staged-release-") as temp:
            root = Path(temp)
            gh = root / "gh"
            gh.write_text("#!" + sys.executable + "\n" + FAKE_GH)
            gh.chmod(0o755)
            (root / "src-tauri").mkdir()
            key = "REPLACE_WITH_PUBLIC_KEY" if placeholder else "configured-public-key"
            (root / "src-tauri/tauri.conf.json").write_text(json.dumps({"plugins": {"updater": {"pubkey": key}}}))
            (root / "tools").mkdir()
            shutil.copy(MANIFEST_SCRIPT, root / "tools")
            previous = {"id": 1, "tag_name": "launcher-v0.2.0" if existing else "launcher-v0.1.0", "draft": prior_draft,
                        "body": ENROLLED if ever_published else "Earlier notes",
                        "assets": [{"name": "latest.json", "id": 10}] if enrolled else []}
            history = [previous]
            if duplicate:
                history.append(dict(previous, id=99, draft=True, assets=[]))
            (root / "releases.json").write_text(json.dumps([[], history]))
            names = [
                "nsis/Launcher 0.2.0-setup.exe",
                "appimage/Launcher 0.2.0.AppImage",
                "macos/Launcher.app.tar.gz",
            ]
            files = []
            for name in names:
                for suffix in ("", ".sig"):
                    package = root / "release-bundles" / (name + suffix)
                    package.parent.mkdir(parents=True, exist_ok=True)
                    package.write_text("staged content")
                    files.append(str(package.relative_to(root)))
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                       GITHUB_REF_NAME="launcher-v0.2.0", GITHUB_REPOSITORY="owner/repo")
            if existing:
                env["EXISTING_RELEASE"] = "1"
            if fail_upload:
                env["UPLOAD_FAILURE"] = "1"
            if fail_lookup:
                env["RELEASE_LOOKUP_FAILURE"] = "1"
            if fail_record:
                env["PATCH_FAILURE"] = "1"
            result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", SCRIPT],
                                    cwd=root, env=env, capture_output=True, text=True, timeout=10)
            calls = [json.loads(line) for line in (root / "calls.jsonl").read_text().splitlines()]
            if return_history:
                return result.returncode, calls, files, json.loads((root / "releases.json").read_text())
            return result.returncode, calls, files

    def test_staged_platform_bundles_and_signatures_are_uploaded_together(self):
        code, calls, files = self.upload()
        self.assertEqual(code, 0)
        creation = next(call for call in calls if call[:3] == ["api", "--method", "POST"])
        self.assertIn("draft=true", creation)
        upload = next(call for call in calls if call[:2] == ["release", "upload"])
        self.assertTrue(all(name in upload for name in files))
        self.assertIn("--clobber", upload)

    def test_existing_tag_can_still_be_drafted_and_rebuilt(self):
        code, calls, _, history = self.upload(existing=True, return_history=True)
        self.assertEqual(code, 0)
        self.assertFalse(any(call[:3] == ["api", "--method", "POST"] or call[:2] == ["release", "create"] for call in calls))
        replacement = next(call for call in calls if call[:3] == ["api", "--method", "PATCH"])
        self.assertIn("draft=true", replacement)
        self.assertEqual(len([r for page in history for r in page if r['tag_name'] == 'launcher-v0.2.0']), 1)
        self.assertTrue(any(call[:2] == ["release", "upload"] for call in calls))

    def test_existing_draft_is_reused_without_another_creation(self):
        code, calls, _ = self.upload(existing=True, prior_draft=True)
        self.assertEqual(code, 0)
        self.assertFalse(any(call[:3] == ["api", "--method", "POST"] or call[:2] == ["release", "create"] for call in calls))

    def test_ambiguous_releases_stop_before_mutation(self):
        code, calls, _ = self.upload(existing=True, duplicate=True)
        self.assertNotEqual(code, 0)
        self.assertTrue(all(call[0] == "api" and "--method" not in call for call in calls))

    def test_upload_failure_stops_the_step(self):
        code, _, _ = self.upload(fail_upload=True)
        self.assertNotEqual(code, 0)

    def test_placeholder_rollback_preserves_an_enrolled_release(self):
        for existing in (False, True):
            with self.subTest(existing_candidate=existing):
                code, calls, _ = self.upload(existing=existing, placeholder=True, enrolled=True)
                self.assertNotEqual(code, 0)
                # Stop before draft edits or uploads, including same-tag retries.
                self.assertTrue(all(call[0] == "api" for call in calls))

    def test_unsigned_bootstrap_still_uploads_without_an_enrolled_channel(self):
        code, calls, _ = self.upload(placeholder=True)
        self.assertEqual(code, 0)
        self.assertTrue(any(call[:2] == ["release", "upload"] for call in calls))

    def test_unpublished_manifest_does_not_disable_unsigned_bootstrap(self):
        code, calls, _ = self.upload(existing=True, placeholder=True, enrolled=True, prior_draft=True)
        self.assertEqual(code, 0)
        self.assertTrue(any(call[:2] == ["release", "upload"] for call in calls))
        self.assertFalse(any(any(value.startswith("body=") for value in call) for call in calls))

    def test_bootstrap_lookup_failure_stops_before_mutating_a_release(self):
        code, calls, _ = self.upload(placeholder=True, fail_lookup=True)
        self.assertNotEqual(code, 0)
        self.assertTrue(all(call[0] == "api" for call in calls))

    def test_redrafted_enrolled_release_still_blocks_placeholder_rollback(self):
        code, calls, _ = self.upload(placeholder=True, prior_draft=True, ever_published=True)
        self.assertNotEqual(code, 0)
        self.assertTrue(all(call[0] == "api" and "--method" not in call for call in calls))

    def test_legacy_public_offer_is_remembered_before_redrafting(self):
        code, calls, _, history = self.upload(existing=True, enrolled=True, return_history=True)
        self.assertEqual(code, 0)
        patch = next(i for i, call in enumerate(calls) if call[:3] == ["api", "--method", "PATCH"])
        redraft = next(i for i, call in enumerate(calls) if "draft=true" in call)
        self.assertLess(patch, redraft)
        self.assertTrue(history[1][0]["draft"])
        self.assertIn(ENROLLED, history[1][0]["body"])

    def test_failed_enrollment_recording_stops_before_redrafting(self):
        code, calls, _, history = self.upload(existing=True, enrolled=True, fail_record=True, return_history=True)
        self.assertNotEqual(code, 0)
        self.assertTrue(all(call[0] == "api" for call in calls))
        self.assertFalse(history[1][0]["draft"])

    def publish_unsigned(self, latest="launcher-v0.1.0", status="200", retained_manifest=False, signed=False, fail_cleanup=False, return_history=False):
        with tempfile.TemporaryDirectory(prefix="unsigned-release-") as temp:
            root = Path(temp)
            gh = root / "gh"
            gh.write_text("#!" + sys.executable + "\n" + FAKE_GH)
            gh.chmod(0o755)
            (root / "tools").mkdir()
            shutil.copy(MANIFEST_SCRIPT, root / "tools")
            (root / "src-tauri").mkdir()
            key = "configured-public-key" if signed else "REPLACE_WITH_PUBLIC_KEY"
            (root / "src-tauri/tauri.conf.json").write_text(json.dumps({"plugins": {"updater": {"pubkey": key}}}))
            staged = root / "release-bundles"
            staged.mkdir()
            assets = [{"name": "latest.json", "id": 10}] if retained_manifest else []
            if signed:
                for name in ("Launcher-setup.exe", "Launcher_amd64.AppImage", "Launcher_aarch64.AppImage", "Launcher.app.tar.gz"):
                    for suffix in ("", ".sig"):
                        (staged / (name + suffix)).write_text("current build")
                        assets.append({"name": name + suffix, "id": len(assets) + 20})
            release = {"id": 2, "tag_name": "launcher-v0.2.0", "draft": True, "body": "Release notes", "assets": assets}
            (root / "releases.json").write_text(json.dumps([[release]]))
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                       GITHUB_REF_NAME="launcher-v0.2.0", GITHUB_REPOSITORY="owner/repo",
                       LATEST_TAG=latest, LATEST_STATUS=status)
            if fail_cleanup:
                env["DELETE_FAILURE"] = "1"
            result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", PUBLISH],
                                    cwd=root, env=env, capture_output=True, text=True, timeout=10)
            calls = [json.loads(line) for line in (root / "calls.jsonl").read_text().splitlines()]
            edits = [call for call in calls if call[:2] == ["release", "edit"]]
            if return_history:
                return result.returncode, edits, json.loads((root / "releases.json").read_text()), calls
            return result.returncode, edits

    def test_older_unsigned_tag_publishes_without_replacing_latest(self):
        code, edits = self.publish_unsigned(latest="launcher-v0.3.0")
        self.assertEqual(code, 0)
        self.assertEqual(len(edits), 1)
        self.assertIn("--latest=false", edits[0])
        self.assertIn("--prerelease=false", edits[0])

    def test_first_unsigned_release_still_publishes(self):
        code, edits = self.publish_unsigned(status="404")
        self.assertEqual(code, 0)
        self.assertIn("--latest", edits[0])

    def test_unsigned_release_lookup_failure_stops_publication(self):
        code, edits = self.publish_unsigned(status="503")
        self.assertNotEqual(code, 0)
        self.assertEqual(edits, [])

    def test_bootstrap_removes_an_unpublished_retained_manifest(self):
        code, edits, history, calls = self.publish_unsigned(retained_manifest=True, return_history=True)
        self.assertEqual(code, 0)
        self.assertEqual(len(edits), 1)
        self.assertFalse(history[0][0]["draft"])
        self.assertNotIn(ENROLLED, history[0][0]["body"])
        self.assertFalse(any(a["name"] == "latest.json" for a in history[0][0]["assets"]))
        deletion = next(i for i, call in enumerate(calls) if call[:3] == ["api", "--method", "DELETE"])
        publication = next(i for i, call in enumerate(calls) if "--draft=false" in call)
        self.assertLess(deletion, publication)

    def test_failed_bootstrap_cleanup_stops_publication(self):
        code, edits = self.publish_unsigned(retained_manifest=True, fail_cleanup=True)
        self.assertNotEqual(code, 0)
        self.assertEqual(edits, [])

    def test_signed_publication_records_enrollment_in_the_same_release_edit(self):
        code, edits, history, _ = self.publish_unsigned(signed=True, return_history=True)
        self.assertEqual(code, 0)
        self.assertEqual(len(edits), 1)
        self.assertIn("--draft=false", edits[0])
        self.assertIn("--notes-file", edits[0])
        self.assertFalse(history[0][0]["draft"])
        self.assertIn(ENROLLED, history[0][0]["body"])
        self.assertIn("Release notes", history[0][0]["body"])


if __name__ == "__main__":
    unittest.main()
