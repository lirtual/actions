"""Spec #162: synthetic config and post-Claim isolation contracts."""
import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("session_rclone", ROOT / ".github/scripts/session_rclone.py")
rclone = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rclone)


class RcloneTests(unittest.TestCase):
    def test_only_four_post_claim_steps_reference_secret(self):
        consumers = set()
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            source = path.read_text()
            if "secrets.RCLONE_CONFIG" not in source:
                continue
            consumers.add(path.stem)
            self.assertEqual(source.count("secrets.RCLONE_CONFIG"), 1)
            self.assertLess(source.index("session_action.py claim"), source.index("secrets.RCLONE_CONFIG"))
            if path.stem != "download":
                self.assertLess(source.index("session_cli_prepare.py wait"), source.index("secrets.RCLONE_CONFIG"))
                self.assertIn("steps.cli_prepare.outputs.safe_to_activate", source)
            else:
                self.assertLess(source.index("download_batch.py"), source.index("secrets.RCLONE_CONFIG"))
        self.assertEqual(consumers, {"ubuntu", "windows", "code-server", "download"})
        code = (ROOT / ".github/workflows/code-server.yml").read_text()
        self.assertIn("start-rclone", code)
        self.assertNotIn("secrets.GH_TOKEN", code)
        self.assertNotIn("secrets.CLOUDFLARE_API_TOKEN", code)

    def test_archive_integrity_and_exact_member(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "archive.zip"
            (root / "out").mkdir()
            target = root / "out" / "binary"
            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr(f"rclone-v{rclone.VERSION}-linux-amd64/rclone", b"fixture")
                zipped.writestr("../escape", b"unsafe")
            with self.assertRaises(ValueError):
                rclone.verified_binary(archive, target, "linux")
            self.assertFalse(target.exists())
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            with patch.dict(rclone.DIGESTS, linux=digest):
                self.assertEqual(rclone.verified_binary(archive, target, "linux"),
                                 hashlib.sha256(b"fixture").hexdigest())
            self.assertFalse((root / "escape").exists())

    @unittest.skipUnless(os.name == "posix", "Linux config permissions")
    def test_config_permissions_and_failure_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            binary = root / "rclone"
            binary.write_text("#!/bin/sh\nprintf 'fixture:\\n'\n")
            binary.chmod(0o700)
            config = root / "auth" / "rclone.conf"
            content = "[fixture]\ntype = local\n"
            with patch.object(rclone, "paths", return_value=(binary, config)):
                with patch.dict(os.environ, RCLONE_CONFIG_CONTENT=content):
                    self.assertEqual(rclone.activate(), 0)
                    self.assertNotIn("RCLONE_CONFIG_CONTENT", os.environ)
                self.assertEqual(config.read_text(), content)
                self.assertEqual(config.stat().st_mode & 0o777, 0o600)
                self.assertEqual(config.parent.stat().st_mode & 0o777, 0o700)
                with patch.dict(os.environ, RCLONE_CONFIG_CONTENT=""):
                    self.assertEqual(rclone.activate(), 1)
                self.assertFalse(config.exists())


if __name__ == "__main__":
    unittest.main()
