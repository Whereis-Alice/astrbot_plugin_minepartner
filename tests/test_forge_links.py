"""Dedicated game-port tests, using loopback, temporary certificates and a byte echo fixture."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

from minepartner import forge_link
from minepartner.dashboard import Dashboard
from minepartner.engine import ROOT, Engine
from minepartner.rooms import Peer
from minepartner.service import Service
from minepartner.settings import Refused, Settings

CONNECTOR = Path(os.environ.get("MINEPARTNER_FORGE_CONNECTOR", ROOT)) / "forge-connector.js"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def profile(name: str, port: int, route: str = "host") -> Settings:
    return Settings.from_dict(
        {
            "username": name,
            "transport": "forge",
            "forge_route": route,
            "host": "127.0.0.1",
            "port": port,
            "version": "1.20.1",
            "relay_port": free_port(),
        }
    )


class PairTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name)
        self.cfg = profile("Willow_42", 25568)

    @unittest.skipUnless(shutil.which("node"), "requires Node")
    async def test_connector_files(self):
        folder = self.home / "电脑 连接器"
        folder.mkdir()
        route = folder / "forge-ssh.json"
        route.write_text('{"mode":"loopback"}')
        server, pc = forge_link.issue(self.cfg)
        pc["relay_port"] = free_port()
        download = self.home / "下载的 forge-pc.json"

        async def cli(*args, success=True):
            proc = await asyncio.create_subprocess_exec(
                "node", str(CONNECTOR), args[0], str(folder), *args[1:], stdout=-1, stderr=-1
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), 6)
            self.assertEqual(proc.returncode, 0 if success else 1)
            output = (stdout + stderr).decode()
            for private in (pc["key"], pc["token"], server["gameLink"]["password"]):
                self.assertNotIn(private, output)
            return output

        self.assertIn("尚待导入", await cli("--check"))
        download.write_text(json.dumps(pc), encoding="utf-8-sig")
        self.assertIn("Willow_42", await cli("--import", str(download)))
        self.assertIn("未连接网络", await cli("--check"))
        trusted = folder / "forge-known-hosts"
        ssh = {"mode": "ssh", "host": "localhost", "port": 22, "user": "local"}
        route.write_text(json.dumps({**ssh, "knownHosts": str(trusted)}))
        await cli("--check", success=False)
        trusted.write_text("example.invalid ssh-ed25519 test-fixture", encoding="ascii")
        self.assertIn("未连接网络", await cli("--check"))
        for bad in [server, {**pc, "name": "invalid"}, {**pc, "key": "invalid"}, {**pc, "username": "a b"}]:
            download.write_text(json.dumps(bad))
            await cli("--import", str(download), success=False)
            self.assertEqual(json.loads((folder / "forge-pc.json").read_text()), pc)
        for bad in [
            {"mode": "wss", "url": "ws://127.0.0.1:1/minepartner"},
            {"mode": "ssh", "host": "localhost", "port": 22},
            {**ssh, "knownHosts": "relative/path"},
            {**ssh, "knownHosts": str(folder)},
            {**ssh, "knownHosts": str(trusted) + '"'},
            {**ssh, "knownHosts": str(trusted) + "%h"},
        ]:
            route.write_text(json.dumps(bad))
            await cli("--check", success=False)

    async def test_private_data_and_storage(self):
        cfg = self.cfg
        e = Engine(cfg, self.home, AsyncMock())
        self.addAsyncCleanup(e.shutdown)
        await e.initialize()
        self.assertIsNone(e.runner)
        with self.assertRaises(Refused):
            await e.start()
        with self.assertRaises(Refused):
            await e.rotate()
        first = await e.game_pair()
        self.assertEqual(list(first), ["server"])
        self.assertEqual(first["server"]["username"], cfg.username)
        self.assertNotIn(e.relay_secret, json.dumps(first))
        self.assertNotIn(e.pair["key"], json.dumps(first))
        self.assertNotIn(first["server"]["gameLink"]["identity"], e.key_file.read_text())
        self.assertNotIn(e.relay_secret, json.dumps(e.status()))
        self.assertFalse(forge_link.load(e.key_file, replace(cfg, username="willow_42")))
        self.assertFalse(forge_link.load(e.key_file, replace(cfg, port=25565)))
        self.assertEqual(forge_link.load(e.key_file, cfg), e.pair)
        with self.assertRaises(Refused):
            await e.game_pair(export=True)
        self.assertNotEqual((await e.game_pair())["server"], first["server"])

    async def test_autostart_does_not_lock_a_first_pair(self):
        for route in ("pc", "host"):
            cfg = replace(self.cfg, forge_route=route, auto_connect=True)
            engine = Engine(cfg, self.home / route, AsyncMock())
            self.addAsyncCleanup(engine.shutdown)
            await engine.initialize()
            self.assertFalse(engine.desired)
            self.assertIn("server", await engine.game_pair())
            self.assertFalse(engine.desired)

    async def test_route_keeps_world_and_switches_listener(self):
        cfg = self.cfg
        svc = Service(None, cfg, self.home, AsyncMock())
        self.addAsyncCleanup(svc.shutdown)
        e = svc.engine
        await e.initialize()
        panel = Dashboard(svc, AsyncMock())

        async def do(op, **args):
            return await panel.control({"op": op, "revision": panel.revision, **args})

        result = await do("pair_forge")
        token = e.relay_secret
        self.assertNotIn("pc", result)
        await do("save", settings={"forge_route": "pc"})
        self.assertIsNotNone(e.runner)
        self.assertEqual(cfg.world, e.cfg.world)
        self.assertEqual(token, e.relay_secret)
        pc = await do("export_pc")
        self.assertEqual(pc["pc"]["name"], result["server"]["gameLink"]["name"])
        self.assertNotEqual(pc["pc"]["token"], token)
        self.assertNotIn("server", pc)
        self.assertNotIn(e.relay_secret, json.dumps(panel.state()))
        await do("bookmark", name="电脑")
        await do("save", settings={"forge_route": "host"})
        self.assertIsNone(e.runner)
        self.assertEqual(pc["pc"]["token"], e.relay_secret)
        await do("select_profile", name="电脑")
        self.assertEqual(e.cfg.forge_route, "pc")
        self.assertEqual(pc["pc"]["token"], e.relay_secret)
        await do("save", settings={"username": "Elsewhere"})
        self.assertFalse(e.pair)
        self.assertFalse(e.relay_secret)
        with self.assertRaises(Refused):
            await do("export_pc")

    async def test_bad_route_and_direct_mixed_modes(self):
        with self.assertRaises(Refused):
            Settings.from_dict({"forge_route": "unknown"})
        for backend in ["local", "connector"]:
            cfg = replace(self.cfg, transport=backend)
            self.assertFalse(cfg.game_link)
            self.assertFalse(cfg.forge_host)
            e = Engine(cfg, self.home, AsyncMock())
            self.assertEqual(e.needs_listener, backend == "connector")
            with self.assertRaises(Refused):
                await e.game_pair()


@unittest.skipUnless(os.environ.get("MINEPARTNER_FORGE_CLASSPATH"), "build the Forge probe first")
class PortTest(unittest.IsolatedAsyncioTestCase):
    async def wait(self, ok, timeout=12):
        async with asyncio.timeout(timeout):
            while not ok():
                await asyncio.sleep(0.02)

    async def asyncSetUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name)
        self.clients = []
        self.secrets = []
        self.server = await asyncio.create_subprocess_exec(
            os.environ.get("MINEPARTNER_JAVA", "java"),
            "-cp",
            os.environ["MINEPARTNER_FORGE_CLASSPATH"],
            "org.minepartner.forge.PortProbe",
            stdin=-1,
            stdout=-1,
            stderr=-1,
        )
        self.addAsyncCleanup(self.finish)
        self.port = int(await asyncio.wait_for(self.server.stdout.readline(), 12))
        self.host = Service(
            None, profile("Willow_42", self.port), self.home / "a", AsyncMock(return_value=True)
        )
        self.pc = Service(
            None, profile("Nova", self.port, "pc"), self.home / "b", AsyncMock(return_value=True)
        )
        self.a, self.b = self.host.engine, self.pc.engine
        for client in (self.a, self.b):
            await client.initialize()
        self.one, self.two = await self.a.game_pair(), await self.b.game_pair()
        profiles = [r["server"] for r in (self.one, self.two)]
        self.secrets += [
            self.a.relay_secret,
            self.b.relay_secret,
            *(p["gameLink"]["password"] for p in profiles),
        ]
        self.server.stdin.write((json.dumps(profiles) + "\n").encode())
        await self.server.stdin.drain()
        self.assertEqual((await asyncio.wait_for(self.server.stdout.readline(), 10)).strip(), b"ready")

    async def finish(self):
        logs = []
        for pc in self.clients:
            if pc.returncode is None:
                pc.kill()
            logs.extend(await pc.communicate())
        for service in filter(None, [getattr(self, "host", None), getattr(self, "pc", None)]):
            await service.shutdown()
        if self.server.returncode is None:
            self.server.stdin.write(b"quit\n")
        try:
            logs.extend(await asyncio.wait_for(self.server.communicate(), 6))
        except TimeoutError:
            self.server.kill()
            logs.extend(await self.server.communicate())
            self.fail("probe did not terminate")
        for key in self.secrets:
            self.assertNotIn(key.encode(), b"".join(logs))
        self.assertEqual(self.server.returncode, 0)

    async def launch(self, *, fake_ssh=False):
        self.assertTrue(shutil.which("node"))
        (self.home / "forge-pc.json").write_text(json.dumps(self.two["pc"]))
        (self.home / "forge-ssh.json").write_text('{"mode":"loopback"}')
        cmd = ["node", str(CONNECTOR), "--start", str(self.home)]
        if fake_ssh:
            cmd = ["node", str(Path(__file__).with_name("stdio-bridge.cjs")), str(CONNECTOR), str(self.home)]
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=-1, stderr=-1)
        self.clients.append(proc)
        await self.wait(lambda: self.b.socket is not None or proc.returncode is not None)
        self.assertIsNone(proc.returncode)
        return proc

    async def test_mixed_engines(self):
        a, b = self.a, self.b
        receipt = []
        a.on_task_event = lambda ev, data: receipt.append(("a", ev, data))
        b.on_task_event = lambda ev, data: receipt.append(("b", ev, data))
        await self.launch()
        await asyncio.gather(a.start(), b.start())
        self.assertEqual((a.state["name"], b.state["name"]), ("Willow_42", "Nova"))
        # Two real Engine instances share request ids and even the same job id. Nothing may cross.
        queries = await asyncio.gather(*(e.rpc("query", item=f"石头{i}") for i in range(24) for e in [a, b]))
        for i, reply in enumerate(queries):
            self.assertEqual(reply["bot"], ["Willow_42", "Nova"][i % 2])
            self.assertEqual(reply["query"]["item"], f"石头{i // 2}")
        await asyncio.gather(*(e.submit_action(1, id="same", actions=[{"op": "wave"}]) for e in (a, b)))
        self.assertEqual(
            sorted((a, ev, d["bot"]) for a, ev, d in receipt),
            [("a", "result", "Willow_42"), ("b", "result", "Nova")],
        )
        await a.disconnect()
        self.assertTrue(b.online)
        self.assertTrue(await b.rpc("stop", hard=True))
        await a.start()
        self.assertTrue(a.online)
        await b.disconnect()
        self.assertTrue(a.online)
        self.assertTrue((await b.start())["state"]["online"])

    async def test_mixed_qq_room_actions_and_early_receipts(self):
        await self.launch(fake_ssh=True)
        await asyncio.gather(self.a.start(), self.b.start())

        async def ask(service, player, uuid, phrase, expected, answer):
            name = service.cfg.username
            peer = Peer(
                f'["unit","group","{name}"]', f"unit:GroupMessage:{name}", "aiocqhttp", "42", player, False
            )
            service.rooms.request(peer)
            service.rooms.approve(peer.room)
            code = service.rooms.issue(peer, player, uuid)
            service.rooms.confirm(peer, code)
            consumed, _, _ = await service.qq(peer, name + "，" + phrase, "same-message")
            self.assertTrue(consumed)
            await self.wait(lambda: service.send.await_count > 0)
            self.assertIsNone(service.job)
            self.assertEqual((await service.engine.rpc("query"))["lastPlan"], expected)
            service.send.assert_awaited_once_with(peer.umo, "[旅伴] " + name + " " + answer)
            record = await service.receipts(peer)
            self.assertIn("已完成", record)
            self.assertIn(f"第 {len(expected)}/{len(expected)} 步", record)

        await asyncio.gather(
            ask(self.host, "Steve", "2" * 32, "进屋", [{"op": "enter"}], "已进屋"),
            ask(
                self.pc,
                "Alex",
                "1" * 32,
                "先跟着我进屋，然后去右键床重新设置重生点",
                [{"op": "enter", "player": "Alex", "uuid": "1" * 32}, {"op": "bedspawn"}],
                "已设置重生点",
            ),
        )

        for service, phrase, answer in (
            (self.host, "走出去", "已到室外"),
            (self.pc, "清理一下背包", "已整理背包，腾出 12 格，剩余空位 26 格"),
        ):
            service.send.reset_mock()
            name = service.cfg.username
            peer = Peer(
                f'["unit","group","{name}"]', f"unit:GroupMessage:{name}", "aiocqhttp", "42", "玩家", False
            )
            consumed, _, _ = await service.qq(peer, name + "，" + phrase, "different-message")
            self.assertTrue(consumed)
            await self.wait(lambda service=service: service.send.await_count > 0)
            self.assertIsNone(service.job)
            service.send.assert_awaited_once_with(peer.umo, "[旅伴] " + name + " " + answer)
            self.assertIn(answer, await service.receipts(peer))

    async def test_manual_dismiss_and_rejoin(self):
        await self.launch()
        for e in self.a, self.b:
            await e.start()
            self.server.stdin.write(("dismiss " + e.cfg.username + "\n").encode())
            await self.server.stdin.drain()
            await self.wait(lambda e=e: not e.online)
            self.assertFalse(e.desired)
            self.assertTrue((await e.start())["state"]["online"])
            self.assertEqual((await e.rpc("query"))["bot"], e.cfg.username)

    async def test_stdio_ssh_path_without_real_ssh(self):
        await self.b.start()
        self.assertTrue(self.b.desired)
        await self.launch(fake_ssh=True)
        await self.wait(lambda: self.b.online)
        self.assertEqual((await self.b.rpc("query", item="右键床"))["query"]["item"], "右键床")
        await self.b.disconnect()
        self.assertTrue((await self.b.start())["state"]["online"])

    @unittest.skipUnless(os.environ.get("MINEPARTNER_LONG_LINK"), "optional idle heartbeat check")
    async def test_idle_connections(self):
        await self.launch(fake_ssh=True)
        await asyncio.gather(self.a.start(), self.b.start())
        sockets = (self.a.socket, self.b.socket)
        await asyncio.sleep(47)
        for e, old in zip((self.a, self.b), sockets, strict=True):
            self.assertTrue(e.online)
            self.assertIs(old, e.socket)
            self.assertEqual((await e.rpc("query"))["bot"], e.cfg.username)

    async def test_disconnect_reconnect_no_action_replay(self):
        a, b = self.a, self.b
        await self.launch()
        await asyncio.gather(a.start(), b.start())
        await b.submit_action(1, id="once", actions=[{"op": "wave"}])
        self.server.stdin.write(b"Nova\n")
        await self.server.stdin.drain()
        await self.wait(lambda: not b.online)
        self.assertTrue(a.online)
        await self.wait(lambda: b.online)
        self.assertEqual((await b.rpc("query"))["actions"], 1)
        self.server.stdin.write(b"Willow_42\n")
        await self.server.stdin.drain()
        await self.wait(lambda: not a.online)
        self.assertTrue(b.online)
        await self.wait(lambda: a.online)
        self.assertEqual((await a.rpc("query"))["actions"], 1)
        self.assertTrue(b.online)

    async def _rejected_connections(self):
        a, b = self.a, self.b
        for patch in (
            {},  # A second controller cannot displace an already connected one.
            {"key": b.pair["key"], "cert": b.pair["cert"]},
            {"name": b.pair["name"]},
            {"name": "f" * 32 + ".minepartner.invalid"},
        ):
            with self.assertRaises((Refused, OSError, ValueError)):
                stream = await forge_link.ForgeStream.open(a.home, a.cfg, {**a.pair, **patch})
                try:
                    await stream.receive_json()
                finally:
                    await stream.close()

    async def test_pin_unknown_route_duplicate_and_player_bytes(self):
        a = self.a
        await a.start()
        if os.name == "nt":
            # Windows Proactor can raise WSAECONNRESET in shutdown() after a deliberate
            # handshake rejection, leaving an unclosed socket. Only the rejected clients
            # use a selector. The active engine and subprocesses stay on the default loop.
            def refuse():
                with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                    runner.run(self._rejected_connections())

            await asyncio.to_thread(refuse)
        else:
            await self._rejected_connections()
        self.assertTrue(await a.rpc("stop"))
        for data in [b"\xfe", b"\x16\x00" + b"A" * 21, b"\x0e\x00\xfb\x05example", b"\x01\x00"]:
            reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
            try:
                for byte in data:
                    writer.write(bytes([byte]))
                    await writer.drain()
                    await asyncio.sleep(0.002)
                self.assertEqual(await asyncio.wait_for(reader.readexactly(len(data)), 2), data)
            finally:
                writer.close()
                await writer.wait_closed()
        self.assertTrue(a.online)
