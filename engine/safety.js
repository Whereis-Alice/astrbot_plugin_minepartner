'use strict'

const NAME = /^[A-Za-z0-9_]{1,16}$/
const ITEM = /^[a-z][a-z0-9_]{0,55}$/
const AIR = new Set(['air', 'cave_air', 'void_air'])
const DANGER = new Set(['lava', 'fire', 'soul_fire', 'magma_block', 'cactus', 'sweet_berry_bush', 'powder_snow', 'campfire', 'soul_campfire', 'wither_rose'])
const HOSTILE = new Set(('zombie zombie_villager husk drowned skeleton bogged stray spider cave_spider witch ' +
  'creeper slime magma_cube blaze ghast pillager vindicator evoker vex ravager guardian elder_guardian phantom ' +
  'silverfish endermite hoglin zoglin piglin_brute wither_skeleton shulker breeze warden ender_dragon wither enderman piglin zombified_piglin').split(' '))
const FORBIDDEN = /(?:^|_)(?:tnt|fire|lava|water|command_block|bedrock|structure_block|jigsaw|barrier|portal|spawner|trial_spawner|end_crystal|spawn_egg|respawn_anchor|lightning_rod|sculk_shrieker|wither_skeleton_skull)(?:_|$)/
const SENSITIVE = /(?:^|_)(?:chest|barrel|hopper|shulker_box|dispenser|dropper|crafter|beacon|furnace|brewing_stand|decorated_pot|vault|smoker|sign|bookshelf|spawner|bed|lectern|respawn_anchor|tnt|anvil|jukebox|lodestone|banner|budding_amethyst|end_portal_frame|bee_nest|beehive)(?:_|$)/
const COMMANDS = {
  time: /^time set (day|night|noon|midnight)$/,
  weather: /^weather (clear|rain|thunder)$/,
  tp: /^tp @s [A-Za-z0-9_]{1,16}$/,
  give: /^give @s [a-z][a-z0-9_]{0,55} (?:[1-9]|[1-5][0-9]|6[0-4])$/,
  gamemode: /^gamemode (creative|survival|adventure) @s$/,
  skin: /^skin set [A-Za-z0-9_]{1,16}$/,
  locate: /^locate (structure|biome) [a-z][a-z0-9_]{0,55}$/,
  fill: /^fill(?: -?\d{1,8}){6} [a-z_]+ keep$/,
  setblock: /^setblock(?: -?\d{1,8}){3} [a-z_]+ keep$/
}

function ensure (condition, reason) {
  if (!condition) throw new Error(reason)
}
function validName (v) { return typeof v === 'string' && NAME.test(v) && !/\s/.test(v) }
function uuidOf (v) { return String(v || '').toLowerCase().replaceAll('-', '') }
function clean (s, n = 180) {
  return String(s || '').replace(/[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/g, ' ').replace(/§./g, '').replace(/\s+/g, ' ').trim().slice(0, n)
}
function safeChat (bot, text, to, uuid) {
  let body = clean(text, 180)
  ensure(body, '消息为空')
  if (to) {
    const p = findPlayer(bot, to)
    ensure(p && uuid && uuidOf(p.uuid) === uuidOf(uuid), '私信对象已离线或身份不符')
    bot.whisper(p.username, body)
  } else {
    if (/^[/!#]/.test(body)) body = '· ' + body
    bot.chat(body)
  }
}
function findPlayer (bot, name) {
  if (!validName(name)) return null
  return Object.values(bot.players).find(p => p.username?.toLowerCase() === name.toLowerCase() && p.username !== bot.username) || null
}
function eyeOf (bot) { return bot.entity.position.offset(0, bot.entity.eyeHeight || 1.62, 0) }
function clearRay (bot, aim, endpoint = null) {
  if (!bot.world?.raycast) return false
  const eye = eyeOf(bot)
  const delta = aim.minus(eye)
  const distance = delta.norm()
  if (!Number.isFinite(distance) || distance > 128) return false
  // WorldSync skips unloaded chunks. Require all columns across the short ray to be loaded.
  if (bot.world.getColumn) {
    for (let x = Math.floor(Math.min(eye.x, aim.x) / 16); x <= Math.floor(Math.max(eye.x, aim.x) / 16); x++) {
      for (let z = Math.floor(Math.min(eye.z, aim.z) / 16); z <= Math.floor(Math.max(eye.z, aim.z) / 16); z++) {
        if (!bot.world.getColumn(x, z)) return false
      }
    }
  }
  if (distance < 0.01) return true
  const hit = bot.world.raycast(eye, delta.normalize(), distance)
  return !hit || !!(endpoint && hit.position?.equals(endpoint)) || !!(hit.intersect && eye.distanceTo(hit.intersect) > distance)
}
function visible (bot, target) {
  return !!target?.isValid && clearRay(bot, target.position.offset(0, Math.min((target.height || 1.8) * 0.65, 1.45), 0))
}
function runCommand (bot, cfg, text, admin) {
  const verb = String(text).split(' ')[0]
  ensure(admin === true && cfg.commands.includes(verb) && Object.hasOwn(COMMANDS, verb) && COMMANDS[verb].test(text) && !/[\r\n]/.test(text), '指令未授权')
  if (verb === 'fill' || verb === 'setblock') {
    const parts = text.split(' ')
    const item = parts.at(-2)
    ensure(cfg.allow_build && /^(?:[a-z_]+_planks|[a-z_]+_log|stone|cobblestone|stone_bricks|glass|bricks|[a-z_]+_concrete)$/.test(item) && Object.hasOwn(bot.registry.blocksByName, item), '仅允许普通建材')
    const a = parts.slice(1, 4).map(Number)
    const b = verb === 'fill' ? parts.slice(4, 7).map(Number) : a
    ensure(a.reduce((n, v, i) => n * (Math.abs(v - b[i]) + 1), 1) <= cfg.max_blocks, '超过方块预算')
    for (let i = 0; i < 8; i++) checkPoint(bot, cfg, a.map((v, axis) => (i >> axis) & 1 ? b[axis] : v))
    for (const player of [bot.entity, ...Object.values(bot.players).map(p => p.entity)]) {
      if (!player?.position) continue
      const pos = player.position.floored()
      ensure(![pos.y, pos.y + 1].some(y => [pos.x, y, pos.z].every((v, i) => v >= Math.min(a[i], b[i]) && v <= Math.max(a[i], b[i]))), '施工范围有玩家')
    }
  }
  if (verb === 'tp') ensure(findPlayer(bot, text.split(' ')[2]), '传送目标不在线')
  if (verb === 'give') ensure(Object.hasOwn(bot.registry.itemsByName, text.split(' ')[2]) && !FORBIDDEN.test(text.split(' ')[2]), '物品不可用')
  bot.chat('/' + text)
}
function checkPoint (bot, cfg, pos) {
  ensure(Array.isArray(pos) && pos.length === 3 && pos.every(Number.isSafeInteger), '坐标格式无效')
  const { x, y, z } = bot.entity.position
  const bottom = bot.game.minY ?? -64
  ensure(pos[1] >= bottom && pos[1] < bottom + (bot.game.height || 384) &&
    Math.hypot(pos[0] - x, pos[1] - y, pos[2] - z) <= cfg.max_range, '目标超出范围')
}
function readable (e) {
  if (e?.name === 'NoPath' || e?.name === 'PathStopped') return '没有可用的安全路线'
  if (e?.name === 'Timeout') return '寻路超时'
  const s = clean(e?.message, 136)
  if (/token|bearer|password|https?:|secret|access.key|\beyJ/i.test(s)) return '连接或登录失败，请检查账号、网络与服务器版本'
  return s || '动作未完成'
}
module.exports = { AIR, ITEM, DANGER, HOSTILE, SENSITIVE, FORBIDDEN, validName, uuidOf, clean, safeChat, findPlayer, visible, clearRay, eyeOf, runCommand, checkPoint, ensure, readable }
