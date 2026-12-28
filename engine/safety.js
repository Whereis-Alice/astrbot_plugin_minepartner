'use strict'

const NAME = /^[A-Za-z0-9_]{1,16}$/
const ITEM = /^[a-z][a-z0-9_]{0,55}$/
const AIR = new Set(['air', 'cave_air', 'void_air'])
const DANGER = new Set(['lava', 'fire', 'soul_fire', 'magma_block', 'cactus', 'sweet_berry_bush', 'powder_snow', 'campfire', 'soul_campfire', 'wither_rose'])
const HOSTILE = new Set(('zombie zombie_villager husk drowned skeleton bogged stray spider cave_spider witch ' +
  'creeper slime magma_cube blaze ghast pillager vindicator evoker vex ravager guardian elder_guardian phantom ' +
  'silverfish endermite hoglin zoglin piglin_brute wither_skeleton shulker breeze warden ender_dragon wither enderman piglin zombified_piglin').split(' '))
const HUNTABLE = new Set(['pig', 'cow', 'sheep', 'chicken', 'rabbit', 'mooshroom', 'hoglin'])
const FORBIDDEN = /(?:^|_)(?:tnt|fire|lava|water|command_block|bedrock|structure_block|jigsaw|barrier|portal|spawner|trial_spawner|end_crystal|spawn_egg|respawn_anchor|lightning_rod|sculk_shrieker|wither_skeleton_skull)(?:_|$)/
const SENSITIVE = /(?:^|_)(?:door|trapdoor|fence_gate|chest|barrel|hopper|shulker_box|dispenser|dropper|crafter|beacon|furnace|brewing_stand|decorated_pot|vault|smoker|sign|bookshelf|spawner|bed|lectern|respawn_anchor|tnt|anvil|jukebox|lodestone|banner|budding_amethyst|end_portal_frame|bee_nest|beehive)(?:_|$)/

function ensure (condition, reason) {
  if (!condition) throw new Error(reason)
}
function validName (v) { return typeof v === 'string' && NAME.test(v) && !/\s/.test(v) }
function uuidOf (v) { return String(v || '').toLowerCase().replaceAll('-', '') }
function clean (s, n = 180) {
  return String(s || '').replace(/[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/g, ' ').replace(/§./g, '').replace(/\s+/g, ' ').trim().slice(0, n)
}
function safeChat (bot, text, to, uuid, recipient) {
  if (recipient) ensure(uuid && uuidOf(findPlayer(bot, recipient)?.uuid) === uuidOf(uuid), '对方已离线或身份不符')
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
  ensure(admin === true && cfg.allow_commands === true && typeof text === 'string' && text.length <= 220 && !/[\x00-\x1f\x7f]/.test(text), '指令未授权或格式无效')
  const cleanText = text.trim().replace(/^\/+/, '').trim()
  const verb = cleanText.split(/\s+/)[0].toLowerCase()
  ensure(/^(?:[a-z0-9_.-]+:)?[a-z0-9_.-]+$/.test(verb), '指令名无效')
  const name = verb.split(':').at(-1)
  const list = Array.isArray(cfg.commands) ? cfg.commands.map(c => String(c).trim().toLowerCase()).filter(Boolean) : []
  if (list.length) {
    if (cfg.command_mode === 'blacklist') ensure(!list.includes(verb) && !list.includes(name), '指令已被黑名单禁止')
    else ensure(list.includes(verb) || (verb.startsWith('minecraft:') && list.includes(name)), '指令不在白名单内')
  }
  if (['fill', 'setblock'].includes(name)) ensure(cfg.allow_build, '已关闭建造')
  bot.chat('/' + cleanText)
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
module.exports = { AIR, ITEM, DANGER, HOSTILE, HUNTABLE, SENSITIVE, FORBIDDEN, validName, uuidOf, clean, safeChat, findPlayer, visible, clearRay, eyeOf, runCommand, checkPoint, ensure, readable }
