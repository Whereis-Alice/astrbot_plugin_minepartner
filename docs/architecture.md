# 选型、运行成本与验证

[使用指南](../README.md) · [部署](deployment.md) · [操作与权限](commands.md)

## 调研与取舍

产品目标是让同一个 QQ 角色作为游戏玩家参与行动，同时保留原有 AstrBot 供应商、人设和管理员体系。以下为设计时对照的上游项目及在本项目里的选择。它们各自的安装条件和许可以上游仓库为准。

| 方向 | 参考的一手资料 | 采用的做法 |
| --- | --- | --- |
| 多人聊天节奏 | [MaiBot](https://github.com/MaiM-with-u/MaiBot)、[群聊主动回复](https://github.com/qa296/astrbot_plugin_group_chat)、[群间核心](https://github.com/ysyhlly/astrbot_plugin_chat_dynamics) | 区分普通旁听、点名、绑定用户和游戏事件。用短期上下文、发言冷却和主动启用的本地台词控制打扰程度 |
| QQ 接入 | [AstrBot](https://github.com/AstrBotDevs/AstrBot/tree/v4.30.5)、[NapCat](https://github.com/NapNeko/NapCatQQ)、[SnowLuma](https://github.com/SnowLuma/SnowLuma)、[OneBot v11](https://github.com/botuniverse/onebot-11) | 复用宿主的平台事件、会话和发送接口，把 QQ 官方事件与 OneBot 路径分开识别。平台实例 ID 参与会话隔离 |
| 消息桥和服内查询 | [Minecraft 适配器](https://github.com/Railgun19457/astrbot_plugin_minecraft_adapter)、[鹊桥互通](https://github.com/XTsat/astrbot_plugin_minecraft_queqiao)、[MineAstr](https://github.com/Hgit-1/MineAstr) | 真实玩家连接可用于无权装插件的服务器。聊天被改写时，提供可独立选择的 Paper 或 Fabric UUID 通道，不依赖 RCON |
| 玩家代理和计划 | [LLM-MC 插件](https://github.com/advent259141/astrbot_plugin_llmmc)、[Mindcraft](https://github.com/mindcraft-bots/mindcraft)、[Voyager](https://github.com/MineDojo/Voyager) | 采用可复用的动作与有限的失败反馈。模型只能选择可验证的操作，禁止模型编写并运行任意代码。在线且符合自主模式时按配置间隔考虑下一步，危险反应留给本地引擎 |
| 游戏动作 | [Mineflayer](https://github.com/PrismarineJS/mineflayer)、[Pathfinder](https://github.com/PrismarineJS/mineflayer-pathfinder)、[Minecraft Data](https://github.com/PrismarineJS/minecraft-data) | 独立 Node 进程持有实体、方块、移动与背包。跟随、敌怪识别和采掘检查在本地走游戏时钟，配方随协议版本读取 |
| 外观与服务器扩展 | [SkinsRestorer](https://github.com/SkinsRestorer/SkinsRestorer)、[Spigot API](https://hub.spigotmc.org/javadocs/spigot/)、[Fabric 网络指南](https://docs.fabricmc.net/develop/networking) | 提供原创账号皮肤。两套桥只递交聊天与发件人身份，操作权限仍归服务器和插件控制 |

## 两个原型带来的改进

重点对照了 [MineBuddy v1.3.1 的固定版本](https://github.com/Whereis-Alice/astrbot_plugin_minebuddy/tree/35021a57249b664c4d1447a23e31e66267688077) 和本地视野实验原型。下表记录功能评估和独立实现的选择。安装包不包含原型源码、原型技能或它们的运行数据，也不接管旧插件的会话或配置。

| 对照点 | 评估与本项目的实现 |
| --- | --- |
| 旧插件 `main.py` 注册的 45 个工具 | 细粒度工具便于定位操作，但其中包含脚本、技能文件和连接生命周期管理。将游戏能力分成 11 个工具，`help` 按需列出授权动作。已接入且有控制权的 QQ 玩家可请聊天模型通过 `minepartner_session` 进出游戏或切换自主模式，模型不执行脚本。`native.py` 复核同一轮的工具权限，跨类动作需逐项通过 |
| 旧插件的精简观察和消息合并 | 按发言人 UUID、会话和可否安排动作分别合并，保留到达顺序，抢先处理急停。默认向 QQ 原生模型只附身份和必要提示，物品、聊天、配方按需查询。游戏对话附短期记录 |
| 危险观察器与战斗技能 | 参考低血、低饥饿、攻击来源和邻近威胁的区分。紧急反应直接在 Node 引擎执行，护卫限制追击并检查玩家遮挡。撤退候选点按方向和终点与其他可见怪物的距离评分。不同服务器可能缺少伤害来源或死亡事件，此时降低结论的确定性 |
| 旧技能的多树种采集 | 允许泛指木头，优先检查立向树干、叶片状态和视线。区分本地预测、服务端方块变更和进入背包三种结果。木板合成可组合普通原木，并保留指定树种的用法。显式指定方块时由玩家先确认位置 |
| 合成、分享与任务回报 | 配方搜索在单一模拟背包内预留材料，按实际库存排序，限制分支、深度和步数。允许就地架设工作台时把工作台与最终物品一起预检。分享时结合新出现的物品、数量与拾取包反馈，不把抛出等同于收货 |
| 视野实验中的可见、记忆和未知 | 用已加载区块和视线复核资源与实体。`perception.js` 只记一小组有用的方块，标记上次可见时间。走散后只到最后见过的地点找人。不会把世界地图逐帧发给模型 |
| 从紧急推送扩展到共同经历 | `companion.py` 将低延迟提醒和可沉默的场景聊天分开。主动聊天只允许回一句话。玩家接这种话时也只走聊天，重新点名才允许行动。模型沉默、超时或玩家插话时，已启用的完工回执仍可单独发回 QQ。材料追问只记目标，按提问顺序更新并重新查库存 |

## 工作流程

```text
QQ 群或私聊 ─ AstrBot 适配器 ─ 会话审批和 UUID 绑定 ─┬─ 精确短句、手动操作
                                                    ├─ 当前人设与分工模型
管理页 ───── AstrBot 插件 API ───────────────────────┘
                          │ 已验证的动作和查询
               本机标准输入输出 / 主动连接的 WebSocket
                          │
                   Mineflayer 游戏引擎 ─ Java 服务器
                          │
              跟随、护卫、避险、寻路、背包、施工
```

1. `main.py` 过滤已接入的 QQ 会话与显式命令。已消费的动作结束本轮宿主处理，普通聊天沿用 AstrBot。原生工具只保留宿主已经允许的子集，使用当前请求独立的工具列表。模型和控制路径都保留原始 UMO，群内单独会话模式下仍可解析发言者自己的人设。
2. `rooms.py` 以平台实例、会话类型和群或用户 ID 分区，保存绑定与地标。配对码只存内存，走游戏私信。聊天来源是结构化数据，旧格式化公屏只作展示。群与私聊各有短期记录和独立路由标识。`visitors.py` 将没有游戏控制权的玩家按 UUID 和频道隔离，合并短句并在发言前复核会话。访客模型只能返回聊天，不能调用工具，提示中没有 QQ 记录和背包。
3. `intent.py` 优先完整匹配本地动作和组合句。`brain.py` 向 AstrBot 请求 JSON 计划或对话。计划步数跟随任务需要，实际受输出长度、传输体积与现场条件影响。模型只看精简快照、少量近邻、当前发言人对应的游戏身份和本会话片段。按需请求附近资源，建筑时再附材料清单。台词准备只发送人设与六种场景。
4. `service.py` 复核控制权、动作、预算与目标。急停会废弃旧任务和迟到的规划。断线、换维度或重生时旧动作失效。涉及材料消耗的任务不会盲目重复。施工按原起点和已放置的方块继续。自主决策有独立身份，不借用绑定玩家的权限或聊天。调用前后及提交时检查玩家任务、跟随目标、会话、急停和当前模式。换目标或新任务到来时作废旧计划。
5. `engine/controller.js` 每两个物理 tick 检查一次本地反应。按常见的 20 tick/s 估算约 100 ms 一次。这是检查周期，网络、服务器 TPS、寻路和实际动作耗时另计。高危敌怪、着火类地形、缺氧和低血威胁优先于跟随及普通工作。自动防御只选指定敌怪，近战复核视线和距离。普通寻路按采掘和建造开关决定是否挖掘或取背包中的可用材料垫脚。蓝图施工和放置期间单独使用不挖不垫的寻路配置，防止拆掉刚建好的墙。
6. `engine/skills.js`、`workshop.js` 与 `blueprints.js` 处理有限时长的任务、版本配方、现场检查和逐块建造。引擎检查实际物品、游戏维度、材料和管理员指令。管理命令经授权后默认提交，支持仅预览和可选的本人一次性确认。

### 人设与游戏会话

`worldtree.py` 通过 AstrBot 运行时查找已启用的世界树插件，检查生效的插件配置。对旅伴直调的请求，在同一个临时游戏事件上依次调用 `on_waiting_llm_request` 与 `on_llm_request`，保留系统提示和额外用户内容两个通道。可选采用单次提供商与模型覆盖。普通 QQ 对话已经由宿主处理，不会由旅伴再注入。游戏事件不送入宿主消息队列，也不获得用户或管理员权限。兼容性测试使用 AstrBot 4.30.5 和世界树 v1.8.0。

合并短句后，完整问候进入纯聊天。待命和急停仅允许发起该动作的当轮发送自己的台词。游戏重生只保留被中断对话的收件身份，复核登录会话、绑定、频道和配置后再接话。不会重发旧计划或把私信发往公屏。
7. `pages/station/` 是 AstrBot 原生静态视图，无外部字体、图床和前端构建步骤。只在页面可见时定期刷新。控制接口由宿主管理面板鉴权，配置保存使用版本标记。不要将插件扩展 API 单独公开反代。
8. `usage.py` 只聚合计数。插件直调读取 `LLMResponse.usage`。QQ 工具回合由 `on_agent_done` 核对本轮事件、调用次数与观察标记，在后台回放主会话 `AgentTurn.events()`。按请求 ID 合并开始与结束事件，每个结束事件只计一次。跳过流式文本、累计快照、上下文占用和其他会话。宿主 4.30.5 的结束钩子先于终止事件，观察任务有超时且不阻塞回复。宿主未提供可用的 `_output_turn` 时仅保留末次报告并标记不完整，只有整轮汇总时单列提示。

## 资源、可靠性与隐私

- 离线且不上线时没有常驻游戏子进程。默认本地模式也不开连接器端口。连接器模式仅在回环地址监听，设备通过 WSS 或本机隧道接入。连接器固定目标，独立限制容器和管理员权限。
- 插件包不包含 `node_modules`、JDK、Gradle、游戏程序或模型权重。按锁文件在开发机安装的引擎依赖，精简前约 526 MiB，去掉固定版本的非 Java 数据后约 124 MiB。数字是磁盘文件体积，运行内存随版本、视距、实体数和地形变化。保留完整依赖可运行 `npm ci --omit=dev --ignore-scripts`。
- 游戏快照定时压缩上报。聊天由消息或具体事件触发，自主规划只在符合模式且空闲时按设置间隔尝试。短期记录按会话隔离，默认缓存 100 行，携带条数调高后按需扩容。同一会话的直调避免重叠，独立访客可以并行。全局同时只做一次主动发言判断。插件每次运行独立统计调用次数。服务器指令、挖掘、放置与容器操作有不同权限层。
- 近 90 个自然日的用量按北京时间、用途、供应商与模型聚合，标准库 SQLite 串行增量写入，读写放在工作线程。每天最多保留 128 种组合，其余按用途归入「其他模型」。未收到请求时不创建新数据库。常规状态接口只返回今天的汇总与修订号，历史接口只在打开用量页、范围或数据变化时读取。写入失败保留内存增量并重试，读取损坏文件时保留原文件并提示。正常重载会等待已提交的数据写完。
- 保持群聊「前缀转发」直到所有参与者知情。使用受信任的服务器和适配器。服务器属于游戏侧身份的信任边界，任何在线服务器都能看到发到它的内容，含私信。绑定证明的是当前 QQ 发送人能读取角色私信。插件无法独立证明离线服上的现实身份。
- 模型输出、玩家聊天和物品数据均视为输入。系统提示不构成访问控制。动作归一化后再验权，未支持的操作拒绝，模型无终端或控制台。授权采掘、容器和施工仍会影响真实世界，建议先在备份存档尝试。管理员请使用最小权限，确认领地规则与服主许可。

## 测试范围

开发环境使用 Python 3.12、AstrBot 4.30.5、Node.js 24。下表区分实际使用的库和模拟端。

| 层次 | 已检查 | 仍需在自己的环境确认 |
| --- | --- | --- |
| Python、Node | 访客公屏与私信隔离、多人点名与追问、狩猎掉落、自主决策让位、权限撤销、急停并发、过期计划、台词路由、材料与配方、危险反应、会话隔离 | 自定义权限和其他插件联动 |
| AstrBot | 实际 SDK 的元数据、事件、模型工具和 Web API。三个适配器名下构造群聊和私聊事件。用确定性模型走宿主工具循环，先查背包，再靠近、给面包并核对拾取 | 真实 QQ 账号、平台审核和主动消息额度 |
| Java 协议 | 实际 Mineflayer 客户端连接本机协议模拟端，覆盖直连、反向连接、1.20.1 与 1.21.11 无桥无 QQ 访客公屏和私信、角色绑定、私聊、采掘、护卫受伤、墙后敌怪、死亡回执、入夜主动交流与接话、工作台与木镐、重连、指令审批、模型分工与定制施工 | 正版 OAuth、实际服务器的碰撞、延迟、保护、反作弊和插件链 |
| 建筑 | 六张内置图纸逐块与期望坐标、材料核对，小屋 71 块含急停续建。模型由确定性测试替身提供 | 自然地形、不同输入模型生成图纸的可施工性 |
| 用量 | 实际 SDK 工具循环与测试模型核对 3 次请求、2 次工具调用、1 个回合，检查跨日、重载、流式去重、报告缺失和写入故障 | 不同供应商的实际字段、计价和宿主自定义运行时 |
| 管理页 | 无外部网络的 Chromium，模拟宿主 API，320 至 1280 像素的十种宽度，浅色与深色，含用量筛选、CSV、确认、取消和配置保存 | 自定义 Dashboard、旧浏览器 |
| 可选服务端桥 | 用固定 Spigot API 编译、Fabric Loom 编译和 remap，验证 JAR 结构与通道协议 | 未启动真实游戏或在目标模组组合中加载 JAR |

项目历次隔离协议烟测版本为 `1.19.4`、`1.20.1`、`1.20.2`、`1.20.4`、`1.20.6`、`1.21.1`、`1.21.3`、`1.21.4`、`1.21.5`、`1.21.8`、`1.21.11` 与 `26.1`。不同版本的覆盖深度不同，所有版本都不承诺支持特殊握手插件。真实游戏验收请由玩家自行启动并确认授权。

## 本地复现

从仓库根目录运行。测试只需本地模拟端，不用真实 QQ、模型密钥或 Minecraft 账号。网络测试如需下载依赖请先完成 `npm run setup`。

```sh
npm --prefix engine run setup
npm --prefix engine test
python -m unittest discover -s tests -p test_core.py
python -m unittest discover -s tests -p test_usage.py
python -m unittest discover -s tests -p test_setup.py
python -m unittest discover -s tests -p test_protocol.py -v
```

完整施工矩阵需设置环境变量 `MINEPARTNER_STRUCTURES=all`。另设 `MINEPARTNER_VERSION=26.1` 可附加指定版本协议检查。测试使用回环端口，完整矩阵需要数分钟。AstrBot SDK 验证需要安装 `astrbot==4.30.5` 的隔离环境，开启 `MINEPARTNER_SDK_TEST=1` 后运行 `python -m unittest discover -s tests -p test_astrbot.py -v`。浏览器检查用外部开发环境提供 `playwright-core` 和 Chrome，执行 `node tests/ui.cjs`。支持用 `CHROME_PATH` 指定浏览器，`MINEPARTNER_SCREENSHOTS` 指定截图目录。静态检查使用 `ruff check` 和 `ruff format --check`。

## 分发包构建

- 运行 `python tools/package.py --out dist` 可生成插件 ZIP、独立连接器 ZIP、皮肤及 SHA-256 清单。打包仅包含显式列出的文件。图形素材由 `tools/art.py` 生成，开发期才需要 Pillow。
- 追加两个服务端桥时，使用 JDK 21 或更高版本、Gradle 9.3.1、Fabric Loom 1.15.5，先运行 `gradle --no-daemon -p fabric build`。构建仅编译服务端桥，不启动游戏。Fabric 版固定为 Minecraft 1.21.1 和 Java 21。
- 从 [Spigot 快照仓库](https://hub.spigotmc.org/nexus/content/repositories/snapshots/org/spigotmc/spigot-api/1.20.4-R0.1-SNAPSHOT/spigot-api-1.20.4-R0.1-20240423.152506-123.jar) 获取构建用 API。文件的 SHA-256 必须为 `a6e6a32e882ec3861be5ef307c5289e3926c0a25489d66da880e98a83e139592`。以 `python tools/package.py --out dist --spigot-api /path/to/spigot-api.jar` 编译 Java 17 目标并打全套包。两个 JAR 均不包含游戏服务端或 API 本体。
- 在下载目录用 `sha256sum -c SHA256SUMS.txt` 检查全部文件。单独下载某项时用 `Get-FileHash -Algorithm SHA256 -LiteralPath 文件名` 或 `sha256sum 文件名` 与清单中对应值比对。
