'use strict'

// User-controlled one-time setup. Never accept credentials on the command line.
const fs = require('node:fs')
const path = require('node:path')
const { createInterface } = require('node:readline/promises')
const { stdin, stdout } = require('node:process')
const { Writable } = require('node:stream')
const { validate } = require('./connector')
async function setup () {
  const target = path.join(__dirname, 'connector.json')
  if (fs.existsSync(target)) throw new Error('已有 connector.json。请在本机修改或备份移走后重试。')
  let muted = false
  const out = new Writable({ write (data, encoding, done) { if (!muted) stdout.write(data); done() } })
  const rl = createInterface({ input: stdin, output: out, terminal: Boolean(stdin.isTTY) })
  const ask = async (prompt, def) => (await rl.question(prompt + ' [' + def + '] ')).trim() || def
  try {
    console.log('请先在方块旅伴「服务器」中选择内网连接器，并保存与这里相同的游戏设置。')
    const url = await ask('连接器地址，默认使用本机 SSH 隧道', 'ws://127.0.0.1:28746/minepartner')
    const host = await ask('Minecraft 地址', '127.0.0.1')
    const port = Number(await ask('Minecraft 端口', '25565'))
    const username = await ask('游戏名或正版账号标记', 'MinePartner')
    const auth = await ask('登录方式，offline 或 microsoft', 'offline')
    stdout.write('面板生成的连接器密钥（输入时隐藏） ')
    muted = true
    const token = (await rl.question('')).trim()
    muted = false
    stdout.write('\n')
    const config = validate({ url, host, port, username, auth, token, allow_commands: false, allow_storage: false, targets: [] })
    fs.writeFileSync(target, JSON.stringify(config, null, 2) + '\n', { mode: 0o600, flag: 'wx' })
    console.log('已保存到本机 connector.json。请妥善保管，启动命令为 node connector.js。')
  } finally { rl.close() }
}
setup().catch(e => { console.error(e.code === 'ERR_INVALID_URL' ? '无效的连接器地址' : e.message); process.exitCode = 1 })
