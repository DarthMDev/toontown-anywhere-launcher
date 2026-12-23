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
    "linux-x86_64": "Launcher_0.2.0_amd64.AppImage",
    "linux-aarch64": "Launcher_0.2.0_aarch64.AppImage",
    "darwin-aarch64": "Launcher.app.tar.gz",
}


class UpdaterManifestTests(unittest.TestCase):
    def generate(self, signed_targets, require_all=True, release_count=1, staged_targets=None):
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
        if staged_targets is not None:
            args.extend(["--artifacts-dir", "staged"])
        previous = Path.cwd()
        with tempfile.TemporaryDirectory(prefix="updater-manifest-") as temp:
            try:
                os.chdir(temp)
                if staged_targets is not None:
                    for key, parts in staged_targets.items():
                        directory = Path("staged") / key
                        directory.mkdir(parents=True, exist_ok=True)
                        for part in parts:
                            suffix = ".sig" if part == "signature" else ""
                            (directory / (TARGETS[key] + suffix)).write_text("current build")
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

    def test_stale_remote_signature_cannot_complete_a_retry(self):
        for missing in TARGETS:
            with self.subTest(missing_signature=missing):
                staged = {key: {"bundle", "signature"} for key in TARGETS}
                staged[missing] = {"bundle"}
                # The release still has all old signatures, but the retry does not.
                code, uploads, wrote_manifest = self.generate(TARGETS, staged_targets=staged)
                self.assertEqual(code, 1)
                self.assertEqual(uploads, [])
                self.assertFalse(wrote_manifest)

    def test_stale_remote_bundle_cannot_complete_a_retry(self):
        staged = {key: {"bundle", "signature"} for key in TARGETS}
        staged["windows-x86_64"] = {"signature"}
        code, uploads, wrote_manifest = self.generate(TARGETS, staged_targets=staged)
        self.assertEqual(code, 1)
        self.assertEqual(uploads, [])
        self.assertFalse(wrote_manifest)

    def test_complete_current_build_can_replace_a_previous_attempt(self):
        staged = {key: {"bundle", "signature"} for key in TARGETS}
        code, uploads, wrote_manifest = self.generate(TARGETS, staged_targets=staged)
        self.assertEqual(code, 0)
        self.assertTrue(wrote_manifest)
        self.assertEqual(set(uploads[0]["platforms"]), set(TARGETS))

    def test_github_dot_normalized_release_assets_match_spaced_staged_files(self):
        spaced_targets = {
            "windows-x86_64": "Toontown Anywhere_0.2.1_x64-setup.exe",
            "linux-x86_64": "Toontown Anywhere_0.2.1_amd64.AppImage",
            "linux-aarch64": "Toontown Anywhere_0.2.1_aarch64.AppImage",
            "darwin-aarch64": "Toontown Anywhere.app.tar.gz",
        }
        assets = []
        for name in spaced_targets.values():
            normalized = name.replace(" ", ".")
            assets.append({"name": normalized, "id": len(assets)})
            assets.append({"name": normalized + ".sig", "id": len(assets)})
        release = {"tag_name": "launcher-v0.2.1", "draft": True, "assets": assets}
        pages = [[release]]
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

        args = [str(SCRIPT), "owner/repo", "launcher-v0.2.1", "--require-all-platforms", "--artifacts-dir", "staged"]
        previous = Path.cwd()
        with tempfile.TemporaryDirectory(prefix="updater-manifest-") as temp:
            try:
                os.chdir(temp)
                for key, name in spaced_targets.items():
                    directory = Path("staged") / key
                    directory.mkdir(parents=True, exist_ok=True)
                    (directory / name).write_text("current build")
                    (directory / (name + ".sig")).write_text("current signature")
                with mock.patch.object(sys, "argv", args), mock.patch("subprocess.run", side_effect=gh), contextlib.redirect_stdout(io.StringIO()):
                    runpy.run_path(str(SCRIPT), run_name="__main__")
            finally:
                os.chdir(previous)
        self.assertEqual(len(uploads), 1)
        manifest = uploads[0]
        self.assertEqual(set(manifest["platforms"]), set(spaced_targets))
        self.assertEqual(
            manifest["platforms"]["darwin-aarch64"]["url"],
            "https://github.com/owner/repo/releases/download/launcher-v0.2.1/Toontown.Anywhere.app.tar.gz",
        )


if __name__ == "__main__":
    unittest.main()
