'use strict'

const assert = require('node:assert/strict')
const test = require('node:test')
const { Vec3 } = require('vec3')
const { Provision, missingPick, obtain, quantity, fuelFor, canFit } = require('../provision')

// Real data and recipes. Only the server inventory and furnace window are simulated.
function lab (version = '1.20.1', initial = {}) {
  const registry = require('prismarine-registry')(version)
  const recipes = require('prismarine-recipe')(registry).Recipe
  const stock = { ...initial }
  const seen = new Set()
  const station = { name: 'furnace', position: new Vec3(2, 64, 0) }
  const bot = {
    game: { gameMode: 'survival', dimension: 'overworld' }, world: { raycast: () => null },
    entity: { position: new Vec3(0, 64, 0) }, registry,
    blockAt: p => p.equals(station.position) ? station : { position: p, name: [...seen][0] || 'air' },
    findBlocks: ({ matching }) => [...seen].some(name => matching.includes(registry.blocksByName[name].id)) ? [new Vec3(3,64,0)] : [],
    recipesAll: id => recipes.find(id, null),
    waitForTicks: async () => {},
    inventory: {
      emptySlotCount: () => 8,
      items: () => Object.entries(stock).filter(([, n]) => n > 0).map(([name, count]) =>
        ({ name, count, type: registry.itemsByName[name].id, stackSize: registry.itemsByName[name].stackSize }))
    }
  }
  const events = [], gathered = []
  const skills = {
    bot, cfg: { allow_storage: true, allow_build: true, allow_dig: true, max_range: 100, max_blocks: 160 },
    owner: { progress: (...args) => events.push(args) }, job: { id: 'one' },
    check () {}, wait: p => p, reach: async b => b,
    async craftSteps (steps) {
      for (const step of steps) {
        for (const delta of step.recipe.delta) {
          const name = registry.items[delta.id].name
          stock[name] = (stock[name] || 0) + delta.count * step.times
          assert.ok(stock[name] >= 0, name + ' spent twice')
        }
      }
    },
    async collect ({ item, count }) {
      gathered.push([item, count])
      if (item === 'logs') item = 'birch_log'
      stock[item] = (stock[item] || 0) + count
    }
  }
  const work = new Provision(skills)
  work.station = async name => name === 'furnace' ? station : { name, position: new Vec3(1,64,0) }
  return { work, skills, bot, stock, station, events, gathered, seen }
}

function oven (lab, output, mode = '') {
  const { bot, stock } = lab
  let raw = null, product = mode === 'busy' ? { name: 'gold_ingot', count: 1 } : null
  const ops = []
  function cook () {
    product = { name: mode === 'changed' ? 'gold_ingot' : output, count: raw.count }
    raw = null
  }
  const window = {
    inputItem: () => raw, outputItem: () => product, fuelItem: () => null,
    async putInput (type, _, count) {
      const name = bot.registry.items[type].name
      ops.push(['input', name, count])
      assert.ok(stock[name] >= count)
      stock[name] -= count
      raw = { name, count }
      if (mode === 'closed') window.close()
    },
    async putFuel (type, _, count) {
      const name = bot.registry.items[type].name
      ops.push(['fuel', name, count])
      assert.ok(stock[name] >= count)
      stock[name] -= count
      cook()
    },
    async takeOutput () {
      ops.push(['output', product.name, product.count])
      if (mode !== 'missing') stock[output] = (stock[output] || 0) + product.count
      product = null
    },
    close () { bot.currentWindow = null; ops.push(['close']) }
  }
  return { window, ops, cook }
}

for (const version of ['1.20.1', '1.21.1', '1.21.11', '26.1']) {
  test(version + ' picks a working tier, excludes silk and respects already-owned tools', async () => {
    const { bot, stock } = lab(version)
    assert.equal(missingPick(bot, 'raw_iron'), 'stone_pickaxe')
    assert.equal(missingPick(bot, 'diamond'), 'iron_pickaxe')
    assert.equal(missingPick(bot, 'cobblestone'), 'wooden_pickaxe')
    stock.golden_pickaxe = 1
    assert.equal(missingPick(bot, 'raw_iron'), 'stone_pickaxe')
    stock.iron_pickaxe = 1
    assert.equal(missingPick(bot, 'diamond'), null)
    const pick = bot.inventory.items().find(i => i.name === 'iron_pickaxe')
    pick.enchants = [{ name: 'silk_touch', lvl: 1 }]
    bot.inventory.items = () => [pick]
    assert.equal(missingPick(bot, 'diamond'), 'iron_pickaxe')
  })

  test(version + ' makes a stone pick with the local tree and available rock type', async () => {
    for (const [rock, drop] of [['stone','cobblestone'], ['deepslate','cobbled_deepslate']]) {
      const { work, seen, gathered, stock } = lab(version, { wooden_pickaxe: 1 })
      seen.add(rock)
      await work.obtain('stone_pickaxe', 1)
      assert.equal(stock.stone_pickaxe, 1)
      assert.deepEqual(gathered, [[drop, 3], ['logs', 1]])
      await work.obtain('stone_pickaxe', 1)
      assert.equal(gathered.length, 2)
    }
  })

  test(version + ' exact wood type and mixed torch fuels are honored', async () => {
    const { work, stock, gathered } = lab(version, { birch_log: 2, coal: 2, charcoal: 2, stick: 4 })
    await work.obtain('torch', 16)
    assert.equal(stock.torch,16)
    assert.deepEqual(gathered, [])
    await work.obtain('oak_planks', 4)
    assert.deepEqual(gathered, [['oak_log',1]])
    assert.equal(stock.birch_log,2)
    await work.obtain('planks',12)
    assert.equal(stock.oak_planks + stock.birch_planks,12)
  })

  test(version + ' visible coal is preferred for torches over smelting wood', async () => {
    const { work, seen, stock, gathered } = lab(version, { wooden_pickaxe:1, birch_log: 1 })
    seen.add('coal_ore')
    await work.obtain('torch', 12)
    assert.equal(stock.torch,12)
    assert.deepEqual(gathered, [['coal',3]])
  })
}

test('goal targets include stock, fresh goals make additional items, no silent missing pickups', async () => {
  const { bot, skills, stock, work } = lab('1.20.1', { birch_log: 3, oak_log: 2, stripped_birch_log: 4 })
  assert.equal(quantity(bot,'logs'),5)
  assert.match(await obtain(skills,{item:'logs',count:5}), /×5，目标 5/)
  assert.match(await obtain(skills,{item:'logs',count:2,fresh:true}), /×7，目标 7/)
  skills.collect = async () => { stock.apple = (stock.apple || 0) + 1 }
  await assert.rejects(work.obtain('logs',8),/背包没有增加/)
  assert.equal(stock.apple,1)
  assert.equal(work.active.size,0)
  await assert.rejects(work.obtain('logs',NaN),/目标数量/)
})

test('full inventory blocks new digging but allows a partially filled stack', async () => {
  const { bot, work, gathered } = lab('1.20.1',{ dirt: 64, sand: 46 })
  bot.inventory.emptySlotCount = () => 0
  assert.equal(canFit(bot,'sand',12),true)
  assert.equal(canFit(bot,'sand',32),false)
  assert.equal(canFit(bot,'dirt'),false)
  await assert.rejects(work.obtain('dirt',65),/背包空间不足/)
  assert.equal(gathered.length,0)
  await work.obtain('sand',47)
  assert.deepEqual(gathered,[['sand',1]])
})

test('smelting uses a verified unoccupied furnace and skips someone else’s output', async () => {
  const f = lab('1.20.1',{raw_iron: 5, iron_ingot: 1, coal: 1})
  const busy = oven(f,'iron_ingot','busy')
  const free = oven(f,'iron_ingot')
  const windows = [busy,free]
  f.bot.openFurnace = async () => (f.bot.currentWindow = windows.shift().window)
  await f.work.obtain('iron_ingot',3)
  assert.deepEqual(busy.ops,[['close']])
  assert.deepEqual(free.ops,[['input','raw_iron',2],['fuel','coal',1],['output','iron_ingot',2],['close']])
  assert.equal(f.stock.iron_ingot,3)
  assert.equal(f.stock.raw_iron,3)
})

test('mixed ore batches reuse verified heat instead of gathering fuel again', async () => {
  for (const coal of [1, 2]) {
    const f = lab('1.21.11', { raw_iron: 2, deepslate_iron_ore: 3, coal })
    const first = oven(f, 'iron_ingot')
    const next = oven(f, 'iron_ingot')
    next.window.fuel = 0.7
    next.window.fuelSeconds = 56
    next.window.totalProgressSeconds = 10
    const windows = [first, next]
    f.bot.openFurnace = async () => (f.bot.currentWindow = windows.shift().window)
    f.bot.waitForTicks = async () => {
      if (f.bot.currentWindow === next.window && next.window.inputItem()) next.cook()
    }
    await f.work.obtain('iron_ingot', 5)
    assert.equal(f.stock.iron_ingot, 5)
    assert.equal(f.stock.coal, coal - 1)
    assert.deepEqual(f.gathered, [])
    assert.equal(next.ops.filter(([op]) => op === 'fuel').length, 0)
  }
})

test('fuel updates arriving before the window resolve are scoped and detached', async () => {
  const f = lab('1.21.11', { raw_iron: 1 })
  const stove = oven(f, 'iron_ingot')
  f.bot._client = new (require('node:events').EventEmitter)()
  f.work.usedFurnaces.add(f.station.position.toString())
  stove.window.id = 4
  f.bot.openFurnace = async () => {
    for (const [windowId, value] of [[4, 1100], [8, 0]]) {
      f.bot._client.emit('craft_progress_bar', { windowId, property: 0, value })
    }
    return (f.bot.currentWindow = stove.window)
  }
  f.bot.waitForTicks = async () => { if (stove.window.inputItem()) stove.cook() }
  await f.work.obtain('iron_ingot', 1)
  assert.equal(f.bot._client.listenerCount('craft_progress_bar'), 0)
  assert.deepEqual(stove.ops, [['input', 'raw_iron', 1], ['output', 'iron_ingot', 1], ['close']])
  f.stock.raw_iron = 1
  f.bot.openFurnace = async () => { throw new Error('closed') }
  await assert.rejects(f.work.obtain('iron_ingot', 2), /closed/)
  assert.equal(f.bot._client.listenerCount('craft_progress_bar'), 0)
})

test('additional fuel is prepared when the same furnace is cold, not when a foreign one is burning', async () => {
  const f = lab('1.20.1', { raw_iron: 9, coal: 2 })
  const other = oven(f, 'iron_ingot')
  other.window.fuelSeconds = 25
  other.window.fuel = 0.3
  const first = oven(f, 'iron_ingot')
  const next = oven(f, 'iron_ingot')
  const windows = [other, first, next]
  f.bot.openFurnace = async () => (f.bot.currentWindow = windows.shift().window)
  await f.work.obtain('iron_ingot', 9)
  assert.deepEqual(other.ops, [['close']])
  assert.equal(f.stock.iron_ingot, 9)
  assert.equal(f.stock.coal, 0)
  assert.deepEqual(f.gathered, [])
})

test('wood-only fuel reserves the actual input and never burns the target charcoal', async () => {
  const f = lab('1.20.1',{oak_log: 2, charcoal: 1})
  const stove = oven(f,'charcoal')
  f.bot.openFurnace = async () => (f.bot.currentWindow = stove.window)
  await f.work.obtain('charcoal',3)
  assert.equal(f.stock.charcoal,3)
  assert.deepEqual(stove.ops.slice(0,2),[['input','oak_log',2],['fuel','birch_planks',2]])
  assert.deepEqual(f.gathered,[['logs',1]])
  assert.equal(fuelFor({coal: 0, charcoal: 1},1,'birch_log','charcoal'),null)
})

for (const [mode, expected] of [['closed', /窗口已关闭/],['changed',/内容已变化/],['missing',/未确认烧炼产物/]]) {
  test('interrupted smelting ' + mode + ' never claims success or takes a foreign product', async () => {
    const f = lab('1.20.1',{raw_iron:3,coal:1})
    const stove = oven(f,'iron_ingot',mode)
    f.bot.openFurnace = async () => (f.bot.currentWindow = stove.window)
    await assert.rejects(f.work.obtain('iron_ingot',3), expected)
    assert.equal(f.bot.currentWindow,null)
    assert.equal(stove.ops.filter(r=>r[0]==='output').length,mode==='missing'?1:0)
    assert.equal(f.work.active.size,0)
  })
}

test('repeating an unchanged prerequisite terminates even if unrelated items increase', async () => {
  const { work, stock } = lab('1.21.11')
  let calls = 0
  work.gather = async () => {
    if (++calls > 3) throw new Error('loop')
    stock.apple = calls
  }
  await assert.rejects(work.obtain('wooden_pickaxe',1), /背包没有增加|新的备料方案/)
  assert.equal(calls,1)
})

test('blueprint provisioning restores the logs consumed by planks and only fills the shortfall', async () => {
  const { supply } = require('../provision')
  const f = lab('1.21.11', { oak_log: 7, oak_planks: 16, cobblestone: 6, stone_pickaxe: 1 })
  assert.match(await supply(f.skills, { name: 'camp' }), /已备齐 camp 蓝图材料 ×33/)
  assert.deepEqual(f.gathered, [['cobblestone', 1]])
  assert.equal(f.stock.oak_log, 6)
  assert.equal(f.stock.oak_planks, 20)
  await supply(f.skills, { name: 'camp' })
  assert.equal(f.gathered.length, 1)
  f.skills.cfg.allow_build = false
  await assert.rejects(supply(f.skills, { name: 'camp' }), /建造已关闭/)
})

test('blueprint provisioning can use natural oak as an exact material after crafting', async () => {
  const { supply } = require('../provision')
  const f = lab('1.20.1', { oak_log: 6, cobblestone: 7 })
  await supply(f.skills, { name: 'camp' })
  assert.deepEqual(f.gathered, [['oak_log', 5]])
  assert.equal(f.stock.oak_log, 6)
  assert.equal(f.stock.oak_planks, 20)
})

for (const v of ['1.20.1', '1.21.1', '1.21.11', '26.1']) {
  test(v + ' complete plan uses local birch, preserving pillars; explicit oak is never substituted', async () => {
    const { supply } = require('../provision')
    const { blueprint } = require('../blueprints')
    const f = lab(v, { birch_log: 11, cobblestone: 7 })
    const step = { op: 'supply', name: 'camp' }
    await supply(f.skills, step)
    assert.equal(step.wood, 'birch')
    assert.deepEqual(f.stock, { birch_log: 6, birch_planks: 20, cobblestone: 7 })
    assert.deepEqual(f.skills.job.proof.stock, blueprint(step, 160).totals)
    assert.equal(f.gathered.length, 0)
    const oak = { op: 'supply', name: 'camp', wood: 'oak' }
    await supply(f.skills, oak)
    assert.equal(oak.wood, 'oak')
    assert.equal(f.stock.oak_log, 6)
    assert.equal(f.stock.oak_planks, 20)
    assert.deepEqual(blueprint({ op: 'design', wood: 'birch', design: { palette: { A: 'oak_planks' }, layers: [['A']] } }, 10).totals,
      { oak_planks: 1 })
  })
}
test('no timber in sight explores for any natural log first and commits a single palette', async () => {
  const { supply } = require('../provision')
  const f = lab('1.20.1', { cobblestone: 7 })
  const step = { op: 'supply', name: 'camp' }
  await supply(f.skills, step)
  assert.deepEqual(f.gathered[0], ['logs', 1])
  assert.ok(f.gathered.slice(1).every(([name]) => name === 'birch_log'))
  assert.deepEqual(f.skills.job.proof.stock, { birch_log: 6, birch_planks: 20, cobblestone: 7 })
})
