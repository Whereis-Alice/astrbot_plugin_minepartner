"""AstrBot entry point for 方块旅伴. No game connections on a default install."""

from __future__ import annotations

from astrbot.api import AstrBotConfig, FunctionTool, ToolSet
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools
from astrbot.api.web import json_response, request

from .minepartner.dashboard import Dashboard
from .minepartner.rooms import Peer
from .minepartner.service import COMMAND, SECRET, Service, addressed
from .minepartner.settings import Refused, Settings, clean

PLUGIN = "astrbot_plugin_minepartner"
MIRROR = PLUGIN + ".mirror"
TOOL = PLUGIN + ".tool"


def plain(text: str) -> MessageChain:
    return MessageChain().message(text).use_t2i(False).use_markdown(False)


class QQRoomFilter(filter.CustomFilter):
    """Do not wake AstrBot on normal messages outside configured rooms."""

    service: Service | None = None

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        service = self.service
        if not service or not service.alive:
            return False
        text = (event.get_message_str() or "").strip()
        peer = Peer.of(event)
        if not peer or not text:
            return False
        if COMMAND.fullmatch(text):
            return True
        room = service.rooms.active(peer.room)
        if not room:
            return False
        return bool(
            text.lower().startswith("#mc ")
            or (
                service.engine.online
                and (
                    (room.relay == "all" and (not peer.private or service.rooms.link(peer)))
                    or (
                        service.rooms.can_control(peer)
                        and (
                            event.is_at_or_wake_command
                            or addressed(text, service.cfg.alias, service.engine.state.get("name", ""))
                        )
                    )
                )
            )
        )


class MinePartner(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.home = StarTools.get_data_dir(PLUGIN)
        self.service = Service(context, Settings.from_dict(config), self.home, self._send)
        self.panel = Dashboard(self.service, config)

    async def initialize(self) -> None:
        await self.service.initialize()
        QQRoomFilter.service = self.service
        for endpoint, method, handler in (
            ("state", "GET", self.get_state),
            ("settings", "GET", self.get_settings),
            ("control", "POST", self.control),
        ):
            self.context.register_web_api(
                f"/{PLUGIN}/{endpoint}", handler, [method], "MinePartner · " + endpoint
            )

    async def _send(self, umo: str, text: str) -> bool:
        return await self.context.send_message(umo, plain(text))

    @filter.event_message_type(
        filter.EventMessageType.GROUP_MESSAGE | filter.EventMessageType.PRIVATE_MESSAGE, priority=80
    )
    @filter.custom_filter(QQRoomFilter, priority=80)
    async def on_message(self, event: AstrMessageEvent) -> None:
        """Handle only QQ rooms that have opted in, plus the explicit /mp command."""
        peer = Peer.of(event)
        if not peer or not self.service.alive:
            return
        text = event.get_message_str().strip()
        if not text or not (COMMAND.fullmatch(text) or self.service.rooms.active(peer.room)):
            return
        try:
            consumed, reply, mirror = await self.service.qq(
                peer,
                text,
                str(getattr(event.message_obj, "message_id", "") or ""),
                wake=event.is_at_or_wake_command,
                prefixed=bool(event.get_extra("_consumed_wake_prefix")),
            )
        except Refused as exc:
            consumed, reply, mirror = True, str(exc), False
        except Exception as exc:  # noqa: BLE001 - never pass adapter errors or secrets to users.
            self.logger.warning("MinePartner 消息处理失败 (%s)", type(exc).__name__)
            consumed = bool(COMMAND.fullmatch(text))
            reply, mirror = "方块旅伴处理失败，请检查管理页。", False
        if mirror:
            event.set_extra(
                MIRROR, (peer.room, peer.uid, self.service.engine.session, self.service.route(peer.room))
            )
        if consumed:
            event.should_call_llm(True)  # 4.30.x uses this flag to suppress the default LLM pass.
            event.stop_event()
            if reply:
                await event.send(plain(reply))

    @filter.on_llm_request()
    async def extend_request(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        peer = Peer.of(event)
        text = event.get_message_str().strip()
        service = self.service
        if (
            not peer
            or not service.alive
            or event.get_extra(TOOL)
            or COMMAND.fullmatch(text)
            or event.get_extra("_consumed_wake_prefix")
        ):
            return
        evidence = service.native_context(peer, text)
        if not evidence:
            return
        # Use an independent tool list for this request, never mutate a shared toolset.
        ticket = service.ticket
        session = service.engine.session
        scope = service.route(peer.room)
        event.set_extra(TOOL, True)
        req.system_prompt = (req.system_prompt or "") + evidence

        async def run(invocation: AstrMessageEvent, action: str) -> str:
            if (
                invocation is not event
                or Peer.of(invocation) != peer
                or service.engine.session != session
                or service.route(peer.room) != scope
            ):
                return "游戏请求已失效。"
            try:
                return await service.native_call(peer, action, ticket)
            except Refused as exc:
                return str(exc)

        tools = ToolSet(tools=list(req.func_tool.tools) if req.func_tool else [])
        tools.add_tool(
            FunctionTool(
                name="minepartner_action",
                description="仅应当前玩家明确要求执行一次 Minecraft 动作。可用 status、nearby、scan、inventory、players、gear、follow、guard、come、wave、stop、go x y z、collect 方块 数量、craft 物品 数量、make 物品 数量、supplies cabin、prepare cabin、give 物品 数量、build cabin。禁止指令。提交不代表完成。",
                parameters={
                    "type": "object",
                    "properties": {"action": {"type": "string"}},
                    "required": ["action"],
                    "additionalProperties": False,
                },
                handler=run,
            )
        )
        req.func_tool = tools

    @filter.after_message_sent()
    async def after_reply(self, event: AstrMessageEvent) -> None:
        key = event.get_extra(MIRROR)
        if not key:
            return
        result = event.get_result()
        peer = Peer.of(event)
        if (
            not result
            or not result.is_model_result()
            or not peer
            or key != (peer.room, peer.uid, self.service.engine.session, self.service.route(peer.room))
        ):
            return
        event.set_extra(MIRROR, None)
        room = self.service.rooms.active(peer.room)
        text = clean(result.get_plain_text(), 160)
        if room and room.relay == "all" and text and not SECRET.search(text):
            self.service.journal.remember(peer.room, "旅伴", self.service.cfg.alias, text)
            self.service.spawn(self.service.quiet_say(peer, text), peer.room)

    @staticmethod
    def _response(data=None, error: str = ""):
        return json_response(
            {"status": "error" if error else "ok", "message": error, "data": data},
            headers={"Cache-Control": "no-store"},
        )

    async def get_state(self):
        return self._response(self.panel.state())

    async def get_settings(self):
        return self._response(self.panel.settings())

    async def control(self):
        try:
            if (
                not (request.content_type or "").lower().startswith("application/json")
                or len(await request.body()) > 32768
            ):
                raise Refused("请发送不超过 32 KB 的 JSON 请求。")
            return self._response(await self.panel.control(await request.json()))
        except Refused as exc:
            return self._response(error=str(exc))
        except Exception as exc:  # noqa: BLE001 - never pass adapter errors or secrets to users.
            self.logger.warning("MinePartner 控制请求失败 (%s)", type(exc).__name__)
            return self._response(error="操作未完成，请检查插件状态。")

    async def terminate(self) -> None:
        if QQRoomFilter.service is self.service:
            QQRoomFilter.service = None
        routes = self.context.registered_web_apis
        routes[:] = [api for api in routes if getattr(api[1], "__self__", None) is not self]
        await self.panel.close()
        await self.service.shutdown()
