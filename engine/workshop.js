'use strict'

const { blueprint } = require('./blueprints')
const { ensure, FORBIDDEN, ITEM } = require('./safety')

// Only these intermediates may be made without an explicit request for each.
// In particular never uncraft valuables or convert a storage block into ingots.
const intermediates = /^(?:[a-z_]+_planks|stick|oak_fence|stone_bricks)$/
function inventory (bot) {
  const items = Object.create(null)
  for (const i of bot.inventory.items()) items[i.name] = (items[i.name] || 0) + i.count
  return items
}
function recipesFor (bot, name) {
  const id = bot.registry.itemsByName[name]?.id
  if (id == null) return []
  return bot.recipesAll(id, null, true).slice(0, 20).filter(r =>
    r.result.id === id && r.result.count > 0 && !r.delta.some(i => i.count > 0 && i.id !== id))
}
function demand (bot, order, make = false) {
  const owned = inventory(bot)
  let stock = { ...owned }
  const missing = {}, reserved = {}, steps = []
  let budget = 300
  function produce (name, n, depth) {
    if (depth > 3 || --budget < 0 || (depth && !intermediates.test(name))) return false
    if (!make && !intermediates.test(name)) return false
    for (const recipe of recipesFor(bot, name)) {
      const times = Math.ceil(n / recipe.result.count)
      if (times * recipe.result.count > 64) continue
      const prior = { ...stock }, length = steps.length
      let ok = true, hasInput = false
      for (const d of recipe.delta) {
        if (d.count >= 0) continue
        const item = bot.registry.items[d.id]?.name
        const amount = -d.count * times
        hasInput = true
        const lack = amount - (stock[item] || 0)
        if (!item || item === name || (lack > 0 && !produce(item, lack, depth + 1))) { ok = false; break }
        stock[item] -= amount
      }
      if (!ok || !hasInput || steps.length >= 15) {
        stock = prior; steps.length = length; continue
      }
      const count = times * recipe.result.count
      stock[name] = (stock[name] || 0) + count
      steps.push({ item: name, count, times, recipe })
      return true
    }
    return false
  }
  for (const [key, val] of Object.entries(order)) {
    ensure(ITEM.test(key) && !FORBIDDEN.test(key) && Object.hasOwn(bot.registry.itemsByName, key) &&
      Number.isSafeInteger(val) && val > 0 && val <= 512, '物品或数量无效')
    reserved[key] = make ? 0 : Math.min(val, stock[key] || 0)
    stock[key] = (stock[key] || 0) - reserved[key]
  }
  for (const [key, val] of Object.entries(order)) {
    const lack = val - reserved[key]
    if (!lack) continue
    if (!produce(key, lack, 0)) missing[key] = lack
    else stock[key] -= lack
  }
  return { steps, missing, table: steps.some(s => !!s.recipe.requiresTable),
    summary: steps.map(s => [s.item, s.count]) }
}
function supplies (bot, cfg, name) {
  const { totals } = blueprint({ name }, cfg.max_blocks)
  const { summary, missing, table } = demand(bot, totals)
  return { totals, summary, missing, table }
}
module.exports = { demand, supplies, inventory }
