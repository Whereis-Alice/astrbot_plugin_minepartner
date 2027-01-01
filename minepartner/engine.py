"""Asynchronous engine supervisor. Local stdio by default, optional outbound LAN client."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from . import forge_link
from .diagnostics import engine_detail
from .settings import Refused, Settings, clean

ROOT = Path(__file__).resolve().parents[1] / "engine"


class Engine:
    def __init__(self, cfg: Settings, home: Path, receive: Callable[[str, dict], Awaitable[None]]):
        self.cfg = cfg
        self.home = home
        self.receive = receive
        self.on_event: Callable | None = None
        self.on_reset: Callable[[dict], None] | None = None
        self.on_progress: Callable[[dict], None] | None = None
        self.on_chat: Callable[[dict], None] | None = None
        self.on_task_event: Callable[[str, dict], None] | None = None
        self.proc: asyncio.subprocess.Process | None = None
        self.request_id = 0
        self.waiting: dict[int, asyncio.Future] = {}
        self.session = 0
        self.desired = False
        self.connecting = False
        self.active = False
        self.state: dict[str, Any] = {"online": False}
        self.login: dict = {}
        self.reason = "尚未连接"
        self.next_try = 0.0
        self.failures = 0
        self.lock = asyncio.Lock()
        self.write_lock = asyncio.Lock()
        self.tasks: set[asyncio.Task] = set()
        self.socket = self.runner = None
        self.provision = False
        self.smart_work = False
        self.rooms_capable = False
        self.mobility_capable = False
        self.relay_secret = ""
        self.pair: dict = {}
        self.forge_actions: tuple[str, ...] = ()
        self.mod_version = ""
        self.ready = False
        self.last_frame = 0.0
        self.started = 0.0
        self._queue = asyncio.Queue()
        self.action_fence = 0
        self.action_latest = 0

    def invalidate_actions(self, ticket: int) -> None:
        """Fence actions that were queued before a stop, reset, or permission change."""
        self.action_fence = max(self.action_fence, ticket)

    async def submit_action(self, ticket: int, *, _guard=None, **args):
        if type(ticket) is not int or ticket <= max(self.action_fence, self.action_latest):
            raise Refused("操作已过期，未提交到游戏。")
        if (
            self.cfg.transport == "forge"
            and self.socket is not None
            and any(step.get("op") not in self.forge_actions for step in args.get("actions", []))
        ):
            if any(
                a.get("op") in {"exit", "organize", "prospect"} and a.get("op") not in self.forge_actions
                for a in args.get("actions", [])
            ):
                raise Refused("请将 Forge 服务端伙伴更新至 0.1.4 或以上，原配对可沿用。整组未执行。")
            raise Refused("当前 Forge 伙伴版本不支持此动作，整组未执行。")
        if (
            self.cfg.transport == "forge"
            and self.mod_version == "0.1.0"
            and any("hand" in step for step in args.get("actions", []))
        ):
            raise Refused("副手照明需要 Forge 服务端伙伴 0.1.1 或更新版本。")
        if (
            self.cfg.transport == "connector"
            and self.socket is not None
            and not self.rooms_capable
            and any(step.get("op") in ("enter", "bedspawn") for step in args.get("actions", []))
        ):
            raise Refused("请将电脑连接器升级至 v1.8.0-beta.3 再使用进屋和设置重生点。")
        if (
            self.cfg.transport == "connector"
            and self.socket is not None
            and not self.mobility_capable
            and any(step.get("op") in ("exit", "organize") for step in args.get("actions", []))
        ):
            raise Refused("请将原版电脑连接器升级至 v1.8.0-beta.4 再使用出屋和整理背包。")
        if (
            self.cfg.transport == "connector"
            and self.socket is not None
            and not self.provision
            and any(step.get("op") in ("obtain", "supply") for step in args.get("actions", []))
        ):
            raise Refused("自动备料需要 v1.6.0 或更新的电脑连接器，请先更新。")
        if self.cfg.transport == "connector" and self.socket is not None and not self.smart_work:
            actions = args.get("actions", [])
            if any(
                s.get("op") in {"give", "take", "store"}
                or s.keys() & {"product", "relation", "autoSite", "select", "engage", "wood"}
                for s in actions
            ):
                raise Refused("当前电脑连接器不支持物品或现场核对，请先更新到 v1.7.0 或以上。")
        self.action_latest = ticket

        def current() -> bool:
            return ticket > self.action_fence and ticket == self.action_latest and (not _guard or _guard())

        return await self.rpc("action", _guard=current, **args)

    def spawn(self, awaitable) -> asyncio.Task:
        task = asyncio.create_task(awaitable)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    @property
    def online(self) -> bool:
        return bool(self.active and self.state.get("online"))

    def runtime_path(self) -> str:
        """Use the operator's plugin-local Node without changing AstrBot's own PATH."""
        private = self.home / "runtime" / "node" / "bin"
        path = os.environ.get("PATH", os.defpath)
        if (private / "node").is_file() and os.access(private / "node", os.X_OK):
            return os.pathsep.join((str(private.resolve()), path))
        return path

    def runtime_executable(self, name: str) -> str | None:
        return shutil.which(name, path=self.runtime_path())

    def status(self) -> dict:
        if self.login and self.login["until"] <= time.time():
            self.login = {}
        return {
            "state": self.state,
            "reason": self.cfg.login_error or self.reason,
            "login_error": self.cfg.login_error,
            "connecting": self.connecting,
            "desired": self.desired,
            "connector": self.socket is not None,
            "forge_actions": list(self.forge_actions),
            "mod_version": self.mod_version,
            "rooms_capable": self.rooms_capable,
            "mobility_capable": self.mobility_capable,
            "smart_work": self.cfg.transport == "local" or (self.socket is not None and self.smart_work),
            "provision": self.cfg.transport == "local" or (self.socket is not None and self.provision),
            "login": self.login,
            "retry": max(0, int(self.next_try - time.monotonic())) if self.desired else 0,
            "node": bool(self.runtime_executable("node")),
            "dependencies": all(
                (ROOT / "node_modules" / name / "package.json").is_file()
                for name in (
                    "mineflayer",
                    "mineflayer-pathfinder",
                    "vec3",
                    "prismarine-item",
                    "prismarine-chat",
                )
            ),
        }

    async def initialize(self, *, autostart: bool = True) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.pair = forge_link.load(self.key_file, self.cfg) if self.cfg.game_link else {}
        self.relay_secret = self.pair.get("token", "")
        if self.needs_listener:
            await self.listen()
        self.ready = True
        self.spawn(self.events())
        self.spawn(self.watch())
        if autostart and self.cfg.auto_connect and not self.cfg.login_error:
            if self.cfg.game_link and not self.pair:
                self.reason = "请先在服务器设置里生成本服的配对文件。"
            else:
                self.desired = True

    async def events(self) -> None:
        while True:
            session, event, data = await self._queue.get()
            if session == self.session:
                try:
                    await self.receive(event, data)
                except Exception as exc:  # noqa: BLE001 - keep the lifecycle reader alive.
                    self.event_error(exc)

    def event_error(self, exc: Exception) -> None:
        self.reason = "处理游戏事件失败 · " + type(exc).__name__
        if self.on_event:
            self.on_event("error", self.reason)

    def enqueue(self, event: str, data: dict) -> None:
        # Bound ambient traffic at admission. Never evict an earlier result
        # to admit a notice or reaction in the middle of a chat burst.
        if event in ("chat", "notice", "reaction") and self._queue.qsize() >= 90:
            return
        self._queue.put_nowait((self.session, event, data))

    async def watch(self) -> None:
        while self.ready:
            await asyncio.sleep(1)
            now = time.monotonic()
            if self.active and now - self.last_frame > (
                970 if self.cfg.auth == "microsoft" and self.connecting else 75
            ):
                async with self.lock:
                    if self.active:
                        await self._close()
                        self._lost("未收到引擎心跳")
            if self.desired and not self.connecting and not self.active and now >= self.next_try:
                if self.needs_listener and self.socket is None:
                    self.reason = (
                        "正在等待 Forge 伙伴" if self.cfg.transport == "forge" else "正在等待内网连接器"
                    )
                    continue
                with contextlib.suppress(Refused):
                    await self.start(manual=False)

    def _lost(self, reason: str) -> None:
        # Invalidate pending work before a reconnect can advance the session.
        if self.on_reset:
            self.on_reset(self.state)
        self.active = self.connecting = False
        self.state = {"online": False}
        self.login = {}
        self.reason = clean(reason, 160) or "已断开"
        for fut in self.waiting.values():
            if not fut.done():
                fut.set_exception(Refused("游戏连接已断开"))
        if self.desired and self.cfg.reconnect:
            self.failures += 1
            if self.cfg.game_link or self.failures <= 8:
                self.next_try = time.monotonic() + min(
                    60 if self.cfg.game_link else 150, 3 * 2 ** min(self.failures - 1, 6)
                )
            else:
                self.desired = False
                self.reason = "达到重试上限，" + self.reason
        else:
            self.desired = False
        self.enqueue("end", {"reason": self.reason, "reset": self.on_reset is not None})

    async def start(self, manual: bool = True) -> dict:
        async with self.lock:
            if self.cfg.login_error:
                raise Refused(self.cfg.login_error)
            if self.connecting or self.active or (not manual and not self.desired):
                return self.status()
            if manual:
                self.failures = 0
            self.desired = True
            if self.on_event:
                self.on_event("connection", "正在连接游戏" if manual else f"开始第 {self.failures} 次重连")
            if self.cfg.game_link and not self.pair:
                self.desired = False
                raise Refused("请先在服务器设置里生成本服的配对文件。")
            if self.needs_listener and self.socket is None:
                self.reason = (
                    "等待 Forge 模组接入后加入"
                    if self.cfg.transport == "forge"
                    else "等待内网连接器，设备上线后将自动加入"
                )
                if self.on_event:
                    self.on_event("connection", self.reason)
                return self.status()
            if self.proc or (self.cfg.forge_host and self.socket is not None):
                await self._close()
            self.connecting = True
            self.session += 1
            self.started = self.last_frame = time.monotonic()
            self.reason = "正在连接服务器"
            self.next_try = 0
            try:
                if self.cfg.forge_host:
                    await self.dial_forge()
                elif self.cfg.transport == "local":
                    info = self.status()
                    if not info["node"] or not info["dependencies"]:
                        self.desired = False
                        raise Refused(
                            "请先安装 Node.js 22+ 并在 engine 中执行 npm ci --omit=dev --ignore-scripts。"
                        )
                    env = {
                        k: v
                        for k, v in os.environ.items()
                        if k.upper()
                        in {
                            "PATH",
                            "HOME",
                            "USERPROFILE",
                            "SYSTEMROOT",
                            "WINDIR",
                            "TEMP",
                            "TMP",
                            "TMPDIR",
                            "LANG",
                            "LC_ALL",
                            "NODE_EXTRA_CA_CERTS",
                            "SSL_CERT_FILE",
                            "HTTPS_PROXY",
                            "NO_PROXY",
                        }
                    }
                    env["MINEPARTNER_DATA"] = str(self.home)
                    env["PATH"] = self.runtime_path()
                    self.proc = await asyncio.create_subprocess_exec(
                        self.runtime_executable("node") or "node",
                        str(ROOT / "index.js"),
                        cwd=ROOT,
                        env=env,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                        limit=131072,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    self.spawn(self.read_local(self.proc, self.session))
                    check = await self.rpc("hello")
                    if int(check["node"].split(".")[0]) < 22:
                        self.desired = False
                        raise Refused("请升级到 Node.js 22 或更高版本。")
                self.active = True
                await self.rpc("connect", config=self.cfg.engine(), timeout=18)
            except (Refused, OSError, KeyError, ValueError, NotImplementedError) as exc:
                msg = str(exc) if isinstance(exc, Refused) else "无法启动引擎 · " + type(exc).__name__
                if self.connecting or self.active:
                    await self._close()
                    self._lost(msg)
                raise Refused(self.reason) from exc
            return self.status()

    async def read_local(self, proc, session: int) -> None:
        try:
            while line := await proc.stdout.readline():
                if self.session != session or self.proc is not proc:
                    return
                try:
                    self.handle(json.loads(line))
                except (ValueError, TypeError, RecursionError, KeyError):
                    continue
        finally:
            if self.proc is proc and self.session == session and (self.active or self.connecting):
                self._lost("引擎意外退出，请检查版本与依赖")

    def handle(self, msg: dict) -> None:
        if not isinstance(msg, dict):
            return
        self.last_frame = time.monotonic()
        if type(msg.get("id")) is int:
            fut = self.waiting.get(msg["id"])
            if fut and not fut.done():
                if msg.get("error"):
                    reason = engine_detail(msg["error"], "引擎拒绝请求，请检查当前游戏状态和引擎版本。")
                    fut.set_exception(Refused(reason))
                else:
                    fut.set_result(msg.get("result"))
            return
        if not self.active:
            return
        event, data = msg.get("event"), msg.get("data")
        if not isinstance(data, dict):
            return
        if event == "state":
            became_ready = not self.online and data.get("online")
            if (
                self.online
                and (not data.get("online") or self.state.get("dimension") != data.get("dimension"))
                and self.on_reset
            ):
                self.on_reset(self.state)
            if self.cfg.transport == "forge" and data.get("online"):
                data["forge_actions"] = list(self.forge_actions)
            self.state = data
            if self.on_progress and isinstance(data.get("task"), dict):
                self.on_progress(data["task"])
            if data.get("online"):
                self.login = {}
                self.connecting = False
                self.reason = "游戏已连接"
                if became_ready:
                    self.enqueue("spawned", {})
                if self.last_frame - self.started > 30:
                    self.failures = 0
            else:
                self.reason = "等待重生或切换维度"
        elif event == "end":
            if self.cfg.transport == "forge" and data.get("manual") is True:
                self.desired = False
            self._lost(engine_detail(data.get("reason"), "游戏连接已关闭"))
        elif event == "login":
            self.login = {
                "code": clean(data.get("code"), 20),
                "until": time.time() + min(int(data["expires"]), 900),
            }
            self.reason = "请在管理页完成微软设备授权"
        elif event == "chat" and self.on_chat:
            # Classify synchronously before any bounded conversation queue. A
            # verified stop must be routable even if ordinary chat is saturated.
            self.on_chat(data)
        elif self.on_task_event and (event == "result" or (event == "notice" and data.get("id"))):
            # Commit terminal state on the reader's turn. An immediately following
            # disconnect must not discard a result or its preceding task notices.
            try:
                self.on_task_event(event, data)
            except Exception as exc:  # noqa: BLE001 - keep the transport alive.
                self.event_error(exc)
        elif event in ("chat", "result", "notice", "reaction"):
            self.enqueue(event, data)

    async def rpc(self, method: str, *, timeout: float = 6, _guard=None, **args):
        if method not in ("hello", "connect", "close", "state") and not self.online:
            raise Refused("游戏尚未连接，请在管理页加入服务器。")
        if len(self.waiting) >= 48 and method != "stop":
            raise Refused("请求繁忙，稍后再试。")
        session = self.session
        self.request_id += 1
        n = self.request_id
        fut = asyncio.get_running_loop().create_future()
        self.waiting[n] = fut
        payload = json.dumps(
            {"id": n, "method": method, "args": args}, ensure_ascii=False, separators=(",", ":")
        )
        try:
            if len(payload.encode("utf-8")) >= 65000:
                raise Refused("请求超出游戏连接器单条消息容量，请拆成几段执行。")
            async with asyncio.timeout(timeout):
                async with self.write_lock:
                    if session != self.session or (
                        method not in ("hello", "connect", "close", "state") and not self.online
                    ):
                        raise Refused("连接已变化，旧请求已作废。")
                    if _guard and not _guard():
                        raise Refused("出现了更新的动作或急停请求，旧动作已作废。")
                    if self.socket is not None:
                        await self.socket.send_str(payload)
                    elif self.proc and self.proc.stdin and self.proc.returncode is None:
                        self.proc.stdin.write((payload + "\n").encode())
                        await self.proc.stdin.drain()
                    else:
                        raise Refused("无法连接游戏引擎。")
                return await fut
        except TimeoutError as exc:
            raise Refused("引擎响应超时，请检查游戏状态。") from exc
        except (OSError, RuntimeError) as exc:
            raise Refused("游戏引擎管道已断开。") from exc
        finally:
            self.waiting.pop(n, None)
            if not fut.done():
                fut.cancel()
            if fut.done() and not fut.cancelled():
                fut.exception()

    async def _close(self) -> None:
        self.session += 1
        self.connecting = self.active = False
        if self.socket is not None:
            with contextlib.suppress(Refused):
                await self.rpc("close", timeout=2)
            if self.cfg.forge_host and self.socket is not None:
                old = self.socket
                self.clear_socket()
                await old.close()
        proc, self.proc = self.proc, None
        if proc and proc.returncode is None:
            if proc.stdin:
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()

    async def disconnect(self) -> None:
        async with self.lock:
            self.desired = False
            self.next_try = 0
            await self._close()
            self._lost("已手动断开")

    async def shutdown(self) -> None:
        self.ready = False
        await self.disconnect()
        if self.socket is not None:
            await self.socket.close()
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
        pending = list(self.tasks)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    @property
    def needs_listener(self) -> bool:
        return self.cfg.transport == "connector" or (
            self.cfg.transport == "forge" and not self.cfg.forge_host
        )

    @property
    def key_file(self) -> Path:
        if self.cfg.transport == "forge":
            scope = hashlib.sha256(self.cfg.world.encode()).hexdigest()[:32]
            if self.cfg.game_link:
                return self.home / f"forge-{scope}.pair"
            return self.home / f"forge-{scope}.key"
        return self.home / "connector.key"

    def forge_hello(self, hello: dict) -> bool:
        actions = hello.get("actions")
        return (
            hello.get("minecraft") == "1.20.1"
            and hello.get("username") == self.cfg.username
            and str(hello.get("host", "")).lower() == self.cfg.host.lower()
            and type(hello.get("port")) is int
            and hello.get("port") == self.cfg.port
            and isinstance(actions, list)
            and 0 < len(actions) <= 100
            and all(isinstance(op, str) and op.isidentifier() and len(op) <= 32 for op in actions)
        )

    async def game_pair(self, *, export: bool = False) -> dict:
        async with self.lock:
            if not self.cfg.game_link or self.cfg.login_error or not self.ready:
                raise Refused("请先选好 Forge 本机直连或电脑中转，保存当前服务器配置。")
            if self.active or self.connecting or self.desired:
                raise Refused("请先离开游戏并取消重连。")
            if export:
                if not self.pair or self.cfg.forge_route != "pc":
                    raise Refused("请先为本服生成配对文件，选择电脑中转。")
                client = {**self.pair, "token": secrets.token_urlsafe(32)}
                result = {}
            else:
                server, client = await asyncio.to_thread(forge_link.issue, self.cfg)
                result = {"server": server}
            try:
                forge_link.save(self.key_file, client)
            except OSError as exc:
                raise Refused("无法保存本服配对，请检查插件数据目录。") from exc
            self.pair = client
            self.relay_secret = client["token"]
            if self.socket is not None:
                await self.socket.close(code=4003)
            if self.cfg.forge_route == "pc":
                result["pc"] = {**client, "relay_port": self.cfg.relay_port}
            self.reason = "请启动电脑中转" if self.cfg.forge_route == "pc" else "已配对，加入时连接游戏服"
            return result

    def clear_socket(self) -> None:
        self.socket = None
        self.provision = self.smart_work = False
        self.rooms_capable = False
        self.mobility_capable = False
        self.forge_actions = ()
        self.mod_version = ""

    async def dial_forge(self) -> None:
        link = await forge_link.ForgeStream.open(self.home, self.cfg, self.pair)
        try:
            async with asyncio.timeout(8):
                hello = await link.receive_json()
            if not (
                hello.get("protocol") == hello.get("forge") == hello.get("terrain") == 1
                and self.forge_hello(hello)
                and "token" not in hello
            ):
                raise Refused("游戏端口返回的伙伴档案不匹配，请核对游戏名、地址和端口。")
            await link.send_str('{"ready":true,"forge":1,"want":true}')
        except (TimeoutError, OSError, ValueError, RecursionError) as exc:
            await link.close()
            if isinstance(exc, Refused):
                raise
            raise Refused("未收到 Forge 伙伴握手，请核对本服配对文件和是否已有其他连接。") from exc
        except BaseException:
            await link.close()
            raise
        self.socket = link
        self.forge_actions = tuple(hello["actions"])
        self.mod_version = clean(hello.get("mod_version"), 18)
        self.provision = "obtain" in self.forge_actions
        self.spawn(self.read_forge(link))

    async def read_forge(self, link: forge_link.ForgeStream) -> None:
        try:
            while self.socket is link:
                msg = await link.receive_json()
                if self.socket is not link:
                    return
                if "heartbeat" in msg:
                    self.last_frame = time.monotonic()
                    await link.send_str('{"heartbeat":true}')
                else:
                    self.handle(msg)
        except (OSError, ValueError, TimeoutError, RecursionError):
            pass
        finally:
            if self.socket is link:
                self.clear_socket()
                if self.active or self.connecting:
                    self._lost("Forge 本机直连断开")
            await link.close()

    async def listen(self) -> None:
        from aiohttp import web

        file = self.key_file
        if not self.cfg.game_link and file.exists():
            self.relay_secret = file.read_text(encoding="utf-8").strip()
        app = web.Application(client_max_size=65536)
        app.router.add_get("/minepartner", self.accept)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner, "127.0.0.1", self.cfg.relay_port).start()
        except OSError as exc:
            await self.runner.cleanup()
            self.runner = None
            raise Refused("连接器回环端口不可用，请更换端口。") from exc

    async def rotate(self) -> str:
        if self.cfg.game_link:
            raise Refused("请在本服档案中生成 Forge 配对文件。")
        if self.runner is None:
            raise Refused("请先切换到电脑连接器或 Forge 伙伴模式。")
        await self.disconnect()
        secret = secrets.token_urlsafe(32)
        file = self.key_file
        with os.fdopen(
            os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8"
        ) as f:
            f.write(secret)
        self.relay_secret = secret
        if self.socket is not None:
            await self.socket.close(code=4003)
        return secret

    async def accept(self, request):
        from aiohttp import WSMsgType, web

        if not self.relay_secret or request.headers.get("Origin"):
            raise web.HTTPForbidden()
        socket = web.WebSocketResponse(heartbeat=18, max_msg_size=65536, compress=False)
        await socket.prepare(request)
        try:
            # The PC is already on the AstrBot websocket when it starts the game-side handshake.
            hello = await socket.receive_json(timeout=22 if self.cfg.game_link else 6)
            forge = self.cfg.transport == "forge"
            # Leave an idle PC connector able to retry after changing server profiles.
            if isinstance(hello, dict) and (hello.get("forge") == 1) != forge:
                await socket.close(code=4004, message=b"Inactive backend")
                return socket
            if (
                not isinstance(hello, dict)
                or hello.get("protocol") != 1
                or not self.ready
                or self.socket is not None
                or not secrets.compare_digest(
                    str(hello.get("token", "")).encode(), self.relay_secret.encode()
                )
            ):
                await socket.close(code=4003)
                return socket
            if forge and (not self.forge_hello(hello) or self.cfg.game_link != (hello.get("pc") == 1)):
                self.reason = "Forge 配对的服务器地址、端口、游戏名或模组版本不匹配"
                await socket.close(code=4004)
                return socket
            if forge and hello.get("terrain") != 1:
                self.reason = "Forge 模组缺少建筑保护能力，请更新服务端伙伴"
                await socket.close(code=4004)
                return socket
            if hello.get("terrain") != 1:
                # Older connectors run their own unguarded pathfinder. They
                # cannot safely interpret independent travel/work permissions.
                self.reason = "请将电脑连接器更新至 v1.4.0 或以上，旧版寻路可能误拆建筑"
                if self.on_event:
                    self.on_event("warning", self.reason)
                self.desired = False
                await socket.close(code=4003, message=b"Update MinePartner Connector to v1.4.0+")
                return socket
            self.socket = socket
            if forge:
                self.forge_actions = tuple(hello["actions"])
                self.mod_version = clean(hello.get("mod_version"), 18)
            self.provision = "obtain" in self.forge_actions if forge else hello.get("provision") == 1
            self.smart_work = hello.get("smart_work") == 1
            self.rooms_capable = hello.get("rooms") == 1
            self.mobility_capable = hello.get("mobility") == 1
            if not forge and self.provision and not self.smart_work and self.on_event:
                self.on_event("warning", "旧电脑连接器不支持物品核对和新版建筑识别，请更新至 v1.7.0 或以上")
            if not forge and not self.provision and self.on_event:
                self.on_event("warning", "自动备料需要 v1.6.0 或更新的电脑连接器，原有功能仍可使用")
            welcome = {"ready": True, "forge": 1} if forge else {"ready": True}
            if self.cfg.game_link:
                welcome["want"] = self.desired
            await socket.send_json(welcome)
            self.reason = "Forge 伙伴已配对，等待加入" if forge else "连接器已就绪，等待加入服务器"
            async for msg in socket:
                if msg.type != WSMsgType.TEXT:
                    break
                frame = msg.json()
                if isinstance(frame, dict) and "heartbeat" in frame:
                    if socket is self.socket and self.cfg.game_link:
                        self.last_frame = time.monotonic()
                    await socket.send_json({"heartbeat": True})
                else:
                    self.handle(frame)
        except (ValueError, KeyError, TimeoutError, TypeError, OSError, RecursionError):
            pass
        finally:
            if self.socket is socket:
                self.clear_socket()
                if self.active or self.connecting:
                    self._lost("Forge 模组断开" if self.cfg.transport == "forge" else "内网连接器断开")
            await socket.close()
        return socket
