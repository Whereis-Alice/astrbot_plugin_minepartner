"""Small, authenticated dashboard API. Never return AstrBot credentials or raw config."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import subprocess
from dataclasses import asdict

from .engine import ROOT
from .goals import parse_queue
from .history import scope
from .intent import MARK, local
from .native import TOOLS, registration
from .rooms import Journal, Peer
from .service import Service
from .settings import Refused, Settings, clean

CONNECTION = (
    "transport",
    "forge_route",
    "host",
    "port",
    "version",
    "username",
    "auth",
    "paper_channel",
    "legacy_chat",
    "relay_port",
    "view_distance",
    "auto_connect",
    "reconnect",
)
PANEL = Peer("@panel", "", "dashboard", "@panel", "管理页", False, True)


class Dashboard:
    def __init__(self, service: Service, config):
        self.service, self.config = service, config
        service.servers = self
        self.schema = json.loads((ROOT.parent / "_conf_schema.json").read_text("utf-8"))
        self.templates = json.loads((ROOT / "blueprints.json").read_text("utf-8"))
        self.profiles_path = service.home / "servers.json"
        self.profiles: dict[str, dict] = {}
        if self.profiles_path.exists():
            stored = json.loads(self.profiles_path.read_text("utf-8"))
            self.profiles = {
                name: {k: v for k, v in raw.items() if k in CONNECTION}
                for name, raw in stored.items()
                if isinstance(raw, dict) and self.valid_name(name)
            }
            for profile in self.profiles.values():
                profile.setdefault("forge_route", "reverse")
        self.revision = secrets.token_hex(6)
        self.lock = asyncio.Lock()
        self.installing = None
        self.install_message = ""

    def state(self) -> dict:
        s = self.service
        status = s.engine.status()
        rooms = s.rooms
        rooms.expire()
        entries = []
        for r in rooms.rooms.values():
            entries.append(
                {
                    "key": r.key,
                    "title": r.title,
                    "platform": r.platform,
                    "private": r.private,
                    "relay": r.relay,
                    "control": r.control,
                    "enabled": r.enabled,
                    "links": [
                        {"uid": p.uid, "name": p.nickname, "player": p.player}
                        for p in rooms.links.get(r.key, {}).values()
                    ],
                    "marks": rooms.marks.get(r.key, {}),
                }
            )
        checkpoint = s.resume.get(PANEL.room)
        return {
            **status,
            "checkpoint": (
                {
                    "name": checkpoint[1][0].get("name"),
                    "pos": checkpoint[1][0]["pos"],
                    "dimension": checkpoint[2],
                }
                if checkpoint
                else None
            ),
            "revision": self.revision,
            "rooms": entries,
            "pending": [
                {"key": r.key, "title": r.title, "platform": r.platform} for r, _ in rooms.pending.values()
            ],
            "events": list(s.notes),
            "log_revision": s.history.revision,
            "log_world": scope(s.cfg.world)[:16],
            "log_error": s.history.error,
            "companion_mode": s.companion.mode(s.active_peer) if s.active_peer else s.cfg.companion_mode,
            "autonomy_mode": s.autonomy_mode,
            "active_profile": self.active_profile,
            "autonomy_priority": s.priority,
            "autonomy_review": list(s.auto_review.values()),
            "awaiting": (
                {
                    "goal": s.awaiting.job.goal_id,
                    "trace": s.awaiting.job.trace,
                    "observed": s.awaiting.observed,
                }
                if s.awaiting
                else None
            ),
            "goals": s.goals.view(),
            "recovering": s.recovery.job.trace if s.recovery else "",
            "autonomy_paused": s.auto_paused,
            "usage": {**s.brain.usage(), "social": dict(s.companion.stats), "today": s.ledger.overview()},
            "tools": [
                {
                    "name": name,
                    "title": label,
                    "state": registration(s, name),
                    "calls": s.native_calls.get(name, 0),
                }
                for name, label in TOOLS.items()
            ],
            "local": s.local_count,
            "local_routines": s.local_routines,
            "idle_skips": s.idle_skips,
            "forwarded": s.forwarded,
            "skipped": s.skipped,
            "thinking": len(s.brain.busy),
            "worldtree": s.brain.worldtree.status(s.cfg),
            "listening": bool(s.engine.runner),
            "paired": bool(s.engine.relay_secret),
            "installing": bool(self.installing and not self.installing.done()),
            "install_message": self.install_message,
        }

    def settings(self) -> dict:
        # Names are all the page needs. Do not serialize provider objects or prompts.
        ctx = self.service.ctx
        providers = set()
        for provider in ctx.get_all_providers():
            with contextlib.suppress(AttributeError, KeyError, TypeError):
                provider_id = provider.meta().id
                if provider_id:
                    providers.add(str(provider_id))
        personas = {p["name"] for p in ctx.persona_manager.personas_v3 if p.get("name")}
        return {
            "settings": asdict(self.service.cfg),
            "schema": self.schema,
            "templates": self.templates,
            "revision": self.revision,
            "providers": sorted(providers),
            "personas": sorted(personas),
            "profiles": self.profiles,
            "active_profile": self.active_profile,
        }

    def _offline(self) -> None:
        engine = self.service.engine
        if engine.active or engine.connecting or engine.desired:
            raise Refused("请先离开游戏并取消重连，再更改连接或引擎选项。")
        if self.installing and not self.installing.done():
            raise Refused("正在安装引擎依赖，请稍后。")

    async def _configure(self, data: dict) -> dict:
        s = self.service
        raw = data.get("settings")
        old = s.cfg
        if not isinstance(raw, dict) or set(raw) - set(asdict(old)):
            raise Refused("未知配置字段。")
        cfg = Settings.from_dict({**asdict(old), **raw})
        restart = (cfg.transport, cfg.relay_port) != (old.transport, old.relay_port)
        restart |= cfg.transport == "forge" and (
            cfg.world != old.world or cfg.username != old.username or cfg.forge_route != old.forge_route
        )
        if cfg.engine() != old.engine() or restart:
            self._offline()
        changed_world = cfg.world != old.world
        e = s.engine
        if restart:
            await e.shutdown()
            e.relay_secret = ""
        try:
            if restart:
                e.cfg = cfg
                await e.initialize(autostart=False)
            if await self.config.save_config_async(replace_config=asdict(cfg)) is False:
                raise Refused("配置已被其他页面更新，请刷新后重试。")
        except Exception:
            self.config.update(asdict(old))
            if restart:
                await e.shutdown()
                e.cfg = old
                await e.initialize(autostart=False)
            raise
        if changed_world:
            s.reset(s.engine.state, switching=True)
            s.rooms = s.brain.rooms = s.rooms.switch(cfg.world)
            s.journal = s.brain.journal = Journal(cfg.history_lines)
            s.resume.clear()
            s.notes.clear()
            s.owner = s.job = None
        elif cfg.history_lines != old.history_lines:
            s.journal.resize(cfg.history_lines)
        if cfg.memory_minutes < old.memory_minutes:
            s.journal.prune(cfg.memory_minutes)
        if (cfg.persona, cfg.alias, cfg.worldtree_mode) != (old.persona, old.alias, old.worldtree_mode):
            s.voices.clear()
        if old != cfg:
            s.proposals.clear()
            s.companion.clear(forget=True)
            s.visitors.clear()
        s.cfg = e.cfg = s.brain.cfg = cfg
        if not changed_world and old.private_public_mode != cfg.private_public_mode:
            await s.close_public_channels()
        if cfg.autonomy_mode != old.autonomy_mode or ("autonomy_mode" in raw and s.auto_override):
            await s.change_autonomy(None)
        self.revision = secrets.token_hex(6)
        s.note("config", "已保存配置" + ("，已切换服务器的会话和地标" if changed_world else ""))
        return {"message": "配置已保存", "revision": self.revision, "active_profile": self.active_profile}

    @staticmethod
    def valid_name(name) -> bool:
        return bool(
            isinstance(name, str)
            and MARK.fullmatch(name)
            and name not in ("__proto__", "constructor", "prototype")
        )

    @property
    def active_profile(self) -> str:
        return next(
            (
                name
                for name, values in self.profiles.items()
                if "host" in values and all(getattr(self.service.cfg, k) == v for k, v in values.items())
            ),
            "",
        )

    def profile_config(self, values: dict) -> Settings:
        if not isinstance(values, dict) or "host" not in values or set(values) - set(CONNECTION):
            raise Refused("只能在服务器档案中保存连接与账号选项。")
        return Settings.from_dict({**asdict(self.service.cfg), **values})

    async def _profile(self, data: dict, remove: bool) -> dict:
        name = data.get("name")
        if not self.valid_name(name):
            raise Refused("服务器名可用 1–20 个文字、数字、下划线或短横线。")
        profiles = self.profiles.copy()
        if remove:
            profiles.pop(name, None)
        else:
            cfg = self.profile_config(data["server"]) if "server" in data else self.service.cfg
            if cfg.login_error:
                raise Refused(cfg.login_error)
            previous = data.get("previous")
            if previous and previous != name:
                if not self.valid_name(previous) or previous not in profiles:
                    raise Refused("要编辑的服务器已变化，请刷新。")
                profiles.pop(previous)
            profiles[name] = {k: getattr(cfg, k) for k in CONNECTION}
        temp = self.profiles_path.with_suffix(".tmp")
        await asyncio.to_thread(temp.write_text, json.dumps(profiles, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, self.profiles_path)
        self.profiles = profiles
        self.revision = secrets.token_hex(6)
        return {
            "message": "已移除服务器" if remove else f"已保存「{name}」",
            "profiles": profiles,
            "active_profile": self.active_profile,
            "revision": self.revision,
        }

    async def _select(self, name: str, join: bool) -> dict:
        if not self.valid_name(name) or name not in self.profiles or type(join) is not bool:
            raise Refused("请选择已保存的服务器。")
        s = self.service
        e, old = s.engine, s.cfg
        cfg = self.profile_config(self.profiles[name])
        if self.installing and not self.installing.done():
            raise Refused("正在安装引擎依赖，请稍后。")
        changed = old != cfg
        was_active = e.active or e.connecting or e.desired
        if changed:
            # Never strand a user who started with the single-server editor.
            if (
                not self.active_profile
                and not old.login_error
                and (was_active or old.world != Settings().world)
            ):
                index = 1
                while f"原服务器-{index}" in self.profiles:
                    index += 1
                await self._profile({"name": f"原服务器-{index}"}, False)
            if was_active:
                await e.disconnect()
            try:
                await self._configure({"settings": self.profiles[name]})
            except Exception:
                if was_active and s.cfg is old:
                    with contextlib.suppress(Refused):
                        await e.start(manual=True)
                raise
        message = f"已选择「{name}」"
        if join:
            if e.online:
                message += "，已经在线。"
            else:
                try:
                    await e.start(manual=True)
                    message += "，" + e.reason
                except Refused as exc:
                    message += "，尚未连上。" + str(exc)
        return {
            "message": message,
            "revision": self.revision,
            "settings": asdict(s.cfg),
            "profiles": self.profiles,
            "active_profile": self.active_profile,
        }

    def can_visit(self, peer: Peer, name: str) -> bool:
        if name not in self.profiles:
            return False
        if peer.admin:
            return True
        try:
            cfg = self.profile_config(self.profiles[name])
        except Refused:
            return False
        s = self.service
        target = s.rooms if cfg.world == s.cfg.world else s.rooms.switch(cfg.world)
        return bool(s.rooms.link(peer) and target.link(peer) and target.can_control(peer))

    async def travel(
        self, peer: Peer, name: str = "", *, join: bool = False, guard=None, goal: str | None = None
    ) -> str:
        """QQ only sees saved labels. Never accept connection fields from a chat."""
        async with self.lock:
            s = self.service
            if guard and not guard():
                raise Refused("请求已过期，请重新选择服务器。")
            s.ensure_control(peer)
            if not name:
                labels = [
                    n + ("（当前）" if n == self.active_profile else "")
                    for n in self.profiles
                    if self.can_visit(peer, n)
                ]
                return (
                    "可选择的服务器：" + "、".join(labels)
                    if labels
                    else "还没有可用档案，请在管理页添加服务器并分别绑定。"
                )
            if not self.can_visit(peer, name):
                raise Refused("未找到可切换的服务器。请核对名称及目标服的会话绑定。")
            result = await self._select(name, join)
            message = result["message"]
            if not s.rooms.active(peer.room):
                message += " 这个世界需要先 /mp apply 接入，再绑定游戏角色。"
            elif not s.rooms.link(peer) and (peer.private or not peer.admin):
                message += " 请在这个世界绑定游戏角色。"
            elif goal is not None and (s.engine.desired or s.engine.online):
                # This is a new world. Never carry over grants from the previous
                # session, or schedule an action if the target room is inactive.
                message += " " + await s.request_mode(peer, "survival", goal)
            return message

    async def _room(self, op: str, data: dict) -> dict:
        s = self.service
        key, uid = data.get("key"), data.get("uid")
        if not isinstance(key, str) or not key:
            raise Refused("请选择正确的会话。")
        if op == "approve":
            s.rooms.approve(key)
        elif op == "reject":
            s.rooms.pending.pop(key, None)
        elif op == "forget":
            s.rooms.forget(key)
            s.journal.drop(key)
            s.resume.pop(key, None)
        elif op == "edit":
            s.rooms.edit(key, data.get("relay"), data.get("control"), data.get("enabled"))
        elif op == "unlink":
            if not isinstance(uid, str) or uid not in s.rooms.links.get(key, {}):
                raise Refused("没有这个绑定。")
            await s.unlink(key, uid)
            return {"message": "已解除角色绑定"}
        elif op == "purge":
            s.journal.drop(key)
            for channel in s.rooms.public.values():
                if channel.source.key == key:
                    s.journal.drop(channel.room.key)
            return {"message": "已清除本会话的临时记录"}
        if op in ("edit", "forget"):
            scope = s.revoke(key)
            await s.close_public_channels(key)
            if any(p and p.room == key and not s.rooms.can_control(p) for p in (s.owner, s.active_peer)):
                with contextlib.suppress(Refused):
                    await s.stop()
            await s.flush_route(scope)
        await s.rooms.save()
        return {"message": "已更新会话"}

    async def control(self, data: dict) -> dict:
        if not isinstance(data, dict) or not isinstance(data.get("op"), str) or not self.service.alive:
            raise Refused("无效的管理请求。")
        s = self.service
        op = data["op"]
        if op == "stop":
            return {"message": await s.stop()}
        async with self.lock:
            if op == "disconnect":
                await s.engine.disconnect()
                return {"message": "已离开游戏，自动重连已取消"}
            if data.get("revision") != self.revision:
                raise Refused("配置已在其他页面更新，请刷新后重试。")
            if op == "goals":
                kind = data.get("kind")
                if kind in ("append", "next"):
                    text = data.get("action")
                    if not isinstance(text, str) or not text.strip() or len(text) > 500:
                        raise Refused("请填写不超过 500 字的目标。")
                    change = parse_queue(("queue next " if kind == "next" else "queue ") + text)
                    if not change or change["kind"] != kind:
                        raise Refused("请填写具体目标。")
                else:
                    change = {"kind": kind, "id": data.get("id")}
                change["revision"] = data.get("goals_revision")
                return {"message": await s.goals.control(PANEL, change)}
            if op == "connect":
                self._offline()
                # Preserve standby on a managed reconnect after a plugin reload.
                previous = s.auto_paused
                if data.get("paused") is True:
                    s.auto_paused = True
                try:
                    await s.engine.start()
                except BaseException:
                    s.auto_paused = previous
                    raise
                return {"message": s.engine.reason}
            if op == "save":
                return await self._configure(data)
            if op == "select_profile":
                return await self._select(data.get("name"), data.get("join", False))
            if op in ("bookmark", "remove_bookmark"):
                return await self._profile(data, op == "remove_bookmark")
            if op in ("pair_forge", "export_pc"):
                self._offline()
                return await s.engine.game_pair(export=op == "export_pc")
            if op == "rotate":
                self._offline()
                return {"message": "仅显示一次，请妥善保管。", "token": await s.engine.rotate()}
            if op == "install":
                self._offline()
                if s.cfg.transport != "local" or not all(
                    s.engine.runtime_executable(name) for name in ("node", "npm")
                ):
                    raise Refused("请先在本地模式下安装 Node.js 22+ 与 npm。")
                self.install_message = "安装中…"
                self.installing = asyncio.create_task(self._install())
                return {"message": self.install_message}
            if op in ("approve", "reject", "forget", "edit", "unlink", "purge"):
                return await self._room(op, data)
            if op == "site":
                return {"site": await s.site({"name": data.get("name"), "pos": data.get("pos")})}
            if op == "resume":
                if "checkpoint" in data and data["checkpoint"] != self.state()["checkpoint"]:
                    raise Refused("施工记录已变化，请重新确认。")
                return {"message": await s.resume_build(PANEL)}
            if op == "action":
                if "dimension" in data and data["dimension"] != s.engine.state.get("dimension"):
                    raise Refused("维度已变化，请重新检查工地。")
                line = clean(data.get("action"), 180)
                action = local(line)
                if not action or action["op"] == "command":
                    raise Refused("仅接受明确的本地动作。管理指令请在 QQ 中单独授权。")
                return {"message": await s.direct(PANEL, action, line)}
            raise Refused("未知管理操作。")

    async def _install(self) -> None:
        proc = None
        try:
            # No user-provided paths, arguments or registry overrides. Skip lifecycle scripts.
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
                    "APPDATA",
                    "LOCALAPPDATA",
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
            env["PATH"] = self.service.engine.runtime_path()
            proc = await asyncio.create_subprocess_exec(
                self.service.engine.runtime_executable("npm") or "npm",
                "ci",
                "--omit=dev",
                "--ignore-scripts",
                "--no-fund",
                "--no-audit",
                cwd=ROOT,
                env=env,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if await asyncio.wait_for(proc.wait(), 300) or not self.service.engine.status()["dependencies"]:
                raise Refused("安装失败")
            proc = await asyncio.create_subprocess_exec(
                self.service.engine.runtime_executable("node") or "node",
                str(ROOT / "java-only.js"),
                cwd=ROOT,
                env=env,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if await asyncio.wait_for(proc.wait(), 45):
                raise Refused("Java 版依赖检查失败")
            self.install_message = "引擎依赖已就绪"
            self.service.note("success", self.install_message)
        except (OSError, TimeoutError, Refused, NotImplementedError, RuntimeError):
            self.install_message = "依赖安装失败，请检查 Node 版本、目录权限或 npm 网络。"
            self.service.note("error", self.install_message)
        finally:
            if proc and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()

    async def close(self) -> None:
        if self.installing and not self.installing.done():
            self.installing.cancel()
            await asyncio.gather(self.installing, return_exceptions=True)
