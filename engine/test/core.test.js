'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const { Vec3 } = require('vec3')
const { Controller, safeExit } = require('../controller')
const { demand, supplies } = require('../workshop')
const { checkTarget, validate } = require('../connector')
const { runCommand, safeChat, checkPoint, readable } = require('../safety')
const { templates, blueprint, buildOrder, survey } = require('../blueprints')
const { Skills, food } = require('../skills')
const { attachChat, CHANNEL } = require('../senses')
const uuid = 'ab'.repeat(16)
const cfg = {
  host: 'localhost', port: 25565, auth: 'offline', username: 'Scout',
  allow_commands: true, commands: ['weather','time','give','tp'], max_blocks: 160, max_range: 80,
  follow_distance: 3, auto_eat: true, retreat_hp: 7, auto_defend: true
}
const point = (x,z=0) => new Vec3(x, 64, z)
const entity = (x,name='zombie') => ({ name, height: 1.8, isValid: true, position: point(x) })
function setup () {
  const hist = []
  const items = ['bread','rotten_flesh','spider_eye'].map((name,i)=>({name,count:3+i}))
  const bot = Object.assign(new EventEmitter(), {
    _client: new EventEmitter(), entity: entity(0,'player'), entities: {}, game: { dimension:'overworld' },
    username:'Scout', players:{ Alex:{ username:'Alex', uuid, entity: entity(8,'player') } },
    inventory:{ items:()=>items }, health:20, food:20, isAlive:true, version:'1.20.4',
    registry:{ blocksByName:{ oak_log:{id:1} }, itemsByName:{ oak_log:{id:1} } },
    pathfinder:{setGoal:goal=>hist.push(['goal',goal])},
    blockAt: p => p.y < 64 ? {name:'stone',boundingBox:'block'} : {name:'air', boundingBox:'empty'},
    setControlState:(k,v)=>hist.push([k,v]), clearControlStates:()=>hist.push(['clear']),
    equip:async item=>hist.push(['equip',item.name]), consume:async()=>hist.push(['eat']),
    lookAt:async()=>{}, swingArm:()=>hist.push(['wave']), world:{raycast:()=>null},attack:e=>hist.push(['attack',e.name]),
    chat:t=>hist.push(['chat',t]),whisper:(to,t)=>hist.push(['dm',to,t])
  })
  const c = new Controller(bot,{ ...cfg },(k,v)=>hist.push([k,v]))
  c.ready = true
  const tick = () => { c.tick(); c.tick() }
  return {bot,c,hist,items,tick}
}
const settle = () => new Promise(resolve=>setImmediate(resolve))

test('an unobserved handover remains visible after a later action succeeds', async t => {
  const { c, hist } = setup()
  t.mock.method(Skills.prototype, 'perform', async function (step) {
    if (step.op === 'give') this.job.proof = { op: 'give', count: 0 }
    return 'ok'
  })
  c.start({ id: 'combo', actions: [{ op: 'give', player: 'Alex', item: 'bread', count: 1 }, { op: 'wave' }] })
  await settle()
  const results = hist.filter(([k]) => k === 'result')
  assert.equal(results.length, 1)
  assert.equal(results[0][1].unconfirmed, 0)
  assert.equal(results[0][1].index, 1)
})

function forest () {
  const { bot, c, items } = setup()
  const blocks = new Map(), dug = []
  c.cfg.allow_dig = true
  c.progress = () => {}
  c.job = { controller: new AbortController(), until: Date.now() + 15000 }
  const skills = new Skills(c, c.job)
  skills.reach = async block => block
  bot.registry.blocksByName.birch_log = { id: 2 }
  bot.registry.blocksByName.spruce_log = { id: 3 }
  function put (position, name, props = { axis: 'y' }) {
    const block = { position, name, diggable: true, canHarvest: () => true, getProperties: () => props }
    blocks.set(position.toString(), block)
    return block
  }
  bot.blockAt = p => blocks.get(p.toString()) || { position: p, name: 'air' }
  bot.findBlocks = ({ matching }) => [...blocks.values()].filter(b => matching.includes(bot.registry.blocksByName[b.name]?.id)).map(b => b.position)
  bot.pathfinder.bestHarvestTool = () => null
  bot.nearestEntity = () => null
  bot.canDigBlock = () => true
  bot.dig = async block => {
    dug.push(block.name)
    blocks.delete(block.position.toString())
    if (block.name === 'birch_log') items.push({ name: block.name, count: 1 })
    if (block.name === 'spruce_log') {
      const { x, y, z } = block.position
      bot._client.emit('multi_block_change', { chunkCoordinates: { x: x >> 4, y: y >> 4, z: z >> 4 },
        records: [((x & 15) << 8) | ((z & 15) << 4) | (y & 15)] })
    } else bot._client.emit('block_change', { location: block.position, type: 0 })
  }
  return { bot, c, skills, put, blocks, dug }
}

test('autonomy cannot borrow a demolition order, and a changed target is rechecked after equipping', async () => {
  const { bot, c, skills, put, dug } = forest()
  const p = point(2)
  const wall = put(p, 'glass')
  bot.registry.blocksByName.glass = { id: 7 }
  c.job.autonomous = true
  await assert.rejects(skills.excavate({ pos: [2, 64, 0], ordered: true }), /建筑/)
  await assert.rejects(skills.collect({ item: 'glass', count: 1, ordered: true }), /建筑/)
  await assert.rejects(skills.dig(wall, { ordered: true }), /建筑/)
  c.job.autonomous = false
  bot.inventory.items = () => [{ type: 3, name: 'diamond_pickaxe', enchants: [{ name: 'silk_touch', lvl: 1 }] }]
  bot.equip = async () => put(p, 'oak_planks')
  await assert.rejects(skills.dig(wall, { ordered: true }), /已变化/)
  assert.deepEqual(dug, [])
})

test('the original block still needs safe footing and dry neighbors after equipping', async () => {
  for (const risk of ['player', 'lava', 'waterlogged', 'gravel']) {
    const { bot, skills, put, dug } = forest()
    const p = point(2)
    const wall = put(p, 'glass')
    bot.inventory.items = () => [{ type: 3, name: 'diamond_pickaxe', enchants: [{ name: 'silk_touch', lvl: 1 }] }]
    bot.equip = async () => {
      if (risk === 'player') bot.entities[2] = { position: p.offset(0.5, 1, 0.5), type: 'player' }
      if (risk === 'lava') put(p.offset(0, -1, 0), 'lava')
      if (risk === 'waterlogged') put(p.offset(1, 0, 0), 'oak_slab', { waterlogged: true })
      if (risk === 'gravel') put(p.offset(0, 1, 0), 'gravel')
    }
    await assert.rejects(skills.dig(wall, { ordered: true }), /玩家|流体|落沙/)
    assert.deepEqual(dug, [])
  }
})

test('explicit dismantling honors the material and never expands its initial selection', async () => {
  const { bot, skills, put, dug } = forest()
  bot.registry.blocksByName.glass = { id: 7 }
  put(point(2), 'glass')
  put(point(3), 'oak_planks')
  const dig = bot.dig
  bot.dig = async block => { await dig(block); put(point(4), 'glass') }
  await assert.rejects(skills.collect({ item: 'glass', count: 2, ordered: true }), /1\/2/)
  assert.deepEqual(dug, ['glass'])
  assert.equal(bot.blockAt(point(4)).name, 'glass')
  await skills.excavate({ pos: [3, 64, 0], end: [4, 64, 0], ordered: true, item: 'oak_planks' })
  assert.deepEqual(dug, ['glass', 'oak_planks'])
})

test('active harvesting prefers a suitable pick over a faster tool that yields no drop', async () => {
  const { bot, skills, put, dug } = forest()
  const ore = put(point(3), 'iron_ore')
  ore.canHarvest = type => type === 2
  bot.inventory.items = () => [{ type: 1, name: 'golden_pickaxe' }, { type: 2, name: 'stone_pickaxe' }]
  bot.pathfinder.bestHarvestTool = () => bot.inventory.items()[0]
  bot.equip = async tool => { bot.heldItem = tool }
  await skills.dig(ore)
  assert.equal(bot.heldItem.name, 'stone_pickaxe')
  assert.deepEqual(dug, ['iron_ore'])
})

test('collecting cobblestone only mines natural stone and ore drops include deepslate', async () => {
  const { bot, c, skills, put, dug } = forest()
  Object.assign(bot.registry.blocksByName, { stone: { id: 4 }, cobblestone: { id: 5 }, deepslate_iron_ore: { id: 6 } })
  c.job.autonomous = true
  put(point(-1), 'cobblestone')
  for (let x = 3; x <= 5; x++) for (const z of [-1, 0, 1]) {
    put(point(x, z), 'stone')
    put(point(x, z).offset(0, -1, 0), 'stone')
  }
  put(point(7), 'deepslate_iron_ore')
  await skills.collect({ item: 'cobblestone', count: 1 })
  await skills.collect({ item: 'raw_iron', count: 1 })
  assert.deepEqual(dug, ['stone', 'deepslate_iron_ore'])
})

test('connector applies only the selected server permissions', () => {
  const second = { ...cfg, host: 'second.local', username: 'ScoutTwo', allow_commands: false, allow_storage: true }
  const config = validate({ ...cfg, url: 'ws://127.0.0.1:12345', token: 'a'.repeat(45), targets: [second] })
  const request = { ...second, allow_commands: true, commands: ['give'] }
  checkTarget(request, config)
  assert.deepEqual(request.commands, [])
  assert.equal(request.allow_commands, false)
  assert.equal(request.allow_storage, true)
  const first = { ...cfg, allow_storage: true }
  checkTarget(first, config)
  assert.equal(first.allow_commands, true)
  assert.equal(first.allow_storage, false)
  assert.throws(() => checkTarget({ ...cfg, host: second.host }, config), /目标不一致/)
  assert.throws(() => validate({ ...config, targets: [{}] }), /固定/)
})

test('generic timber skips walls, beams and decorative leaves, and reports inventory separately', async () => {
  const { bot, c, skills, put, dug } = forest()
  put(point(1), 'oak_log')
  put(point(3), 'oak_log')
  put(point(3).offset(0, 1, 0), 'oak_leaves', { persistent: true })
  put(point(5), 'oak_log', { axis: 'x' })
  put(point(5).offset(0, 1, 0), 'oak_leaves', { persistent: false })
  put(point(7), 'oak_log')
  put(point(7).offset(0, 1, 0), 'spruce_leaves', { persistent: false })
  put(point(9), 'birch_log')
  put(point(9).offset(0, 1, 0), 'birch_leaves', { persistent: false })
  put(point(-3, -1), 'spruce_log')
  put(point(-3, -1).offset(0, 1, 0), 'spruce_leaves', { persistent: false })
  const result = await skills.collect({ item: 'logs', count: 2 })
  assert.deepEqual(dug, ['birch_log', 'spruce_log'])
  assert.match(result, /birch_log ×1，spruce_log ×1，背包对应原木净增加 1/)
  assert.equal(bot._client.listenerCount('block_change') + bot._client.listenerCount('multi_block_change'), 0)
  await assert.rejects(skills.collect({ item: 'logs', count: 1 }), /树冠/)
  await assert.rejects(skills.collect({ item: 'logs', count: 128 }), /0\/128/)
  await skills.collect({ item: 'oak_log', count: 1 })
  assert.deepEqual(dug, ['birch_log', 'spruce_log', 'oak_log'])
  c.cfg.allow_dig = false
  await assert.rejects(skills.collect({ item: 'oak_log', count: 1 }), /未授权/)
})

test('tree canopy must still be visible on arrival and unconfirmed digging stops the batch', async () => {
  for (const reason of ['gone', 'hidden', 'no-axis', 'local-only', 'unloaded', 'denied']) {
    const { bot, skills, put, blocks, dug } = forest()
    const trunk = point(2), top = trunk.offset(0, 1, 0)
    put(trunk, 'oak_log', reason === 'no-axis' ? {} : { axis: 'y' })
    put(top, 'oak_leaves', { persistent: false })
    if (reason === 'hidden') bot.world.raycast = (p, dir) => dir.y > -0.1 ? { position: point(1) } : null
    if (reason === 'gone') skills.reach = async block => { blocks.delete(top.toString()); return block }
    const predicted = ['local-only', 'unloaded', 'denied'].includes(reason)
    if (predicted) {
      put(point(5), 'birch_log')
      put(point(5).offset(0, 1, 0), 'birch_leaves', { persistent: false })
      bot.dig = async block => {
        dug.push(block.name)
        blocks.delete(block.position.toString())
        bot._client.emit('block_change', { location: point(0), type: 0 })
        if (reason === 'denied') bot._client.emit('block_change', { location: trunk, type: 1 })
        if (reason === 'unloaded') {
          bot._client.emit('block_change', { location: trunk, type: 0 })
          bot.blockAt = () => null
        }
      }
      const wait = skills.wait.bind(skills)
      skills.wait = (p, ms) => wait(p, Math.min(ms, 60))
    }
    await assert.rejects(skills.collect({ item: 'logs', count: 1 }), predicted ? /未确认采掘/ : /树冠/, reason)
    assert.deepEqual(dug, predicted ? ['oak_log'] : [], reason)
    assert.equal(bot._client.listenerCount('block_change') + bot._client.listenerCount('multi_block_change'), 0)
  }
})

test('generic planks use ordinary logs only, preflight the entire order and verify every batch', async () => {
  const { craftPlan } = require('../workshop')
  const { c, bot, skills } = forest()
  bot.registry = require('prismarine-registry')('1.20.4')
  const recipes = require('prismarine-recipe')(bot.registry).Recipe
  bot.recipesAll = id => recipes.find(id, null)
  const stock = { birch_log: 1, spruce_log: 2, stripped_oak_log: 4, oak_wood: 8, crimson_stem: 2 }
  bot.inventory.items = () => Object.entries(stock).map(([name, count]) => ({ name, count }))
  bot.craft = async recipe => {
    for (const d of recipe.delta) {
      const name = bot.registry.items[d.id].name
      stock[name] = (stock[name] || 0) + d.count
      assert.ok(stock[name] >= 0)
    }
  }
  assert.deepEqual(craftPlan(bot, 'planks', 14).missing, { logs: 1 })
  await assert.rejects(skills.craft({ op: 'craft', item: 'planks', count: 14 }), /未消耗材料/)
  assert.equal(stock.spruce_log, 2)
  assert.deepEqual(craftPlan(bot, 'planks', 9).summary, [['spruce_planks', 8], ['birch_planks', 4]])
  await skills.craft({ op: 'craft', item: 'planks', count: 9 })
  assert.equal(stock.spruce_planks + stock.birch_planks, 12)
  assert.equal(stock.stripped_oak_log + stock.oak_wood + stock.crimson_stem, 14)
  assert.equal(craftPlan(bot, 'planks', 1).ready, false)
  stock.birch_log = 32
  assert.equal(craftPlan(bot, 'birch_planks', 128).ready, true)
  await skills.perform({ op: 'make', item: 'planks', count: 128 })
  assert.equal(stock.birch_planks, 132)
  bot.craft = async () => {}
  stock.birch_log = 1
  await assert.rejects(new Skills(c, c.job).produce({ op: 'make', item: 'planks', count: 4 }), /未确认合成/)
})

test('a freshly crafted sword in the active slot is not used for reflex attacks', async () => {
  const { bot, items, c, hist } = setup()
  const { beginProduct, endProduct } = require('../products')
  const step = { item: 'iron_sword', product: 'sword-for-alex' }
  beginProduct(bot, step)
  const sword = { name: step.item, slot: 36, count: 1, maxDurability: 250 }
  items.push(sword)
  bot.inventory.slots = []
  bot.inventory.slots[36] = bot.heldItem = sword
  bot.setQuickBarSlot = n => { bot.heldItem = bot.inventory.slots[36 + n] }
  endProduct(bot, step)
  const enemy = entity(2)
  enemy.id = 18
  bot.entities[18] = enemy
  assert.equal(await c.strike(enemy, () => {}), true)
  assert.equal(bot.heldItem, undefined)
  assert.equal(hist.filter(([k]) => k === 'attack').length, 1)
})

test('large partial handovers count each dropped entity once', async () => {
  const { watchDelivery } = require('../delivery')
  const { identity } = require('../products')
  const { bot } = setup()
  const target = bot.players.Alex.entity
  target.position = point(2)
  target.id = 33
  const bread = { name: 'bread', count: 1 }
  const rows = [{ key: identity(bread), count: 32, size: 64 }]
  const watch = watchDelivery(bot, target, 'bread', 32, rows)
  for (let id = 40; id < 72; id++) {
    const drop = { id, position: point(0).offset(0.1, 1.2, 0), name: 'item', getDroppedItem: () => bread }
    watch.throwing()
    bot.emit('entitySpawn', drop)
    const packet = { collectedEntityId: id, collectorEntityId: 33, pickupItemCount: 1 }
    for (let duplicate = 0; duplicate < 2; duplicate++) {
      bot.emit('itemDrop', drop)
      bot._client.emit('collect', packet)
    }
    if (id < 71) assert.equal(watch.proof, null)
  }
  assert.equal(watch.proof.count, 32)
  watch.close()
})

test('delivery receipts require a newly spawned stack and the same visible recipient', async () => {
  const { watchDelivery } = require('../delivery')
  for (const scenario of ['recipient', 'other', 'changed', 'old', 'partial', 'ambiguous', 'cancelled']) {
    const { bot } = setup()
    const target = bot.players.Alex.entity
    target.position = point(2)
    target.id = 33
    const drop = { id: 42, position: point(0).offset(0.1, 1.2, 0), name: 'item', getDroppedItem: () => ({ name: 'bread', count: 2 }) }
    const watch = watchDelivery(bot, target, 'bread', 2)
    if (scenario !== 'old') bot.emit('entitySpawn', drop)
    bot.emit('itemDrop', drop)
    if (scenario === 'changed') bot.players.Alex.uuid = 'f'.repeat(32)
    if (scenario === 'ambiguous') {
      const duplicate = { ...drop, id: 43 }
      bot.emit('entitySpawn', duplicate)
      bot.emit('itemDrop', duplicate)
    }
    if (scenario !== 'cancelled') bot._client.emit('collect', { collectedEntityId: 42,
      collectorEntityId: scenario === 'other' ? 99 : 33, pickupItemCount: scenario === 'partial' ? 1 : 2 })
    const result = watch.wait()
    watch.close()
    assert.equal(await result, scenario === 'recipient' ? '看到 Alex 拾取了对应物品 ×2' :
      scenario === 'other' ? '有其他拾取者，未确认交给目标' : '未确认对方拾取', scenario)
    assert.deepEqual(watch.proof, scenario === 'recipient'
      ? { op: 'give', player: 'Alex', uuid: bot.players.Alex.uuid.replaceAll('-', ''), item: 'bread', count: 2 }
      : null)
    assert.equal(bot.listenerCount('itemDrop') + bot.listenerCount('entitySpawn') + bot._client.listenerCount('collect'), 0)
  }
})

test('real Java recipes expand bounded intermediate steps and protect reserved logs',()=>{
  const registry=require('prismarine-registry')('1.20.4')
  const R=require('prismarine-recipe')(registry).Recipe
  const items=[{name:'oak_log',count:20}]
  const bot={registry,recipesAll:(id)=>R.find(id,null),inventory:{items:()=>items}}
  const bridge=supplies(bot,cfg,'bridge')
  assert.deepEqual(bridge.missing,{});assert.ok(bridge.table)
  assert.deepEqual(bridge.summary.at(-1),['oak_fence',18])
  const pick=demand(bot,{wooden_pickaxe:1},true)
  assert.deepEqual(pick.summary.at(-1),['wooden_pickaxe',1])
  assert.ok(pick.summary.some(([item])=>item==='stick'))
  assert.deepEqual(supplies(bot,cfg,'cabin').missing,{glass:3,cobblestone:25})
  items[0].count=12
  assert.equal(supplies(bot,cfg,'cabin').missing.oak_planks,31)
  assert.throws(()=>demand(bot,{tnt:1},true))
})

test('recipe alternatives follow inventory across Java versions and include ordinary components', () => {
  const { optionsFor } = require('../workshop')
  for (const version of ['1.20.4', '1.21.1', '1.21.8', '1.21.11', '26.1']) {
    const registry = require('prismarine-registry')(version)
    const recipes = require('prismarine-recipe')(registry).Recipe
    const stock = { birch_log: 4, sugar_cane: 9, leather: 3, coal: 1, iron_ingot: 5, cobblestone: 8 }
    const bot = { registry, recipesAll: id => recipes.find(id, null),
      inventory: { items: () => Object.entries(stock).map(([name, count]) => ({ name, count })) } }
    for (const [name, parts] of Object.entries({
      barrel: ['birch_planks', 'birch_slab'], bookshelf: ['book', 'paper'],
      hopper: ['chest'], campfire: ['stick'], shield: ['birch_planks']
    })) {
      const plan = demand(bot, { [name]: 1 }, true)
      assert.deepEqual(plan.missing, {}, version + ' ' + name)
      for (const part of parts) assert.ok(plan.summary.some(([id]) => id === part), version + ' ' + part)
      assert.equal(plan.summary.at(-1)[0], name)
    }
    assert.ok(optionsFor(bot, 'campfire')[0].delta.some(i => registry.items[i.id].name === 'birch_log'))
    stock.birch_log = 3
    assert.deepEqual(demand(bot, { campfire: 1 }, true).missing, { campfire: 1 })
    stock.leather = 2
    assert.deepEqual(demand(bot, { bookshelf: 1 }, true).estimate.costs, { leather: 1 })
    stock.iron_block = 1
    stock.iron_ingot = 0
    assert.deepEqual(demand(bot, { hopper: 1 }, true).estimate.costs, { iron_ingot: 5 })
  }
})

test('offline safety reflexes prefer creeper escape over nearby combat',async()=>{
  const {c,bot,tick,hist} = setup()
  bot.entities = { one:entity(1), two:entity(5,'creeper') }
  tick(); await settle()
  assert.equal(c.reflex,'避险')
  assert.ok(hist.some(h=>h[0]==='goal' && h[1]))
  assert.ok(!hist.some(h=>h[0]==='attack'))
  assert.ok(safeExit(bot,bot.entities.two).x<0)
  c.stop(true); hist.length=0; tick()
  assert.equal(hist.length,0)
})
test('withdrawal accounts for other visible threats but ignores hidden, dead and friendly entities', () => {
  const { bot, c } = setup()
  const first = entity(4, 'creeper')
  const second = entity(-6, 'creeper')
  bot.entities = { first, second }
  const next = safeExit(bot, first)
  assert.ok(next.distanceTo(first.position) > 7 && next.distanceTo(second.position) > 7)
  assert.ok(Math.abs(next.z) >= 6)
  const straight = point(-8)
  bot.emit('entityDead', second)
  assert.deepEqual(safeExit(bot, first, 8, c.dead), straight)
  second.type = 'player'
  assert.deepEqual(safeExit(bot, first), straight)
  second.type = 'mob'
  bot.world.raycast = (from, dir) => dir.x < 0 ? { position: point(-2) } : null
  assert.deepEqual(safeExit(bot, first), straight)
})
test('surface when air is low and release jump afterwards',()=>{
  const {bot,tick,hist,c}=setup()
  bot.entity.isInWater = true; bot.oxygenLevel = 7; tick()
  assert.equal(c.reflex,'上浮'); assert.deepEqual(hist.at(-1),['jump',true])
  bot.entity.isInWater=false; tick()
  assert.deepEqual(hist.at(-1),['jump',false])
})
test('neutral mobs need evidence or an explicit target, even beside a guard', async () => {
  for (const name of ['enderman', 'piglin', 'zombified_piglin', 'spider', 'cave_spider']) {
    const { bot, c, hist, tick } = setup()
    bot.time = { isDay: true }
    bot.entities = { mob: entity(2, name) }
    bot.players.Alex.entity.position = point(-2)
    c.setEscort('guard', 'Alex', uuid)
    tick(); await settle()
    assert.equal(c.threat(5), null, name)
    assert.equal(c.threat(5, point(0), false, null, false, name), bot.entities.mob)
    assert.ok(!hist.some(([op]) => op === 'attack'))
    bot.emit('entityHurt', name === 'piglin' ? bot.players.Alex.entity : bot.entity, bot.entities.mob)
    tick(); await settle()
    assert.deepEqual(hist.filter(([op]) => op === 'attack'), [['attack', name]])
  }
})

test('aggressive metadata, darkness, gold and sustained closing motion matter', () => {
  const { hostile, observeApproach } = require('../combat')
  for (const version of ['1.20.1', '1.21.11']) {
    const { bot } = setup()
    bot.registry = require('prismarine-registry')(version)
    const mob = entity(2, 'enderman')
    mob.metadata = []
    mob.metadata[bot.registry.entitiesByName.enderman.metadataKeys.indexOf('creepy')] = true
    assert.ok(hostile(bot, mob))
    bot.time = { isDay: true }
    for (const name of ['piglin', 'spider']) {
      const e = entity(6, name)
      bot.inventory.slots = { 5: { name: 'golden_helmet' } }
      for (let i = 0; i < 3; i++) {
        e.position = point(6 - i)
        observeApproach(bot, e, i * 200)
      }
      assert.equal(hostile(bot, e, 500), false)
      bot.time.isDay = false
      bot.inventory.slots = {}
      assert.equal(hostile(bot, e, 500), true)
      assert.equal(hostile(bot, e, 3000), false)
      bot.time.isDay = true
    }
  }
})

test('ranged defence checks a moving teammate at the time the arrow would arrive', () => {
  const { shot } = require('../combat')
  const { bot } = setup()
  const target = entity(17, 'skeleton')
  const ally = bot.players.Alex.entity
  ally.position = point(13, 3.2)
  assert.ok(shot(bot, target, 1000))
  ally.position = point(13, 2)
  assert.equal(shot(bot, target, 1200), null)
  ally.position = point(13, 2.6)
  assert.ok(shot(bot, target, 1400))
  ally.velocity = new Vec3(0, 0, -0.32)
  ally.position = point(13, 1.6)
  assert.equal(shot(bot, target, 2200), null)
  ally.velocity = new Vec3(0, 0, 0)
  assert.ok(shot(bot, target, 2400))
})

test('ordinary ammunition is checked in offhand, hotbar and bag order', () => {
  const { ordinaryArrow } = require('../combat')
  const { bot, items } = setup()
  bot.inventory.slots = []
  items.push({ name: 'tipped_arrow', count: 4, slot: 9 }, { name: 'arrow', count: 4, slot: 36 })
  assert.ok(ordinaryArrow(bot))
  bot.inventory.slots[45] = { name: 'spectral_arrow', count: 1, slot: 45 }
  assert.ok(!ordinaryArrow(bot))
  bot.inventory.slots[45] = null
  items.push({ name: 'spectral_arrow', count: 1, slot: 37 })
  items.find(i => i.slot === 36).count = 0
  assert.ok(!ordinaryArrow(bot))
})

test('ranged defence cancels a draw if a teammate enters the corridor and restores the tool', async () => {
  for (const stop of ['teammate', 'stop', 'wall', 'ammo', 'clear']) {
    const { bot, c, hist, items } = setup()
    const tool = bot.heldItem = { name: 'diamond_pickaxe', slot: 36 }
    items.push(tool, { name: 'bow', slot: 37 }, { name: 'arrow', count: 5 })
    const mob = entity(10, 'skeleton')
    bot.entities = { mob }
    bot.quickBarSlot = 0
    bot.players.Alex.entity.position = point(8, 4)
    bot.equip = async item => { bot.heldItem = item; bot.quickBarSlot = item.slot - 36 }
    bot.setQuickBarSlot = i => hist.push(['switch', i])
    bot.activateItem = () => hist.push(['draw'])
    bot.deactivateItem = () => hist.push(['release'])
    bot.waitForTicks = async () => {
      if (stop === 'teammate') bot.players.Alex.entity.position = point(4)
      if (stop === 'ammo') items.find(i => i.name === 'arrow' || i.name === 'tipped_arrow').name = 'tipped_arrow'
      if (stop === 'wall') bot.world.raycast = () => ({ position: point(7) })
      if (stop === 'stop') c.stop()
    }
    assert.equal(await c.shoot(mob, () => {}), stop === 'clear')
    assert.ok(hist.some(([op]) => op === 'draw'))
    assert.equal(hist.some(([op]) => op === 'release'), stop === 'clear')
    assert.equal(hist.some(([op]) => op === 'switch'), stop !== 'clear')
    if (stop === 'clear') {
      await c.restoreHand(() => {})
      assert.equal(bot.heldItem.name, 'diamond_pickaxe')
    }
  }
})

test('defence is restricted to hostile mobs and attack has cooldown',async()=>{
  const {bot,tick,hist}=setup()
  bot.entities={player:{...entity(1),type:'player'},animal:entity(1.2,'cow'),mob:entity(2)}
  tick(); await settle(); tick(); await settle()
  assert.deepEqual(hist.filter(h=>h[0]==='attack'),[['attack','zombie']])
})
test('solid blocks between the bot and a mob prevent attacks',async()=>{
  const {bot,tick,hist}=setup()
  bot.entities={mob:entity(2)}
  bot.world.raycast=()=>({intersect:new Vec3(1,65.2,0)})
  tick(); await settle()
  assert.ok(!hist.some(h=>h[0]==='attack'))
})
test('eating uses safe foods and respects emergency stop while equipping',async()=>{
  const {bot,tick,hist,c,items}=setup()
  bot.food=8; tick(); await settle()
  assert.equal(hist.some(h=>h[0]==='eat'),true)
  items.shift(); assert.equal(food(bot),undefined)
  hist.length=0; items.push({name:'apple',count:1}); c.lastEat=0
  tick(); c.stop(); await settle()
  assert.equal(hist.some(h=>h[0]==='eat'),false)
})
test('escort does not follow the same name with a different UUID and expires',()=>{
  const {bot,c,tick,hist}=setup()
  assert.throws(()=>c.setEscort('guard','Alex','f'.repeat(32)))
  c.setEscort('follow','Alex',uuid);tick()
  assert.ok(c.followEntity)
  bot.players.Alex.uuid='f'.repeat(32);tick()
  assert.equal(c.followEntity,null); assert.ok(c.escort.lost)
  c.escort.lost-=91000; tick()
  assert.equal(c.escort,null);assert.equal(hist.filter(h=>h[0]==='notice').length,2)
})
test('persona cues identify the escorted player and stop with escort',async()=>{
  const {bot,c,tick,hist}=setup()
  c.setEscort('guard','Alex',uuid)
  const alex=bot.players.Alex
  delete bot.players.Alex;tick();tick()
  bot.players.Alex=alex;tick()
  bot.entities={mob:entity(2)};tick(); await settle()
  bot.entities={mob:entity(4,'creeper')};tick();tick()
  const cues=hist.filter(row=>row[0]==='reaction').map(row=>row[1])
  assert.deepEqual(cues.map(v=>v.kind),['lost','found','defend','danger'])
  assert.ok(cues.every(v=>v.uuid===uuid && v.player==='Alex'))
  c.stop();tick()
  assert.equal(hist.filter(row=>row[0]==='reaction').length,4)
})
test('guard stops pursuing a mob which leaves the protected area',()=>{
  const {bot,c,tick,hist}=setup()
  bot.players.Alex.entity.position=point(3)
  c.setEscort('guard','Alex'); bot.entities={mob:entity(6)};tick()
  assert.ok(c.pursuing);bot.entities={};tick()
  assert.equal(c.pursuing,null);assert.deepEqual(hist.filter(h=>h[0]==='goal').at(-1),['goal',null])
})
test('a cancelled asynchronous action never resumes the previous job',async()=>{
  const {hist,c}=setup()
  c.start({id:'cancel',actions:[{op:'wave',player:'Alex'},{op:'follow',player:'Alex'}]})
  c.stop();await settle()
  assert.equal(c.job,null);assert.equal(c.escort,null)
  assert.equal(hist.filter(h=>h[0]==='result').length,1)
  assert.ok(hist.find(h=>h[0]==='result')[1].cancelled)
})
test('storage, dimensions, item use and command grammar are checked in the engine',async()=>{
  const {bot,c,hist}=setup()
  const job=c.job={controller:new AbortController(),until:Date.now()+1000}
  const skills=new Skills(c,job)
  await assert.rejects(skills.perform({op:'take',item:'bread',count:1}),/关闭/)
  bot.game.dimension='the_nether'; await assert.rejects(skills.perform({op:'sleep'}),/主世界/)
  await assert.rejects(skills.perform({op:'give',player:'Alex',uuid:'f'.repeat(32),item:'bread',count:1}),/身份/)
  for(const p of [[1,320,2],[1000,64,2],[1,60,null],[0,0,0,0]]) assert.throws(()=>checkPoint(bot,cfg,p))
  for(const t of ['op Alex','other:time set day','weather clear\nstop','gamemode creative @s','time\x00stop','']) assert.throws(()=>runCommand(bot,cfg,t,true))
  assert.throws(()=>runCommand(bot,cfg,'weather clear',false))
  runCommand(bot,cfg,'tp @s Alex',true);assert.deepEqual(hist.at(-1),['chat','/tp @s Alex'])
  safeChat(bot,' /op Alex'); assert.ok(!hist.at(-1)[1].startsWith('/'))
  assert.throws(()=>safeChat(bot,'hello','Alex','a'.repeat(32)))
  assert.ok(!readable(new Error('token=abcdef')).includes('abcdef'))
})
test('command lists match namespaces, enforce explicit grants and preserve plugin arguments', () => {
  const { bot, hist } = setup()
  const options = { ...cfg, commands: ['fill', 'setblock', 'skin:set'], allow_build: true }
  const line = 'minecraft:fill -4 64 1 0 64 3 oak_log replace'
  runCommand(bot, options, line, true)
  assert.deepEqual(hist.at(-1), ['chat', '/' + line])
  runCommand(bot, options, 'skin:set Blue', true)
  assert.throws(() => runCommand(bot, options, 'other:fill test', true))
  assert.throws(() => runCommand(bot, { ...options, allow_build: false }, line, true))
  assert.throws(() => runCommand(bot, { ...options, allow_commands: false }, line, true))
  assert.throws(() => runCommand(bot, { ...options, allow_commands: undefined }, line, true))
  assert.throws(() => runCommand(bot, options, line, false))
  const deny = { ...cfg, commands: ['stop', 'BAN', 'foo:custom'], command_mode: 'blacklist' }
  for (const text of ['STOP', '/minecraft:stop', 'Bukkit:ban Alex', 'foo:custom a']) {
    assert.throws(() => runCommand(bot, deny, text, true))
  }
  runCommand(bot, { ...deny, commands: [] }, '/custom:echo a  b', true)
  assert.deepEqual(hist.at(-1), ['chat', '/custom:echo a  b'])
  safeChat(bot, '你好', undefined, uuid, 'Alex')
  assert.throws(() => safeChat(bot, '晚来的回复', undefined, 'd'.repeat(32), 'Alex'))
})
test('gear fills empty armor slots from plain items without replacing existing gear', async () => {
  const { bot, c, items } = setup()
  const job = c.job = { controller: new AbortController(), until: Date.now() + 1500 }
  bot.getEquipmentDestSlot = name => ({ head: 5, torso: 6, legs: 7, feet: 8, 'off-hand': 45 })[name]
  bot.inventory.slots = { 6: { name: 'elytra' } }
  items.push({ name: 'iron_boots' }, { name: 'diamond_boots' }, { name: 'shield' },
    { name: 'netherite_chestplate' }, { name: 'iron_helmet', nbt: {} }, { name: 'diamond_leggings', componentMap: new Map([['enchantments', {}]]) })
  bot.equip = async (item, dest) => { bot.inventory.slots[bot.getEquipmentDestSlot(dest)] = item }
  await new Skills(c, job).perform({ op: 'gear' })
  assert.deepEqual(Object.values(bot.inventory.slots).map(item => item.name), ['elytra', 'diamond_boots', 'shield'])
})
test('a different controller cannot inherit an old escort', async () => {
  const { c } = setup()
  c.setEscort('follow', 'Alex')
  c.start({ id: 'next', handover: true, actions: [{ op: 'wave', player: 'Alex' }] })
  assert.equal(c.escort, null)
  c.stop(); await settle()
})
test('all template permutations preserve their exact placements and quotas',()=>{
  for(const name of Object.keys(templates)) {
    const d=blueprint({name},160),order=buildOrder(d.cells,d.height,name)
    const keys=xs=>xs.map(c=>[c.x,c.y,c.z,c.item].join()).sort()
    assert.deepEqual(keys(order),keys(d.cells))
    assert.equal(new Set(keys(order)).size,order.length)
    assert.equal(Object.values(d.totals).reduce((a,b)=>a+b),order.length)
    assert.throws(()=>blueprint({name},order.length-1))
  }
  for(const item of ['tnt','barrier','command_block','lava','constructor','end_crystal','water_bucket']) assert.throws(()=>blueprint({op:'design',design:{palette:{A:item},layers:[['A']]}},1))
})
test('survey checks loaded cells, skips existing blocks and computes shortages',()=>{
  const {bot}=setup()
  const step={op:'design',pos:[0,64,0],design:{palette:{A:'oak_log'},layers:[['AAA']]}}
  bot.blockAt=p=>({name:p.x===0?'oak_log':'air'})
  const plan=survey(bot,cfg,step)
  assert.deepEqual(plan.missing,{oak_log:2});assert.equal(plan.todo.length,2)
  bot.blockAt=()=>({name:'chest'});assert.throws(()=>survey(bot,cfg,step),/占用/)
  bot.blockAt=()=>null;assert.throws(()=>survey(bot,cfg,step),/加载/)
})
test('connector only permits encrypted or loopback transport and its pinned destination',()=>{
  const base={...cfg,allow_commands:false,url:'wss://example.org/minepartner',token:'a'.repeat(43)}
  validate(base); validate({...base,url:'ws://127.0.0.1:1234/minepartner'})
  for(const url of ['http://localhost/','ws://example.com/','wss://user@example.com/','wss://example.com/?token=x']) assert.throws(()=>validate({...base,url}))
  assert.throws(()=>checkTarget({...cfg,host:'other.example'},base))
  const panel={...cfg,allow_storage:true};checkTarget(panel,base)
  assert.deepEqual(panel.commands,[]);assert.equal(panel.allow_storage,false)
})
test('paper messages require a matching identity, typed chat beats formatted text',()=>{
  const {bot,hist}=setup()
  attachChat(bot,{paper_channel:true,legacy_chat:true},(k,d)=>hist.push(d))
  const send=id=>bot._client.emit('custom_payload',{channel:CHANNEL,data:Buffer.from(['dm',id,'Alex','hey'].join('\n'))})
  send('c'.repeat(32));assert.equal(hist.length,0)
  send(uuid); send(uuid);assert.equal(hist.length,1);assert.equal(hist[0].private,true)
  bot.emit('messagestr','<Alex> hello','system');assert.equal(hist.at(-1).uuid,'')
  bot.registry.chatFormattingById={0:{name:'minecraft:chat'}}
  const n=hist.length
  bot._client.emit('playerChat',{sender:uuid,type:0,plainMessage:'conflicting target',targetName:'Scout'})
  assert.equal(hist.length,n)
  bot._client.emit('playerChat',{sender:uuid,type:0,plainMessage:'come here'})
  assert.equal(hist.at(-1).uuid,uuid)
})


test('combat checks team obstruction before and after equipment changes, lowers the shield on stop', async () => {
  const { bot, c, hist, items } = setup()
  const enemy = entity(2.6), alex = bot.players.Alex.entity
  bot.entities = { enemy }
  bot.inventory.slots = { 45: { name: 'shield' } }
  bot.activateItem = off => hist.push(['shield', off])
  bot.deactivateItem = () => hist.push(['lower'])
  items.push({ name: 'iron_axe' }, { name: 'diamond_sword' })
  alex.position = point(1.5)
  assert.equal(c.canStrike(enemy), false)
  alex.position = point(4)
  bot.equip = async item => { bot.heldItem = item; alex.position = point(1) }
  assert.equal(await c.strike(enemy, () => {}), false)
  assert.equal(bot.heldItem.name, 'diamond_sword')
  assert.ok(!hist.some(([op]) => op === 'attack'))
  alex.position = point(4)
  assert.equal(await c.strike(enemy, () => {}), true)
  assert.equal(await c.strike(enemy, () => {}), false)
  assert.ok(c.blocking)
  assert.deepEqual(hist.slice(-3), [
    ['attack', 'zombie'], ['notice', { text: '近战 zombie · diamond_sword', id: undefined }], ['shield', true]
  ])
  assert.equal(hist.filter(([event]) => event === 'notice').length, 1)
  c.stop()
  assert.equal(c.blocking, false)
  assert.equal(hist.at(-2)[0], 'lower')
})

test('a real death event is distinct from a vanished entity and bounded clearing avoids players', async () => {
  const { bot, c, hist } = setup()
  const enemies = [entity(2), entity(2.4, 'skeleton')]
  bot.entities = { ...enemies, animal: entity(1, 'pig'), player: { ...entity(1), type: 'player' } }
  bot.attack = target => {
    hist.push(['attack', target.name])
    if (target === enemies[0]) bot.emit('entityDead', target)
    else target.isValid = false
  }
  c.start({ id: 'sweep', actions: [{ op: 'clear', count: 4 }] })
  await new Promise(resolve => setTimeout(resolve, 1200))
  assert.deepEqual(hist.filter(([op]) => op === 'attack'), [['attack', 'zombie'], ['attack', 'skeleton']])
  const result = hist.find(([op]) => op === 'result')[1]
  assert.ok(result.ok)
  assert.match(result.detail, /确认死亡 1.*离开视野/)
})

test('guard reacts to a verified nearby hurt companion, gives up blocked pursuit and resumes follow', () => {
  const { bot, c, hist, tick } = setup()
  const player = bot.players.Alex.entity
  player.position = point(6)
  c.setEscort('guard', 'Alex', uuid)
  const near = entity(5), recent = entity(8, 'skeleton')
  bot.entities = { near, recent }
  bot.emit('entityHurt', entity(6, 'player'), near)
  assert.equal(c.attacker, null)
  bot.emit('entityHurt', player, recent)
  assert.equal(c.attacker.entity, recent)
  tick()
  assert.equal(c.pursuing, recent)
  assert.ok(hist.some(([op, v]) => op === 'reaction' && v.kind === 'hurt'))
  c.pursuit.since -= 8100
  tick()
  assert.equal(c.pursuing, null)
  assert.equal(c.followEntity, player)
  bot.entities = { unrelated: entity(-7) }
  recent.isValid = false
  tick()
  assert.equal(c.pursuing, null)
  assert.equal(c.followEntity, player)
})

test('low health interrupts combat, food recovery precedes retreat reunion and disengage prevents retaliation', async () => {
  const { bot, c, hist, tick } = setup()
  bot.players.Alex.entity.position = point(6)
  c.setEscort('guard', 'Alex', uuid)
  bot.entities = { near: entity(2) }
  bot.health = 5
  tick()
  assert.equal(c.reflex, '避险')
  assert.ok(!hist.some(([op]) => op === 'attack'))
  bot.entities = {}
  c.escapeUntil = Date.now() - 1
  bot.food = 16
  tick(); await settle()
  assert.ok(hist.some(([op]) => op === 'eat'))
  bot.health = bot.food = 20
  c.escapedAt = Date.now() - 21000
  tick()
  assert.ok(hist.some(([op, cue]) => op === 'reaction' && cue.kind === 'rescue'))
  assert.equal(c.followEntity, bot.players.Alex.entity)
  c.start({ id: 'halt', actions: [{ op: 'disengage' }] })
  await settle()
  assert.equal(c.escort.mode, 'follow')
  bot.entities = { near: entity(2) }
  tick(); await settle()
  assert.ok(!hist.some(([op]) => op === 'attack'))
  bot.entities = { near: entity(2, 'creeper') }
  c.lastExit = 0; tick()
  assert.equal(c.reflex, '避险')
})

test('a verified rendezvous enables a short conversation without starting pursuit', async () => {
  const { bot, c, hist, tick } = setup()
  bot.players.Alex.entity.position = point(1)
  c.meet('Alex', null)
  c.meet('Alex', 'f'.repeat(32))
  assert.equal(c.escort, null)
  c.start({ id: 'visit', actions: [{ op: 'come', player: 'Alex', uuid }] })
  await settle()
  assert.equal(c.escort.mode, 'nearby')
  bot.time = { isDay: true }; tick()
  bot.players.Alex.entity.position = point(8)
  bot.time.isDay = false; c.lastScene -= 5000; tick()
  assert.ok(hist.some(([op, detail]) => op === 'reaction' && detail.kind === 'dusk'))
  assert.ok(!hist.some(([op, goal]) => op === 'goal' && goal))
  c.escort.until = Date.now() - 1; tick()
  assert.equal(c.escort, null)
  bot.players.Alex.entity.position = point(2)
  c.meet('Alex', uuid)
  bot.players.Alex.uuid = 'e'.repeat(32); tick()
  assert.equal(c.escort, null)
  assert.ok(!hist.some(([op, detail]) => op === 'reaction' && detail.kind === 'lost'))
})

test('scene cues use transitions and proximity, not a periodic speaker', () => {
  const { bot, c, hist, tick, items } = setup()
  c.setEscort('follow', 'Alex', uuid)
  bot.time = { isDay: true }; bot.isRaining = false
  tick()
  bot.time.isDay = false; c.lastScene -= 5000; tick()
  bot.isRaining = true; c.lastScene -= 5000; tick()
  items.push({ name: 'diamond', count: 1 }); c.lastScene -= 5000; tick()
  c.lastScene -= 5000; tick()
  items.shift(); bot.food = 4; tick()
  c.battle = { at: Date.now() - 5000, mob: 'zombie' }; tick()
  bot.time.isDay = true; c.lastScene -= 5000; tick()
  c.scene.distance = 115; c.scene.at -= 110000; c.lastScene -= 5000; tick()
  bot.players.Alex.entity.position = point(20)
  bot.time.isDay = false; c.lastScene -= 5000; tick()
  assert.deepEqual(hist.filter(([op]) => op === 'reaction').map(([, data]) => data.kind),
    ['dusk', 'rain', 'diamond', 'hungry', 'calm', 'dawn', 'journey'])
})

test('invalid entities prevent escort and walls still block look/wave', async () => {
  const { bot, c, hist } = setup()
  const blocked = () => ({ position: point(3) })
  for (const op of ['look', 'wave']) {
    bot.world.raycast = blocked
    c.start({ id: op, actions: [{ op, player: 'Alex', uuid }] })
    await settle()
    const result = hist.filter(([k]) => k === 'result').at(-1)[1]
    assert.equal(result.id, op)
    assert.equal(result.ok, false)
    assert.match(result.detail, /找不到/)
  }
  bot.world.raycast = blocked
  c.setEscort('follow', 'Alex', uuid)
  assert.equal(c.escort.mode, 'follow')
  c.cancel('reset')
  bot.world.raycast = () => null
  bot.players.Alex.entity.isValid = false
  assert.throws(() => c.setEscort('follow', 'Alex', uuid), /找不到/)
  assert.equal(hist.some(([k, v]) => k === 'wave' || (k === 'goal' && v)), false)
})

test('following persists around corners and suspends on identity changes or out-of-range', () => {
  const { bot, c, tick, hist } = setup()
  c.setEscort('follow', 'Alex', uuid); tick()
  bot.world.raycast = () => ({ position: point(3) })
  bot.players.Alex.entity.position = point(16)
  tick()
  assert.ok(c.followEntity && !c.escort.lost)
  bot.players.Alex.entity.isValid = false
  c.escort.seenAt -= 7000
  tick()
  assert.ok(c.escort.lost && !c.followEntity)
  bot.players.Alex.entity.isValid = true
  bot.world.raycast = () => null
  tick()
  const at = hist.findIndex(([op, data]) => op === 'reaction' && data.kind === 'found')
  assert.equal(hist[at - 1][1].escort.lost, false)
  bot.players.Alex.uuid = 'c'.repeat(32); tick()
  assert.ok(c.escort.lost && !c.escort.searching && !c.followEntity)
})

test('landmark memories distinguish visible, hidden, changed, unloaded, expired and other dimensions', () => {
  const { bot } = setup()
  const { inspect, recall } = require('../perception')
  const p = point(6)
  let name = 'crafting_table'
  bot.blockAt = pos => ({ name, position: pos })
  inspect(bot, p, 1000)
  assert.ok(recall(bot, name, 2000)[0].visible)
  bot.world.raycast = () => ({ position: point(3) })
  name = 'diamond_ore'
  assert.equal(inspect(bot, p, 2500), null)
  assert.equal(recall(bot, 'crafting_table', 3500)[0].age, 1)
  assert.deepEqual(recall(bot, name, 3500), [])
  bot.world.raycast = () => null
  bot.world.getColumn = () => null
  assert.equal(inspect(bot, p, 3600), null)
  bot.world.getColumn = () => ({})
  assert.deepEqual(recall(bot, 'crafting_table', 4000), [])
  assert.ok(recall(bot, name, 4000)[0].visible)
  assert.deepEqual(recall(bot, name, 4000 + 1200001), [])
  inspect(bot, p, 5000)
  bot.game.dimension = 'the_nether'
  assert.deepEqual(recall(bot, name, 6000), [])
})


test('a loaded online identity gets a last-position search when its entity unloads', () => {
  for (const change of ['return', 'rename', 'dimension', 'offline', 'expired', 'stop']) {
    const { c, bot, hist, tick } = setup()
    c.setEscort('follow', 'Alex', uuid); tick()
    const p = bot.players.Alex
    const old = p.entity
    p.entity = null
    tick()
    assert.ok(c.escort.searching)
    assert.equal(c.followEntity, null)
    assert.equal(hist.filter(h => h[0] === 'goal').at(-1)[1].x, 8)
    if (change === 'return') p.entity = old
    if (change === 'rename') p.uuid = 'f'.repeat(32)
    if (change === 'dimension') bot.game.dimension = 'the_end'
    if (change === 'offline') delete bot.players.Alex
    if (change === 'expired') c.escort.searchUntil = Date.now() - 1
    if (change === 'stop') c.stop()
    tick()
    if (change === 'return') assert.equal(c.followEntity, old)
    else if (change === 'stop') assert.equal(c.escort, null)
    else assert.ok(c.escort.lost && !c.escort.searching && !c.followEntity)
  }
})

test('follow wait can be unlimited while still rejecting a replacement UUID', () => {
  const { c, bot, tick } = setup()
  c.cfg.follow_memory = 0
  c.setEscort('guard', 'Alex', uuid); tick()
  bot.players.Alex.uuid = 'c'.repeat(32); tick()
  c.escort.lost -= 200000; tick()
  assert.ok(c.escort.lost && !c.followEntity)
  c.cfg.follow_memory = 3; tick()
  assert.equal(c.escort, null)
})

test('hunting only targets the chosen species, verifies the death and accounts for actual loot', async () => {
  const { bot, c, hist, items } = setup()
  const cow = entity(2, 'cow')
  bot.entities = { cow, pig: entity(1, 'pig'), player: { ...entity(1, 'cow'), type: 'player' } }
  assert.equal(c.threat(10), null)
  assert.equal(c.canStrike(cow), false)
  bot.attack = mob => {
    assert.equal(mob, cow)
    hist.push(['attack', mob.name]); bot.emit('entityDead', mob)
    bot.entities.drop = { ...entity(2, 'item'), getDroppedItem: () => ({ name: 'beef' }) }
  }
  bot.pathfinder.goto = async goal => {
    bot.entity.position = point(goal.x); items.push({ name: 'beef', count: 2 })
  }
  c.start({ id: 'food', actions: [{ op: 'hunt', mob: 'cow', count: 1 }] })
  await new Promise(resolve => setTimeout(resolve, 1000))
  const result = hist.find(([op]) => op === 'result')[1]
  assert.ok(result.ok, result.detail)
  assert.match(result.detail, /确认死亡 1.*增加 2/)
  assert.deepEqual(hist.filter(h => h[0] === 'attack'), [['attack', 'cow']])
})

test('hunting refuses invalid targets and cannot attack through an obstacle', async () => {
  const { bot, c, hist } = setup()
  const job = c.job = { controller: new AbortController(), until: Date.now() + 4000 }
  const skills = new Skills(c, job)
  bot.entities = { cow: entity(2, 'cow'), impostor: { ...entity(1, 'cow'), type: 'player' } }
  for (const mob of [undefined, 'player', 'wolf', 'zombie', 'creeper']) {
    await assert.rejects(skills.perform({ op: 'hunt', mob }), /指定普通猎物/)
  }
  await assert.rejects(skills.perform({ op: 'attack', mob: 'cow' }), /普通敌怪/)
  bot.world.raycast = () => ({ position: point(1) })
  await assert.rejects(skills.perform({ op: 'hunt', mob: 'cow' }), /没看到/)
  assert.ok(!hist.some(([op]) => op === 'attack'))
})

test('autonomous gathering yields to the escort and never overrides a stop or a player job', async () => {
  const { bot, c, tick } = setup()
  c.setEscort('guard', 'Alex', uuid)
  const args = { id: 'self', autonomous: true, escort: 'Alex', escort_uuid: uuid, actions: [{ op: 'wait', seconds: 1 }] }
  assert.throws(() => c.start({ ...args, admin: true }))
  assert.throws(() => c.start({ ...args, actions: [{ op: 'command', text: 'time set day' }] }))
  c.start(args)
  assert.equal(c.escort.mode, 'guard')
  assert.throws(() => c.start(args))
  bot.players.Alex.entity.position = point(24); tick()
  assert.equal(c.job, null)
  assert.equal(c.followEntity, bot.players.Alex.entity)
  c.start({ id: 'player', actions: Array.from({ length: 12 }, () => ({ op: 'wait', seconds: 1 })) })
  assert.throws(() => c.start(args))
  assert.equal(c.job.id, 'player')
  c.stop()
  assert.throws(() => c.start({ ...args, escort: null }))
  assert.ok(c.suspended)
  await settle()
})

test('the selected hoglin does not pre-empt its own hunt, other dangers still interrupt', async () => {
  const { bot, c, tick, hist } = setup()
  const hoglin = entity(2, 'hoglin')
  bot.entities = { hoglin }
  c.start({ id: 'prey', actions: [{ op: 'hunt', mob: 'hoglin', count: 1 }] })
  tick()
  await settle()
  assert.equal(c.job?.id, 'prey')
  assert.ok(hist.some(h => h[0] === 'attack' && h[1] === 'hoglin'))
  bot.entities.creeper = entity(2, 'creeper')
  tick()
  assert.equal(c.job, null)
  assert.equal(c.reflex, '避险')
})

test('waiting beyond ten seconds can be interrupted and player counts include the full roster', async () => {
  const { bot, c, hist } = setup()
  for (let i = 0; i < 50; i++) bot.players['player' + i] = { username: 'player' + i }
  assert.equal(c.snapshot().player_count, 51)
  c.start({ id: 'long', actions: [{ op: 'wait', seconds: 720 }] })
  await settle()
  assert.equal(c.job?.id, 'long')
  c.stop()
  await settle()
  assert.equal(hist.filter(([k]) => k === 'result').length, 1)
})

test('custom designs use the configured block budget, including tall and wide drawings', () => {
  const design = { palette: { Z: 'oak_planks' }, layers: Array(7).fill(Array(13).fill('Z'.repeat(13))) }
  const step = { op: 'design', design }
  const plan = blueprint(step, 1183)
  assert.equal(plan.cells.length, 1183)
  assert.equal(plan.totals.oak_planks, 1183)
  const order = buildOrder(plan.cells, plan.height)
  assert.equal(order.length, 1183)
  assert.equal(new Set(order.map(({ x, y, z }) => [x, y, z].join(','))).size, 1183)
  assert.throws(() => blueprint(step, 1182), /配额/)
})
