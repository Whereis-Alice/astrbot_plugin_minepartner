'use strict'

// A goal is a minimum inventory level. Re-plan after each verified change,
// including when a prerequisite pickaxe/bench used some of the original stock.
const { Vec3 } = require('vec3')
const { goals: G } = require('mineflayer-pathfinder')
const { ensure, FORBIDDEN, checkPoint } = require('./safety')
const { effectsOf, remaining } = require('./equipment')
const { expedition } = require('./exploration')
const { blueprint } = require('./blueprints')
const { findSeen, inspect, recall } = require('./perception')
const { inventory, treeLogs, demand, plankPlan, benchSite, selectWood, reportWood } = require('./workshop')

const planks = treeLogs.map(n => n.replace('_log', '_planks'))
const ores = {
  cobblestone: 'stone', cobbled_deepslate: 'deepslate', coal: 'coal_ore', raw_iron: 'iron_ore',
  raw_copper: 'copper_ore', raw_gold: 'gold_ore', diamond: 'diamond_ore', redstone: 'redstone_ore',
  lapis_lazuli: 'lapis_ore', emerald: 'emerald_ore'
}
const cooked = {
  iron_ingot: ['raw_iron', 'iron_ore', 'deepslate_iron_ore'],
  copper_ingot: ['raw_copper', 'copper_ore', 'deepslate_copper_ore'],
  gold_ingot: ['raw_gold', 'gold_ore', 'deepslate_gold_ore'],
  stone: ['cobblestone'], glass: ['sand', 'red_sand'], charcoal: treeLogs,
  cooked_beef: ['beef'], cooked_chicken: ['chicken'], cooked_porkchop: ['porkchop'],
  cooked_mutton: ['mutton'], cooked_cod: ['cod'], cooked_salmon: ['salmon'], baked_potato: ['potato']
}
const natural = new Set(['logs', ...treeLogs, 'dirt', 'sand', 'red_sand', 'gravel', 'sugar_cane', 'bamboo', ...Object.keys(ores)])
const xyz = p => [p.x, p.y, p.z]

// Prefer a non-silk tool that already works. If none does, build only the
// lowest adequate tier, never assume that a golden pickaxe can mine iron.
function missingPick (bot, item) {
  const types = bot.registry.blocksByName[ores[item]]?.harvestTools
  if (!types || bot.game.gameMode === 'creative') return null
  if (bot.inventory.items().some(i => types[i.type] && remaining(i) > 0 && !effectsOf(bot, i).silk_touch)) return null
  const pick = ['wooden_pickaxe', 'stone_pickaxe', 'iron_pickaxe', 'diamond_pickaxe']
    .find(name => types[bot.registry.itemsByName[name]?.id])
  ensure(pick, '缺少合适的采掘工具')
  return pick
}

function quantity (bot, name) {
  const stock = inventory(bot)
  const group = name === 'logs' ? treeLogs : name === 'planks' ? planks : [name]
  return group.reduce((n, item) => n + (stock[item] || 0), 0)
}

function canFit (bot, item, count = 1) {
  const empty = bot.inventory.emptySlotCount?.()
  if (empty == null || empty > 0) return true
  const items = bot.inventory.items()
  return items.some(i => i.name === item && (i.stackSize || bot.registry.itemsByName[item]?.stackSize || 1) - i.count >= count)
}

function fuelFor (stock, count, input, output) {
  for (const name of ['coal', 'charcoal', ...planks]) {
    const cost = Math.ceil(count / (planks.includes(name) ? 1.5 : 8))
    if (name !== input && name !== output && stock[name] >= cost) return { name, cost }
  }
  return null
}

class Provision {
  constructor (skills) {
    this.s = skills
    this.b = skills.bot
    this.cfg = skills.cfg
    this.origin = this.b.entity.position.clone()
    this.stations = new Map()
    this.active = new Set()
    this.usedFurnaces = new Set()
  }

  async obtain (item, total) {
    const { b, s } = this
    s.check()
    ensure(Number.isSafeInteger(total) && total > 0, '目标数量无效')
    if (quantity(b, item) >= total) return
    ensure(!this.active.has(item), '不能用循环配方补齐 ' + item)
    ensure(!FORBIDDEN.test(item) && (['planks', 'logs'].includes(item) ||
      Object.hasOwn(b.registry.itemsByName, item)), '当前版本没有这个物品 ' + item)
    this.active.add(item)
    try {
      while (quantity(b, item) < total) {
        s.check()
        const before = quantity(b, item)
        const count = Math.min(total - before, b.registry.itemsByName[item]?.stackSize || 64)
        if (natural.has(item)) await this.gather(item, count)
        else if (Object.hasOwn(cooked, item)) await this.smelt(item, Math.min(8, count))
        else await this.craft(item, count)
        s.check()
        const have = quantity(b, item)
        ensure(have > before, '背包没有增加 ' + item + '，请检查拾取空间和掉落')
        s.owner.progress(Math.min(have, total), total, '备齐 ' + item)
      }
    } finally {
      this.active.delete(item)
    }
  }

  async gather (item, count) {
    const { s, b, cfg } = this
    ensure(cfg.allow_dig, '补齐材料需要采集 ' + item)
    const need = missingPick(b, item)
    if (need) {
      // Even if a silk version of this tool exists, we need an extra plain one.
      await this.obtain(need, quantity(b, need) + 1)
      ensure(!missingPick(b, item), '缺少合适的采掘工具')
    }
    if (item !== 'logs') ensure(canFit(b, item), '背包空间不足，先整理背包再采集')
    const trip = expedition(s, 48)
    trip.origin = this.origin
    const before = quantity(b, item)
    s.owner.progress(0, count, '寻找 ' + item)
    await s.collect({ item, count }, trip, true, () => quantity(b, item) - before)
  }

  async craft (item, count) {
    const { s, b } = this
    if (item === 'planks') {
      const logs = Math.ceil(count / 4)
      await this.obtain('logs', logs)
      const plan = plankPlan(b, count)
      ensure(!plan.missing.logs, '缺少普通原木')
      return s.craftSteps(plan.steps, null)
    }
    const seen = new Set()
    for (;;) {
      s.check()
      let plan = demand(b, { [item]: count }, true).estimate
      // Different valid recipes can share an order (two coal plus two charcoal
      // for 16 torches). Make the funded batch first and re-evaluate inventory.
      if (count > 1 && plan?.shortage) {
        const single = demand(b, { [item]: 1 }, true).estimate
        if (single && !single.shortage) {
          count = Math.min(count, single.steps.at(-1).count)
          plan = single
        }
      }
      ensure(plan, '缺少 ' + item + '，没有可用的普通合成配方')
      const needs = Object.entries(plan.costs)
      const table = plan.steps.some(step => step.recipe.requiresTable)
      if (!needs.length) {
        const bench = table ? await this.station('crafting_table') : null
        // Making a bench, walking and scaffolding can all change the stock.
        const fresh = demand(b, { [item]: count }, true).estimate
        if (!fresh || fresh.shortage) {
          const key = 'station:' + JSON.stringify(fresh?.costs)
          ensure(!seen.has(key), '材料发生变化，暂时无法合成')
          seen.add(key)
          continue
        }
        return s.craftSteps(fresh.steps, bench)
      }
      const stock = inventory(b)
      // Unrelated loot (e.g. saplings) must not disguise a stalled recipe.
      const [material, missing] = needs[0]
      const key = JSON.stringify([plan.costs, this.stations.size])
      const repeated = seen.has(key)
      seen.add(key)
      const canUse = alternative => {
        if (alternative === material || !b.registry.itemsByName[alternative]) return false
        const preview = demand(b, { [item]: count }, true, true,
          { ...stock, [alternative]: (stock[alternative] || 0) + missing }).estimate
        return preview && preview.shortage < plan.shortage && (preview.costs[material] || 0) < missing
      }
      let chosen = material
      if (/(?:_log|_wood|_stem|_hyphae)$/.test(material)) {
        const exact = item.startsWith(material.replace(/_log$/, '_'))
        const generic = !exact && !repeated && treeLogs.some(canUse)
        if (generic) chosen = 'logs'
      } else if (['cobblestone', 'cobbled_deepslate', 'blackstone'].includes(material)) {
        // The first recipe in 1.21.11+ can require deepslate even on the surface.
        const stone = findSeen(b, ['stone'], 24, 96)
        const deep = !stone && findSeen(b, ['deepslate'], 24, 96)
        const preferred = deep ? 'cobbled_deepslate' : 'cobblestone'
        if (canUse(preferred)) chosen = preferred
      } else if (['coal', 'charcoal'].includes(material)) {
        const coal = findSeen(b, ['coal_ore', 'deepslate_coal_ore'], 32, 32)
        const preferWood = !coal && this.cfg.allow_storage &&
          (quantity(b, 'logs') || findSeen(b, treeLogs, 24, 48))
        const preferred = preferWood ? 'charcoal' : 'coal'
        if (canUse(preferred)) chosen = preferred
      }
      // After trying a generic ingredient, allow one exact match instead.
      const resolved = key + ':' + chosen
      ensure(!seen.has(resolved), '还缺 ' + material + '，没有找到新的备料方案')
      seen.add(resolved)
      ensure(natural.has(chosen) || Object.hasOwn(cooked, chosen),
        '缺少 ' + chosen + ' ×' + missing + '，请先准备这种材料')
      await this.obtain(chosen, quantity(b, chosen) + missing)
    }
  }

  async station (name, skipped = new Set()) {
    const { b, s, cfg } = this
    s.check()
    const radius = s.job.autonomous && ['follow', 'guard'].includes(s.owner.escort?.mode) ? Math.min(6, cfg.max_range) : cfg.max_range
    const allowed = p => p.distanceTo(b.entity.position) <= cfg.max_range &&
      p.distanceTo(this.origin) <= radius && !skipped.has(p.toString())
    const preferred = this.stations.get(name)
    const targets = [preferred, ...recall(b, name).map(e => new Vec3(...e.pos)),
      ...b.findBlocks({ matching: b.registry.blocksByName[name].id, count: 24, maxDistance: Math.min(cfg.max_range, 28) })
        .filter(p => inspect(b, p)?.name === name)]
    for (const p of targets) {
      if (!p || !allowed(p)) continue
      skipped.add(p.toString())
      try {
        if (!inspect(b, p)) await s.walk(new G.GoalNear(...xyz(p), 2), 16000)
        const block = inspect(b, p)
        if (block?.name !== name) continue
        const live = await s.reach(block)
        if (inspect(b, p)?.name !== name || live?.name !== name || b.entity.position.distanceTo(p) > 5) continue
        this.stations.set(name, p)
        return live
      } catch { s.check() }
    }
    if (!cfg.allow_build) {
      const block = await s.findVisible([name], 24, b => allowed(b.position))
      ensure(block, '附近没找到可用的 ' + name)
      return s.reach(block)
    }
    if (!quantity(b, name)) await this.obtain(name, 1)
    s.check()
    let p = benchSite(b, true, null, s.job.id)
    if (!p) {
      const { viewpoints } = require('./exploration')
      const next = viewpoints(b, cfg, this.origin, [], Math.min(8, cfg.max_range))[0]
      if (next) await s.walk(new G.GoalNear(...xyz(next), 1), 9000)
      p = benchSite(b, true, null, s.job.id)
    }
    ensure(p && allowed(p), '附近没有可安全放置设施的空地，已保留 ' + name)
    checkPoint(b, cfg, xyz(p))
    await s.place(p, name, null, { base: p.y, height: 2, bridge: false })
    const block = inspect(b, p)
    ensure(block?.name === name, '服务端没有确认放置 ' + name)
    this.stations.set(name, p)
    return block
  }

  async smelt (item, count) {
    const { s, b, cfg } = this
    ensure(cfg.allow_storage, '烧炼需要容器交互权限')
    const sources = cooked[item]
    const raw = item === 'charcoal' ? 'logs' : sources[0]
    ensure(natural.has(raw) || sources.some(n => quantity(b, n)), '缺少 ' + raw + '，请准备食材')
    const skipped = new Set()
    for (;;) {
      // Making the furnace and tools can itself consume logs. Reserve inputs
      // only after the station exists, then check them again at the furnace.
      const block = await this.station('furnace', skipped)
      const place = block.position.toString()
      skipped.add(place)
      let input = sources.find(name => quantity(b, name))
      if (!input) {
        ensure(natural.has(raw), '缺少 ' + raw + '，请准备食材')
        await this.obtain(raw, count)
        input = sources.find(name => quantity(b, name))
        ensure(input, '缺少 ' + raw)
      }
      let amount = Math.min(count, quantity(b, input))
      let fuel = fuelFor(inventory(b), amount, input, item)
      if (!fuel && this.usedFurnaces.has(place)) {
        // A second raw material (e.g. deep ore after raw iron) can use the
        // remaining burn. Check before walking away to cut another tree.
        const result = await this.tryFurnace(block, input, null, item, amount)
        if (result === 'done') return
        if (result === 'busy') {
          ensure(skipped.size < 4, '炉子已被占用')
          continue
        }
      }
      if (!fuel) {
        // Smelt a smaller batch if a mix of planks would not fit in one slot.
        const partial = fuelFor(inventory(b), 1, input, item)
        if (partial) {
          amount = Math.min(amount, Math.floor(quantity(b, partial.name) * 1.5))
          fuel = fuelFor(inventory(b), amount, input, item)
        } else {
          const spare = name => quantity(b, name) - (name === input ? amount : 0)
          if (!treeLogs.some(n => spare(n) > 0)) {
            await this.obtain('logs', quantity(b, 'logs') + Math.ceil(amount / 6))
          }
          const log = treeLogs.filter(n => spare(n) > 0).sort((a, b) => spare(b) - spare(a))[0]
          ensure(log, '缺少可用燃料或原料')
          const planksName = log.replace('_log', '_planks')
          amount = Math.min(amount, spare(log) * 6)
          await this.obtain(planksName, Math.ceil(amount / 1.5))
          fuel = fuelFor(inventory(b), amount, input, item)
        }
      }
      ensure(fuel, '缺少可用燃料或原料')
      if (await this.tryFurnace(block, input, fuel, item, amount) === 'done') return
      ensure(skipped.size < 4, '炉子已被占用')
    }
  }

  async tryFurnace (block, input, fuel, item, amount) {
    const { s, b } = this
    const place = block.position.toString()
    await s.reach(block)
    s.check()
    ensure(quantity(b, input) >= amount && (!fuel || quantity(b, fuel.name) >= fuel.cost), '缺少可用燃料或原料')
    ensure(inspect(b, block.position)?.name === 'furnace', '原定熔炉已变化')
    // Fuel may arrive in the same packet burst as window_items, before
    // Mineflayer has attached its window listener, or before total fuel.
    const properties = new Map()
    const observe = ({ windowId, property, value }) => {
      if ((property !== 0 && property !== 3) || !Number.isSafeInteger(value) || value < 0) return
      if (!properties.has(windowId)) properties.set(windowId, {})
      properties.get(windowId)[property] = value
    }
    b._client?.on('craft_progress_bar', observe)
    let window
    try {
      window = await s.wait(b.openFurnace(block))
      await s.wait(b.waitForTicks(2), 4000)
      if (b._client && window.fuelSeconds == null && properties.get(window.id)?.[0] == null) {
        await s.wait(b.waitForTicks(4), 4000)
      }
      ensure(b.currentWindow === window, '熔炉窗口已关闭')
      const ticks = properties.get(window.id)
      const heat = ticks?.[0] != null ? ticks[0] / 20 : window.fuelSeconds
      const ours = this.usedFurnaces.has(place)
      if (window.inputItem() || window.outputItem() || window.fuelItem() ||
          (!ours && (window.fuel > 0 || heat > 0))) return 'busy'
      // Leave time for inventory packets. Only trust heat reported by the
      // currently open, empty furnace we actually used during this task.
      const seconds = Math.max(10, window.totalProgressSeconds || 0, (ticks?.[3] || 0) / 20)
      const hot = ours && Number.isFinite(heat) ? Math.floor((heat - 1.5) / seconds) : 0
      if (hot > 0) {
        amount = Math.min(hot, amount)
        fuel = null
      } else if (!fuel) return 'cold'
      await this.fire(window, block, input, fuel, item, amount)
      this.usedFurnaces.add(place)
      return 'done'
    } finally {
      b._client?.off('craft_progress_bar', observe)
      if (window && b.currentWindow === window) window.close()
    }
  }

  async fire (window, block, input, fuel, item, count) {
    const { b, s } = this
    const current = () => {
      s.check()
      ensure(b.currentWindow === window && b.blockAt(block.position)?.name === 'furnace', '熔炉窗口已关闭')
      const output = window.outputItem()
      const raw = window.inputItem()
      const burning = window.fuelItem()
      ensure((!raw || (raw.name === input && raw.count <= count)) &&
        (!burning || (fuel && burning.name === fuel.name && burning.count <= fuel.cost)) &&
        (!output || (output.name === item && output.count <= count)), '熔炉内容已变化，未取出未知物品')
      return output?.count || 0
    }
    const before = quantity(b, item)
    ensure(!current() && !window.inputItem() && !window.fuelItem(), '炉子已被占用')
    ensure(canFit(b, item, count) || b.inventory.items().some(i => (i.name === input && i.count <= count) ||
      (fuel && i.name === fuel.name && i.count <= fuel.cost)), '背包空间不足，无法收取烧炼产物')
    await s.wait(window.putInput(b.registry.itemsByName[input].id, null, count))
    ensure(!current() && window.inputItem()?.count === count && !window.fuelItem(), '熔炉内容已变化')
    if (fuel) await s.wait(window.putFuel(b.registry.itemsByName[fuel.name].id, null, fuel.cost))
    let last = -1, deadline = 0
    for (;;) {
      const done = current()
      if (done !== last) {
        last = done
        deadline = Date.now() + 32000
        s.owner.progress(done, count, '烧炼 ' + item)
      }
      if (done === count && !window.inputItem()) break
      ensure(Date.now() < deadline, '烧炼未见进展，物品留在熔炉里')
      await s.wait(b.waitForTicks(5), 4000)
    }
    ensure(current() === count && !window.inputItem(), '熔炉内容已变化')
    await s.wait(window.takeOutput())
    // Mineflayer copies container slots back into bot.inventory on close.
    if (b.currentWindow === window) window.close()
    ensure(quantity(b, item) >= before + count, '未确认烧炼产物入包')
  }
}

// Process crafted/smelted components before stocking the planks, logs and
// stone they consume. A verified final inventory is required for handoff.
async function supply (skills, step) {
  const { bot, cfg } = skills
  ensure(cfg.allow_build, '建造已关闭')
  const choice = { ...step, op: 'supply' }
  let why = selectWood(bot, cfg, choice)
  // No stock or viable tree in sight. Let normal exploration find a real
  // tree before committing the entire project to the default oak palette.
  if (why === '沿用图纸' && cfg.allow_dig && !quantity(bot, 'logs') && !quantity(bot, 'planks')) {
    await obtain(skills, { item: 'logs', count: 1 })
    delete choice.wood
    why = selectWood(bot, cfg, choice)
  }
  if (choice.wood) step.wood = choice.wood
  reportWood(skills, step, why)
  const { totals, cells } = blueprint(step, cfg.max_blocks)
  if (bot.game.gameMode !== 'creative') {
    const plan = new Provision(skills)
    const family = step.wood || 'oak'
    const order = ['glass', 'stone_bricks', family + '_fence', family + '_planks', family + '_log', 'cobblestone']
    const targets = Object.entries(totals).sort(([a], [b]) => order.indexOf(a) - order.indexOf(b))
    const seen = new Set()
    for (;;) {
      skills.check()
      const missing = targets.filter(([name, n]) => quantity(bot, name) < n)
      if (!missing.length) break
      const key = JSON.stringify(missing.map(([name, n]) => [name, n - quantity(bot, name)]))
      ensure(!seen.has(key), '材料发生变化，暂时无法合成')
      seen.add(key)
      for (const [name, n] of missing) {
        await plan.obtain(name, n)
        const complete = targets.reduce((s, [k, amount]) => s + Math.min(quantity(bot, k), amount), 0)
        skills.owner.progress(complete, cells.length, '蓝图备料')
      }
    }
  }
  skills.job.proof = {
    op: 'supply', name: step.name, ...(step.wood && { wood: step.wood }), creative: bot.game.gameMode === 'creative',
    stock: Object.fromEntries(Object.keys(totals).map(name => [name, quantity(bot, name)]))
  }
  return '已备齐 ' + step.name + ' 蓝图材料 ×' + cells.length
}

async function obtain (skills, step) {
  const goal = new Provision(skills)
  const total = step.count + (step.fresh ? quantity(skills.bot, step.item) : 0)
  await goal.obtain(step.item, total)
  const held = quantity(skills.bot, step.item)
  skills.job.proof = { op: 'obtain', item: step.item, target: total, held }
  return '已备齐 ' + step.item + ' ×' + held + '，目标 ' + total
}

module.exports = { obtain, supply, Provision, missingPick, fuelFor, quantity, canFit }
