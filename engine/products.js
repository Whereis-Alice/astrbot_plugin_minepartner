'use strict'

const { createHash } = require('node:crypto')
const { ensure } = require('./safety')

// Vanilla stacks don't have unique serial numbers. Keep a multiset of
// pre-existing stacks and favor slots that actually grew. A relocation alone
// cannot become a new product. Never send names, NBT or lore to a log/model.
const reservations = new WeakMap()
function identity (i) {
  const data = [i.name, i.metadata || 0, i.durabilityUsed || 0, i.nbt || null,
    i.components || [], [...(i.componentMap || [])], i.customName || null]
  return createHash('sha256').update(JSON.stringify(data, (_, v) => typeof v === 'bigint' ? String(v) : v)).digest('hex')
}

function beginProduct (bot, step) {
  let lots = reservations.get(bot)
  if (!lots) reservations.set(bot, (lots = new Map()))
  const id = step.product
  if (lots.has(id)) return
  if (lots.size >= 256) lots.delete(lots.keys().next().value)
  const before = new Map()
  for (const i of bot.inventory.items()) {
    if (i.name === step.item) before.set(i.slot, { key: identity(i), count: i.count })
  }
  lots.set(id, { before, item: step.item, dimension: bot.game.dimension })
}

function endProduct (bot, step) {
  const lot = reservations.get(bot)?.get(step.product)
  ensure(lot && lot.item === step.item && lot.dimension === bot.game.dimension, '无法核对本次制作记录')
  const delta = new Map()
  for (const { key, count } of lot.before.values()) delta.set(key, (delta.get(key) || 0) - count)
  const fresh = []
  for (const i of bot.inventory.items()) {
    if (i.name !== step.item) continue
    const key = identity(i)
    delta.set(key, (delta.get(key) || 0) + i.count)
    const previous = lot.before.get(i.slot)
    const gained = i.count - (previous?.key === key ? previous.count : 0)
    if (gained > 0) fresh.push({ slot: i.slot, key, gained })
  }
  lot.slots = fresh
  lot.delta = delta
  lot.protectUntil = Date.now() + 120000
}

// Keep a new handover out of automatic tool/armour/meal selection during the
// transition to the next job. Cancelled plans must not lock a slot forever.
function reserved (bot, item) {
  const lots = reservations.get(bot)
  if (!lots?.size || !item) return false
  for (const lot of lots.values()) {
    if (!lot.slots || lot.item !== item.name || lot.dimension !== bot.game.dimension ||
        lot.protectUntil < Date.now()) continue
    const row = lot.slots.find(r => r.slot === item.slot)
    if (row && lot.delta.get(row.key) > 0 && row.key === identity(item)) return true
  }
  return false
}

module.exports = { beginProduct, endProduct, identity, reservations, reserved }
