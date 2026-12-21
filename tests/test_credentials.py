import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.check_credentials import Rejected, blocked_path, has_secret, push_objects, scan


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_credentials.py"


def google_key():
    return b"AI" + b"za" + b"X" * 35


class CredentialTests(unittest.TestCase):
    def test_blocked_paths(self):
        paths = (
            b".env",
            b"nested/.env.local",
            b".ENV.Production",
            b"token.json",
            b"backup/TOKEN-BACKUP.JSON",
            b"credentials-copy.json",
            b"oauth/client_secret_abc.apps.googleusercontent.com.json",
            b"nested/server.pem",
            b"private.key",
            b"backup.ZIP",
        )
        for path in paths:
            with self.subTest(path=path):
                self.assertTrue(blocked_path(path))

    def test_safe_paths(self):
        paths = (b".env.example", b"docs/setup.md", b"scripts/example.py")
        for path in paths:
            with self.subTest(path=path):
                self.assertFalse(blocked_path(path))

    def test_secret_content(self):
        samples = {
            "Google API key": b"GOOGLE_API_KEY=" + google_key(),
            "Anthropic key": b"sk-" + b"ant-api03-" + b"A" * 95,
            "OpenAI key": b"sk-" + b"proj-" + b"A" * 80,
            "OAuth access token": json.dumps({"access_token": "ya" + "29." + "a" * 50}).encode(),
            "OAuth refresh token": json.dumps({"refresh_token": "1//" + "b" * 50}).encode(),
            "OAuth client secret": json.dumps({"client_secret": "GOC" + "SPX-" + "c" * 28}).encode(),
            "private key": b"-----BEGIN " + b"PRIVATE KEY-----\nexample\n",
            "generic OAuth token": json.dumps({"refresh_token": "z" * 30}).encode(),
            "multiline JSON": b'{"client_secret":\n "' + b"x" * 18 + b'"}',
            "generic env assignment": b"ANTHROPIC_API_KEY=" + b"Z" * 24,
            "punctuation": b"PASSWORD=" + b"test@123!",
            "YAML": b"  password: " + b"s" * 18,
            "UTF-16 key": google_key().decode().encode("utf-16"),
        }
        for kind, data in samples.items():
            with self.subTest(kind=kind):
                self.assertTrue(has_secret(data))

    def test_safe_content(self):
        samples = (
            b"GOOGLE_API_KEY=your_google_api_key_here\nANTHROPIC_API_KEY=\n",
            b"Use the environment variable ANTHROPIC_API_KEY to configure the client.",
            b'api_key = os.environ.get("ANTHROPIC_API_KEY")',
            b'page_token = response.get("nextPageToken")',
            b'page_token = next_page_token',
            b'token = credentials.token',
            b'with open(path) as token:\n    token.write(value)',
        )
        for data in samples:
            with self.subTest(data=data):
                self.assertFalse(has_secret(data))


class CredentialIndexTests(unittest.TestCase):
    def test_installer_is_idempotent_and_respects_existing_hooks(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            subprocess.run(["git", "init", "--quiet"], cwd=repo, env=env, check=True)
            hooks = repo / ".git" / "hooks"
            hooks.mkdir(exist_ok=True)
            scripts = repo / "scripts"
            scripts.mkdir()
            installer = scripts / "install_hooks.py"
            shutil.copyfile(SCRIPT.with_name(installer.name), installer)
            shutil.copyfile(SCRIPT, scripts / SCRIPT.name)

            def install():
                return subprocess.run(
                    [sys.executable, "-I", "-B", "-S", str(installer)],
                    cwd=repo, env=env, capture_output=True,
                )

            existing = hooks / "pre-push"
            existing.write_bytes(b"existing hook")
            self.assertNotEqual(install().returncode, 0)
            self.assertEqual(existing.read_bytes(), b"existing hook")
            self.assertFalse((hooks / "pre-commit").exists())
            existing.unlink()
            self.assertEqual(install().returncode, 0)
            self.assertEqual(install().returncode, 0)
            self.assertEqual((hooks / "gmail-agent-check.py").read_bytes(), SCRIPT.read_bytes())
            for name in ("pre-commit", "pre-push"):
                launcher = (hooks / name).read_bytes()
                self.assertIn(b'"' + name.encode() + b'"', launcher)
                self.assertNotIn(b"\r", launcher)

    def test_pre_commit_checks_index_and_redacts_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

            def git(*args):
                subprocess.run(
                    ["git", *args], cwd=repo, env=env, check=True, capture_output=True
                )

            def scan():
                return subprocess.run(
                    [sys.executable, "-I", "-B", "-S", str(SCRIPT), "pre-commit"],
                    cwd=repo,
                    env=env,
                    capture_output=True,
                    check=False,
                )

            git("init", "--quiet")
            safe_file = repo / "example.txt"
            safe_file.write_bytes(b"ordinary text\n")
            git("add", "--force", "--", safe_file.name)
            self.assertEqual(scan().returncode, 0)

            secret = google_key()
            safe_file.write_bytes(b"GOOGLE_API_KEY=" + secret + b"\n")
            git("add", "--force", "--", safe_file.name)
            safe_file.write_bytes(b"ordinary text\n")
            result = scan()
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(secret, result.stdout + result.stderr)

            git("add", "--force", "--", safe_file.name)
            self.assertEqual(scan().returncode, 0)

            unsafe_path = ".env.private-regression-test"
            (repo / unsafe_path).write_bytes(b"ordinary text\n")
            git("add", "--force", "--", unsafe_path)
            result = scan()
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(unsafe_path.encode(), result.stdout + result.stderr)


class CredentialPushTests(unittest.TestCase):
    @patch("scripts.check_credentials.git")
    def test_inspects_all_new_tips_and_skips_deletions(self, git):
        first, second, zero = b"a" * 40, b"b" * 40, b"0" * 40
        lines = [
            b"refs/heads/main " + first + b" refs/heads/main " + second,
            b"refs/tags/v1 " + second + b" refs/tags/v1 " + zero,
            b"(delete) " + zero + b" refs/heads/old " + first,
        ]
        self.assertEqual(push_objects(lines[-1:]), [])
        git.assert_not_called()
        git.return_value = first + b"\n" + second + b"\n"
        self.assertEqual(push_objects(lines), [first, second])
        self.assertEqual(set(git.call_args.kwargs["data"].splitlines()), {first, second})
        self.assertIn("--objects", git.call_args.args)
        with self.assertRaises(ValueError):
            push_objects([b"invalid hook input"])

    @patch("scripts.check_credentials.git")
    def test_history_even_when_tip_is_clean(self, git):
        tip, old = b"b" * 40, b"a" * 40
        for kind, data in [
            (b"blob", google_key()),
            (b"commit", b"message\n" + google_key()),
            (b"tag", b"notes\n" + google_key()),
            (b"tree", b"100644 safe\0" + bytes(20) + b"100644 .env\0" + bytes(20)),
        ]:
            with self.subTest(kind=kind):
                length = str(len(data)).encode()
                git.side_effect = [
                    tip + b"\n" + old + b"\n",
                    b"5\n" + length + b"\n",
                    tip + b" commit 5\nclean\n" + old + b" " + kind + b" " + length + b"\n" + data + b"\n",
                ]
                with self.assertRaises(Rejected) as caught:
                    scan(push_objects([b"HEAD " + tip + b" refs/heads/main " + b"0" * 40]))
                self.assertNotIn(google_key().decode(), str(caught.exception))

    @patch("scripts.check_credentials.git")
    def test_fails_closed_on_missing_data_or_oversized_history(self, git):
        oid = b"f" * 40
        git.return_value = b"67108865\n"
        with self.assertRaises(Rejected):
            scan([oid])
        git.side_effect = [b"15\n", oid + b" blob 15\ntruncated"]
        with self.assertRaises(ValueError):
            scan([oid])


if __name__ == "__main__":
    unittest.main()
