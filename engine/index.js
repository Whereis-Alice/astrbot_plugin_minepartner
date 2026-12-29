'use strict'

// Only JSON lines go to stdout. Avoid leaking authentication library diagnostics.
const write = data => process.stdout.write(JSON.stringify(data) + '\n')
const emit = (event, data) => write({ event, data })
console.log = console.warn = console.info = console.debug = () => {}
const readline = require('node:readline')
const path = require('node:path')
const fs = require('node:fs')
const { ensure, readable, safeChat, validName, clean } = require('./safety')
let bot, controller, cfg, saveTerrain
let closing = false
let fault = ''
let loginTimer
let lastSend = 0
const outbox = []

function fatal (reason) {
  if (closing) return
  closing = true
  clearTimeout(loginTimer)
  if (controller) controller.ready = false
  saveTerrain?.()
  emit('end', { reason: reason || '已断开' })
  try { bot?.end('MinePartner disconnect') } catch {}
  setTimeout(() => process.exit(reason ? 1 : 0), 90)
}
process.on('uncaughtException', e => fatal(readable(e)))
process.on('unhandledRejection', e => {
  const msg = String(e?.message || e || '')
  if (/GoalChanged|PathStopped|NoPath|Timeout|Digging aborted|aborted/i.test(msg)) return
  emit('notice', { text: '忽略异步异常：' + readable(e) })
})
process.on('SIGTERM', () => fatal())
process.on('SIGINT', () => fatal())

function connect (args) {
  ensure(!bot && !closing, '已经连接')
  cfg = args.config
  ensure(validName(cfg.username) && ['offline', 'microsoft'].includes(cfg.auth), '登录配置错误')
  const mineflayer = require('mineflayer')
  const { travelPlugin } = require('./navigation')
  const { Controller } = require('./controller')
  const { attachChat } = require('./senses')
  const dir = path.resolve(process.env.MINEPARTNER_DATA || process.cwd(), 'auth')
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 })
  loginTimer = setTimeout(() => fatal('等待服务器或微软登录超时'), cfg.auth === 'microsoft' ? 960000 : 55000)
  bot = mineflayer.createBot({
    host: cfg.host, port: cfg.port, version: cfg.version || false,
    auth: cfg.auth, username: cfg.username, profilesFolder: dir,
    viewDistance: cfg.view_distance, logErrors: false, hideErrors: true, checkTimeoutInterval: 120000,
    defaultChatPatterns: false, respawn: true,
    onMsaCode: data => emit('login', { code: clean(data.user_code, 20), expires: Math.min(data.expires_in || 900, 900) })
  })
  bot.loadPlugin(travelPlugin)
  saveTerrain = require('./terrain').rememberConstruction(bot, cfg, process.env.MINEPARTNER_DATA,
    text => emit('notice', { text }))
  controller = new Controller(bot, cfg, emit)
  attachChat(bot, cfg, emit)
  bot.on('spawn', () => {
    if (closing) return
    clearTimeout(loginTimer)
    controller.spawn()
    emit('notice', { text: '已加入世界 · Java ' + bot.version })
  })
  bot.on('physicsTick', () => { if (!closing) controller.tick() })
  bot.on('death', () => {
    outbox.length = 0
    controller.cancel('角色死亡，任务已结束')
    controller.ready = false
    emit('notice', { text: '角色死亡，等待重生' })
    controller.state()
  })
  bot.on('respawn', () => {
    outbox.length = 0
    controller.cancel('已切换维度或重生')
    controller.ready = false
    controller.state()
  })
  bot.on('kicked', reason => {
    let msg
    try { msg = require('prismarine-chat')(bot.registry).fromNotch(reason).toString() } catch {}
    fault = '服务器拒绝连接：' + readable(new Error(msg || '请检查白名单、版本和 Mod 要求'))
  })
  bot.on('error', e => { fault = readable(e) })
  bot.once('end', reason => fatal(fault || clean(reason, 90) || '连接结束'))
  return { connecting: true }
}

function say (args) {
  ensure(outbox.length < 14, '游戏消息队列已满')
  ensure(typeof args.text === 'string' && args.text.trim() && (args.to == null || validName(args.to)), '消息或目标无效')
  if (args.to || args.recipient) {
    const { findPlayer, uuidOf } = require('./safety')
    ensure(args.uuid && uuidOf(findPlayer(bot, args.to || args.recipient)?.uuid) === uuidOf(args.uuid), '对方离线或 UUID 不匹配')
  }
  outbox.push(args)
  flush()
  return { queued: true }
}
function flush () {
  if (!controller?.ready || closing || !outbox.length || Date.now() - lastSend < 650) return
  const args = outbox.shift()
  try { safeChat(bot, args.text, args.to, args.uuid, args.recipient); lastSend = Date.now() } catch (e) { emit('notice', { text: readable(e) }) }
}
setInterval(flush, 150).unref()
setInterval(() => { if (!closing) emit('ping', { t: Date.now() }) }, 20000).unref()
function handle (method, args) {
  if (method === 'hello') return { protocol: 1, node: process.versions.node, engine: require('./package.json').version }
  if (method === 'connect') return connect(args)
  if (method === 'close') { setImmediate(() => fatal()); return true }
  if (method === 'state') return controller?.snapshot() || { online: false }
  ensure(controller?.ready, '还没有进入游戏')
  if (method === 'stop') { controller.stop(args.hard !== false); outbox.length = 0; return true }
  if (method === 'discard') {
    for (let i = outbox.length - 1; i >= 0; i--) if (outbox[i].scope === args.scope) outbox.splice(i, 1)
    return true
  }
  if (method === 'say') return say(args)
  if (method === 'resume_auto') {
    if (args.solo && controller.escort) {
      controller.escort = controller.scene = controller.battle = controller.attacker = null
      if (!controller.job && !controller.reflex) controller.clearMotion()
    }
    controller.suspended = false
    controller.state()
    return true
  }
  if (method === 'cancel_auto') {
    if (controller.job?.autonomous && controller.job.id === args.id) { controller.cancel('已切换自主模式', false); controller.state() }
    return true
  }
  if (method === 'action') return controller.start(args)
  if (method === 'query') return require('./skills').query(bot, cfg, args)
  throw new Error('未知请求')
}
const input = readline.createInterface({ input: process.stdin, crlfDelay: Infinity, terminal: false })
input.on('line', line => {
  let id
  try {
    ensure(line.length < 65000, '请求过长')
    const msg = JSON.parse(line)
    id = msg.id
    ensure(Number.isSafeInteger(id), '无效编号')
    write({ id, result: handle(msg.method, msg.args || {}) })
  } catch (e) { write({ id, error: readable(e) }) }
})
input.once('close', () => fatal())
