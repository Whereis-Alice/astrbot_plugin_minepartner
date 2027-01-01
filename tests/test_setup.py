"""Exercise the connector wizard against an isolated, temporary copy."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import tempfile
import unittest
from pathlib import Path

from minepartner.engine import ROOT


@unittest.skipUnless(shutil.which("node"), "Node.js required")
class PairingTest(unittest.IsolatedAsyncioTestCase):
    async def test_pair(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)
            connector = Path(os.environ.get("MINEPARTNER_TEST_CONNECTOR", ROOT))
            for filename in ("pair.js", "connector.js", "safety.js"):
                shutil.copyfile(connector / filename, path / filename)
            key = secrets.token_urlsafe(32)
            proc = await asyncio.create_subprocess_exec(
                "node", "pair.js", cwd=path, stdin=-1, stdout=-1, stderr=-1
            )
            try:
                async with asyncio.timeout(10):
                    prompts = b""
                    for answer in ("", "mc.example.org", "25570", "Scout", "microsoft", key):
                        prompts += await proc.stdout.readuntil(
                            ("隐藏） " if answer == key else "] ").encode()
                        )
                        proc.stdin.write(answer.encode() + b"\n")
                        await proc.stdin.drain()
                    await proc.wait()
                    prompts += await proc.stdout.read()
                    self.assertNotIn(key.encode(), prompts + await proc.stderr.read())
                    self.assertEqual(proc.returncode, 0)
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
                proc.stdin.close()
            data_file = path / "connector.json"
            cfg = json.loads(data_file.read_text("utf-8"))
            self.assertEqual(cfg["host"], "mc.example.org")
            self.assertEqual(cfg["url"], "ws://127.0.0.1:28746/minepartner")
            self.assertEqual(cfg["auth"], "microsoft")
            self.assertEqual(cfg["port"], 25570)
            self.assertFalse(cfg["allow_commands"] or cfg["allow_storage"])
            self.assertTrue(secrets.compare_digest(cfg["token"], key))
            if os.name != "nt":
                self.assertEqual(data_file.stat().st_mode & 0o777, 0o600)
            again = await asyncio.create_subprocess_exec(
                "node", "pair.js", cwd=path, stdin=-1, stdout=-1, stderr=-1
            )
            _, error = await again.communicate()
            self.assertEqual(again.returncode, 1)
            self.assertIn("已有 connector.json", error.decode())
            self.assertEqual(cfg, json.loads(data_file.read_text("utf-8")))
