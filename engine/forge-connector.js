'use strict'

// No Minecraft client or npm install required. Only the local operator chooses the SSH destination.
const fs = require('node:fs')
const path = require('node:path')
const net = require('node:net')
const tls = require('node:tls')
const { X509Certificate, createPrivateKey } = require('node:crypto')
const { spawn } = require('node:child_process')

const protocol = 'minepartner/1'
const frameSize = 65536
class SetupError extends Error {}
function check (test, message = '配对文件格式不正确，请从 Forge 电脑中转页重新下载。') {
  if (!test) throw new SetupError(message)
}

function read (file) {
  check(fs.statSync(file).size < 16384)
  return JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''))
}
function port (value) { return Number.isSafeInteger(value) && value > 0 && value <= 65535 }
function host (value) {
  return typeof value === 'string' && value.length <= 253 && (net.isIP(value) ||
    value.split('.').every(s => /^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$/.test(s)))
}
function validate (p) {
  check(p?.mode === 'minepartner-forge-1' && /^[0-9a-f]{32}\.minepartner\.invalid$/.test(p.name))
  check(host(p.host) && port(p.port) && port(p.relay_port) && p.relay_port >= 1024)
  check(typeof p.username === 'string' && /^[a-zA-Z0-9_]{1,16}$/.test(p.username))
  check(typeof p.token === 'string' && /^[a-zA-Z0-9_-]{40,90}$/.test(p.token))
  const server = new X509Certificate(p.server)
  const client = new X509Certificate(p.cert)
  check(server.checkHost(p.name) === p.name && client.checkPrivateKey(createPrivateKey(p.key)))
  check(!client.ca && !server.ca && server.fingerprint256 !== client.fingerprint256)
  for (const cert of [server, client]) {
    check(Date.parse(cert.validFrom) <= Date.now() && Date.parse(cert.validTo) > Date.now(),
      '配对证书过期或电脑时间有误，请校准时间或重新配对。')
  }
  return p
}
function validateRoute (s) {
  if (s?.mode === 'loopback') return s
  if (s?.mode === 'wss') {
    const u = new URL(s.url)
    check(u.protocol === 'wss:' && !u.username && !u.password && !u.search && !u.hash &&
      u.port !== '0' && u.pathname === '/minepartner', '请填写有效的 AstrBot WSS 地址。')
    return s
  }
  check(s?.mode === 'ssh' && host(s.host) && port(s.port) && typeof s.user === 'string' && /^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}$/.test(s.user),
    '请在 forge-ssh.json 设置 SSH 主机、用户和端口。')
  if (s.identity) check(typeof s.identity === 'string' && path.isAbsolute(s.identity) &&
    fs.existsSync(s.identity) && fs.statSync(s.identity).isFile(), '请检查 SSH 密钥路径。')
  if (s.knownHosts !== undefined) {
    check(typeof s.knownHosts === 'string' && path.isAbsolute(s.knownHosts) &&
      !/["%\x00-\x1f\x7f]|\$\{/.test(s.knownHosts) && fs.existsSync(s.knownHosts) &&
      fs.statSync(s.knownHosts).isFile() && fs.statSync(s.knownHosts).size > 0,
      '请检查本机 SSH 主机信任文件 knownHosts 的绝对路径和内容。')
  }
  return s
}
function sshArgs (route, target) {
  // Only the local operator's route can specify a dedicated trusted-hosts file.
  const trust = route.knownHosts && (process.platform === 'win32' ? route.knownHosts.replaceAll('\\', '/') : route.knownHosts)
  return ['-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'ClearAllForwardings=yes',
    '-o', 'ConnectTimeout=12', '-o', 'ServerAliveInterval=12', '-o', 'ServerAliveCountMax=3',
    ...(trust ? ['-o', 'UserKnownHostsFile="' + trust + '"', '-o', 'UpdateHostKeys=no'] : []),
    ...(route.identity ? ['-i', route.identity, '-o', 'IdentitiesOnly=yes'] : []),
    '-p', String(route.port), '-W', '127.0.0.1:' + target, route.user + '@' + route.host]
}

// A one-use loopback socket lets Node's WebSocket talk through OpenSSH stdio. The server closes
// as soon as this client connects. No fixed local port, detached SSH window or remote listener.
function upstream (route, relayPort, open, fail, launch = spawn) {
  if (route.mode !== 'ssh') {
    open(route.mode === 'loopback' ? 'ws://127.0.0.1:' + relayPort + '/minepartner' : route.url)
    return () => {}
  }
  let child, peer, closed = false
  function error () { if (!closed) fail('SSH 未连通。请检查密钥、已信任主机和 AstrBot 端的插件监听。') }
  const server = net.createServer(socket => {
    if (closed || peer) return socket.destroy()
    peer = socket
    server.close()
    try {
      child = launch('ssh', sshArgs(route, relayPort), { stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true })
    } catch { error(); return }
    child.on('error', error)
    child.once('exit', () => { if (!closed) error() })
    child.stdin.on('error', error)
    child.stdout.on('error', error)
    socket.on('error', error)
    child.stdout.pipe(socket)
    socket.pipe(child.stdin)
  })
  server.on('error', error)
  server.listen({ host: '127.0.0.1', port: 0, exclusive: true }, () => {
    if (closed) return server.close()
    open('ws://127.0.0.1:' + server.address().port + '/minepartner')
  })
  return () => {
    closed = true
    if (server.listening) server.close()
    peer?.destroy()
    if (child && child.exitCode == null) child.kill()
  }
}

function target (p, meta) {
  return meta?.username === p.username && meta.host?.toLowerCase() === p.host.toLowerCase() && meta.port === p.port
}

function connect (p, route, report, done, launch) {
  let ws, game, tunnel, timer, ended = false, paired = false, hello = false
  let received = 0, lastGame = Date.now(), lastCloud = lastGame, sentBeat = lastGame
  const frame = Buffer.alloc(frameSize)
  const serverCert = new X509Certificate(p.server)
  function finish (reason, stop = false) {
    if (ended) return
    ended = true
    clearInterval(timer)
    game?.destroy()
    if (ws && ws.readyState < 2) ws.close()
    tunnel?.()
    done(reason, stop, paired)
  }
  function sendCloud (msg) {
    const line = JSON.stringify(msg)
    check(ws.readyState === 1 && ws.bufferedAmount < 512 * 1024 && Buffer.byteLength(line) < frameSize)
    ws.send(line)
  }
  function sendGame (msg) {
    const line = JSON.stringify(msg)
    check(game?.writable && game.writableLength < 512 * 1024 && Buffer.byteLength(line) < frameSize)
    game.write(line + '\n')
  }
  function fromGame (msg) {
    lastGame = Date.now()
    if (!hello) {
      check(msg.protocol === 1 && msg.terrain === 1 && msg.forge === 1 && msg.minecraft === '1.20.1' &&
        Array.isArray(msg.actions) && !Object.hasOwn(msg, 'token') && target(p, msg))
      hello = true
      sendCloud({ ...msg, token: p.token, pc: 1 })
      return
    }
    check(paired)
    if (Object.hasOwn(msg, 'heartbeat')) sendGame({ heartbeat: true })
    else {
      check(Number.isSafeInteger(msg.id) || (typeof msg.event === 'string' && typeof msg.data === 'object'))
      sendCloud(msg)
      if (msg.event === 'end') report('角色已离开，连接器继续待命。')
    }
  }
  function readGame (chunk) {
    if (ended) return
    try {
      for (let offset = 0; offset < chunk.length;) {
        const eol = chunk.indexOf(10, offset)
        const end = eol < 0 ? chunk.length : eol
        const size = end - offset
        check(received + size < frameSize)
        chunk.copy(frame, received, offset, end)
        received += size
        if (eol < 0) break
        const line = new TextDecoder('utf-8', { fatal: true }).decode(frame.subarray(0, received))
        received = 0
        fromGame(JSON.parse(line))
        offset = end + 1
      }
    } catch { finish('游戏服消息异常或角色档案不一致。') }
  }
  function openGame () {
    if (ended) return
    report('AstrBot 通道已接通，正在验证游戏服。')
    try {
      game = tls.connect({
        host: p.host, port: p.port, servername: p.name, ca: p.server, key: p.key, cert: p.cert,
        rejectUnauthorized: true, minVersion: 'TLSv1.3', ALPNProtocols: [protocol]
      }, () => {
        if (ended) return
        if (!game.authorized || game.alpnProtocol !== protocol ||
            !serverCert.raw.equals(game.getPeerCertificate().raw)) return finish('游戏服证书不匹配，请重新配对。')
        game.setNoDelay(true)
        game.on('data', readGame)
      })
      game.on('error', () => finish('游戏通道未接通。检查模组、游戏端口、配对文件和托管平台的协议支持。'))
      game.on('close', () => finish('游戏通道已关闭。请检查服端状态或是否已有其他连接器。'))
    } catch { finish('游戏端证书或配对文件无效。', true) }
  }
  function openCloud (url) {
    if (ended) return
    ws = new WebSocket(url)
    ws.addEventListener('open', openGame)
    ws.addEventListener('message', e => {
      if (ended) return
      try {
        check(typeof e.data === 'string' && Buffer.byteLength(e.data) < frameSize && hello)
        const msg = JSON.parse(e.data)
        lastCloud = Date.now()
        if (!paired) {
          check(msg.ready === true && msg.forge === 1)
          sendGame(msg)
          paired = true
          report('已配对 ' + p.username + '，现在可以通过 QQ 或管理页加入游戏。')
        } else if (!Object.hasOwn(msg, 'heartbeat')) {
          check(Number.isSafeInteger(msg.id) && typeof msg.method === 'string' && msg.args)
          if (msg.method === 'connect') {
            const c = msg.args.config
            check(target(p, c) && c.auth === 'offline' && ['', '1.20.1'].includes(c.version))
            report('收到上号请求，等待游戏服确认。')
          }
          sendGame(msg)
        }
      } catch { finish('AstrBot 消息或服务器档案不匹配。') }
    })
    ws.addEventListener('error', () => finish('AstrBot 通道不可用。检查插件版本、Forge 线路、SSH 主机信任和回环端口。'))
    ws.addEventListener('close', e => finish(e.code === 4003
      ? '密钥失效或已有设备在线。请检查电脑配对文件。'
      : e.code === 4004 ? 'AstrBot 的当前档案不匹配。' : 'AstrBot 通道断开。'))
  }
  timer = setInterval(() => {
    const now = Date.now()
    if (now - Math.min(lastGame, lastCloud) > (paired ? 35000 : 19000)) return finish('连接超时。')
    if (paired && now - sentBeat >= 10000) {
      sentBeat = now
      try { sendCloud({ heartbeat: now }) } catch { finish('AstrBot 心跳超时。') }
    }
  }, 1000)
  tunnel = upstream(route, p.relay_port, openCloud, finish, launch)
  return () => finish('连接器已停止。', true)
}

function run (p, route, report = console.log) {
  let stopped = false, cancel, retry, delay = 2000
  const dial = () => {
    cancel = connect(p, route, report, (message, final, paired) => {
      if (final || stopped) { report(message); return }
      if (paired) delay = 2000
      report(message + ' ' + Math.ceil(delay / 1000) + ' 秒后重连。')
      retry = setTimeout(dial, delay)
      delay = Math.min(delay * 2, 30000)
    })
  }
  dial()
  return () => { stopped = true; clearTimeout(retry); cancel?.() }
}

if (require.main === module) {
  try {
    check(Number(process.versions.node.split('.')[0]) >= 22, '需要 Node.js 22 或更高版本。')
    const args = process.argv.slice(2)
    const action = args.shift() || '--start'
    check(['--start', '--check', '--import'].includes(action), '支持 --start、--check 和 --import。')
    const home = path.resolve(args.shift() || __dirname)
    const file = path.join(home, 'forge-pc.json')
    const server = path.join(home, 'forge-ssh.json')
    check(fs.existsSync(server), '缺少 forge-ssh.json，请先配置到 AstrBot 的线路。')
    const route = validateRoute(read(server))
    if (action === '--import') {
      const source = path.resolve(args.shift() || '')
      check(fs.existsSync(source) && source !== file, '请选择下载的 forge-pc 文件。')
      const data = validate(read(source))
      const tmp = file + '.' + process.pid + '.tmp'
      fs.writeFileSync(tmp, JSON.stringify(data), { flag: 'wx', mode: 0o600 })
      try { fs.renameSync(tmp, file) } finally { if (fs.existsSync(tmp)) fs.unlinkSync(tmp) }
      console.log('已导入 ' + data.username + ' 的电脑配对文件。下次双击即可启动。')
    } else if (action === '--check' && !fs.existsSync(file)) {
      console.log('程序和本地线路配置检查通过，尚待导入 forge-pc 配对文件。未连接网络。')
    } else {
      check(fs.existsSync(file), '尚未配对。请将管理页下载的 forge-pc 文件拖到启动脚本上，或保存为 ' + file)
      const p = validate(read(file))
      if (action === '--check') console.log('本地配对文件检查通过，未连接网络。')
      else {
        console.log('MinePartner Forge · ' + p.username + ' · ' + p.host + ':' + p.port)
        const stop = run(p, route)
        process.once('SIGINT', stop)
        process.once('SIGTERM', stop)
      }
    }
  } catch (e) {
    console.error(e instanceof SetupError ? e.message : '配置读取失败，请检查 JSON 格式、证书和本机密钥路径。')
    process.exitCode = 1
  }
}

module.exports = { validate, validateRoute, sshArgs, upstream, connect, target, run }
