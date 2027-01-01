# MinePartner 内网连接器

此包适用于原版协议。选择 Forge 1.20.1 服务端伙伴时，电脑中转请用单独的 `MinePartner-Forge-Connector` 包，参阅 [Forge 电脑中转](https://github.com/Whereis-Alice/astrbot_plugin_minepartner/blob/main/docs/forge-connector.md)。原版 `connector.json` 与 Forge 配对文件独立。

让游戏引擎在能访问 Minecraft 的电脑上运行。电脑主动连接 AstrBot，移动、护卫、施工都在电脑上计算。只需一个本地引擎或一个内网连接器。公网可直达的游戏服可以直接选「本地引擎」，无需本包。

## 首次配对

1. 将与插件匹配的电脑连接器 ZIP 完整解压到一个有写入权限的目录，或使用[本项目源码](https://github.com/Whereis-Alice/astrbot_plugin_minepartner)里的 `engine/` 目录，安装 [Node.js](https://nodejs.org/) 22 或更高版本，包含 npm。首装需要联网下载依赖，请预留 1 GB。
2. 在 AstrBot 的「方块旅伴 → 服务器」里选择「内网连接器」，回环端口默认 `28746`。设定**从电脑看过去**的游戏地址。游戏也在这台电脑上时，可填 `127.0.0.1` 和实际游戏端口。保存后点「生成连接器密钥」，仅显示一次。
3. 用下面两种方式之一连通面板。连接器地址中不能放口令、参数或片段。面板和游戏服在同一台电脑上时可直接使用默认回环地址。
4. Windows 双击 `start-connector.cmd`，Linux 或 macOS 在解压目录运行 `sh start-connector.sh`。首次自动安装依赖并启动配对向导。依次填写连接器地址、游戏地址、游戏端口、游戏名或账号标记、登录方式和连接器密钥。密钥输入时隐藏。
5. 看到「已连接 AstrBot，等待面板指令」后，保持终端和隧道开启。在营地点「加入游戏」。微软设备登录码仅在这台电脑的终端显示。用旅伴自己的账号授权，勿转发设备码。

**四项必须逐字一致**　面板和 `connector.json` 的 `host`、`port`、`username`、`auth`。例如 `localhost` 与 `127.0.0.1` 指向同一台机器时，字符串也需要一致。配对不会自动改变服务端配置。

## 多个服务器

连接器仍支持只写一个服务器的旧配置。要给同一台电脑增加目标，保留原文件里的连接器地址、配对密钥和第一台服务器，在 `connector.json` 最外层加入 `targets` 数组。下面是数组的值，按实际情况替换每个目标。

```json
[
  {
    "host": "build.example.org",
    "port": 25567,
    "username": "MinePartner",
    "auth": "offline",
    "allow_storage": true,
    "allow_commands": false
  },
  {
    "host": "survival.example.org",
    "port": 25565,
    "username": "PartnerJava",
    "auth": "microsoft",
    "allow_storage": true,
    "allow_commands": true
  }
]
```

保存后重启连接器。在管理页把这些目标分别存成档案，连接方式选「内网连接器」，同一条隧道使用相同的回环端口。以后选服无需反复改文件。一次连接一个目标，按地址、端口、账号标记和登录方式匹配第一条完整记录。每台服务器分别决定容器和指令权限，省略时两项都关闭，面板也需要开启。第一台服务器的权限不会自动传给其他服。只用本地引擎时无需配置此文件。

## 方案 A　SSH 本地端口转发

适合有 AstrBot 主机 SSH 访问权的管理员。先在电脑打开一个终端，将下方示例的登录账号、主机名和 SSH 端口换成自己的值。保持终端开启，连接器用默认地址 `ws://127.0.0.1:28746/minepartner`。

```sh
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 127.0.0.1:28746:127.0.0.1:28746 -p 22 operator@bot.example.org
```

第一个端口是电脑端口，第二个是 AstrBot 侧的回环端口。若电脑端口占用，改第一个端口和连接器地址即可。先确认服务器主机密钥。使用容器时，SSH 服务端必须能访问插件所在网络命名空间的回环地址。

## 方案 B　已有 HTTPS 站点的 WSS 反向代理

适合向朋友提供一个专用的配对地址。以下 Nginx 片段放在已有有效 TLS 证书、与 AstrBot 共用回环网络的 `server` 内。仅代理连接器路径。不要暴露 AstrBot 管理端口。

```nginx
location = /minepartner {
    proxy_pass http://127.0.0.1:28746;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_read_timeout 75s;
    proxy_send_timeout 75s;
}
```

使用 `wss://bot.example.org/minepartner`，将域名替换为实际站点。公网只接受 WSS，需使用系统可信证书。插件仅监听 `127.0.0.1`，拒绝浏览器 Origin。不要让代理插入 Origin 或记录 WebSocket 帧。若使用容器，可将反代作为共用 AstrBot 网络命名空间的伴随容器。

## 手动运行与更新

**升级到 v1.7.1 时，请同步更新电脑端。** 自动备料、装备选择、交付核对、施工前复查和建筑识别都由电脑上的引擎负责。升级时保留 `.minepartner/`，其中的 `terrain/` 保存最近观察到的施工位置。连接后「服务器」应显示「自动备料与物品核对　支持」。v1.4 至 v1.6 仍可使用已有的兼容动作，交付、存取和需要现场核对的新参数会要求同步升级，缺少新功能时会提示更新。早于 v1.4 的连接器缺少地形识别能力，须先升级。保留原有的私有配置、账号缓存和隧道设置，无需重新绑定玩家。连接器显示已连接表示电脑已就绪，旅伴是否已进服请看「营地」。

```sh
npm run setup
npm run pair
node connector.js
```

已有 `connector.json` 时跳过配对。向导不会覆盖已有文件。可指定配置路径，如 `node connector.js /home/operator/minepartner/connector.json`。

1. 先在「营地」离开游戏，用 Ctrl+C 结束旧连接器，保留旧目录作为备份。
2. 将 `MinePartner-Connector-v1.7.1.zip` 解压到新目录，也可使用同版本源码中的 `engine/`。从源码构建独立 ZIP 时，在仓库根目录执行 `python tools/package.py --out dist`。确认新目录有 `navigation.js`、`terrain.js`、`equipment.js`、`exploration.js`、`doors.js`、`provision.js`、`products.js` 和 `combat.js`，在其中执行 `npm run setup`。
3. 复制自己的 `connector.json` 和 `.minepartner/` 到新目录，或指定原配置文件路径。启动新目录里的 `node connector.js`。如果使用快捷方式或开机启动脚本，记得更新它的工作目录。回「营地」加入游戏。

不要将个人配置或登录目录打包发给别人。

- `connector.json` 是本机私有配置，`.minepartner/auth/` 存放微软授权缓存。丢失密钥时在离线状态轮换，再修改本地文件。不要把 AstrBot API 密钥、微软密码或 SSH 私钥填进配对向导。
- 本机的 `allow_commands` 和 `allow_storage` 均默认关闭。需要指令或容器交互时，须同时在本机文件设为 `true` 并在面板授权，然后重启连接器。普通采集和建造受面板权限控制，只与信任的 AstrBot 管理员配对。
- 家里网络中断会停止游戏子进程。恢复连接时不重放旧动作。若不想自动重连，请先点「离开游戏」。
- 本地游戏目标是局域网开放的单人世界时，留意每次开放后显示的实际端口。更改地址、端口、登录标记或连接方式会切换绑定空间。

[完整项目与源码](https://github.com/Whereis-Alice/astrbot_plugin_minepartner) · AGPL-3.0-or-later
