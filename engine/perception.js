'use strict'

// A few landmarks from this connection only. No map files, player tracks or extra sockets.
const { Vec3 } = require('vec3')
const { clearRay, eyeOf, ITEM, ensure } = require('./safety')
const books = new WeakMap()
const lifetime = 20 * 60 * 1000
const useful = /(?:_ore|_log|_bed|_stem|_door)$|^(?:crafting_table|furnace|blast_furnace|smoker|chest|barrel|ender_chest|anvil|enchanting_table|nether_portal|ancient_debris|lava|water|wheat|carrots|potatoes|beetroots)$/

function resetSight (bot) { books.delete(bot) }
function book (bot) {
  const dim = bot.game?.dimension
  let state = books.get(bot)
  if (!state || state.dim !== dim) {
    state = { dim, entries: new Map(), sampled: 0, bearing: 0 }
    books.set(bot, state)
  }
  return state
}
function remember (bot, block, now) {
  const { entries } = book(bot)
  const key = block.position.toString()
  entries.delete(key)
  if (useful.test(block.name)) {
    entries.set(key, { name: block.name, pos: block.position.clone(), seen: now })
    if (entries.size > 96) entries.delete(entries.keys().next().value)
  }
}
// Never replace a hidden memory with a block update received behind a wall.
function inspect (bot, pos, now = Date.now()) {
  const center = pos.offset(0.5, 0.5, 0.5)
  if (bot.entity.position.distanceTo(center) > 48 || !clearRay(bot, center, pos)) return null
  const block = bot.blockAt(pos, false)
  if (!block?.position) return null
  remember(bot, block, now)
  return block
}
function findSeen (bot, names, radius, count = 16) {
  const ids = names.map(n => bot.registry.blocksByName[n]?.id).filter(id => id != null && id > 0)
  if (!ids.length) return null
  for (const pos of bot.findBlocks({ matching: ids, maxDistance: Math.min(radius, 48), count })) {
    const block = inspect(bot, pos)
    if (block && names.includes(block.name)) return block
  }
  return null
}
// Sample four short rays at a time. Explicit scans are separate and only run on demand.
function glance (bot, now) {
  const state = book(bot)
  if (now - state.sampled < 850 || !Number.isFinite(bot.entity.yaw) || !bot.world?.raycast) return
  state.sampled = now
  const eye = eyeOf(bot)
  for (let i = 0; i < 4; i++) {
    const a = bot.entity.yaw + (i === 0 ? 0 : ++state.bearing * 2.399963)
    const tilt = i === 0 ? Math.sin(bot.entity.pitch || 0) : [-0.1, -0.24, -0.55][i - 1]
    const dir = new Vec3(-Math.sin(a), tilt, -Math.cos(a)).normalize()
    const hit = bot.world.raycast(eye, dir, 12)
    if (hit?.position && useful.test(hit.name)) inspect(bot, hit.position, now)
  }
}
function recall (bot, name, now = Date.now()) {
  const names = Array.isArray(name) ? new Set(name) : null
  ensure(names ? [...names].every(n => ITEM.test(n)) : !name || ITEM.test(name), '请提供方块 ID')
  const { entries } = book(bot)
  const here = bot.entity.position
  const candidates = []
  for (const [key, row] of entries) {
    if (now - row.seen > lifetime) entries.delete(key)
    else if (names ? names.has(row.name) : !name || row.name === name) candidates.push(row)
  }
  const result = []
  candidates.sort((a, b) => here.distanceTo(a.pos) - here.distanceTo(b.pos))
  for (const row of candidates.slice(0, 16)) {
    const block = inspect(bot, row.pos, now)
    if (block && row.name !== block.name) continue
    result.push({ name: row.name, pos: [row.pos.x, row.pos.y, row.pos.z], visible: !!block,
      age: block ? 0 : Math.max(0, Math.floor((now - row.seen) / 1000)) })
    if (result.length >= 6) break
  }
  return result
}
module.exports = { resetSight, inspect, glance, findSeen, recall }
