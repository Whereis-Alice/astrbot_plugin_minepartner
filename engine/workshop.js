'use strict'

const { findSeen, recall, inspect } = require('./perception')
const { blueprint } = require('./blueprints')
const { openGround } = require('./terrain')
const { ensure, AIR, DANGER, SENSITIVE, FORBIDDEN, ITEM } = require('./safety')
const treeLogs = 'oak birch spruce jungle acacia dark_oak cherry mangrove pale_oak'.split(' ').map(n => n + '_log')

// Only these intermediates may be made without an explicit request for each.
// In particular never uncraft valuables or convert a storage block into ingots.
const intermediates = /^(?:[a-z_]+_planks|(?:oak|dark_oak|spruce|birch|jungle|acacia|mangrove|cherry|bamboo|warped|crimson|pale_oak)_slab|stick|oak_fence|stone_bricks|chest|paper|book|bowl|torch|redstone_torch|sugar|furnace|fishing_rod)$/
function inventory (bot) {
  const items = Object.create(null)
  for (const i of bot.inventory.items()) items[i.name] = (items[i.name] || 0) + i.count
  return items
}
// Some protocol versions enumerate over 100 wood combinations. Rank before the
// branch cap so a stack of birch logs remains useful even if oak comes first.
function optionsFor (bot, name, stock = inventory(bot)) {
  const id = bot.registry.itemsByName[name]?.id
  if (id == null) return []
  function score (recipe) {
    let missing = 0
    for (const d of recipe.delta) {
      if (d.count >= 0) continue
      const input = bot.registry.items[d.id]?.name
      if (!input) return Infinity
      const lack = -d.count - (stock[input] || 0)
      if (lack <= 0) continue
      const match = input.match(/^([a-z_]+)_(planks|slab)$/)
      const family = match?.[1]
      const wood = family && (stock[family + '_log'] || stock[family + '_wood'] || stock[family + '_stem'] ||
        stock[family + '_hyphae'] || stock['stripped_' + family + '_log'] || stock[family + '_planks'])
      missing += wood ? 0.25 : lack
    }
    return missing
  }
  return bot.recipesAll(id, null, true).filter(r =>
    r.result.id === id && r.result.count > 0 && !r.delta.some(i => i.count > 0 && i.id !== id))
    .map(r => [r, score(r)]).sort((a, b) => a[1] - b[1]).slice(0, 32).map(([r]) => r)
}
// Generic planks may span several ordinary log species. Stick to a known one-log
// recipe for each species, never spending stripped logs, wood blocks or rare stems.
function plankPlan (bot, count) {
  ensure(Number.isSafeInteger(count) && count > 0, '木板数量应为正整数')
  const stock = inventory(bot)
  const steps = []
  let batches = Math.ceil(count / 4)
  for (const log of treeLogs.filter(n => stock[n]).sort((a, b) => stock[b] - stock[a])) {
    const item = log.replace(/_log$/, '_planks')
    const recipe = optionsFor(bot, item, stock).find(r => !r.requiresTable && r.result.count === 4 &&
      r.delta.length === 2 && r.delta.some(d => d.count === -1 && bot.registry.items[d.id]?.name === log))
    if (!recipe) continue
    const times = Math.min(stock[log], batches)
    steps.push({ item, recipe, count: times * 4, times })
    batches -= times
    if (!batches) break
  }
  return { steps, missing: batches ? { logs: batches } : {} }
}
// A plan simulates one inventory. Each alternative starts from the same stock, so
// planks used in a handle cannot also pay for the pickaxe head. A speculative
// shortage is only a shopping list, never permission to consume partial inputs.
function demand (bot, order, make = false, chain = true, initial = inventory(bot)) {
  const stock = { ...initial }
  const missing = {}, reserved = {}, steps = []
  const recipes = new Map()
  let budget = 1800
  function options (name) {
    if (!recipes.has(name)) recipes.set(name, optionsFor(bot, name, stock))
    return recipes.get(name)
  }
  function produce (name, n, base, depth) {
    if (depth > 4 || --budget < 0 || (depth && !chain)) return null
    if ((depth || !make) && !intermediates.test(name)) return null
    let best = null
    for (const recipe of options(name)) {
      const times = Math.ceil(n / recipe.result.count)
      const count = times * recipe.result.count
      if (!Number.isSafeInteger(count)) continue
      const inputs = recipe.delta.filter(i => i.count < 0)
      if (!inputs.length) continue
      const next = { ...base }, costs = {}, path = []
      let invalid = false
      for (const d of inputs) {
        const item = bot.registry.items[d.id]?.name
        if (!item || item === name || FORBIDDEN.test(item)) { invalid = true; break }
        const amount = -d.count * times
        const used = Math.min(next[item] || 0, amount)
        next[item] = (next[item] || 0) - used
        const lack = amount - used
        if (!lack) continue
        const sub = produce(item, lack, next, depth + 1)
        if (sub) {
          Object.assign(next, sub.stock)
          next[item] -= lack
          path.push(...sub.steps)
          for (const [k, v] of Object.entries(sub.costs)) costs[k] = (costs[k] || 0) + v
        } else costs[item] = (costs[item] || 0) + lack
      }
      if (invalid || path.length >= 15) continue
      next[name] = (next[name] || 0) + count
      path.push({ item: name, count, times, recipe })
      const shortage = Object.values(costs).reduce((n, v) => n + v, 0)
      if (!best || shortage < best.shortage || (shortage === best.shortage && path.length < best.steps.length)) {
        best = { stock: next, costs, steps: path, shortage }
      }
      if (!shortage && path.length === 1) break
    }
    return best
  }
  for (const [key, val] of Object.entries(order)) {
    ensure(ITEM.test(key) && !FORBIDDEN.test(key) && Object.hasOwn(bot.registry.itemsByName, key) &&
      Number.isSafeInteger(val) && val > 0, '物品或数量无效')
    reserved[key] = make ? 0 : Math.min(val, stock[key] || 0)
    stock[key] = (stock[key] || 0) - reserved[key]
  }
  let estimate = null
  for (const [key, val] of Object.entries(order)) {
    const lack = val - reserved[key]
    if (!lack) continue
    const plan = produce(key, lack, stock, 0)
    if (make) estimate = plan
    if (!plan || plan.shortage || plan.steps.length + steps.length > 15) {
      missing[key] = lack
      continue
    }
    steps.push(...plan.steps)
    Object.assign(stock, plan.stock)
    stock[key] -= lack
  }
  return { steps, missing, table: steps.some(s => !!s.recipe.requiresTable), estimate,
    summary: steps.map(s => [s.item, s.count]) }
}

// Workbench placement is a separate, explicit permission. Only try flat, visible,
// nearby floor space and never mine or replace an existing block to make room.
function freeBenchSite (bot, pos) {
  const floor = inspect(bot, pos.offset(0, -1, 0))
  if (floor?.boundingBox !== 'block' || DANGER.has(floor.name) || SENSITIVE.test(floor.name) ||
      FORBIDDEN.test(floor.name) || !AIR.has(inspect(bot, pos)?.name) ||
      !AIR.has(inspect(bot, pos.offset(0, 1, 0))?.name)) return false
  return ![bot.entity, ...Object.values(bot.entities)].some(e => {
    if (!e?.position || e.isValid === false) return false
    const d = e.position.minus(pos)
    const radius = Math.max(0.35, (e.width || 0) / 2)
    return d.y < 1 && d.y + (e.height || 1.8) > 0 && Math.abs(d.x - 0.5) < radius + 0.5 && Math.abs(d.z - 0.5) < radius + 0.5
  })
}
function benchSite (bot, autonomous = false, doorSite = null, batch = null) {
  const base = bot.entity.position.floored()
  return [[2, 0], [-2, 0], [0, 2], [0, -2], [1, 1], [-1, 1], [1, -1], [-1, -1],
    [3, 0], [-3, 0], [0, 3], [0, -3], [2, 2], [-2, 2], [2, -2], [-2, -2]]
    .map(([x, z]) => base.offset(x, 0, z)).find(p => (!doorSite || p.distanceTo(doorSite.p) > 1.5) &&
      freeBenchSite(bot, p) && (!autonomous || openGround(bot, p, undefined, batch)))
}
function planBench (bot, item, count, autonomous = false, doorSite = null) {
  const carried = (inventory(bot).crafting_table || 0) > 0
  const bench = carried ? null : demand(bot, { crafting_table: 1 }, true).estimate
  if (!carried && (!bench || bench.steps.some(s => s.recipe.requiresTable))) return null
  const stock = { ...(bench?.stock || inventory(bot)) }
  stock.crafting_table--
  const result = demand(bot, { [item]: count }, true, true, stock).estimate
  if (!result) return null
  const missing = { ...bench?.costs }
  for (const [k, v] of Object.entries(result.costs)) missing[k] = (missing[k] || 0) + v
  const site = benchSite(bot, autonomous, doorSite)
  return { carried, missing, site, before: bench?.steps || [], after: result.steps }
}
function craftPlan (bot, item, count, chain = true, allowBuild = false, autonomous = false) {
  if (item === 'planks') {
    const { steps, missing } = plankPlan(bot, count)
    return { item, count, table: false, station: null, missing, ready: !missing.logs,
      summary: steps.map(s => [s.item, s.count]) }
  }
  const { estimate } = demand(bot, { [item]: count }, true, chain)
  ensure(estimate, '没有可用的普通合成配方，请核对版本、数量或工作方式（如烧炼）')
  const table = estimate.steps.some(s => !!s.recipe.requiresTable)
  let station = null
  if (table) {
    const block = findSeen(bot, ['crafting_table'], 16)
    if (block) station = [block.position.x, block.position.y, block.position.z]
  }
  const option = table && !station && chain && allowBuild ? planBench(bot, item, count, autonomous) : null
  const bench = option ? { carried: option.carried, missing: option.missing,
    site: option.site && [option.site.x, option.site.y, option.site.z] } : undefined
  return { item, count, table, station, bench, previous: table && !station ? recall(bot, 'crafting_table')[0] : undefined, missing: estimate.costs,
    ready: !estimate.shortage && (!table || !!station),
    summary: estimate.steps.map(s => [s.item, s.count]) }
}
function supplies (bot, cfg, name) {
  const { totals } = blueprint({ name }, cfg.max_blocks)
  const { summary, missing, table } = demand(bot, totals)
  return { totals, summary, missing, table }
}
module.exports = { craftPlan, optionsFor, demand, supplies, inventory, planBench, benchSite, freeBenchSite, treeLogs, plankPlan }
