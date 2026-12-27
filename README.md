<p align="center">
  <img src="logo.png" width="108" alt="方块旅伴的像素探险机器人">
</p>
<h1 align="center">方块旅伴 · MinePartner</h1>
<p align="center">让 QQ 里熟悉的 AstrBot 角色，作为一名玩家陪你探索 Minecraft Java 版。</p>
<p align="center">
  <a href="https://github.com/Whereis-Alice/astrbot_plugin_minepartner/releases/latest">下载安装包</a>　·　<a href="docs/deployment.md">服务器接入</a>　·　<a href="docs/commands.md">指令速查</a>　·　<a href="docs/architecture.md">选型与验证</a>
</p>

在 QQ 里照常叫醒你的角色，说「我快饿死了，你看看包里还有没有面包，有的话分我两块」。模型可以先查背包，再让旅伴走到你的游戏角色面前扔面包。游戏里看到谁捡走了，就按实际情况反馈。没看清时会问你有没有捡到。

**沿用会话人设，名字由你决定。** 可以边走边聊，也可以让它安静地跟着。入夜、重逢、打完一场或盖好房子时，旅伴有机会主动说一句。遇到怪物和危险地形，游戏引擎直接反应。

![方块旅伴管理页，离线示例](https://raw.githubusercontent.com/Whereis-Alice/astrbot_plugin_minepartner/main/docs/camp.png)

## 我需要下载什么？

在 [Releases](https://github.com/Whereis-Alice/astrbot_plugin_minepartner/releases/latest) 里按需下载。**只用公网服时通常只要第一项。**

| 文件 | 放在哪里 | 用途 |
| --- | --- | --- |
| [AstrBot 插件 ZIP](https://github.com/Whereis-Alice/astrbot_plugin_minepartner/releases/latest/download/astrbot_plugin_minepartner-v1.1.1.zip) | AstrBot 插件管理 → 上传安装 | 必装。自带管理页、游戏引擎源码和依赖锁文件 |
| [电脑连接器 ZIP](https://github.com/Whereis-Alice/astrbot_plugin_minepartner/releases/latest/download/MinePartner-Connector-v1.1.1.zip) | 能访问内网游戏服的电脑 | 电脑主动连 AstrBot，家中无需开放 Minecraft 端口 |
| [Paper / Spigot 桥](https://github.com/Whereis-Alice/astrbot_plugin_minepartner/releases/latest/download/MinePartner-Paper-v1.1.1.jar) | 对应服务端的 `plugins/` | 聊天被改写时提供显式消息和 UUID 通道 |
| [Fabric 1.21.1 桥](https://github.com/Whereis-Alice/astrbot_plugin_minepartner/releases/latest/download/MinePartner-Fabric-1.21.1-v1.1.1.jar) | Fabric 独立服务端的 `mods/` | 提供 `/mpchat` 和 `/mpwhisper`，需 Fabric API |
| [探险机器人皮肤](assets/scout-classic.png) | 旅伴的 Java 账号或兼容的皮肤插件 | 64 × 64，选择经典手臂 |

需要 AstrBot 4.30.5 至 4.x，游戏引擎所在的机器需要 Node.js 22+ 和 npm。使用连接器时 AstrBot 主机可以不装 Node.js。默认离线、无会话、无管理指令权限。没有额外的 Python 包或独立数据库。

## 第一次上线

1. 上传插件 ZIP，或在 AstrBot 中用本仓库地址安装。打开「方块旅伴」的管理页，进入「服务器」。
2. 公网或可直达的服务器选**本地引擎**，点击「安装引擎依赖」，预留 1 GB 临时空间。游戏在家里且云端无法直达时，改用[内网连接器](docs/connector.md)。
3. 服务器地址与端口分开填。正版服选择微软登录，给旅伴使用独立的 Java 账号。只有明确允许离线账号的服务器才选 `offline`。保存后回「营地」点「加入游戏」。
4. 在「人设与模型」选择已有的 AstrBot 供应商，或者全部留空继承会话设置。让玩家也进入同一世界并站在旅伴附近。
5. 在目标 QQ 群或私聊发 `/mp apply`。普通用户等待面板审批，AstrBot 管理员可直接接入。发送 `/mp bind Alex`，把 Alex 换成自己的在线游戏名。查看游戏内私信，在**原 QQ 会话**发 `/mp confirm 六位数字`。
6. 发送 `/mp whoami` 确认身份。**在 QQ 里按平时的方式唤醒角色，直接说「陪我下矿，先穿好护甲再保护我」。** 使用支持工具调用的聊天模型。若人设限制了工具，在 AstrBot 人设设置中勾选对应的 `minepartner_` 工具。管理页「人设与模型」可查看注册状态和调用计数。
7. 在游戏内用当前人设名或游戏名喊它，也可以发 `!mp 跟着我`。需要立即停止时，在 QQ 发 `/mp 急停`、在游戏发 `!mp 急停` 或按管理页的急停。

> 默认 QQ 只把 `#mc 文本` 或 `/mp say 文本` 等显式消息发往游戏。确认双方都同意转发后，可在「会话」改为全量文字同步。公屏只进一个启用的群，QQ 私聊只与绑定角色的游戏私信互通。QQ 官方机器人受事件可见性和主动消息权限限制，默认用 `/mp log` 补看。

## 怎样一起聊天？

下面是一段示例。实际台词由当前人设、最近的共同经历和模型决定。

> 玩家在 QQ 说「过来一下，我想在这儿安家。」<br>
> 入夜后，旅伴在游戏里主动问「今晚住树上，还是就在河边搭个窝？」<br>
> 玩家在公屏说「树屋吧，河边有点吵。」<br>
> 旅伴接话「那我要靠窗那一边。」

点名后的 60 秒内，同一绑定玩家默认能再接三句。别人插话就结束接话。旅伴主动开口后，免点名的回复只聊天，想安排施工请再喊它的名字。`/mp 陪伴 安静` 可暂停主动说话，`/mp 陪伴 默认` 恢复。详见[对话规则和工具授权](docs/commands.md#人设智能与消耗)。

![人设、五类模型和工具状态](https://raw.githubusercontent.com/Whereis-Alice/astrbot_plugin_minepartner/main/docs/brain.png)

## 可以一起做什么？

自然聊天由 AstrBot 决定是否调用工具。想直接执行、节省模型调用时，可以用下列指令。

| 你说的话 | 旅伴的行动 |
| --- | --- |
| `/mp 先整备，再保护我` | 填补空装备槽，跟随并护卫，走散时等候 90 秒 |
| `/mp 台词 开启` | 按当前人设一次生成六句短台词，之后遇险、重逢等场景在本地使用 |
| `/mp 侦察`、`/mp inventory` | 检查附近实体和资源、查看随身物品 |
| `/mp threats`、`/mp clear 3 zombie`、`/mp disengage` | 观察威胁、清理最多三只附近僵尸、脱战 |
| `/mp needs wooden_pickaxe 1` | 查木镐用料、中间步骤、工作台位置和连工作台一起准备的成本 |
| `/mp make wooden_pickaxe 1 bench` | 缺工作台时允许用背包材料制作并放置，之后合成木镐 |
| `/mp 做八块木板材料够吗？`、`/mp 现在还差什么？` | 记住你刚才问的目标，重新盘点材料，查询不动背包 |
| `/mp 先砍三根木头，然后合成八块木板，再跟着我` | 根据树冠选择普通原木，可用多种原木分别做木板，最多八步，失败即停 |
| `/mp mark 家`、`/mp 回家` | 记下旅伴脚下的坐标，再在同一维度寻路返回 |
| `/mp supplies cabin`、`/mp prepare cabin` | 计算缺料，用背包里的原料连锁合成 |
| `/mp design 用木板建个带窗的岗亭` | 建筑模型生成分层蓝图，通过施工检查后开始放置 |
| `/mp suggest 让天晴起来` | 已获授权的管理员预览模型建议的白名单指令，确认后发送 |

![可旋转的蓝图预览和材料清单](https://raw.githubusercontent.com/Whereis-Alice/astrbot_plugin_minepartner/main/docs/build.png)

内置林间小屋、观景亭、营地、木桥、瞭望塔和城墙。可逐层查看、检查地基与材料、指定起点、取消和续建。模型自定义建筑上限为 12 × 12 × 6，实际大小还受方块预算、地形、可达性、材料和服务器权限约束。

## 兼容范围

- 支持 NapCat、SnowLuma 的 OneBot v11 接入，以及 AstrBot 的 QQ 官方机器人和 Webhook 适配器。只同步平台下发的文字。群和私聊分别授权、分别验证身份。
- 可以加入自己电脑、其他主机和经服主允许的第三方 Java 服。一次连接一个服务器。收藏切换时，审批、绑定和地标按目标隔离。
- 插件服、服务端 Mod 服需允许原版协议客户端。强制安装客户端模组、特殊握手、专用启动器、网页验证和自定义登录插件可能阻止连接。服务端桥仅负责聊天。未支持基岩版、任意整合包或反作弊绕过。
- 独立模型预算默认每小时 36 次，其中主动搭话判断最多 4 次，两者都可以设为 0。跟随、护卫、基础动作、避险和内置蓝图不需要模型。AstrBot 自己的普通聊天计费另算。
- 在隔离环境用真实 Mineflayer 和 Java 协议模拟端测试。兼容性结果与未覆盖的实服场景见[验证说明](docs/architecture.md#测试范围)。

## 文档与许可

[部署与排错](docs/deployment.md) · [连接器快速上手](docs/connector.md) · [命令与权限](docs/commands.md) · [工程、调研与复现](docs/architecture.md) · [更新日志](CHANGELOG.md)

由 Whereis-Alice 发布，按 [AGPL-3.0-or-later](LICENSE) 授权。可在 QQ 中通过 `/mp source` 获取源码地址。独立社区项目，与 Mojang、Microsoft、腾讯没有隶属关系。请遵守服务器规则并事先取得聊天参与者同意。
