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
            path.write_text(
                json.dumps({**cfg.engine(), "token": secret, "url": f"ws://127.0.0.1:{relay}/minepartner"}),
                "utf-8",
            )
            connector_root = Path(os.environ.get("MINEPARTNER_TEST_CONNECTOR", ROOT)).resolve()
            self.assertTrue((connector_root / "connector.js").is_file(), "Missing standalone connector")
            child = await asyncio.create_subprocess_exec(
                "node", "connector.js", str(path), cwd=connector_root, stdin=-1, stdout=-1
            )
            self.addAsyncCleanup(self._finish, child)
            await wait_for(lambda: e.socket)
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
        self.assertIn({"dug": "(8, 64, 7)"}, self.packets, str(service.notes))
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
        self.assertNotIn({"dug": "(8, 64, 4)"}, self.packets)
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

    async def laboratory(self, version="1.20.4", **overrides):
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

    async def test_local_protocol(self):
        await self._exercise("1.20.4")

    @unittest.skipUnless(os.environ.get("MINEPARTNER_VERSION"), "optional version compatibility")
    async def test_version(self):
        await self._exercise(os.environ["MINEPARTNER_VERSION"], connector=True)

    async def test_connector_protocol(self):
        await self._exercise("1.21.4", connector=True, autodetect=True)
