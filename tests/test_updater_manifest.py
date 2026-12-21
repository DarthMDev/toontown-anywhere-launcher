import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "tools/make_latest_json.py"
TARGETS = {
    "windows-x86_64": "Launcher 0.2.0-setup.exe",
    "linux-x86_64": "Launcher_0.2.0.AppImage",
    "darwin-aarch64": "Launcher.app.tar.gz",
}


class UpdaterManifestTests(unittest.TestCase):
    def generate(self, signed_targets, require_all=True, release_count=1):
        assets = []
        for key, name in TARGETS.items():
            assets.append({"name": name, "id": len(assets)})
            if key in signed_targets:
                assets.append({"name": name + ".sig", "id": len(assets)})
        release = {"tag_name": "launcher-v0.2.0", "draft": True, "assets": assets}
        # The matching draft is on the second page of the release list.
        pages = [[{"tag_name": "other"}], [release] * release_count]
        uploads = []

        def gh(args, **kwargs):
            if args[:4] == ["gh", "api", "--paginate", "--slurp"]:
                return subprocess.CompletedProcess(args, 0, json.dumps(pages))
            if args[:2] == ["gh", "api"] and "/releases/assets/" in args[-1]:
                return subprocess.CompletedProcess(args, 0, "test-signature\n")
            if args[:3] == ["gh", "release", "upload"]:
                uploads.append(json.loads(Path("latest.json").read_text()))
                return subprocess.CompletedProcess(args, 0)
            raise AssertionError("unexpected GitHub operation: %r" % args)

        args = [str(SCRIPT), "owner/repo", "launcher-v0.2.0"]
        if require_all:
            args.append("--require-all-platforms")
        previous = Path.cwd()
        with tempfile.TemporaryDirectory(prefix="updater-manifest-") as temp:
            try:
                os.chdir(temp)
                with mock.patch.object(sys, "argv", args), mock.patch("subprocess.run", side_effect=gh), contextlib.redirect_stdout(io.StringIO()):
                    try:
                        runpy.run_path(str(SCRIPT), run_name="__main__")
                        code = 0
                    except SystemExit as error:
                        code = error.code if isinstance(error.code, int) else 1
                wrote_manifest = Path("latest.json").exists()
            finally:
                os.chdir(previous)
        return code, uploads, wrote_manifest

    def test_complete_signed_release_uploads_all_documented_targets(self):
        code, uploads, wrote_manifest = self.generate(TARGETS)
        self.assertEqual(code, 0)
        self.assertTrue(wrote_manifest)
        self.assertEqual(len(uploads), 1)
        manifest = uploads[0]
        self.assertEqual(manifest["version"], "0.2.0")
        self.assertEqual(set(manifest["platforms"]), set(TARGETS))
        self.assertEqual(
            manifest["platforms"]["windows-x86_64"]["url"],
            "https://github.com/owner/repo/releases/download/launcher-v0.2.0/Launcher%200.2.0-setup.exe",
        )

    def test_any_missing_platform_prevents_manifest_creation_and_upload(self):
        for missing in TARGETS:
            with self.subTest(missing=missing):
                code, uploads, wrote_manifest = self.generate(set(TARGETS) - {missing})
                self.assertEqual(code, 1)
                self.assertEqual(uploads, [])
                self.assertFalse(wrote_manifest)

    def test_no_signatures_preserve_unsigned_exit_status(self):
        code, uploads, wrote_manifest = self.generate(set())
        self.assertEqual(code, 3)
        self.assertEqual(uploads, [])
        self.assertFalse(wrote_manifest)

    def test_callers_can_still_request_a_partial_manifest(self):
        code, uploads, _ = self.generate({"linux-x86_64"}, require_all=False)
        self.assertEqual(code, 0)
        self.assertEqual(set(uploads[0]["platforms"]), {"linux-x86_64"})

    def test_missing_or_ambiguous_release_stops_before_upload(self):
        for count in (0, 2):
            with self.subTest(release_count=count):
                code, uploads, wrote_manifest = self.generate(TARGETS, release_count=count)
                self.assertEqual(code, 1)
                self.assertEqual(uploads, [])
                self.assertFalse(wrote_manifest)


if __name__ == "__main__":
    unittest.main()
