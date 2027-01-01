"""Real Mineflayer and simulator, with no actual Minecraft server, QQ or provider.

For a split-package check, set MINEPARTNER_TEST_CONNECTOR to the unpacked
MinePartner-Connector directory, with its own installed dependencies.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import socket
import tempfile
import unittest
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from minepartner.engine import ROOT, Engine
from minepartner.rooms import Peer
from minepartner.service import Service
from minepartner.settings import Refused, Settings


async def wait_for(fn, seconds=12):
    async with asyncio.timeout(seconds):
        while not fn():
            await asyncio.sleep(0.05)
        return fn()


@unittest.skipUnless(shutil.which("node") and (ROOT / "node_modules").is_dir(), "install engine first")
class WireTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.events = []
        self.packets = []

    async def _reader(self, server):
        while line := await server.stdout.readline():
            self.packets.append(json.loads(line))

    async def _finish(self, proc):
        if proc.returncode is None:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                proc.kill()
                await proc.wait()

    async def _inject(self, op, text):
        self.server.stdin.write((json.dumps({"op": op, "text": text}) + "\n").encode())
        await self.server.stdin.drain()

    async def _exercise(self, version, connector=False, autodetect=False):
        async def receive(kind, data):
            self.events.append((kind, data))

        self.server = server = await asyncio.create_subprocess_exec(
            "node", "test/fixture.js", version, cwd=ROOT, stdin=-1, stdout=-1
        )
        self.addAsyncCleanup(self._finish, server)
        reader = asyncio.create_task(self._reader(server))
        self.addCleanup(reader.cancel)
        await wait_for(lambda: self.packets)
        port = self.packets[0]["port"]
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            relay = sock.getsockname()[1]
        cfg = Settings(
            host="127.0.0.1",
            port=port,
            version="" if autodetect else version,
            reconnect=False,
            paper_channel=True,
            transport="connector" if connector else "local",
            relay_port=relay,
        )
        e = Engine(cfg, self.home, receive)
        self.addAsyncCleanup(e.shutdown)
        await e.initialize()
        self.assertFalse(e.desired)
        if connector:
            secret = await e.rotate()
            path = self.home / "connector.json"
            target = cfg.engine()
            if autodetect:
                # Serve the selected world from a secondary saved target.
                target = {**target, "host": "different.example.org", "targets": [cfg.engine()]}
            path.write_text(
                json.dumps({**target, "token": secret, "url": f"ws://127.0.0.1:{relay}/minepartner"}),
                "utf-8",
            )
            connector_root = Path(os.environ.get("MINEPARTNER_TEST_CONNECTOR", ROOT)).resolve()
            self.assertTrue((connector_root / "connector.js").is_file(), "Missing standalone connector")
            child = await asyncio.create_subprocess_exec(
                "node", "connector.js", str(path), cwd=connector_root, stdin=-1, stdout=-1
            )
            self.addAsyncCleanup(self._finish, child)
            await wait_for(lambda: e.socket)
            self.assertTrue(e.status()["provision"])
            self.assertTrue(e.status()["smart_work"])
        try:
            await e.start()
            await wait_for(lambda: e.online or not e.active)
            self.assertTrue(e.online, e.reason)
            self.assertEqual(e.state["version"], version)
            self.assertEqual((await e.rpc("query", op="locatePlayer", player="Alex"))["name"], "Alex")
            self.assertEqual((await e.rpc("query", op="preview", item="cabin"))["size"], [5, 4, 5])
            site = await e.rpc("query", op="site", name="cabin", pos=[6, 64, 8])
            self.assertEqual(site["remaining"], 71)
            self.assertEqual(site["grounded"], 15)
            self.assertEqual(site["missing"]["glass"], 3)
            self.assertFalse(any("put" in p for p in self.packets))
            await wait_for(lambda: any("registration" in p for p in self.packets))
            sample = await e.rpc("query", op="observe")
            self.assertIn("Alex", [e[0] for e in sample["entities"]])
            stock = await e.rpc("query", op="supplies", item="cabin")
            self.assertEqual(stock["missing"]["oak_log"], 12)
            await self._inject("player", "你好！")
            await self._inject("dm", "私信测试")
            await self._inject("paper", "适配通道")
            await wait_for(lambda: len([x for x in self.events if x[0] == "chat"]) == 3, 3)
            received = [(v["text"], v["private"]) for k, v in self.events if k == "chat"]
            self.assertEqual(received, [("你好！", False), ("私信测试", True), ("适配通道", True)])
            await e.rpc("say", text="来自 QQ 的消息")
            await e.rpc(
                "say", text="丢弃排队私信", scope="gone", to="Alex", uuid="00000001222233334444555555555555"
            )
            await e.rpc("discard", scope="gone")
            with self.assertRaises(Refused):
                await e.rpc("say", text="不会发送", to="Alex", uuid="9" * 32)
            await e.rpc("say", text="私信回复", to="Alex", uuid="00000001222233334444555555555555")
            await wait_for(lambda: any("私信回复" in p.get("command", "") for p in self.packets), 4)
            self.assertIn({"public": "来自 QQ 的消息"}, self.packets)
            self.assertNotIn("丢弃排队私信", str(self.packets))
            await e.rpc("action", id="escort", actions=[{"op": "follow", "player": "Alex"}])
            await wait_for(lambda: any(k == "result" and d["id"] == "escort" for k, d in self.events), 2)
            self.assertTrue(next(d["ok"] for k, d in self.events if k == "result" and d["id"] == "escort"))
            await wait_for(lambda: any("moved" in p for p in self.packets), 6)
            await e.rpc("stop", hard=True)
            self.assertTrue((await e.rpc("state"))["suspended"])
            await e.rpc("action", id="build", actions=[{"op": "build", "name": "cabin"}])
            await wait_for(lambda: any(k == "result" and d["id"] == "build" for k, d in self.events), 3)
            self.assertIn(
                "缺少材料", next(d["detail"] for k, d in self.events if k == "result" and d["id"] == "build")
            )
            if not connector:
                await self._inject("raw", "")
                for _ in range(25):
                    if (await e.rpc("query", op="inventory")).get("oak_log"):
                        break
                    await asyncio.sleep(0.05)
                stock = await e.rpc("query", op="supplies", item="cabin")
                self.assertEqual(stock["summary"], [["oak_planks", 32]])
                self.assertFalse(stock["missing"])
                await e.rpc("action", id="prepare", actions=[{"op": "prepare", "name": "cabin"}])
                await wait_for(
                    lambda: any(k == "result" and d["id"] == "prepare" for k, d in self.events), 25
                )
                prepared = next(d for k, d in self.events if k == "result" and d["id"] == "prepare")
                self.assertTrue(prepared["ok"], prepared["detail"])
                self.assertEqual(
                    sum(p.get("count", 0) for p in self.packets if p.get("produced") == "oak_planks"), 32
                )
                self.assertEqual((await e.rpc("query", op="inventory")).get("oak_planks"), 32)
                await self._inject("supply", "")
                for _ in range(25):
                    if (await e.rpc("query", op="inventory")).get("oak_log"):
                        break
                    await asyncio.sleep(0.05)
                instruction = {"op": "build", "name": "cabin", "pos": [6, 64, 8]}
                await e.rpc("action", id="first", actions=[instruction])
                await wait_for(lambda: len([p for p in self.packets if "put" in p]) >= 12, 50)
                await e.rpc("stop", hard=True)
                await wait_for(lambda: any(k == "result" and d["id"] == "first" for k, d in self.events), 4)
                checkpoint = next(d for k, d in self.events if k == "result" and d["id"] == "first")
                self.assertEqual(checkpoint["origin"], instruction["pos"])
                self.assertTrue(checkpoint["cancelled"])
                await asyncio.sleep(0.3)
                count = sum("put" in p for p in self.packets)
                await asyncio.sleep(0.65)
                self.assertEqual(sum("put" in p for p in self.packets), count)
                self.assertTrue((await e.rpc("state"))["suspended"])
                await e.rpc("action", id="cabin", actions=[instruction])
                await wait_for(lambda: any(k == "result" and d["id"] == "cabin" for k, d in self.events), 210)
                finish = next(d for k, d in self.events if k == "result" and d["id"] == "cabin")
                self.assertTrue(finish["ok"], finish["detail"])
                self.assertFalse(any("dug" in p for p in self.packets), "construction must not dig shortcuts")
                blocks = {p["pos"]: p["put"] for p in self.packets if "put" in p}
                expected = {}
                drawing = json.loads((ROOT / "blueprints.json").read_text("utf8"))["cabin"]
                for y, layer in enumerate(drawing["layers"]):
                    for z, row in enumerate(layer):
                        for x, letter in enumerate(row):
                            if letter != ".":
                                expected[str((6 + x, 64 + y, 8 + z))] = drawing["palette"][letter]
                self.assertEqual(len(blocks), 71)
                self.assertEqual(blocks, expected)
            await self._inject("kick", "")
            await wait_for(lambda: not e.online)
            self.assertFalse(e.desired)
        except Exception:
            print([p["pos"] for p in self.packets if "put" in p])
            print("fixture", version, self.packets[:10] + self.packets[-6:], self.events[:12], e.status())
            raise
        finally:
            await e.disconnect()

    async def structure(self, name):
        async def receive(kind, data):
            self.events.append((kind, data))

        server = self.server = await asyncio.create_subprocess_exec(
            "node", "test/fixture.js", "1.20.4", cwd=ROOT, stdin=-1, stdout=-1
        )
        self.addAsyncCleanup(self._finish, server)
        reader = asyncio.create_task(self._reader(server))
        self.addCleanup(reader.cancel)
        await wait_for(lambda: self.packets, 18)
        cfg = Settings(host="127.0.0.1", port=self.packets[0]["port"], version="1.20.4", reconnect=False)
        e = Engine(cfg, self.home, receive)
        self.addAsyncCleanup(e.shutdown)
        await e.initialize()
        await e.start()
        await wait_for(lambda: e.online, 18)
        await self._inject("supply", "")
        for _ in range(25):
            if (await e.rpc("query", op="inventory")).get("oak_log"):
                break
            await asyncio.sleep(0.05)
        design = json.loads((ROOT / "blueprints.json").read_text("utf8"))[name]
        x0, z0 = 8 - len(design["layers"][0][0]) // 2, 7 if name != "bridge" else 5
        expected = {}
        for y, layer in enumerate(design["layers"]):
            for z, row in enumerate(layer):
                for x, c in enumerate(row):
                    if c != ".":
                        expected[str((x + x0, 64 + y, z + z0))] = design["palette"][c]
        await e.rpc("action", id=name, actions=[{"op": "build", "name": name, "pos": [x0, 64, z0]}])
        try:
            await wait_for(lambda: any(k == "result" or k == "end" for k, d in self.events), 195)
        finally:
            final_state = e.state.copy()
            await e.shutdown()
            actual = {p["pos"]: p["put"] for p in self.packets if "put" in p}
            if actual != expected:
                print(
                    name,
                    len(actual),
                    "missing",
                    [key for key in expected if key not in actual][:14],
                    self.events[-2:],
                    final_state.get("pos"),
                    flush=True,
                )
        self.assertEqual(actual, expected)
        self.assertFalse(any("dug" in p for p in self.packets))
        self.assertTrue(next(d["ok"] for k, d in self.events if k == "result"))

    @unittest.skipUnless(os.environ.get("MINEPARTNER_STRUCTURES"), "optional full construction matrix")
    async def test_structures(self):
        names = os.environ["MINEPARTNER_STRUCTURES"]
        for name in (
            ["wall", "camp", "pavilion", "bridge", "tower", "cabin"] if names == "all" else names.split(",")
        ):
            with self.subTest(name=name):
                self.events.clear()
                self.packets.clear()
                try:
                    await self.structure(name)
                finally:
                    await self._finish(self.server)

    async def test_qq_identity_guard_mining_reconnect(self):
        """Exercise the actual router, engine RPC, Java packets and reconnect loop together."""
        self.server = await asyncio.create_subprocess_exec(
            "node", "test/fixture.js", "1.20.4", cwd=ROOT, stdin=-1, stdout=-1
        )
        self.addAsyncCleanup(self._finish, self.server)
        reader = asyncio.create_task(self._reader(self.server))
        self.addCleanup(reader.cancel)
        await wait_for(lambda: self.packets, 20)
        cfg = Settings(host="127.0.0.1", port=self.packets[0]["port"], version="1.20.4", max_calls_hour=0)
        send = AsyncMock(return_value=True)
        ctx = SimpleNamespace(llm_generate=AsyncMock())
        service = Service(ctx, cfg, self.home, send)
        self.addAsyncCleanup(service.shutdown)
        await service.initialize()
        engine = service.engine
        await engine.start()
        await wait_for(lambda: engine.online)
        group = Peer('["test","group","party"]', "test:GroupMessage:party", "aiocqhttp", "one", "橡果", False)
        dm = Peer('["test","dm","one"]', "test:FriendMessage:one", "aiocqhttp", "one", "橡果", True)
        for i, peer in enumerate([group, dm]):
            await service.qq(peer, "/mp apply", "apply")
            service.rooms.approve(peer.room)
            await service.qq(peer, "/mp bind Alex", "bind")

            def codes():
                return [p["command"] for p in self.packets if "/mp confirm " in p.get("command", "")]

            await wait_for(lambda index=i: len(codes()) > index)
            self.assertTrue(codes()[-1].startswith(("tell Alex ", "msg Alex ", "w Alex ")))
            code = re.search(r"/mp confirm (\d{6})", codes()[-1])[1]
            await service.qq(peer, "/mp confirm " + code, "confirm")
            self.assertEqual(service.rooms.link(peer).player, "Alex")
            self.assertNotIn(code, str(service.journal.lines))
        await self._inject("player", "大家好")
        await self._inject("dm", "状态")
        await wait_for(lambda: send.await_count >= 3)
        self.assertEqual(
            [c.args[1] for c in send.await_args_list if c.args[0] == group.umo], ["[MC] 橡果（Alex）：大家好"]
        )
        self.assertNotIn("大家好", str(service.journal.lines[dm.room]))
        await service.qq(dm, "#mc 只给你", "private")
        await service.qq(group, "#mc 大家一起", "public")
        await wait_for(lambda: any("大家一起" in p.get("public", "") for p in self.packets))
        self.assertFalse(any("只给你" in p.get("public", "") for p in self.packets))
        self.assertTrue(any("只给你" in p.get("command", "") for p in self.packets))
        await self._inject("resource", "oak_log 8 64 7")
        await self._inject("supply", "")
        await wait_for(lambda: engine.state.get("inventory", {}).get("iron_axe"))
        await service.qq(group, "/mp 砍1根橡木原木", "mine")
        await wait_for(lambda: service.job is None, 20)
        self.assertIn({"dug": "(8, 64, 7)", "tool": "iron_axe"}, self.packets, str(service.notes))
        await self._inject("player", "MinePartner，保护我")
        await wait_for(lambda: (engine.state.get("escort") or {}).get("mode") == "guard")
        await wait_for(lambda: any("moved" in p for p in self.packets))
        await self._inject("mob", "zombie 13.5 7.5")
        await self._inject("hurt", "")
        await wait_for(lambda: any("你还好吗" in p.get("public", "") for p in self.packets), 5)
        await wait_for(lambda: any("attack" in p for p in self.packets), 10)
        self.assertEqual({p["attack"] for p in self.packets if "attack" in p}, {13})
        await self._inject("player", "MinePartner，急停")
        await wait_for(lambda: engine.state.get("suspended"))
        attacked = sum("attack" in p for p in self.packets)
        await asyncio.sleep(0.85)
        self.assertEqual(sum("attack" in p for p in self.packets), attacked)
        await self._inject("clearMob", "")
        await service.qq(group, "/mp follow", "restart")
        await wait_for(lambda: engine.state.get("escort"))
        session = engine.session
        await self._inject("kick", "")
        await wait_for(lambda: not engine.online)
        self.assertIsNone(service.owner)
        self.assertTrue(engine.desired)
        await wait_for(lambda: engine.online and engine.session > session, 22)
        self.assertFalse(engine.state.get("escort"))
        self.assertFalse(engine.state.get("task"))
        self.assertTrue(service.rooms.link(group))
        ctx.llm_generate.assert_not_called()
        await engine.disconnect()
        self.assertFalse(engine.desired)

    async def test_woodland_qq_followup_mixed_planks_and_claim_denial(self):
        self.server = await asyncio.create_subprocess_exec(
            "node", "test/fixture.js", "1.20.4", cwd=ROOT, stdin=-1, stdout=-1
        )
        self.addAsyncCleanup(self._finish, self.server)
        reader = asyncio.create_task(self._reader(self.server))
        self.addCleanup(reader.cancel)
        await wait_for(lambda: self.packets, 20)
        cfg = Settings(host="127.0.0.1", port=self.packets[0]["port"], version="1.20.4", max_calls_hour=0)
        peer = Peer(
            '["test","group","woods"]', "test:GroupMessage:woods", "aiocqhttp", "one", "橡果", False, True
        )
        send = AsyncMock(return_value=True)
        ctx = SimpleNamespace(llm_generate=AsyncMock())
        service = Service(ctx, cfg, self.home, send)
        self.addAsyncCleanup(service.shutdown)
        await service.initialize()
        engine = service.engine
        await engine.start()
        await wait_for(lambda: engine.online)
        await service.qq(peer, "/mp apply", "apply")
        code = service.rooms.issue(peer, "Alex", "00000001222233334444555555555555")
        await service.qq(peer, "/mp confirm " + code, "confirm")
        for block in (
            "oak_log 8 64 4",
            "birch_log 10 64 6",
            "birch_leaves 10 65 6",
            "spruce_log 6 64 7",
            "spruce_leaves 6 65 7",
        ):
            await self._inject("resource", block)
        await self._inject("forest", "")
        await wait_for(lambda: engine.state.get("inventory", {}).get("iron_axe"))
        _, first, _ = await service.qq(peer, "/mp 做八块木板材料够吗？", "estimate")
        self.assertIn("logs ×2", first)
        await service.qq(peer, "/mp 帮我砍两根木头", "timber")
        await wait_for(lambda: service.job is None, 20)
        self.assertEqual(
            {p["dug"] for p in self.packets if "dug" in p}, {"(10, 64, 6)", "(6, 64, 7)"}, str(service.notes)
        )
        await wait_for(lambda: any("净增加 2" in c.args[1] for c in send.await_args_list))
        _, next_report, _ = await service.qq(peer, "/mp 那现在木头够了吗？", "recheck")
        self.assertIn("材料和工作台条件符合", next_report)
        self.assertIn("birch_planks ×4", next_report)
        self.assertIn("spruce_planks ×4", next_report)
        self.assertFalse(any("produced" in p for p in self.packets))
        await service.qq(peer, "/mp 合成八块木板", "planks")
        await wait_for(lambda: service.job is None, 20)
        self.assertCountEqual(
            [p["produced"] for p in self.packets if "produced" in p],
            ["birch_planks", "spruce_planks"],
            str(service.notes),
        )
        stock = await engine.rpc("query", op="inventory")
        self.assertEqual(stock.get("birch_planks"), 4)
        self.assertEqual(stock.get("spruce_planks"), 4)
        await self._inject("denyDig", "")
        await service.qq(peer, "/mp 砍1根橡木原木", "protected")
        await wait_for(lambda: any("refused" in p for p in self.packets), 10)
        await wait_for(lambda: service.job is None, 10)
        await wait_for(lambda: any("未确认采掘" in c.args[1] for c in send.await_args_list))
        self.assertNotIn("(8, 64, 4)", [p.get("dug") for p in self.packets])
        ctx.llm_generate.assert_not_called()

    async def test_ambient_dusk_and_reply_without_follow_or_player_prompt(self):
        self.server = await asyncio.create_subprocess_exec(
            "node", "test/fixture.js", "1.20.4", cwd=ROOT, stdin=-1, stdout=-1
        )
        self.addAsyncCleanup(self._finish, self.server)
        reader = asyncio.create_task(self._reader(self.server))
        self.addCleanup(reader.cancel)
        await wait_for(lambda: self.packets, 20)
        cfg = Settings(
            host="127.0.0.1",
            port=self.packets[0]["port"],
            version="1.20.4",
            scene_provider="dusk",
            chat_provider="social",
            scene_calls_hour=1,
        )
        peer = Peer(
            '["demo","group","demo"]', "demo:GroupMessage:demo", "aiocqhttp", "one", "小树", False, True
        )
        persona = {"name": "林间", "prompt": "住在树林里的萤火虫"}
        pm = SimpleNamespace(
            personas_v3=[persona], resolve_selected_persona=AsyncMock(return_value=("林间", persona, False))
        )
        model = AsyncMock(
            side_effect=[
                SimpleNamespace(completion_text="天黑了，今晚在哪儿落脚？"),
                SimpleNamespace(completion_text='{"say":"好啊，就住树屋吧。","actions":[{"op":"attack"}]}'),
            ]
        )
        ctx = SimpleNamespace(llm_generate=model, persona_manager=pm)
        send = AsyncMock(return_value=True)
        svc = Service(ctx, cfg, self.home, send)
        self.addAsyncCleanup(svc.shutdown)
        await svc.initialize()
        await svc.engine.start()
        await wait_for(lambda: svc.engine.online)
        await svc.qq(peer, "/mp apply", "apply")
        code = svc.rooms.issue(peer, "Alex", "00000001222233334444555555555555")
        await svc.qq(peer, "/mp confirm " + code, "confirm")
        await self._inject("time", "1000")
        await svc.qq(peer, "/mp 来我这", "meet")
        await wait_for(lambda: (svc.engine.state.get("escort") or {}).get("mode") == "nearby")
        await asyncio.sleep(15.2)
        model.assert_not_called()
        await self._inject("time", "13700")
        await wait_for(lambda: any("天黑了" in p.get("public", "") for p in self.packets), 10)
        # Game packets and the adapter notification have independent consumers.
        await wait_for(lambda: any("天黑了" in c.args[1] for c in send.await_args_list), 4)
        self.assertEqual(sum("天黑了" in c.args[1] for c in send.await_args_list), 1)
        await self._inject("player", "住在树屋吧")
        await wait_for(lambda: any(p.get("public") == "好啊，就住树屋吧。" for p in self.packets))
        self.assertEqual([c.kwargs["chat_provider_id"] for c in model.await_args_list], ["dusk", "social"])
        self.assertEqual(svc.brain.usage()["scene_hour"], 1)
        self.assertEqual(svc.companion.stats["followup"], 1)
        self.assertEqual(svc.ticket, 1)
        self.assertFalse(svc.job)
        self.assertFalse(any("attack" in p for p in self.packets))
        self.assertIn("住在树林里的萤火虫", model.await_args.kwargs["system_prompt"])

    async def test_persona_to_design_and_confirmed_command(self):
        """Use a deterministic model with real Java wire packets for the entire action path."""
        self.server = await asyncio.create_subprocess_exec(
            "node", "test/fixture.js", "1.21.1", cwd=ROOT, stdin=-1, stdout=-1
        )
        self.addAsyncCleanup(self._finish, self.server)
        reader = asyncio.create_task(self._reader(self.server))
        self.addCleanup(reader.cancel)
        await wait_for(lambda: self.packets, 20)
        cfg = Settings(
            host="127.0.0.1",
            port=self.packets[0]["port"],
            version="1.21.1",
            build_provider="builder",
            chat_provider="actor",
            plan_provider="planner",
            allow_commands=True,
            confirm_commands=True,
            paper_channel=True,
            max_calls_hour=4,
        )
        peer = Peer(
            '["demo","group","demo"]', "demo:GroupMessage:demo", "aiocqhttp", "someone", "小树", False, True
        )
        prompts = []

        async def model(**kwargs):
            name = kwargs["chat_provider_id"]
            prompts.append((name, kwargs["system_prompt"], json.loads(kwargs["prompt"])))
            result = {
                "builder": {
                    "say": "我来搭两级台阶",
                    "actions": [
                        {
                            "op": "design",
                            "pos": [7, 64, 8],
                            "design": {
                                "palette": {"A": "oak_planks", "B": "cobblestone"},
                                "layers": [["AB"], [".B"]],
                            },
                        }
                    ],
                },
                "planner": {"actions": [{"op": "command", "text": "weather clear"}]},
            }
            reply = (
                json.dumps({"say": "你好呀，小树", "actions": [{"op": "stay"}]})
                if name == "actor"
                else json.dumps(result[name])
            )
            return SimpleNamespace(completion_text=reply, usage=SimpleNamespace(total=82))

        personas = SimpleNamespace(
            resolve_selected_persona=AsyncMock(return_value=("林间", {"prompt": "住在树林里的萤火虫"}, False))
        )
        ctx = SimpleNamespace(llm_generate=model, persona_manager=personas)
        send = AsyncMock(return_value=True)
        service = Service(ctx, cfg, self.home, send)
        self.addAsyncCleanup(service.shutdown)
        await service.initialize()
        await service.engine.start()
        await wait_for(lambda: service.engine.online)
        await service.qq(peer, "/mp apply", "apply")
        code = service.rooms.issue(peer, "Alex", "00000001222233334444555555555555")
        await service.qq(peer, "/mp confirm " + code, "confirm")
        await self._inject("supply", "")
        await wait_for(lambda: service.engine.state.get("inventory", {}).get("oak_planks"))
        await self._inject("bridge_group", "林间，你好")
        await wait_for(lambda: any(p.get("public") == "你好呀，小树" for p in self.packets))
        self.assertFalse(service.auto_paused)
        self.assertTrue(any("你好呀，小树" in c.args[1] for c in send.await_args_list))
        _, reply, _ = await service.qq(peer, "/mp design 用圆石和木板搭台阶", "design")
        self.assertEqual(reply, "我来搭两级台阶")
        await wait_for(lambda: service.job is None, 24)
        actual = {p["pos"]: p["put"] for p in self.packets if "put" in p}
        self.assertEqual(
            actual, {"(7, 64, 8)": "oak_planks", "(8, 64, 8)": "cobblestone", "(8, 65, 8)": "cobblestone"}
        )
        _, note, _ = await service.qq(peer, "/mp suggest 天晴", "proposal")
        self.assertIn("weather clear", note)
        self.assertFalse(any(p.get("command") == "weather clear" for p in self.packets))
        approve = re.search(r"/mp approve [a-f0-9]{6}", note)[0]
        await service.qq(peer, approve, "approve")
        await wait_for(lambda: any(p.get("command") == "weather clear" for p in self.packets))
        with self.assertRaises(Refused):
            await service.qq(peer, approve, "replay")
        self.assertEqual([p[0] for p in prompts], ["actor", "builder", "planner"])
        self.assertIn("近期聊天，仅供参考", prompts[1][2])
        self.assertIn("你好呀，小树", str(prompts[1][2]["近期聊天，仅供参考"]))
        for _, system, evidence in prompts:
            self.assertIn("萤火虫", system)
            self.assertEqual(evidence["当前发言人"], {"QQ称呼": "小树", "同一人的游戏名": "Alex"})
        self.assertEqual(service.brain.usage()["tokens"], 246)
        await wait_for(lambda: service.job is None)
        service.cfg = service.brain.cfg = replace(cfg, confirm_commands=False)
        _, receipt, _ = await service.qq(peer, "/mp suggest 调晴", "direct")
        self.assertIn("已提交", receipt)
        await wait_for(lambda: sum(p.get("command") == "weather clear" for p in self.packets) == 2)

    async def laboratory(self, version="1.20.4", *, via_qq=False, **overrides):
        async def receive(kind, data):
            self.events.append((kind, data))

        server = self.server = await asyncio.create_subprocess_exec(
            "node", "test/fixture.js", version, cwd=ROOT, stdin=-1, stdout=-1
        )
        self.addAsyncCleanup(self._finish, server)
        reader = asyncio.create_task(self._reader(server))
        self.addCleanup(reader.cancel)
        await wait_for(lambda: self.packets, 20)
        cfg = Settings(
            host="127.0.0.1", port=self.packets[0]["port"], version=version, reconnect=False, **overrides
        )
        if via_qq:
            self.service = Service(None, cfg, self.home, AsyncMock(return_value=True))
            self.addAsyncCleanup(self.service.shutdown)
            await self.service.initialize()
            e = self.service.engine
        else:
            e = Engine(cfg, self.home, receive)
            self.addAsyncCleanup(e.shutdown)
            await e.initialize()
        await e.start()
        await wait_for(lambda: e.online, 20)
        return e

    def result_for(self, ident):
        return next((d for k, d in self.events if k == "result" and d["id"] == ident), None)

    async def test_visitor_chat_vanilla_no_qq_12111(self):
        await self._visitor_chat("1.21.11")

    async def test_visitor_chat_vanilla_no_qq_1201(self):
        await self._visitor_chat("1.20.1")

    async def _visitor_chat(self, version):
        server = self.server = await asyncio.create_subprocess_exec(
            "node", "test/fixture.js", version, cwd=ROOT, stdin=-1, stdout=-1
        )
        self.addAsyncCleanup(self._finish, server)
        reader = asyncio.create_task(self._reader(server))
        self.addCleanup(reader.cancel)
        await wait_for(lambda: self.packets, 20)
        cfg = Settings(
            host="127.0.0.1",
            port=self.packets[0]["port"],
            version=version,
            reconnect=False,
            username="Alice",
            alias="爱丽丝",
        )
        replies = ["这边！", "我也觉得。", "私信收到。"]
        model = AsyncMock(side_effect=[SimpleNamespace(role="assistant", completion_text=x) for x in replies])
        ctx = SimpleNamespace(
            llm_generate=model,
            get_current_chat_provider_id=AsyncMock(return_value="actor"),
            persona_manager=SimpleNamespace(
                personas_v3=[],
                get_default_persona_v3=AsyncMock(return_value={"name": "星光", "prompt": "test persona"}),
            ),
        )
        send = AsyncMock()
        svc = Service(ctx, cfg, self.home, send)
        self.addAsyncCleanup(svc.shutdown)
        await svc.initialize()
        await svc.engine.start()
        await wait_for(lambda: svc.engine.online, 20)
        await self._inject("player", "无关对话")
        await self._inject("player", "爱丽丝，听得到吗？")
        await wait_for(lambda: any(x.get("public") == replies[0] for x in self.packets), 6)
        await self._inject("player", "这里好漂亮")
        await wait_for(lambda: any(x.get("public") == replies[1] for x in self.packets), 6)
        await self._inject("dm", "不要跟别人说")
        await wait_for(lambda: any(replies[2] in x.get("command", "") for x in self.packets), 6)
        self.assertEqual([x["public"] for x in self.packets if "public" in x], replies[:2])
        self.assertEqual(model.await_count, 3)
        self.assertTrue(all(call.kwargs["chat_provider_id"] == "actor" for call in model.await_args_list))
        self.assertTrue(all("test persona" in call.kwargs["system_prompt"] for call in model.await_args_list))
        self.assertNotIn("无关对话", model.await_args_list[0].kwargs["prompt"])
        self.assertNotIn("这里好漂亮", model.await_args_list[-1].kwargs["prompt"])
        self.assertIn("这里好漂亮", model.await_args_list[1].kwargs["prompt"])
        self.assertIsNone(svc.job)
        send.assert_not_called()

        # The same player can pair in QQ DM only. No bridge, group, or model required.
        peer = Peer('["demo","dm","one"]', "demo:FriendMessage:one", "qq_official", "one", "伙伴", True)
        svc.rooms.request(peer)
        svc.rooms.approve(peer.room)
        player = await svc.engine.rpc("query", op="locatePlayer", player="Alex")
        code = svc.rooms.issue(peer, player["name"], player["uuid"])
        _, reply, _ = await svc.qq(peer, "/mp confirm " + code, "pair")
        self.assertIn("QQ 私聊", reply)
        await self._inject("player", "爱丽丝跟着我")
        await wait_for(lambda: (svc.engine.state.get("escort") or {}).get("mode") == "follow")
        await wait_for(lambda: any("跟着你" in p.get("public", "") for p in self.packets))
        self.assertEqual(svc.engine.state["escort"]["player"], "Alex")
        await self._inject("dm", "保护我")
        await wait_for(lambda: any("帮你看着" in p.get("command", "") for p in self.packets))
        self.assertEqual(svc.engine.state["escort"]["mode"], "guard")
        svc.cfg = svc.brain.cfg = replace(cfg, private_public_mode="whisper")
        await svc.close_public_channels()
        await self._inject("player", "爱丽丝，跟我走")
        await wait_for(lambda: any("跟着你" in p.get("command", "") for p in self.packets))
        self.assertEqual(
            [x["public"] for x in self.packets if "public" in x], [*replies[:2], "好，我跟着你。"]
        )
        self.assertEqual(model.await_count, 3)

    async def test_vanilla_without_bridge(self):
        e = await self.laboratory(version="1.21.1")
        self.assertFalse(e.cfg.paper_channel or e.cfg.legacy_chat)
        await self._inject("bridge_group", "未启用通道")
        await self._inject("paper", "未启用私信通道")
        await self._inject("player", "原版公屏")
        await self._inject("dm", "原版私信")
        await wait_for(lambda: any(k == "chat" and d["text"] == "原版私信" for k, d in self.events))
        uuid = "00000001222233334444555555555555"
        self.assertEqual(
            [(v["text"], v["private"], v["source"], v["uuid"]) for k, v in self.events if k == "chat"],
            [("原版公屏", False, "player", uuid), ("原版私信", True, "whisper", uuid)],
        )
        await e.rpc("say", text="群里见")
        await e.rpc("say", text="私下说", to="Alex", uuid=uuid)
        await wait_for(lambda: any("私下说" in p.get("command", "") for p in self.packets))
        self.assertEqual([p["public"] for p in self.packets if "public" in p], ["群里见"])
        self.assertFalse(any("minepartner:chat" in p.get("registration", "") for p in self.packets))

    async def test_make_workbench_from_scratch_requires_enough_for_both(self):
        e = await self.laboratory()
        await self._inject("logs", "2")
        await asyncio.sleep(0.35)
        action = {"op": "make", "item": "wooden_pickaxe", "count": 1, "bench": True}
        plan = await e.rpc("query", op="needs", item="wooden_pickaxe", count=1)
        self.assertEqual(plan["bench"]["missing"], {"oak_log": 1}, plan)
        await e.rpc("action", id="short", actions=[action])
        self.assertFalse((await wait_for(lambda: self.result_for("short")))["ok"])
        self.assertEqual(await e.rpc("query", op="inventory"), {"oak_log": 2})
        await self._inject("logs", "3")
        await asyncio.sleep(0.35)
        await e.rpc("action", id="plain", actions=[dict(action, bench=False)])
        self.assertFalse((await wait_for(lambda: self.result_for("plain")))["ok"])
        self.assertFalse(any("produced" in p or "put" in p for p in self.packets))
        await e.rpc("action", id="set-up", actions=[action])
        result = await wait_for(lambda: self.result_for("set-up"), 35)
        self.assertTrue(result["ok"], (result, self.packets))
        self.assertEqual([x["put"] for x in self.packets if "put" in x], ["crafting_table"])
        self.assertEqual(
            [x["produced"] for x in self.packets if "produced" in x],
            ["oak_planks", "crafting_table", "oak_planks", "oak_planks", "stick", "wooden_pickaxe"],
        )
        self.assertEqual((await e.rpc("query", op="inventory")).get("wooden_pickaxe"), 1)

    async def test_workbench_and_landmark(self):
        e = await self.laboratory()
        await self._inject("logs", "1")
        await self._inject("resource", "crafting_table 10 64 5")
        await asyncio.sleep(0.35)
        plan = await e.rpc("query", op="needs", item="wooden_pickaxe", count=1)
        self.assertEqual(plan["missing"], {"oak_log": 1})
        self.assertEqual(plan["station"], [10, 64, 5])
        job = [{"op": "make", "item": "wooden_pickaxe", "count": 1}]
        await e.rpc("action", id="short", actions=job)
        done = await wait_for(lambda: self.result_for("short"))
        self.assertFalse(done["ok"])
        self.assertEqual(await e.rpc("query", op="inventory"), {"oak_log": 1})
        self.assertFalse(any("produced" in x for x in self.packets))
        await self._inject("resource", "stone 9 65 5")
        await self._inject("resource", "stone 9 64 5")
        await asyncio.sleep(0.25)
        self.assertFalse((await e.rpc("query", op="recall", item="crafting_table"))[0]["visible"])
        with self.assertRaises(Refused):
            await e.rpc("query", op="block", pos=[10, 64, 5])
        await self._inject("logs", "2")
        await self._inject("resource", "air 9 65 5")
        await self._inject("resource", "air 9 64 5")
        await asyncio.sleep(0.35)
        plan = await e.rpc("query", op="needs", item="wooden_pickaxe", count=1)
        self.assertTrue(plan["ready"], plan)
        await e.rpc("action", id="make", actions=job)
        result = await wait_for(lambda: self.result_for("make"), 28)
        self.assertTrue(result["ok"], (result, self.packets))
        await wait_for(lambda: any("closedTable" in p for p in self.packets), 4)
        self.assertEqual(
            [p["produced"] for p in self.packets if "produced" in p],
            ["oak_planks", "oak_planks", "stick", "wooden_pickaxe"],
            self.packets,
        )
        self.assertEqual((await e.rpc("query", op="inventory")).get("wooden_pickaxe"), 1)

    async def _door_route(self, version, mode, follow=False):
        e = await self.laboratory(version, follow_distance=1)
        for z in range(3, 8):
            if z != 5:
                for y in range(64, 67):
                    await self._inject("resource", f"bedrock 10 {y} {z}")
        await self._inject("door", "oak_door " + mode)
        await asyncio.sleep(0.3)
        action = {"op": "follow", "player": "Alex"} if follow else {"op": "go", "pos": [14, 64, 5]}
        await e.rpc("action", id="door", actions=[action])
        try:
            await wait_for(lambda: any(p.get("moved", 0) > 12 for p in self.packets), 13)
        except TimeoutError:
            self.fail((self.events[-8:], self.packets[-12:], await e.rpc("state")))
        clicks = [p for p in self.packets if "clickDoor" in p]
        self.assertEqual(len(clicks), 0 if mode == "open" else 1, clicks)
        self.assertFalse(any("attemptedDig" in p for p in self.packets))
        crossing = [p for p in self.packets if "step" in p and 10 < p["step"][0] < 11]
        self.assertTrue(crossing, self.packets)
        for p in crossing:
            if mode == "deny":
                self.assertFalse(3 <= p["step"][2] < 8, p)
            else:
                self.assertTrue(p["doorOpen"] and 5 <= p["step"][2] < 6, p)

    async def test_follow_opens_wooden_door_once_1201(self):
        await self._door_route("1.20.1", "closed", True)

    async def _house(self, mode, *, via_qq=False):
        e = await self.laboratory("1.20.1", via_qq=via_qq, follow_distance=7)
        for z in range(2, 9):
            for y in range(64, 67):
                if z != 5 or y == 66:
                    await self._inject("resource", f"oak_planks 10 {y} {z}")
            for x in range(11, 16):
                await self._inject("resource", f"oak_planks {x} 67 {z}")
        await self._inject("door", "oak_door " + mode)
        await asyncio.sleep(0.4)
        return e

    async def _room(self, mode, follow):
        e = await self._house(mode)
        step = {"op": "follow", "player": "Alex"} if follow else {"op": "enter"}
        await e.rpc("action", id="inside", actions=[step])
        if not follow:
            result = await wait_for(lambda: self.result_for("inside"), 18)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["proof"]["inside"], [11, 64, 5])
        await wait_for(lambda: any(p.get("step", [0])[0] >= 11 for p in self.packets), 12)
        self.assertEqual(sum("clickDoor" in p for p in self.packets), 0 if mode == "open" else 1)
        self.assertFalse(any("attemptedDig" in p for p in self.packets))

    async def test_enter_house_without_coordinates(self):
        await self._room("closed", False)

    async def test_exit_reopens_the_door_and_checks_the_outdoor_landing(self):
        e = await self._house("closed")
        await e.rpc("action", id="in", actions=[{"op": "enter"}])
        arrived = await wait_for(lambda: self.result_for("in"), 15)
        self.assertTrue(arrived["ok"], arrived)
        await self._inject("door", "oak_door closed")
        await asyncio.sleep(0.3)
        await e.rpc("action", id="out", actions=[{"op": "exit"}])
        result = await wait_for(lambda: self.result_for("out"), 15)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["proof"]["outside"], [9, 64, 5])
        self.assertEqual(sum("clickDoor" in p for p in self.packets), 2)
        self.assertFalse(any("attemptedDig" in p or "put" in p for p in self.packets))

    async def test_sprinting_on_real_mineflayer_route_and_no_sprint_packet_when_hungry(self):
        e = await self.laboratory("1.20.1", auto_eat=False)
        await self._inject("route", "")
        await e.rpc("action", id="run", actions=[{"op": "go", "pos": [1, 64, 5]}])
        result = await wait_for(lambda: self.result_for("run"), 15)
        self.assertTrue(result["ok"], result)
        await wait_for(lambda: any(p.get("sprint") is False for p in self.packets), 3)
        self.assertEqual([p["sprint"] for p in self.packets if "sprint" in p], [True, False])
        points = [p["step"][0] for p in self.packets if "step" in p]
        self.assertGreater(max(a - b for a, b in pairwise(points)), 0.25)
        await self._inject("food", "6")
        await asyncio.sleep(0.4)
        index = len(self.packets)
        await e.rpc("action", id="walk", actions=[{"op": "go", "pos": [13, 64, 5]}])
        result = await wait_for(lambda: self.result_for("walk"), 15)
        self.assertTrue(result["ok"], result)
        self.assertFalse(any(p.get("sprint") for p in self.packets[index:]))

    async def test_follow_into_open_door_inside_normal_range(self):
        await self._room("open", True)

    async def test_follow_into_closed_door_inside_normal_range(self):
        await self._room("closed", True)

    async def test_wait_for_guide_inside_before_using_bed(self):
        e = await self._house("closed")
        await self._inject("alex", "9.5")
        await self._inject("bed", "confirm 12 6")
        await asyncio.sleep(0.3)
        await e.rpc("action", id="escort", actions=[{"op": "enter", "player": "Alex"}, {"op": "bedspawn"}])
        await asyncio.sleep(1.1)
        self.assertFalse(self.result_for("escort"))
        self.assertFalse(any("clickedBed" in p or "clickDoor" in p for p in self.packets))
        await self._inject("alex", "14.5")
        result = await wait_for(lambda: self.result_for("escort"), 18)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["proof"]["confirmed"])
        self.assertEqual(sum("clickDoor" in p for p in self.packets), 1)
        self.assertGreaterEqual(next(p["xSelf"] for p in self.packets if "clickedBed" in p), 11)
        self.assertFalse(any("attemptedDig" in p for p in self.packets))

    async def test_qq_escort_and_spawn_through_local_engine(self):
        await self._house("closed", via_qq=True)
        svc = self.service
        peer = Peer('["test","group","home"]', "test:GroupMessage:home", "aiocqhttp", "caller", "小树", False)
        svc.rooms.request(peer)
        svc.rooms.approve(peer.room)
        code = svc.rooms.issue(peer, "Alex", "00000001222233334444555555555555")
        svc.rooms.confirm(peer, code)
        await self._inject("alex", "9.5")
        await self._inject("bed", "confirm 12 6")
        await asyncio.sleep(0.3)
        used, _, _ = await svc.qq(peer, svc.display_name + "，跟着我进屋后去点床", "home1")
        self.assertTrue(used)
        await asyncio.sleep(1)
        self.assertIsNotNone(svc.job)
        self.assertFalse(any("clickedBed" in p or "clickDoor" in p for p in self.packets))
        await self._inject("alex", "14.5")
        await wait_for(lambda: svc.send.await_count > 0, 20)
        self.assertIn("已设置重生点", svc.send.await_args.args[1])
        self.assertIn("已完成 · 第 2/2 步", await svc.receipts(peer))
        self.assertEqual(sum("clickDoor" in p for p in self.packets), 1)
        self.assertEqual(sum("clickedBed" in p for p in self.packets), 1)
        self.assertGreaterEqual(next(p["xSelf"] for p in self.packets if "clickedBed" in p), 11)
        self.assertFalse(any("attemptedDig" in p for p in self.packets))

    async def test_bedspawn_wakes_at_night_and_skips_occupied_bed(self):
        e = await self.laboratory("1.20.1")
        await self._inject("time", "15000")
        await self._inject("bed", "taken")
        await asyncio.sleep(0.3)
        await e.rpc("action", id="occupied", actions=[{"op": "bedspawn", "pos": [10, 64, 5]}])
        result = await wait_for(lambda: self.result_for("occupied"), 5)
        self.assertFalse(result["ok"], result)
        self.assertFalse(any("clickedBed" in p for p in self.packets))
        await self._inject("bed", "night 10 6")
        await asyncio.sleep(0.3)
        await e.rpc("action", id="night", actions=[{"op": "bedspawn"}])
        result = await wait_for(lambda: self.result_for("night"), 10)
        self.assertTrue(result["ok"], result)
        self.assertEqual(sum("clickedBed" in p for p in self.packets), 1)
        await wait_for(lambda: any(p.get("woke") for p in self.packets), 3)

    async def test_bedspawn_day_and_false_confirmation(self):
        e = await self.laboratory("1.20.1")
        for mode in ("confirm", "plain"):
            await self._inject("bed", mode)
            await asyncio.sleep(0.3)
            await e.rpc("action", id=mode, actions=[{"op": "bedspawn"}])
            result = await wait_for(lambda mode=mode: self.result_for(mode), 10)
            self.assertEqual(result["ok"], mode == "confirm", result)
            self.assertEqual(result.get("proof", {}).get("confirmed", False), mode == "confirm")
        self.assertEqual(sum("clickedBed" in p for p in self.packets), 2)

    async def test_find_unseen_bed_via_visible_door(self):
        e = await self._house("closed")
        await self._inject("bed", "confirm 12 6")
        await asyncio.sleep(0.3)
        await e.rpc("action", id="inside-bed", actions=[{"op": "bedspawn"}])
        result = await wait_for(lambda: self.result_for("inside-bed"), 18)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["proof"]["confirmed"])
        self.assertEqual(sum("clickDoor" in p for p in self.packets), 1)
        self.assertGreaterEqual(next(p["xSelf"] for p in self.packets if "clickedBed" in p), 11)
        self.assertFalse(any("attemptedDig" in p for p in self.packets))

    async def test_walk_opens_wooden_door_once_12111(self):
        await self._door_route("1.21.11", "closed")

    async def test_open_door_is_not_toggled(self):
        await self._door_route("1.20.1", "open")

    async def test_protected_door_replans_without_digging(self):
        await self._door_route("1.21.11", "deny")

    async def _avoid_hazard(self, version, name):
        e = await self.laboratory(version, follow_distance=1)
        await self._inject("route", "")
        for x in (10, 11):
            await self._inject("resource", f"{name} {x} 63 5")
        await asyncio.sleep(0.3)
        await e.rpc("action", id="hazard", actions=[{"op": "follow", "player": "Alex"}])
        await wait_for(lambda: any(p.get("moved", 0) > 12.2 for p in self.packets), 12)
        steps = [p["step"] for p in self.packets if "step" in p and 10 <= p["step"][0] < 12]
        self.assertTrue(steps)
        self.assertTrue(all(not 5 <= z < 6 for _, _, z in steps), steps)
        self.assertFalse(any("attemptedDig" in p for p in self.packets))
        hazard = "岩浆块" if name == "magma_block" else "熔岩"
        self.assertTrue(
            any(kind == "notice" and hazard in data["text"] for kind, data in self.events), self.events[-5:]
        )

    async def test_follow_avoids_magma_blocks_1201(self):
        await self._avoid_hazard("1.20.1", "magma_block")

    async def test_follow_avoids_lava_12111(self):
        await self._avoid_hazard("1.21.11", "lava")

    async def test_follow_preserves_glass_and_wood_when_fully_equipped(self):
        for version, material in (("1.20.1", "glass"), ("1.21.11", "oak_planks")):
            with self.subTest(version=version, wall=material):
                self.events.clear()
                self.packets.clear()
                engine = await self.laboratory(version)
                await self._inject("route", "")
                for z in range(11):
                    for y in (64, 65, 66):
                        await self._inject("resource", f"{material} 10 {y} {z}")
                await self._inject("supply", "")
                await wait_for(lambda engine=engine: engine.state.get("inventory", {}).get("iron_axe"))
                await engine.rpc("action", id="follow", actions=[{"op": "follow", "player": "Alex"}])
                await wait_for(lambda: any(p.get("moved", 0) > 11.2 for p in self.packets), 15)
                crossing = [p["step"] for p in self.packets if "step" in p and 10 < p["step"][0] < 11]
                self.assertTrue(crossing and all(z >= 11 for x, y, z in crossing), crossing)
                self.assertFalse(any({"attemptedDig", "dug", "put"} & p.keys() for p in self.packets))
                await engine.shutdown()
                await self._finish(self.server)

    async def test_equipped_follow_spares_low_stone_wall_and_takes_available_detour(self):
        for version in ("1.20.1", "1.21.11"):
            for width in (16, 11):
                with self.subTest(version=version, width=width):
                    self.events.clear()
                    self.packets.clear()
                    engine = await self.laboratory(version, follow_distance=1)
                    try:
                        await self._inject("route", "")
                        for x in range(10, 13):
                            for z in range(width):
                                for y in (64, 65):
                                    await self._inject("resource", f"stone {x} {y} {z}")
                        await self._inject("kit", "diamond_pickaxe")
                        await wait_for(
                            lambda engine=engine: engine.state.get("inventory", {}).get("diamond_pickaxe")
                        )
                        await engine.rpc("action", id="low", actions=[{"op": "follow", "player": "Alex"}])
                        if width == 11:
                            await wait_for(lambda: any(p.get("moved", 0) > 12.5 for p in self.packets), 15)
                            crossing = [
                                p["step"] for p in self.packets if "step" in p and 10 < p["step"][0] < 13
                            ]
                            self.assertTrue(crossing and all(z >= 11 for _, _, z in crossing), crossing)
                        else:
                            await wait_for(
                                lambda: (
                                    any(
                                        k == "notice" and "建筑保护" in d.get("text", "")
                                        for k, d in self.events
                                    )
                                    or any("attemptedDig" in p for p in self.packets)
                                ),
                                10,
                            )
                            await asyncio.sleep(2)
                        edits = [p for p in self.packets if {"attemptedDig", "dug", "put"} & p.keys()]
                        self.assertFalse(edits, edits)
                    finally:
                        await engine.shutdown()
                        await self._finish(self.server)

    async def test_path_clears_wild_leaves_when_no_detour_exists(self):
        engine = await self.laboratory("1.20.4", allow_dig=False, allow_path_dig=True, allow_path_build=False)
        await self._inject("route", "")
        for z in range(16):
            for y in (64, 65, 66):
                await self._inject("resource", f"oak_leaves 10 {y} {z}")
        await asyncio.sleep(0.25)
        await engine.rpc("action", id="brush", actions=[{"op": "go", "pos": [13, 64, 5]}])
        result = await wait_for(lambda: self.result_for("brush"), 20)
        self.assertTrue(
            any(
                k == "notice" and d.get("id") == "brush" and d["text"] == "寻路破障 · oak_leaves"
                for k, d in self.events
            )
        )
        self.assertTrue(result["ok"], (result, self.packets[-6:]))
        self.assertTrue(any("dug" in p for p in self.packets))
        self.assertFalse(any("put" in p for p in self.packets))

    async def test_path_bridges_a_ravine_with_ordinary_material(self):
        engine = await self.laboratory(
            "1.20.4", allow_build=False, allow_path_build=True, allow_path_dig=False
        )
        await self._inject("route", "")
        for z in range(16):
            for x in range(10, 15):
                await self._inject("resource", f"air {x} 63 {z}")
        await self._inject("supply", "")
        await wait_for(lambda: engine.state.get("inventory", {}).get("cobblestone"))
        await engine.rpc("action", id="gap", actions=[{"op": "go", "pos": [15, 64, 5]}])
        result = await wait_for(lambda: self.result_for("gap"), 28)
        self.assertTrue(
            any(
                k == "notice" and d.get("id") == "gap" and "寻路垫脚 · cobblestone" in d["text"]
                for k, d in self.events
            )
        )
        self.assertTrue(result["ok"], (result, self.events[-6:], self.packets[-8:]))
        self.assertEqual({p["put"] for p in self.packets if "put" in p}, {"cobblestone"})
        self.assertFalse(any("dug" in p for p in self.packets))

    async def test_autonomy_declines_glass_then_explicit_range_only_removes_glass(self):
        engine = await self.laboratory("1.20.4")
        await self._inject("route", "")
        for piece in ["glass 8 64 7", "glass 8 65 7", "oak_planks 9 64 7", "glass 7 64 7"]:
            await self._inject("resource", piece)
        await asyncio.sleep(0.25)
        for step in [
            {"op": "collect", "item": "glass", "count": 1},
            {"op": "dig", "pos": [8, 64, 7], "ordered": True},
        ]:
            await engine.rpc("action", id=step["op"], autonomous=True, actions=[step])
            self.assertFalse((await wait_for(lambda step=step: self.result_for(step["op"])))["ok"])
        self.assertFalse(any("attemptedDig" in p for p in self.packets))
        await engine.rpc(
            "action",
            id="renovate",
            actions=[{"op": "dig", "pos": [8, 64, 7], "end": [9, 65, 7], "item": "glass", "ordered": True}],
        )
        result = await wait_for(lambda: self.result_for("renovate"), 15)
        self.assertTrue(result["ok"], result)
        self.assertEqual([p["dug"] for p in self.packets if "dug" in p], ["(8, 65, 7)", "(8, 64, 7)"])

    async def test_zero_pitch_player_focus_resolves_exact_block(self):
        engine = await self.laboratory()
        await self._inject("resource", "glass 14 65 8")
        await self._inject("resource", "oak_planks 14 65 9")
        await asyncio.sleep(0.2)
        alex = await engine.rpc("query", op="locatePlayer", player="Alex")
        target = await engine.rpc("query", op="focus", player="Alex", uuid=alex["uuid"])
        self.assertEqual(target, {"name": "glass", "pos": [14, 65, 8]})
        with self.assertRaises(Refused):
            await engine.rpc("query", op="focus", player="Alex", uuid="a" * 32)
        self.assertFalse(any("dug" in p for p in self.packets))

    async def test_path_steps_into_a_natural_bank(self):
        engine = await self.laboratory(allow_dig=False, allow_path_dig=True, allow_path_build=False)
        await self._inject("route", "")
        for z in range(16):
            for x in range(10, 16):
                for y in (64, 65):
                    await self._inject("resource", f"dirt {x} {y} {z}")
        await asyncio.sleep(0.4)
        await engine.rpc("action", id="bank", actions=[{"op": "go", "pos": [13, 66, 5]}])
        result = await wait_for(lambda: self.result_for("bank"), 20)
        self.assertTrue(result["ok"], (result, self.packets[-6:]))
        self.assertEqual([p["dug"] for p in self.packets if "dug" in p], ["(10, 65, 5)"])
        self.assertFalse(any("put" in p for p in self.packets))

    async def test_autonomous_survey_and_construction_skip_adjacent_house(self):
        engine = await self.laboratory()
        await self._inject("route", "")
        await self._inject("resource", "glass 8 64 8")
        await self._inject("supply", "")
        await wait_for(lambda: engine.state.get("inventory", {}).get("oak_planks"))
        view = await engine.rpc("query", op="observe")
        self.assertTrue(view["explore"])
        design = {"palette": {"A": "oak_planks"}, "layers": [["AA", "AA"]]}
        await engine.rpc(
            "action", id="shelter", autonomous=True, actions=[{"op": "design", "design": design}]
        )
        result = await wait_for(lambda: self.result_for("shelter"), 25)
        self.assertTrue(result["ok"], (result, self.packets[-6:]))
        placed = [
            list(map(int, p["pos"].strip("()").split(", ")))
            for p in self.packets
            if p.get("put") == "oak_planks"
        ]
        self.assertEqual(len(placed), 4)
        self.assertTrue(all(max(abs(x - 8), abs(z - 8)) > 2 for x, y, z in placed))
        self.assertFalse(any("attemptedDig" in p for p in self.packets))

    async def test_autonomy_can_make_its_first_bench_and_pickaxe(self):
        engine = await self.laboratory("1.20.4")
        await self._inject("logs", "3")
        await wait_for(lambda: engine.state.get("inventory", {}).get("oak_log") == 3)
        view = await engine.rpc("query", op="observe")
        self.assertEqual(view["nextTool"]["item"], "wooden_pickaxe")
        self.assertEqual(view["nextTool"]["withWorkbench"]["missing"], {})
        await engine.rpc(
            "action",
            id="upgrade",
            autonomous=True,
            actions=[{"op": "make", "item": "wooden_pickaxe", "count": 1}],
        )
        result = await wait_for(lambda: self.result_for("upgrade"), 35)
        self.assertTrue(result["ok"], result)
        self.assertEqual([p["put"] for p in self.packets if "put" in p], ["crafting_table"])
        self.assertEqual((await engine.rpc("query", op="inventory")).get("wooden_pickaxe"), 1)

    async def test_door_without_coordinates_from_logs_to_confirmed_removal(self):
        e = await self.laboratory("1.20.1")
        await self._inject("logs", "3")
        for y in (64, 65, 66):
            for x in (7, 9):
                await self._inject("resource", f"oak_planks {x} {y} 8")
        await self._inject("resource", "oak_planks 8 66 8")
        await asyncio.sleep(0.3)
        view = await e.rpc("query", op="observe")
        self.assertEqual(view.get("doorway"), [8, 64, 8], view)
        await e.rpc("action", id="install", actions=[{"op": "door"}])
        result = await wait_for(lambda: self.result_for("install"), 40)
        self.assertTrue(result["ok"], (result, self.packets))
        self.assertEqual([p["put"] for p in self.packets if "put" in p], ["crafting_table", "oak_door"])
        self.assertIn({"produced": "oak_door", "count": 3}, self.packets)
        self.assertEqual((await e.rpc("query", op="inventory")).get("oak_door"), 2)
        target = await e.rpc("query", op="front_door")
        self.assertEqual(target, {"name": "oak_door", "pos": [8, 64, 8]})
        with self.assertRaises(Refused):
            await e.rpc("query", op="front_door", item="iron_door")
        await e.rpc(
            "action",
            id="remove",
            actions=[
                {
                    "op": "dig",
                    "ordered": True,
                    "frontDoor": True,
                    "item": target["name"],
                    "pos": target["pos"],
                }
            ],
        )
        result = await wait_for(lambda: self.result_for("remove"), 15)
        self.assertTrue(result["ok"], (result, self.packets))
        self.assertEqual([p["dug"] for p in self.packets if "dug" in p], ["(8, 64, 8)"])
        with self.assertRaises(Refused):
            await e.rpc("query", op="front_door")

    async def test_survival_door_gathers_wood_without_taking_the_house(self):
        e = await self.laboratory("1.20.1")
        await self._inject("forest", "")
        for y in (64, 65, 66):
            for x in (7, 9):
                await self._inject("resource", f"oak_log {x} {y} 8")
        await self._inject("resource", "oak_planks 8 66 8")
        for x, z in [(5, 5), (10, 3), (7, 2)]:
            await self._inject("resource", f"oak_log {x} 64 {z}")
            await self._inject("resource", f"oak_leaves {x} 65 {z}")
        await asyncio.sleep(0.3)
        await e.rpc("action", id="empty", actions=[{"op": "door"}])
        result = await wait_for(lambda: self.result_for("empty"), 55)
        self.assertTrue(result["ok"], (result, self.packets[-15:]))
        self.assertEqual(
            {p["dug"] for p in self.packets if "dug" in p}, {"(5, 64, 5)", "(10, 64, 3)", "(7, 64, 2)"}
        )
        self.assertEqual([p["put"] for p in self.packets if "put" in p], ["crafting_table", "oak_door"])
        self.assertEqual((await e.rpc("query", op="front_door"))["pos"], [8, 64, 8])

    async def test_blueprint_supplies_confirmed_before_auto_site_selection(self):
        e = await self.laboratory("1.20.1", allow_storage=True)
        await self._inject("quarry", "oak_log:7 oak_planks:16 cobblestone:7")
        await wait_for(lambda: e.state.get("inventory", {}).get("oak_log") == 7)
        await e.rpc("action", id="supply-camp", actions=[{"op": "supply", "name": "camp"}])
        result = await wait_for(lambda: self.result_for("supply-camp"), 25)
        self.assertTrue(result["ok"], result)
        inventory = {"oak_log": 6, "oak_planks": 20, "cobblestone": 7}
        self.assertEqual(
            result["proof"],
            {"op": "supply", "name": "camp", "wood": "oak", "stock": inventory, "creative": False},
        )
        self.assertEqual(await e.rpc("query", op="inventory"), inventory)
        self.assertFalse(any("put" in p or "dug" in p for p in self.packets))
        site = await e.rpc("query", op="site", name="camp")
        self.assertEqual(site["missing"], {})
        self.assertEqual(site["total"], 33)

    async def test_inventory_driven_camp_and_checked_pick_handoff(self):
        e = await self.laboratory("1.20.4")
        await self._inject("quarry", "spruce_log:6 spruce_planks:20 cobblestone:7")
        await wait_for(lambda: e.state.get("inventory", {}).get("spruce_log") == 6)
        await e.rpc("action", id="spruce", actions=[{"op": "supply", "name": "camp"}])
        ready = await wait_for(lambda: self.result_for("spruce"))
        self.assertTrue(ready["ok"], ready)
        self.assertEqual(ready["proof"]["wood"], "spruce")
        site = await e.rpc("query", op="site", name="camp")
        self.assertEqual((site["wood"], site["missing"]), ("spruce", {}))
        await self._inject("resource", "crafting_table 8 64 7")
        await self._inject("quarry", "iron_pickaxe iron_ingot:3 stick:2")
        await wait_for(lambda: e.state.get("inventory", {}).get("iron_pickaxe") == 1)
        await e.rpc(
            "action",
            id="newpick",
            actions=[
                {"op": "obtain", "item": "iron_pickaxe", "fresh": True, "count": 1},
                {
                    "op": "give",
                    "item": "iron_pickaxe",
                    "count": 1,
                    "player": "Alex",
                    "uuid": "00000001222233334444555555555555",
                },
            ],
        )
        result = await wait_for(lambda: self.result_for("newpick"), 40)
        self.assertTrue(result["ok"], (result, self.packets[-8:]))
        self.assertEqual(result["proof"]["count"], 1, result)
        self.assertEqual((await e.rpc("query", op="inventory")).get("iron_pickaxe"), 1)
        self.assertEqual(sum(p.get("dropped") == "iron_pickaxe" for p in self.packets), 1)
        self.assertTrue(
            any(
                k == "notice" and "本次新增" in d["text"] and not d["text"].endswith("槽位 36")
                for k, d in self.events
            )
        )

    async def test_goal_queue_qq_to_smelting_pickaxe_receipts_and_history(self):
        self.server = await asyncio.create_subprocess_exec(
            "node", "test/fixture.js", "1.20.1", cwd=ROOT, stdin=-1, stdout=-1
        )
        self.addAsyncCleanup(self._finish, self.server)
        reader = asyncio.create_task(self._reader(self.server))
        self.addCleanup(reader.cancel)
        await wait_for(lambda: self.packets, 20)
        cfg = Settings(
            host="127.0.0.1",
            port=self.packets[0]["port"],
            version="1.20.1",
            allow_storage=True,
            allow_commands=True,
            autonomy_mode="survival",
            autonomy_interval=300,
        )
        ctx, send = SimpleNamespace(llm_generate=AsyncMock()), AsyncMock(return_value=True)
        svc = Service(ctx, cfg, self.home, send)
        self.addAsyncCleanup(svc.shutdown)
        await svc.initialize()
        await svc.engine.start()
        await wait_for(lambda: svc.engine.online, 20)
        peer = Peer(
            '["test","group","work"]', "test:GroupMessage:work", "aiocqhttp", "one", "小树", False, True
        )
        await svc.handle(peer, "apply")
        code = svc.rooms.issue(peer, "Alex", "00000001222233334444555555555555")
        await svc.handle(peer, "confirm " + code)
        await self._inject("quarry", "coal raw_iron:5 iron_ingot stick:2")
        await self._inject("resource", "furnace 10 64 5")
        await self._inject("resource", "crafting_table 8 64 7")
        await wait_for(lambda: svc.engine.state.get("inventory", {}).get("raw_iron") == 5)
        await svc.qq(peer, "/mp wait 3", "active")
        previous = svc.job
        used, line, _ = await svc.qq(peer, "/mp 忙完再备齐3块铁锭，然后做一把铁镐", "plan")
        self.assertTrue(used)
        self.assertIn("#2", line)
        self.assertIs(svc.job, previous)
        await wait_for(
            lambda: (
                len(svc.goals.view()["recent"]) == 2
                or any(r["status"] in ("blocked", "review") for r in svc.goals.rows)
            ),
            65,
        )
        self.assertFalse(svc.goals.rows, (svc.goals.view(), self.packets[-10:], list(svc.notes)[:8]))
        await wait_for(lambda: send.await_count >= 3)
        self.assertEqual(send.await_count, 3)
        self.assertEqual([p["smelting"] for p in self.packets if "smelting" in p], [2])
        self.assertEqual((await svc.engine.rpc("query", op="inventory")).get("iron_pickaxe"), 1)
        text = await svc.handle(peer, "回执")
        self.assertIn("待办 #2", text)
        self.assertIn("iron_pickaxe", text)
        for goal in (1, 2):
            events = (await svc.history.read({"goal": goal, "order": "asc"}))["items"]
            self.assertTrue({"task", "success", "receipt"} <= {r["kind"] for r in events}, events)
            self.assertEqual(len({r["trace"] for r in events}), 1)
        ctx.llm_generate.assert_not_awaited()

    async def test_obtain_only_missing_iron_and_collect_actual_furnace_output(self):
        e = await self.laboratory("1.20.1", allow_storage=True)
        await self._inject("quarry", "coal raw_iron:5 iron_ingot")
        await self._inject("resource", "furnace 10 64 5")
        await wait_for(lambda: e.state.get("inventory", {}).get("raw_iron") == 5)
        step = {"op": "obtain", "item": "iron_ingot", "count": 3}
        await e.rpc("action", id="iron", actions=[step, step])
        result = await wait_for(lambda: self.result_for("iron"), 40)
        self.assertTrue(result["ok"], (result, self.packets[-12:]))
        self.assertEqual(result["proof"], {"op": "obtain", "item": "iron_ingot", "held": 3, "target": 3})
        self.assertEqual([p["smelting"] for p in self.packets if "smelting" in p], [2])
        self.assertEqual(sum("tookOutput" in p for p in self.packets), 1)
        self.assertEqual(await e.rpc("query", op="inventory"), {"iron_ingot": 3, "raw_iron": 3})

    async def test_mix_ore_types_with_one_coal_using_the_servers_remaining_heat(self):
        e = await self.laboratory("1.20.1", allow_storage=True)
        await self._inject("quarry", "coal raw_iron:2 deepslate_iron_ore:3")
        await self._inject("resource", "furnace 10 64 5")
        await wait_for(lambda: e.state.get("inventory", {}).get("raw_iron") == 2)
        await e.rpc("action", id="heat", actions=[{"op": "obtain", "item": "iron_ingot", "count": 5}])
        result = await wait_for(lambda: self.result_for("heat"), 40)
        self.assertTrue(result["ok"], (result, [p for p in self.packets if "moved" not in p][-14:]))
        self.assertEqual(
            [(p["smelting"], p["fuel"]) for p in self.packets if "smelting" in p], [(2, "coal"), (3, "heat")]
        )
        self.assertEqual(await e.rpc("query", op="inventory"), {"iron_ingot": 5})

    async def test_remember_plain_building_block_on_a_new_engine_process_and_honor_explicit_order(self):
        e = await self.laboratory("1.20.1", allow_build=True, allow_dig=True)
        await self._inject("quarry", "iron_ore iron_pickaxe")
        await wait_for(lambda: e.state.get("inventory", {}).get("iron_ore"))
        pos = [10, 64, 5]
        await e.rpc("action", id="place", actions=[{"op": "place", "item": "iron_ore", "pos": pos}])
        self.assertTrue((await wait_for(lambda: self.result_for("place"), 30))["ok"])
        self.assertFalse((await e.rpc("query", op="block", pos=pos))["harvestable"])
        await e.disconnect()
        await wait_for(lambda: any(p.get("left") for p in self.packets))
        paths = list((self.home / "terrain").glob("*.json"))
        self.assertEqual(len(paths), 1)
        self.assertIn("iron_ore", paths[0].read_text("utf-8"))
        await e.start()
        await wait_for(lambda: e.online, 20)
        await self._inject("quarry", "iron_pickaxe")
        await self._inject("resource", "iron_ore 10 64 5")
        await wait_for(lambda: e.state.get("inventory", {}).get("iron_pickaxe"))
        block = await e.rpc("query", op="block", pos=pos)
        self.assertEqual(block["name"], "iron_ore")
        self.assertFalse(block["harvestable"])
        await e.rpc(
            "action",
            id="authorized",
            actions=[{"op": "dig", "item": "iron_ore", "pos": pos, "ordered": True}],
        )
        result = await wait_for(lambda: self.result_for("authorized"), 30)
        self.assertTrue(result["ok"], result)
        self.assertEqual(sum("dug" in p for p in self.packets), 1)

    async def test_survival_from_tree_to_stone_pickaxe_and_iron_without_coordinates(self):
        e = await self.laboratory("1.20.1", allow_storage=True)
        await self._inject("quarry", "iron_axe coal")
        for x, z in [(5, 5), (10, 3), (7, 2), (10, 8), (9, 10)]:
            await self._inject("resource", f"oak_log {x} 64 {z}")
            await self._inject("resource", f"oak_leaves {x} 65 {z}")
        for x in range(1, 6):
            for z in range(8, 15):
                await self._inject("resource", f"stone {x} 64 {z}")
        for z in range(8, 11):
            await self._inject("resource", f"iron_ore 12 64 {z}")
        await wait_for(lambda: e.state.get("inventory", {}).get("iron_axe"))
        await e.rpc("action", id="bootstrap", actions=[{"op": "obtain", "item": "iron_pickaxe", "count": 1}])
        result = await wait_for(lambda: self.result_for("bootstrap"), 135)
        self.assertTrue(result["ok"], (result, self.packets[-20:], await e.rpc("query", op="inventory")))
        inventory = await e.rpc("query", op="inventory")
        for tool in ["wooden_pickaxe", "stone_pickaxe", "iron_pickaxe"]:
            self.assertEqual(inventory.get(tool), 1, inventory)
        self.assertEqual([p["put"] for p in self.packets if "put" in p], ["crafting_table", "furnace"])
        self.assertEqual([p["smelting"] for p in self.packets if "smelting" in p], [3])
        self.assertEqual(
            [p["tool"] for p in self.packets if p.get("dug", "").startswith("(12,")], ["stone_pickaxe"] * 3
        )

    async def test_seek_repositions_for_hidden_bench_without_digging(self):
        e = await self.laboratory("1.20.1")
        await self._inject("route", "")
        await self._inject("resource", "crafting_table 12 64 5")
        for y in (64, 65, 66):
            await self._inject("resource", f"oak_planks 10 {y} 5")
        await asyncio.sleep(0.3)
        with self.assertRaises(Refused):
            await e.rpc("query", op="find", item="crafting_table")
        await e.rpc(
            "action", id="discover", autonomous=True, actions=[{"op": "seek", "item": "crafting_table"}]
        )
        result = await wait_for(lambda: self.result_for("discover"), 36)
        self.assertTrue(result["ok"], (result, self.packets[-4:]))
        self.assertEqual(await e.rpc("query", op="find", item="crafting_table"), [12, 64, 5])
        self.assertTrue(any("step" in p for p in self.packets))
        self.assertFalse(any("attemptedDig" in p for p in self.packets))

    async def _fight_with_inventory(self, version):
        e = await self.laboratory(version)
        await self._inject(
            "kit", "diamond_sword netherite_axe diamond_sword:smite:5 diamond_sword:bane_of_arthropods:5"
        )
        await asyncio.sleep(0.2)
        await self._inject("mob", "zombie 10.5 5.5")
        packet = await wait_for(lambda: next((p for p in self.packets if "attack" in p), None), 6)
        self.assertEqual(packet["slot"], 2, packet)
        await wait_for(
            lambda: any(
                k == "notice" and d.get("text") == "近战 zombie · diamond_sword · 亡灵杀手5"
                for k, d in self.events
            ),
            3,
        )
        await self._inject("clearMob", "")
        await asyncio.sleep(0.2)
        attacks = sum("attack" in p for p in self.packets)
        await self._inject("mob", "spider 10.5 5.5")
        await asyncio.sleep(1.35)
        self.assertEqual(sum("attack" in p for p in self.packets), attacks)
        await self._inject("angry", "spider")
        await wait_for(lambda: any(p.get("slot") == 3 for p in self.packets), 6)
        await self._inject("clearMob", "")
        await self._inject("kit", "wooden_sword netherite_axe")
        await asyncio.sleep(0.2)
        await self._inject("mob", "zombie 10.5 5.5")
        await wait_for(lambda: any(p.get("weapon") == "netherite_axe" for p in self.packets), 6)
        self.assertTrue(e.online)

    async def test_defence_selects_live_inventory_1201(self):
        await self._fight_with_inventory("1.20.1")

    async def test_defence_selects_live_inventory_12111(self):
        await self._fight_with_inventory("1.21.11")

    async def test_collect_selects_fortune_pick_instead_of_fast_silk_touch(self):
        e = await self.laboratory("1.20.1")
        await self._inject(
            "kit", "golden_pickaxe:efficiency:5 diamond_pickaxe:silk_touch:1 iron_pickaxe:fortune:3"
        )
        await self._inject("resource", "diamond_ore 10 64 5")
        await asyncio.sleep(0.2)
        await e.rpc("action", id="collect", actions=[{"op": "collect", "item": "diamond", "count": 1}])
        result = await wait_for(lambda: self.result_for("collect"), 16)
        self.assertTrue(result["ok"], (result, self.packets))
        self.assertIn({"dug": "(10, 64, 5)", "tool": "iron_pickaxe"}, self.packets)
        self.assertTrue(
            any(
                k == "notice"
                and d.get("id") == "collect"
                and d["text"] == "采掘工具 diamond_ore · iron_pickaxe · 时运3"
                for k, d in self.events
            )
        )

    async def test_melee_behind_cover_and_death(self):
        e = await self.laboratory(auto_defend=False)
        await self._inject("resource", "stone 9 65 5")
        await self._inject("mob", "zombie 10.5 5.5")
        await asyncio.sleep(0.35)
        self.assertEqual(await e.rpc("query", op="threats"), [])
        await e.rpc("action", id="hidden", actions=[{"op": "attack"}])
        self.assertFalse((await wait_for(lambda: self.result_for("hidden")))["ok"])
        self.assertFalse(any("attack" in p for p in self.packets))
        await self._inject("resource", "air 9 65 5")
        await asyncio.sleep(0.25)
        self.assertEqual((await e.rpc("query", op="threats"))[0][0], "zombie")
        await e.rpc("action", id="defend", actions=[{"op": "attack", "mob": "zombie"}])
        await wait_for(lambda: any(p.get("attack") == 13 for p in self.packets), 4)
        await self._inject("dead", "13")
        result = await wait_for(lambda: self.result_for("defend"), 4)
        self.assertTrue(result["ok"], result)
        self.assertIn("确认死亡 1", result["detail"])

    async def test_switch_between_live_servers_restores_bindings_and_stops_old_jobs(self):
        from minepartner.dashboard import Dashboard

        config = {}

        class HostConfig(dict):
            async def save_config_async(self, replace_config):
                config.update(replace_config)
                return True

        async def fixture(version):
            proc = await asyncio.create_subprocess_exec(
                "node", "test/fixture.js", version, cwd=ROOT, stdin=-1, stdout=-1
            )
            self.addAsyncCleanup(self._finish, proc)
            port = json.loads(await asyncio.wait_for(proc.stdout.readline(), 12))["port"]
            reader = asyncio.create_task(self._reader(proc))
            self.addCleanup(reader.cancel)
            return port

        first, second = await asyncio.gather(fixture("1.20.4"), fixture("1.21.11"))
        cfg = Settings(host="127.0.0.1", port=first, version="1.20.4", max_calls_hour=0)
        send = AsyncMock(return_value=True)
        svc = Service(SimpleNamespace(llm_generate=AsyncMock()), cfg, self.home, send)
        self.addAsyncCleanup(svc.shutdown)
        panel = Dashboard(svc, HostConfig())
        await svc.initialize()
        peer = Peer(
            '["test","group","travel"]', "test:GroupMessage:travel", "aiocqhttp", "one", "橡果", False, True
        )
        await panel.control({"op": "bookmark", "revision": panel.revision, "name": "营地"})
        await panel.control(
            {
                "op": "bookmark",
                "revision": panel.revision,
                "name": "新服",
                "server": {"host": cfg.host, "port": second, "version": "1.21.11", "username": "OtherBot"},
            }
        )
        await svc.engine.start()
        await wait_for(lambda: svc.engine.online)
        await svc.handle(peer, "apply")
        code = svc.rooms.issue(peer, "Alex", "00000001222233334444555555555555")
        await svc.handle(peer, "confirm " + code)
        await svc.handle(peer, "mark 北门")
        await svc.handle(peer, "wait 120")
        pending = svc.job.id
        _, result, _ = await svc.qq(peer, "/mp 切服 新服", "travel1")
        self.assertIn("新服", result)
        self.assertIn("/mp apply", result)
        await wait_for(lambda: svc.engine.online)
        self.assertEqual(svc.engine.state["name"], "OtherBot")
        self.assertEqual(svc.engine.state["version"], "1.21.11")
        self.assertEqual(config["port"], second)
        self.assertIsNone(svc.job)
        self.assertIsNone(svc.rooms.link(peer))
        self.assertNotIn("北门", svc.rooms.landmarks(peer.room))
        await svc.handle(peer, "apply")
        await svc.handle(peer, "mark 营火")
        await svc.on_engine("result", {"id": pending, "index": 0, "ok": True, "detail": "别服回执"})
        self.assertFalse(any("别服回执" in str(c) for c in send.await_args_list))
        self.assertNotIn("别服回执", str(svc.journal.lines))
        _, result, _ = await svc.qq(peer, "/mp 去营地自己生存，优先做石镐", "travel2")
        self.assertIn("自由生存", result)
        await wait_for(lambda: svc.engine.online)
        self.assertEqual(svc.autonomy_mode, "survival")
        self.assertEqual(svc.priority, "优先做石镐")
        self.assertEqual(svc.engine.state["version"], "1.20.4")
        self.assertEqual(svc.engine.state["name"], cfg.username)
        self.assertEqual(svc.rooms.link(peer).player, "Alex")
        self.assertEqual(set(svc.rooms.landmarks(peer.room)), {"北门"})
        self.assertEqual(config["port"], first)
        self.assertEqual(panel.state()["active_profile"], "营地")
        await svc.handle(peer, "跟着我")
        await wait_for(lambda: svc.engine.state.get("escort"))
        await svc.handle(peer, "自己去生存吧，优先找煤")
        await wait_for(lambda: not svc.engine.state.get("escort"))
        self.assertEqual(svc.priority, "优先找煤")
        await svc.engine.disconnect()
        self.assertEqual(svc.priority, "")

    async def test_local_protocol(self):
        await self._exercise("1.20.4")

    @unittest.skipUnless(os.environ.get("MINEPARTNER_VERSION"), "optional version compatibility")
    async def test_version(self):
        await self._exercise(os.environ["MINEPARTNER_VERSION"], connector=True)

    async def test_connector_protocol(self):
        await self._exercise("1.21.4", connector=True, autodetect=True)
