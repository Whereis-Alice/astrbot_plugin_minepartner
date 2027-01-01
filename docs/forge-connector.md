# MinePartner Forge 电脑连接器

用在 AstrBot 与游戏服之间网络不稳、电脑连两边较稳定的场景。由电脑发起两条出站连接。电脑无需公网地址，玩家客户端退出后仍能让伙伴独立在线。电脑待机、断网或退出连接器会中断中转。

需要 Node.js 22 或更高版本，无需 npm 安装。SSH 线路还需要 OpenSSH 客户端和可免交互使用的 SSH 身份。配套 Minecraft Java 1.20.1 独立服、Forge 伙伴 0.1.3 和 AstrBot 插件 v1.8.0-beta.3。已有 0.1.2 配对可以直接沿用。普通原版服务器请用 MinePartner-Connector。

## 连接前准备

1. 在「方块旅伴 → 服务器」选择「Forge 1.20.1 · 服务端伙伴」和「电脑中转」。填写从电脑访问的游戏地址和端口，以及同服唯一的伙伴游戏名。保存为当前档案，再从「引擎环境」生成配对。插件的连接器端口保留默认即可，属于 AstrBot 侧。
2. 将 `mp-server-游戏名.json` 私下交给服主，保存到游戏服 `config/minepartner-bots/`。服主执行 `minepartner reload`。仅更换现有角色时覆盖该角色原文件，勿同时保留两份。
3. 将 `forge-pc-游戏名.json` **只留在自己的电脑**。配对文件不能公开。文件中不需要填写 SSH 口令。请将解压目录保存在自己的受保护文件夹，避免网盘共享。多人同服时每位使用者用自己的 AstrBot 生成各自文件。
4. 复制 `forge-ssh.example.json` 为 `forge-ssh.json`，放在 `forge-connector.js` 旁边。只在这台电脑配置去 AstrBot 的路线。下表三选一。

| 使用情形 | forge-ssh.json 的内容 |
| --- | --- |
| AstrBot 在远程主机，使用 SSH | 参考示例填主机、端口和账号。identity 填私钥文件的绝对路径，例如 `D:/keys/minepartner.pem`，使用 SSH 代理或默认身份可留空 |
| 电脑能经本机回环访问 AstrBot 监听端口 | `{"mode":"loopback"}` |
| 已有提供有效证书的 AstrBot 反向代理 | `{"mode":"wss","url":"wss://astrbot.example.org/minepartner"}` |

SSH 连接会核对已有主机记录。首次请在电脑上通过可信渠道核实主机指纹，并用 OpenSSH 确认能连上该主机。需要允许转发至 AstrBot 所在主机的回环端口。若 AstrBot 在容器内，请保证宿主机回环可达插件监听。无需把 AstrBot 的回环端口公开。连接器用系统 SSH 的标准输入输出转发，无需手工开启固定本地隧道。不要运行来自别人的 SSH 配置。

如果你为 AstrBot 单独维护了一份已核实的 OpenSSH 主机记录，可以在本机 `forge-ssh.json` 增加 `"knownHosts": "D:/keys/forge-known-hosts"`。此项只从本机线路文件读取，省略时沿用系统默认记录。遇到主机密钥变化时，请先通过可信渠道核对新指纹，再更新对应记录。不要关闭主机校验。

## 导入与启动

- Windows 将自己下载的 `forge-pc-游戏名.json` 拖到 `start-forge.cmd` 上。确认导入完成后双击脚本启动。命令行可用 `start-forge.cmd --check` 做离线检查。
- macOS 或 Linux 先执行 `sh start-forge.sh --import "/路径/forge-pc-游戏名.json"`，再执行 `sh start-forge.sh`。离线检查用 `sh start-forge.sh --check`。
- 也可手动将电脑文件保存为脚本旁的 `forge-pc.json`。重新导出电脑文件后旧的 AstrBot 配对码失效，需重新导入并重启连接器。导入只检查和保存文件，不会自动上号。
- 看到「已配对」后，在 AstrBot 的「营地」点击「加入游戏」，或通过已授权的 QQ 会话叫伙伴上号。看到角色在线后可说「跟着我进屋」「进屋后找张床设重生点」。退出游戏请先让伙伴下线，再关窗口。
- 每个解压目录保留一套当前角色的配对。需要切换时可重新导入，或给各服务器使用不同目录，启动对应的那份。不同 AstrBot 的连接器可以同时运行。不要同时用两个控制端接管同一个角色。

## 排查

离线检查只校验本机文件，无法证明公网链路已通。电脑只需能访问 AstrBot 和游戏服。游戏端要求服务商能将游戏 TCP 端口原样转给 Forge，并允许伙伴协议 TLS 1.3。仅允许 Minecraft 登录流量的代理可能会拒绝。普通玩家能进游戏不能证明伙伴通道可用。

- AstrBot 通道未接通时，检查当前插件、线路、SSH 主机信任、转发权限和 AstrBot 回环监听。原版连接器的密钥不能替代 Forge 配对。
- 游戏通道未接通时，查服主控制台 `minepartner status`、伙伴版本、当前档案、游戏端口是否透传及配对文件。不要占用 SFTP 或语音端口。若该端口不支持伙伴协议，可选游戏服主动连 AstrBot 的反向 WSS，前提是另有可达入口。
- 断线后自动重试，服端会暂留已在线角色约 90 秒并停下当前任务。重连不重复提交已发出的游戏动作。可用 `/mp 回执` 和背包核对现场。
- 只需给服主服端文件。电脑文件、SSH 私钥和配对内容均不要贴到日志、群聊或仓库。怀疑电脑配对材料泄露时，请完整重新配对并更换服端文件。
