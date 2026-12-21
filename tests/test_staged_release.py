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
STEP = WORKFLOW.split("      - name: Upload to the draft GitHub Release\n", 1)[1]
SCRIPT = textwrap.dedent(STEP.split("        run: |\n", 1)[1].split("      - name:", 1)[0])
PUBLISH = textwrap.dedent(WORKFLOW.split("      - name: Write latest.json and publish the release\n", 1)[1].split("        run: |\n", 1)[1])
FAKE_GH = """import json, os, sys
from pathlib import Path
args = sys.argv[1:]
with open('calls.jsonl', 'a') as log:
    log.write(json.dumps(args) + '\\n')
if args[:2] == ['release', 'create'] and os.environ.get('EXISTING_RELEASE'):
    sys.exit(1)
if args[:2] == ['release', 'upload'] and os.environ.get('UPLOAD_FAILURE'):
    sys.exit(1)
if args[:1] == ['api']:
    if '--slurp' in args:
        if os.environ.get('RELEASE_LOOKUP_FAILURE'):
            sys.exit(1)
        print(Path('releases.json').read_text())
        sys.exit(0)
    status = os.environ.get('LATEST_STATUS', '200')
    if status != '200':
        print('HTTP ' + status, file=sys.stderr)
        sys.exit(1)
    print(os.environ.get('LATEST_TAG', 'launcher-v0.1.0'))
"""


@unittest.skipUnless(shutil.which("bash"), "release upload step requires Bash")
class StagedReleaseTests(unittest.TestCase):
    def upload(self, existing=False, fail_upload=False, placeholder=False, enrolled=False, prior_draft=False, fail_lookup=False):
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
            previous = {"tag_name": "launcher-v0.1.0", "draft": prior_draft,
                        "assets": [{"name": "latest.json"}] if enrolled else []}
            (root / "releases.json").write_text(json.dumps([[], [previous]]))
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
            result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", SCRIPT],
                                    cwd=root, env=env, capture_output=True, text=True, timeout=10)
            calls = [json.loads(line) for line in (root / "calls.jsonl").read_text().splitlines()]
            return result.returncode, calls, files

    def test_staged_platform_bundles_and_signatures_are_uploaded_together(self):
        code, calls, files = self.upload()
        self.assertEqual(code, 0)
        self.assertEqual(calls[0][:2], ["release", "create"])
        self.assertIn("--draft", calls[0])
        upload = next(call for call in calls if call[:2] == ["release", "upload"])
        self.assertTrue(all(name in upload for name in files))
        self.assertIn("--clobber", upload)

    def test_existing_tag_can_still_be_drafted_and_rebuilt(self):
        code, calls, _ = self.upload(existing=True)
        self.assertEqual(code, 0)
        self.assertEqual(calls[1][:3], ["release", "edit", "launcher-v0.2.0"])
        self.assertIn("--draft=true", calls[1])
        self.assertEqual(calls[2][:2], ["release", "upload"])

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
        code, calls, _ = self.upload(placeholder=True, enrolled=True, prior_draft=True)
        self.assertEqual(code, 0)
        self.assertTrue(any(call[:2] == ["release", "upload"] for call in calls))

    def test_bootstrap_lookup_failure_stops_before_mutating_a_release(self):
        code, calls, _ = self.upload(placeholder=True, fail_lookup=True)
        self.assertNotEqual(code, 0)
        self.assertTrue(all(call[0] == "api" for call in calls))

    def publish_unsigned(self, latest="launcher-v0.1.0", status="200"):
        with tempfile.TemporaryDirectory(prefix="unsigned-release-") as temp:
            root = Path(temp)
            gh = root / "gh"
            gh.write_text("#!" + sys.executable + "\n" + FAKE_GH)
            gh.chmod(0o755)
            (root / "tools").mkdir()
            # Exercise the workflow's status-3 branch without calling GitHub.
            (root / "tools/make_latest_json.py").write_text("raise SystemExit(3)\n")
            (root / "src-tauri").mkdir()
            (root / "src-tauri/tauri.conf.json").write_text('{"plugins":{"updater":{"pubkey":"REPLACE_WITH_PUBLIC_KEY"}}}')
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                       GITHUB_REF_NAME="launcher-v0.2.0", GITHUB_REPOSITORY="owner/repo",
                       LATEST_TAG=latest, LATEST_STATUS=status)
            result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", PUBLISH],
                                    cwd=root, env=env, capture_output=True, text=True, timeout=10)
            calls = [json.loads(line) for line in (root / "calls.jsonl").read_text().splitlines()]
            edits = [call for call in calls if call[:2] == ["release", "edit"]]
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


if __name__ == "__main__":
    unittest.main()
