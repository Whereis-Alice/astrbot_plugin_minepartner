'use strict'

// Run this optional client on the same LAN as the Minecraft server. No inbound port.
const { spawn } = require('node:child_process')
const readline = require('node:readline')
const path = require('node:path')
const fs = require('node:fs')
const { ensure, validName } = require('./safety')
function runtimeEnv (home) {
  const keep = new Set(['PATH', 'HOME', 'USERPROFILE', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR', 'LANG', 'LC_ALL', 'NODE_EXTRA_CA_CERTS', 'SSL_CERT_FILE', 'HTTPS_PROXY', 'NO_PROXY'])
  return { ...Object.fromEntries(Object.entries(process.env).filter(([k]) => keep.has(k.toUpperCase()))), MINEPARTNER_DATA: home }
}

function validate (config) {
  const url = new URL(config.url)
  ensure(url.protocol === 'wss:' || (url.protocol === 'ws:' && ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)), '公网连接器必须使用 wss://')
  ensure(!url.username && !url.password && !url.search && !url.hash, 'URL 不能含凭据、参数或片段')
  ensure(typeof config.token === 'string' && /^[a-zA-Z0-9_-]{40,90}$/.test(config.token), '请从 AstrBot 面板生成连接器密钥')
  ensure(!Object.hasOwn(config, 'targets') || Array.isArray(config.targets), 'targets 应为服务器列表')
  const targets = [config, ...(config.targets || [])]
  for (const entry of targets) {
    ensure(entry && typeof entry.host === 'string' && entry.host && Number.isSafeInteger(entry.port) &&
      entry.port > 0 && entry.port <= 65535 && validName(entry.username), '请设置固定的目标服务器、端口和账号标记')
    ensure(['offline', 'microsoft'].includes(entry.auth), '登录方式无效')
  }
  return config
}
function checkTarget (cfg, config) {
  const target = [config, ...(config.targets || [])].find(entry =>
    ['host', 'port', 'username', 'auth'].every(key => cfg[key] === entry[key]))
  ensure(target, '面板与连接器的目标不一致，请核对地址、端口、账号和登录方式')
  if (target.allow_commands !== true) { cfg.allow_commands = false; cfg.commands = [] }
  if (target.allow_storage !== true) cfg.allow_storage = false
}
function serve (config, home) {
  let delay = 2000
  function open () {
    const ws = new WebSocket(config.url)
    let child, timer, last = Date.now()
    function stop () {
      if (child) {
        const old = child
        child = null
        old.stdin.end()
        setTimeout(() => { if (old.exitCode == null) old.kill() }, 2200).unref()
      }
    }
    function send (data) { if (ws.readyState === 1) ws.send(JSON.stringify(data)) }
    ws.addEventListener('open', () => {
      send({ token: config.token, protocol: 1, terrain: 1, provision: 1, smart_work: 1, rooms: 1, mobility: 1 })
      timer = setInterval(() => {
        if (Date.now() - last > 35000) { stop(); ws.close() } else send({ heartbeat: Date.now() })
      }, 10000)
    })
    ws.addEventListener('message', message => {
      let msg
      try {
        last = Date.now()
        msg = JSON.parse(message.data)
        if (msg.ready) { delay = 2000; console.log('已连接 AstrBot，等待面板指令。'); return }
        if (msg.heartbeat) return
        if (msg.method === 'close') { stop(); send({ id: msg.id, result: true }); return }
        if (msg.method === 'connect') {
          checkTarget(msg.args.config, config)
          stop()
          const proc = spawn(process.execPath, [path.join(__dirname, 'index.js')], {
            cwd: __dirname, stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true,
            env: runtimeEnv(home)
          })
          child = proc
          readline.createInterface({ input: proc.stdout }).on('line', line => {
            if (child !== proc || ws.readyState !== 1) return
            let data
            try { data = JSON.parse(line) } catch { return }
            if (data.event === 'login') {
              console.log('请在 https://www.microsoft.com/link 登录，设备码 ' + data.data.code)
              send({ event: 'notice', data: { text: '请在连接器本机终端查看微软登录提示' } })
            } else ws.send(line)
          })
          proc.on('exit', () => { if (child === proc) { child = null; send({ event: 'end', data: { reason: '本地引擎退出' } }) } })
          proc.stdin.on('error', () => stop())
          proc.on('error', () => { stop(); send({ event: 'end', data: { reason: '本地引擎启动失败' } }) })
        }
        ensure(child && child.stdin.writable, '引擎未启动')
        child.stdin.write(JSON.stringify(msg) + '\n')
      } catch (e) { send({ id: msg?.id, error: e.message }) }
    })
    ws.addEventListener('error', () => { console.error('无法连接面板，请核对地址和证书。') })
    ws.addEventListener('close', e => {
      clearInterval(timer)
      stop()
      if (e.code === 4003) { console.error('连接器密钥无效、已轮换或已有设备在线。'); return }
      console.log('连接断开，稍后重试。')
      setTimeout(open, delay)
      delay = Math.min(60000, delay * 2)
    })
  }
  open()
}
if (require.main === module) {
  const file = path.resolve(process.argv[2] || path.join(__dirname, 'connector.json'))
  try {
    ensure(Number(process.versions.node.split('.')[0]) >= 22, '需要 Node.js 22 或更高版本')
    const config = validate(JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')))
    serve(config, path.join(path.dirname(file), '.minepartner'))
  } catch (e) {
    console.error(e instanceof SyntaxError ? '配置 JSON 格式错误' : e.message)
    process.exitCode = 1
  }
}
module.exports = { validate, checkTarget }
