"""Regression checks with generated inputs only."""
import pathlib
import subprocess
import sys
import tempfile
import unittest

GUARD = pathlib.Path(__file__).with_name("privacy_guard.py").resolve()


class PrivacyTest(unittest.TestCase):
    def test_scans_index_and_redacts_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            def run(*cmd):
                return subprocess.run(cmd, cwd=tmp, capture_output=True)

            run("git", "init", "-q")
            path = pathlib.Path(tmp, "sample.txt")
            for marker in ("demo-" + "123456.iam.gserviceaccount.com", "team@" + "gmail.com",
                           "-----BEGIN " + "PRIVATE KEY-----"):
                path.write_text(marker)
                run("git", "add", "sample.txt")
                path.write_text("clean")
                result = run(sys.executable, str(GUARD), "--staged")
                self.assertEqual(result.returncode, 1)
                self.assertNotIn(marker.encode(), result.stdout + result.stderr)
            run("git", "add", "sample.txt")
            self.assertEqual(run(sys.executable, str(GUARD), "--staged").returncode, 0)


if __name__ == "__main__":
    unittest.main()
