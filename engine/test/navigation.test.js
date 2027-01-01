'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const { Vec3 } = require('vec3')
const { goals, pathfinder } = require('mineflayer-pathfinder')
const Move = require('mineflayer-pathfinder/lib/move')
const { SafeMovements, watchRoute, safeSprint } = require('../navigation')
const { DANGER, SENSITIVE } = require('../safety')
const { Skills } = require('../skills')
const { enter, entry, separation, verifyBed, bedSpawn, findBed, exit, findExit, outside, feet } = require('../shelter')
const { beginProduct, endProduct } = require('../products')
const { terrainAt } = require('../terrain')
const { doorway, frontDoor, chooseDoor } = require('../doors')
const { viewpoints } = require('../exploration')
const { builtByBot, canClear, canScaffold, recordPlacement, rememberConstruction, resource, watchConstruction } = require('../terrain')

function room (version = '1.20.1') {
  const registry = require('prismarine-registry')(version)
  const Block = require('prismarine-block')(registry)
  const world = new Map()
  const put = (x, y, z, name, props) => {
    const kind = registry.blocksByName[name]
    const state = props ? Block.fromProperties(kind.id, props, 0).stateId : kind.defaultState
    world.set([x, y, z].join(','), state)
  }
  const bot = Object.assign(new EventEmitter(), {
    registry, controlState: {}, clearControlStates () { this.controlState = {} },
    game: { minY: 58 }, entities: {}, inventory: { items: () => [] },
    entity: { position: new Vec3(0.5, 64, 0.5), onGround: true, effects: {}, velocity: new Vec3(0, 0, 0) },
    blockAt (position) {
      const p = position.floored()
      if (Math.max(Math.abs(p.x), Math.abs(p.z)) > 6 || p.y < 58) return null
      const id = world.get([p.x, p.y, p.z].join(',')) ?? (p.y === 63 ? registry.blocksByName.stone.defaultState : 0)
      const block = Block.fromStateId(id, 0)
      block.position = p
      return block
    }
  })
  pathfinder(bot)
  const moves = new SafeMovements(bot)
  bot.pathfinder.setMovements(moves)
  const start = new Move(0, 64, 0, 0, 0)
  const plan = (x, z) => bot.pathfinder.getPathFromTo(moves, bot.entity.position,
    new goals.GoalBlock(x, 64, z), { optimizePath: false, tickTimeout: 1000, timeout: 3000 }).next().value.result
  const door = (name, facing, open, x = 1, z = 0) => {
    for (const half of ['upper', 'lower']) put(x, half === 'upper' ? 65 : 64, z, name,
      { facing, half, hinge: 'left', open, powered: false })
  }
  return { moves, bot, put, start, plan, door }
}

function indoor () {
  const r = room()
  const { put, door, moves, bot } = r
  bot.world = { raycast: () => null }
  bot.waitForTicks = async () => {}
  moves.canDig = moves.allow1by1towers = false
  moves.scafoldingBlocks = []
  for (let x = -3; x <= 3; x++) for (let z = -3; z <= 3; z++) {
    if (x || z) put(x, 67, z, 'bricks') // one skylight
    if (Math.abs(x) === 3 || Math.abs(z) === 3) {
      for (let y = 64; y <= 66; y++) put(x, y, z, 'stone_bricks')
    }
  }
  put(0, 67, 0, 'bricks')
  door('oak_door', 'east', false, 3, 1)
  door('iron_door', 'west', false, -3, 0)
  const job = {}
  const skills = { bot, job, owner: { buildMoves: moves, job }, cfg: { max_range: 16 }, check () {}, wait: p => p }
  return { ...r, skills }
}

test('inside follow crosses a threshold even for a close player and no direct view of the door', async () => {
  const { bot, moves, put, plan, skills } = indoor()
  const target = { position: new Vec3(4.5, 64, 0.5), isValid: true }
  assert.equal(separation(bot, target), 'room')
  put(0, 67, 0, 'air')
  assert.equal(outside(terrainAt(bot), bot.entity.position.floored()), false)
  for (let y = 64; y <= 66; y++) put(1, y, 0, 'stone_bricks')
  const q = await findExit(skills, new Set())
  assert.deepEqual(q, new Vec3(4, 64, 1))
  const path = plan(q.x, q.z)
  assert.equal(path.status, 'success')
  assert.ok(path.path.some(n => n.passage?.equals(new Vec3(3, 64, 1))))
  assert.ok(path.path.every(n => !n.toPlace.length && !n.toBreak.length))
  moves.blockedDoors.set('3,64,1', Date.now() + 9000)
  await assert.rejects(findExit(skills, new Set()), /安全出口/)
})

test('three-block skylight and high ceiling are not outdoor landings', async () => {
  const { put, bot, skills } = indoor()
  for (let x = -1; x <= 1; x++) for (let z = -1; z <= 1; z++) put(x, 67, z, 'air')
  const at = terrainAt(bot)
  for (let x = -1; x <= 1; x++) for (let z = -1; z <= 1; z++) {
    assert.equal(outside(at, new Vec3(x, 64, z)), false)
  }
  assert.deepEqual(await findExit(skills, new Set()), new Vec3(4, 64, 1))
  put(0, 76, 0, 'oak_planks')
  assert.equal(outside(terrainAt(bot), new Vec3(0, 64, 0)), false)
})

test('exit retries another door, walks past the eaves and verifies arrival', async () => {
  const { bot, put, door, moves, skills } = indoor()
  door('birch_door', 'east', false, -3, 2)
  for (let z = -3; z <= 3; z++) put(-4, 67, z, 'bricks')
  let calls = 0
  skills.walk = async goal => {
    if (!calls++) {
      moves.blockedDoors.set('3,64,1', Date.now() + 9000)
      throw new Error('door protected')
    }
    assert.ok(goal.x < -4)
    bot.entity.position = new Vec3(goal.x + 0.5, goal.y, goal.z + 0.5)
  }
  assert.equal(await exit(skills, {}), '已到室外')
  assert.equal(calls, 2)
  assert.deepEqual(skills.job.proof.outside, [-5, 64, 2])
  assert.equal(await exit(skills, {}), '已到室外')
  assert.equal(calls, 2)
  const other = indoor().skills
  other.walk = async () => {}
  await assert.rejects(exit(other, {}), /未确认|安全出口/)
  assert.equal(other.job.proof, undefined)
})

test('specific exit only accepts the chosen complete door, including the upper half', async () => {
  const { bot, skills } = indoor()
  const calls = []
  skills.walk = async goal => {
    calls.push([goal.x, goal.y, goal.z])
    bot.entity.position = new Vec3(goal.x + 0.5, goal.y, goal.z + 0.5)
  }
  await assert.rejects(exit(skills, { pos: [-3, 65, 0] }), /徒手/)
  await assert.rejects(exit(skills, { pos: [3, 65, 1], item: 'birch_door' }), /变化/)
  await exit(skills, { pos: [3, 65, 1], item: 'oak_door' })
  assert.deepEqual(calls, [[3, 64, 1], [4, 64, 1]])
  assert.deepEqual(skills.job.proof, { op: 'exit', outside: [4, 64, 1] })
  assert.equal(bot.pathfinder.movements, skills.owner.buildMoves)
})

test('enter searches for an accessible landing around corners, with a refused closer door', async () => {
  const { bot, skills, moves, door, put } = indoor()
  bot.entity.position = new Vec3(4.5, 64, 0.5)
  moves.blockedDoors.set('3,64,1', Date.now() + 8000)
  door('birch_door', 'south', false, 1, 3)
  let calls = 0
  skills.walk = async goal => {
    calls++
    const { result } = bot.pathfinder.getPathFromTo(moves, bot.entity.position, goal,
      { optimizePath: false, tickTimeout: 1000, timeout: 3000 }).next().value
    assert.equal(result.status, 'success')
    assert.ok(result.path.some(n => n.passage?.equals(new Vec3(1, 64, 3))))
    assert.ok(result.path.every(n => !n.toBreak.length && !n.toPlace.length))
    bot.entity.position = new Vec3(goal.x + 0.5, goal.y, goal.z + 0.5)
  }
  put(1, 63, 2, 'dirt_path')
  await enter(skills, {})
  assert.deepEqual(skills.job.proof, { op: 'enter', inside: [1, 64, 2] })
  assert.equal(calls, 1)
  bot.entity.position.y -= 1 / 16
  assert.deepEqual(feet(bot), new Vec3(1, 64, 2))
  await enter(skills, {})
  assert.equal(calls, 1)
})

test('an unseen bed prompts a search for an accessible indoor landing without claiming a spawn change', async () => {
  const { bot, skills, moves, door } = indoor()
  bot.game = { dimension: 'overworld' }
  bot.entity.position = new Vec3(4.5, 64, 0.5)
  bot.findBlocks = () => []
  moves.blockedDoors.set('3,64,1', Date.now() + 8000)
  door('birch_door', 'south', false, 1, 3)
  skills.walk = async goal => { bot.entity.position = new Vec3(goal.x + 0.5, goal.y, goal.z + 0.5) }
  skills.findVisible = async () => {
    assert.deepEqual(feet(bot), new Vec3(1, 64, 2))
    return 'visible from inside'
  }
  assert.equal(await findBed(skills, {}), 'visible from inside')
  assert.equal(skills.job.proof, null)
})

test('pointed entry requires the actual threshold and verifies the chosen material', async () => {
  const { bot, skills } = indoor()
  bot.entity.position = new Vec3(4.5, 64, 1.5)
  skills.walk = async () => {}
  await assert.rejects(enter(skills, { pos: [3, 65, 1] }), /变化/)
  assert.equal(skills.job.proof, undefined)
  const calls = []
  skills.walk = async ({ x, y, z }) => {
    calls.push([x, y, z])
    bot.entity.position = new Vec3(x + 0.5, y, z + 0.5)
  }
  await enter(skills, { pos: [3, 64, 1], item: 'oak_door' })
  assert.deepEqual(calls, [[3, 64, 1], [2, 64, 1]])
  assert.deepEqual(skills.job.proof.inside, [2, 64, 1])
})

test('organize respects tags, reservations, selected stack and equipment, then verifies the actual transfer', async () => {
  const { bot } = room()
  const slots = Array(46).fill(null)
  const stack = (slot, count, extras = {}) => {
    slots[slot] = { slot, type: 1, metadata: 0, name: 'oak_planks', stackSize: 64, count, ...extras }
  }
  bot.quickBarSlot = 1
  bot.inventory = {
    slots, inventoryStart: 9, inventoryEnd: 45, hotbarStart: 36,
    items: () => slots.filter(Boolean),
    emptySlotCount: () => slots.slice(9, 45).filter(i => !i).length
  }
  stack(37, 40)
  stack(36, 10)
  stack(9, 12)
  stack(10, 1, { nbt: { value: 'tag' } })
  stack(11, 1, { components: [{ type: 'custom_name' }] })
  stack(45, 2)
  const product = { product: 'delivery', item: 'oak_planks' }
  beginProduct(bot, product)
  stack(12, 1)
  endProduct(bot, product)
  bot.transfer = async ({ sourceStart: from, destStart: to, count }) => {
    assert.equal(to, 37)
    slots[to].count += count
    slots[from].count -= count
    if (slots[from].count === 0) slots[from] = null
  }
  const job = { until: Date.now() + 3000, controller: new AbortController() }
  const skills = new Skills({ bot, job, cfg: {}, ready: true }, job)
  await skills.perform({ op: 'organize' })
  assert.deepEqual(job.proof, { op: 'organize', gained: 2, free: 32 })
  assert.deepEqual([37, 10, 11, 12, 45].map(i => slots[i].count), [62, 1, 1, 1, 2])
  stack(9, 2)
  bot.transfer = async () => {}
  await assert.rejects(skills.perform({ op: 'organize' }), /未确认/)
})

test('pathfinder sprint input slows for doors, hunger, work, cliffs and turns', () => {
  const { bot, put } = room()
  bot.food = 7
  const straight = [new Vec3(1.5, 64, 0.5), new Vec3(2.5, 64, 0.5)]
  assert.equal(safeSprint(bot, straight), true)
  bot.food = 6
  assert.equal(safeSprint(bot, straight), false)
  bot.food = 20
  assert.equal(safeSprint(bot, [straight[0], new Vec3(1.5, 64, 1.5)]), false)
  for (const detail of [{ passage: true }, { toBreak: [1] }, { toPlace: [1] }]) {
    assert.equal(safeSprint(bot, [straight[0], { ...straight[1], ...detail }]), false)
  }
  put(2, 63, 1, 'air')
  assert.equal(safeSprint(bot, straight), false)
})

test('an entrance points into the sheltered side even if the door faces out', () => {
  for (const facing of ['east', 'west']) {
    const { bot, put, door } = room()
    bot.world = { raycast: () => null }
    const target = { isValid: true, position: new Vec3(3.5, 64, 0.5) }
    const upper = new Vec3(1, 65, 0)
    door('oak_door', facing, true)
    // A canopy of leaves does not distinguish a house from a freestanding door.
    put(2, 67, 0, 'oak_leaves')
    assert.equal(entry(bot, bot.blockAt(upper), false), undefined)
    for (let x = 2; x < 6; x++) put(x, 67, 0, 'oak_planks')
    assert.deepEqual(entry(bot, bot.blockAt(upper), false).inside, new Vec3(2, 64, 0))
    assert.equal(separation(bot, target), 'room')
    bot.entity.position = new Vec3(2.5, 64, 0.5)
    assert.equal(separation(bot, target), '')
    assert.equal(entry(bot, bot.blockAt(upper), false).already, true)
    door('iron_door', facing, false)
    assert.equal(entry(bot, bot.blockAt(upper), true), undefined)
    door('iron_door', facing, true)
    assert.ok(entry(bot, bot.blockAt(upper), true))
  }
})

test('an opaque wild obstruction and a room use different follow policies', () => {
  const { bot, put } = room()
  bot.world = { raycast: () => ({ position: new Vec3(1, 65, 0) }) }
  const target = { isValid: true, position: new Vec3(3.5, 64, 0.5) }
  assert.equal(separation(bot, target), 'obstacle')
  put(3, 66, 0, 'bricks')
  assert.equal(separation(bot, target), 'room')
})

test('bed interaction refuses explosive or unknown dimensions before moving or clicking', async () => {
  const { bot } = room()
  let uses = 0
  bot.activateBlock = async () => { uses++ }
  for (const dimension of ['the_nether', 'the_end', 'minecraft:the_nether', 'unknown', undefined]) {
    bot.game.dimension = dimension
    await assert.rejects(bedSpawn({ bot }, {}), /主世界/)
    assert.throws(() => verifyBed(bot, null), /主世界/)
  }
  assert.equal(uses, 0)
})

test('bed check accepts the matching head or foot, rejects a change to either half', () => {
  const { bot, put } = room()
  bot.game.dimension = 'overworld'
  bot._client = new EventEmitter()
  bot.supportFeature = key => key === 'blockStateId'
  require('mineflayer/lib/plugins/bed')(bot)
  const foot = new Vec3(1, 64, 0), head = new Vec3(2, 64, 0)
  put(1, 64, 0, 'red_bed', { part: 'foot', occupied: false, facing: 'east' })
  assert.throws(() => verifyBed(bot, bot.blockAt(foot)), /完整/)
  put(2, 64, 0, 'red_bed', { part: 'head', occupied: false, facing: 'east' })
  for (const pos of [foot, head]) assert.deepEqual(verifyBed(bot, bot.blockAt(pos)).position, head)
  assert.throws(() => verifyBed(bot, bot.blockAt(head), 'blue_bed'), /变化/)
  put(2, 64, 0, 'red_bed', { part: 'head', occupied: true, facing: 'east' })
  assert.throws(() => verifyBed(bot, bot.blockAt(foot)), /占用/)
  put(2, 64, 0, 'red_bed', { part: 'head', occupied: false, facing: 'north' })
  assert.throws(() => verifyBed(bot, bot.blockAt(foot)), /完整/)
})

test('evidence survives reconnect but never grants privileges or crosses servers, accounts or dimensions', t => {
  const fs = require('node:fs')
  const path = require('node:path')
  const home = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'mp-terrain-'))
  t.after(() => fs.rmSync(home, { recursive: true, force: true }))
  const cfg = { host: 'example.org', port: 25565, username: 'Scout', auth: 'offline' }
  const p = new Vec3(3, 64, 0)
  const warnings = []
  function session (changes = {}, dim = 'overworld') {
    const { bot, put } = room()
    bot.game.dimension = dim
    put(p.x, p.y, p.z, 'redstone_ore')
    const flush = rememberConstruction(bot, { ...cfg, ...changes }, home, m => warnings.push(m))
    watchConstruction(bot)
    return { bot, put, flush, block: bot.blockAt(p) }
  }
  const first = session()
  recordPlacement(first.bot, p, 'redstone_ore', false, 'private-work-order')
  assert.ok(builtByBot(first.bot, first.block))
  first.flush()
  const dir = path.join(home, 'terrain')
  const file = path.join(dir, fs.readdirSync(dir)[0])
  const data = fs.readFileSync(file, 'utf8')
  assert.doesNotMatch(data, /Scout|example|private-work-order/)
  for (const other of [session({ host: 'other.example' }), session({ port: 25566 }), session({ username: 'Steve' }),
    session({ auth: 'microsoft' }), session({}, 'the_nether')]) assert.ok(resource(other.bot, other.block))
  const back = session({ host: 'EXAMPLE.ORG' })
  assert.ok(!resource(back.bot, back.block))
  assert.ok(!builtByBot(back.bot, back.block))
  back.put(p.x, p.y, p.z, 'air')
  back.bot.emit('blockUpdate', back.block, back.bot.blockAt(p))
  back.flush()
  const removed = session()
  assert.ok(resource(removed.bot, removed.block))
  const rows = JSON.parse(data)
  rows[0][2] -= 31 * 86400000
  fs.writeFileSync(file, JSON.stringify(rows))
  const old = session()
  assert.ok(resource(old.bot, old.block))
  old.flush()
  assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8')), [])
  assert.deepEqual(warnings, [])
  fs.writeFileSync(file, '{unfinished')
  const damaged = session()
  recordPlacement(damaged.bot, p, 'redstone_ore')
  assert.ok(!resource(damaged.bot, damaged.block))
  damaged.flush?.()
  assert.equal(fs.readFileSync(file, 'utf8'), '{unfinished')
  assert.equal(warnings.length, 1)
})

for (const version of ['1.20.1', '1.21.11']) {
  test(version + ' front door lookup honors yaw, rejects ambiguous double doors and never sees through a wall', () => {
    const { bot, door, put } = room(version)
    const cfg = { max_range: 32 }
    const a = new Vec3(0, 64, -3), b = a.offset(1, 0, 0)
    const rear = new Vec3(0, 64, 1)
    door('oak_door', 'south', true, a.x, a.z)
    door('iron_door', 'south', false, rear.x, rear.z)
    bot.findBlocks = () => [rear, a, b]
    bot.entity.yaw = bot.entity.pitch = 0
    bot.world = { raycast: () => null }
    assert.deepEqual(frontDoor(bot, cfg), { name: 'oak_door', pos: [0, 64, -3] })
    assert.throws(() => frontDoor(bot, cfg, 'iron_door'), /材质/)
    bot.world.raycast = () => ({ position: new Vec3(0, 65, -1) })
    assert.throws(() => frontDoor(bot, cfg), /没看见/)
    bot.world.raycast = () => null
    door('spruce_door', 'south', true, b.x, b.z)
    bot.entity.position.x = 1
    assert.throws(() => frontDoor(bot, cfg), /两扇/)
    bot.world.raycast = () => bot.blockAt(a.offset(0, 1, 0))
    assert.deepEqual(frontDoor(bot, cfg).pos, [0, 64, -3])
    put(0, 64, -3, 'air')
    assert.throws(() => frontDoor(bot, cfg), /没看见/)
  })

  test(version + ' entrance-relative removal rejects unrelated or ambiguous glass', () => {
    const { bot, door, put } = room(version)
    const { query } = require('../skills')
    bot.world = { raycast: () => null }
    const glass = [new Vec3(0, 64, 1), new Vec3(1, 65, -3)]
    bot.findBlocks = () => glass
    door('oak_door', 'south', false, 0, -3)
    for (const p of glass) put(p.x, p.y, p.z, 'glass')
    const target = () => query(bot, { max_range: 16 }, { op: 'relative', relation: 'entrance', item: 'glass' })
    assert.deepEqual(target().pos, [1, 65, -3])
    glass.push(new Vec3(-1, 65, -3))
    put(-1, 65, -3, 'glass')
    assert.throws(target, /多块/)
    put(0, 64, -3, 'air')
    put(0, 65, -3, 'air')
    assert.throws(target, /没有看到/)
  })

  test(version + ' installation requires a usable opening; autonomous work only uses its own frame', () => {
    const { bot, put } = room(version)
    bot.world = { raycast: () => null }
    const cfg = { max_range: 6 }
    const p = new Vec3(0, 64, -2)
    assert.equal(doorway(bot, cfg), null)
    for (const x of [-1, 1]) for (const y of [64, 65]) put(x, y, -2, 'oak_planks')
    put(0, 66, -2, 'oak_planks')
    assert.deepEqual(doorway(bot, cfg).p, p)
    assert.equal(doorway(bot, cfg, undefined, 6, true), null)
    for (const x of [-1, 1]) for (const y of [64, 65]) {
      recordPlacement(bot, new Vec3(x, y, -2), 'oak_planks', false, 'house')
    }
    assert.deepEqual(doorway(bot, cfg, undefined, 6, true).p, p)
    put(0, 65, -2, 'glass')
    assert.equal(doorway(bot, cfg), null)
    put(0, 65, -2, 'air')
    put(0, 63, -3, 'magma_block')
    assert.equal(doorway(bot, cfg), null)
    bot.inventory.items = () => [{ name: 'spruce_planks', count: 6 }, { name: 'oak_log', count: 1 }]
    assert.equal(chooseDoor(bot, '', true), 'spruce_door')
    bot.inventory.items = () => [{ name: 'birch_door', count: 1 }]
    assert.equal(chooseDoor(bot, '', true), 'birch_door')
    assert.equal(chooseDoor(bot, 'oak_door', true), 'oak_door')
  })

  test(version + ' exploration selects loaded footholds away from visible threats and failed directions', () => {
    const { bot, put } = room(version)
    bot.world = { raycast: () => null }
    const cfg = { max_range: 6 }
    const first = viewpoints(bot, cfg)[0]
    assert.ok(first)
    const others = viewpoints(bot, cfg, bot.entity.position, [first])
    assert.ok(others.length && others.every(p => p.distanceTo(first) >= 3))
    put(first.x, 63, first.z, 'lava')
    assert.ok(!viewpoints(bot, cfg).some(p => p.equals(first)))
    bot.entities.mob = { isValid: true, name: 'creeper', position: first }
    assert.ok(viewpoints(bot, cfg).every(p => p.distanceTo(first) >= 7))
    bot.world.raycast = () => ({ position: new Vec3(0, 65, -1) })
    assert.deepEqual(viewpoints(bot, cfg), [])
  })

  test(version + ' fully enabled routes spare thin walls, decoration and tree trunks', () => {
    const { bot, moves, put, plan } = room(version)
    moves.canDig = moves.allow1by1towers = true
    bot.inventory.items = () => [{ type: bot.registry.itemsByName.dirt.id, count: 8 }]
    for (const name of ['stone', 'dirt', 'oak_log', 'oak_planks', 'glass', 'stone_bricks', 'white_wool', 'oak_leaves']) {
      for (let z = -2; z <= 2; z++) for (const y of [64, 65, 66]) {
        for (const x of [1, 2]) put(x, y, z, name, name === 'oak_leaves' ? { persistent: true } : undefined)
      }
      const block = bot.blockAt(new Vec3(1, 64, 0))
      assert.ok(!moves.safeToBreak(block), name)
      assert.ok(!resource(bot, block, { loose: true, canopy: true }), name)
      const route = plan(4, 0)
      assert.equal(route.status, 'success')
      assert.ok(route.path.every(n => !n.toBreak.length && !n.toPlace.length), name)
    }
  })

  test(version + ' witnessed player edits protect even a plain ore block, in either packet order', () => {
    for (const first of ['change', 'swing']) {
      const { bot, put } = room(version)
      watchConstruction(bot)
      const p = new Vec3(3, 64, 0)
      const air = bot.blockAt(p)
      put(3, 64, 0, 'redstone_ore')
      const ore = bot.blockAt(p)
      assert.ok(resource(bot, ore))
      const swing = () => bot.emit('entitySwingArm', { type: 'player', position: p.offset(1, 0, 0) })
      const change = () => bot.emit('blockUpdate', air, ore)
      if (first === 'change') { change(); swing() } else { swing(); change() }
      assert.ok(!resource(bot, ore))
      bot.game.dimension = 'the_nether'
      assert.ok(resource(bot, ore))
      recordPlacement(bot, p.offset(1, 0, 0), 'stone')
      bot.game.dimension = undefined
      assert.ok(!resource(bot, ore), 'travel back restores protection')
    }
  })

  test(version + ' construction evidence survives dimension travel and natural soil changes', () => {
    const { bot, put } = room(version)
    bot.game.dimension = 'overworld'
    watchConstruction(bot)
    const p = new Vec3(1, 64, 0)
    for (const x of [1, 2, 3]) for (const z of [-1, 0, 1]) put(x, 64, z, 'dirt')
    put(1, 64, 0, version === '1.20.1' ? 'grass' : 'short_grass')
    const grass = bot.blockAt(p)
    put(1, 64, 0, 'dirt')
    const dirt = bot.blockAt(p)
    assert.ok(resource(bot, dirt))
    bot.emit('entitySwingArm', { type: 'player', position: p.offset(1, 0, 0) })
    bot.emit('blockUpdate', grass, dirt)
    assert.ok(!resource(bot, dirt), 'a player replaced grass with dirt')
    bot.game.dimension = 'the_nether'
    assert.ok(resource(bot, dirt))
    recordPlacement(bot, p.offset(5, 0, 0), 'stone')
    bot.game.dimension = 'overworld'
    assert.ok(!resource(bot, dirt), 'the other dimension must not evict this placement')
    put(1, 64, 0, 'grass_block')
    bot.emit('blockUpdate', dirt, bot.blockAt(p))
    assert.ok(!resource(bot, bot.blockAt(p)), 'grass spreading preserves the foundation')
    const top = bot.blockAt(p)
    put(1, 64, 0, 'air')
    bot.emit('blockUpdate', top, bot.blockAt(p))
    put(1, 64, 0, 'dirt')
    assert.ok(resource(bot, bot.blockAt(p)), 'a removed block no longer protects the coordinate')
  })

  test(version + ' a supported building overhead protects its natural-looking foundation', () => {
    const { bot, put, moves } = room(version)
    moves.canDig = true
    for (const x of [1, 2, 3]) for (const z of [-1, 0, 1]) for (let y = 64; y < 68; ++y) put(x, y, z, 'stone')
    const p = new Vec3(1, 64, 0), block = bot.blockAt(p)
    assert.ok(moves.safeToBreak(block))
    assert.ok(resource(bot, block))
    put(1, 68, 0, 'oak_planks')
    assert.ok(!moves.safeToBreak(block))
    assert.ok(!resource(bot, block))
    put(1, 67, 0, 'air')
    assert.ok(moves.safeToBreak(block), 'a gap breaks the column of support')
  })

  test(version + ' automatic construction rechecks the site after equipping and spares fresh neighbors', async () => {
    const { bot, put } = room(version)
    const job = { id: 'site', until: Date.now() + 5000, controller: new AbortController(),
      autonomous: false, actions: [{ op: 'build' }], index: 0 }
    const skills = new Skills({ bot, job, cfg: { max_range: 24, allow_build: true }, ready: true }, job)
    const dest = new Vec3(2, 64, 0), next = dest.offset(0, 0, 1)
    const site = { base: 64, height: 4, bridge: false }
    bot.world = { getBlock: p => bot.blockAt(p), raycast: () => ({ position: dest.offset(0, -1, 0), face: 1 }) }
    bot.setControlState = () => {}
    let writes = 0
    bot.placeBlock = async () => { ++writes; put(2, 64, 0, 'oak_planks') }
    skills.equip = async () => put(2, 64, 1, 'chest')
    await assert.rejects(skills.place(dest, 'oak_planks', null, site), /工地/)
    assert.equal(writes, 0)
    skills.equip = async () => {}
    put(2, 64, 1, 'oak_planks')
    recordPlacement(bot, next, 'oak_planks', false, job.id)
    await skills.place(dest, 'oak_planks', null, site)
    assert.equal(writes, 1)
    put(2, 64, 0, 'air')
    put(2, 64, 1, 'chest')
    await skills.place(dest, 'oak_planks')
    assert.equal(writes, 2, 'an exact manual location remains usable')
  })

  test(version + ' flat, deep walls and offset windows are protected from following, gathering and foundations', () => {
    for (const [material, depth, window] of [['stone', 3, 3], ['dirt', 4, -4], ['stone', 3, null], ['dirt', 6, 5]]) {
      const { bot, moves, put } = room(version)
      moves.canDig = true
      for (let x = 1; x <= depth; x++) for (let z = -6; z <= 6; z++) {
        for (let y = 64; y <= 66; y++) put(x, y, z, z === window && y === 65 ? 'glass' : material)
      }
      for (const y of [66, 65, 64]) {
        const b = bot.blockAt(new Vec3(1, y, 0))
        assert.equal(moves.safeToBreak(b), false)
        assert.equal(resource(bot, b), false)
      }
      assert.equal(canScaffold(bot, bot.blockAt(new Vec3(1, 66, 0)), bot.blockAt(new Vec3(1, 67, 0))), false)
      if (window !== null) {
        put(1, 66, 0, 'air')
        assert.equal(moves.safeToBreak(bot.blockAt(new Vec3(1, 65, 0))), false)
      }
    }
  })

  test(version + ' following and gathering spare a low wall, a banded wall and a suspended stone deck', () => {
    const { terrainAt, buildingSite } = require('../terrain')
    for (const [depth, height, stripes, window] of [[3, 2, false, false], [3, 3, true, true],
      [3, 3, true, false], [5, 2, true, false], [4, 3, 'columns', false], [4, 2, 'mixed', false]]) {
      const { bot, moves, put, plan } = room(version)
      moves.canDig = true
      for (let x = 1; x <= depth; x++) for (let z = -6; z <= 6; z++) {
        for (let y = 64; y < 64 + height; y++) {
          const accent = stripes === 'columns' ? z % 3 === 0 : stripes === 'mixed' ? (x + y + z) % 2 : stripes && y === 65
          put(x, y, z, window && y === 65 && z === 4 ? 'glass' : accent ? 'andesite' : 'stone')
        }
      }
      for (const y of [64, 65]) {
        const b = bot.blockAt(new Vec3(1, y, 0))
        assert.ok(!moves.safeToBreak(b))
        assert.ok(!resource(bot, b))
      }
      const route = plan(depth + 1, 0)
      assert.ok(!route.path.some(m => m.toBreak.length))
    }
    const { bot, put, moves } = room(version)
    moves.canDig = true
    for (let x = -5; x <= 5; x++) for (let z = -5; z <= 5; z++) {
      for (let y = 67; y <= 68; y++) put(x, y, z, 'stone')
    }
    for (const [x, z] of [[1, 0], [5, 0], [-5, 4], [5, -5], [-5, -5]]) {
      const p = new Vec3(x, 68, z)
      const b = bot.blockAt(p)
      assert.ok(!moves.safeToBreak(b))
      assert.ok(!resource(bot, b))
      assert.ok(!canScaffold(bot, b, bot.blockAt(p.offset(0, 1, 0))))
      assert.ok(!buildingSite(bot, p.offset(0, 1, 0), terrainAt(bot), 2, false))
    }
  })

  test(version + ' a rise on a thin world floor is not a suspended roof', () => {
    const { bot, moves, put } = room(version)
    moves.canDig = true
    for (let x = 1; x <= 6; ++x) for (let z = -6; z <= 6; ++z) {
      for (const y of [64, 65]) put(x, y, z, 'dirt')
    }
    assert.ok(moves.safeToBreak(bot.blockAt(new Vec3(1, 65, 0))))
    const patch = room(version)
    for (let x = -2; x <= 2; ++x) for (let z = -3; z <= 3; ++z) patch.put(x, 64, z, 'stone')
    assert.ok(resource(patch.bot, patch.bot.blockAt(new Vec3(0, 64, 0))))
    assert.ok(resource(patch.bot, patch.bot.blockAt(new Vec3(2, 64, 0))))
    const roof = room(version)
    for (let x = -5; x <= 5; ++x) for (let z = -5; z <= 5; ++z) {
      for (const y of [76, 77]) roof.put(x, y, z, 'stone')
    }
    assert.ok(!resource(roof.bot, roof.bot.blockAt(new Vec3(5, 77, 0))))
    assert.ok(!canClear(roof.bot, roof.bot.blockAt(new Vec3(0, 77, 0))))
  })

  test(version + ' a natural bank can be opened, unless the live site now has a structure', () => {
    const { bot, moves, put } = room(version)
    moves.canDig = true
    for (const x of [1, 2, 3, 4]) for (const z of [-1, 0, 1]) for (const y of [64, 65, 66]) put(x, y, z, 'dirt')
    const lower = bot.blockAt(new Vec3(1, 64, 0))
    assert.ok(moves.safeToBreak(bot.blockAt(new Vec3(1, 65, 0))))
    put(1, 65, 0, 'air')
    assert.ok(moves.safeToBreak(lower))
    assert.ok(resource(bot, lower))
    for (const name of ['farmland', 'torch', 'redstone_wire', 'oak_door', 'furnace', 'rail', 'oak_planks', 'glass']) {
      put(1, 64, 2, name)
      assert.ok(!moves.safeToBreak(lower), name)
      assert.ok(!resource(bot, lower), name)
    }
    put(1, 64, 2, 'air')
    recordPlacement(bot, lower.position, lower.name)
    assert.ok(!resource(bot, lower))
    assert.ok(!canClear(bot, lower))
  })

  test(version + ' scaffolding uses ordinary stacks on empty, unoccupied wilderness cells', () => {
    const { bot, moves, put } = room(version)
    const item = name => ({ type: bot.registry.itemsByName[name].id, count: 3 })
    const plain = item('cobblestone')
    bot.inventory.items = () => [item('diamond_block'), item('oak_planks'), { ...item('dirt'), nbt: {} },
      { ...item('dirt'), components: [{ type: 'custom_name' }] }, plain]
    assert.equal(moves.getScaffoldingItem(), plain)
    assert.equal(moves.countScaffoldingItems(), 3)
    const ref = bot.blockAt(new Vec3(1, 63, 0))
    const p = new Vec3(2, 63, 0)
    const possible = () => canScaffold(bot, ref, bot.blockAt(p))
    put(2, 63, 0, 'air')
    assert.ok(possible())
    for (const name of ['rail', 'torch', 'oak_door', 'redstone_wire', 'farmland', 'lava', 'water']) {
      put(2, 64, 0, name)
      assert.ok(!possible(), name)
    }
    put(2, 64, 0, 'air')
    bot.entities[1] = { position: p.offset(0.5, 0, 0.5), name: 'player' }
    assert.ok(!possible())
    delete bot.entities[1]
    put(2, 63, 0, 'cobblestone')
    assert.ok(!possible())
    recordPlacement(bot, p, 'cobblestone', true)
    put(3, 63, 0, 'air')
    assert.ok(canScaffold(bot, bot.blockAt(p), bot.blockAt(p.offset(1, 0, 0))))
    moves.scafoldingBlocks = []
    assert.equal(moves.countScaffoldingItems(), 0)
    assert.equal(moves.getScaffoldingItem(), null)
  })

  test(version + ' A* prefers the doorway in either direction with no mining or scaffolding', () => {
    const { moves, door, put, plan, start } = room(version)
    for (const facing of ['east', 'west', 'north', 'south']) {
      const x = Number(['east', 'west'].includes(facing)), z = 1 - x
      for (const open of [false, true]) {
        door('oak_door', facing, open, x, z)
        const result = plan(3 * x, 3 * z)
        assert.equal(result.status, 'success')
        assert.ok(result.path[0].passage?.equals(new Vec3(x, 64, z)))
        assert.ok(result.path.every(n => !n.toBreak.length && !n.toPlace.length && n.remainingBlocks === 0))
        const side = new Move(x, 64, z, 4, 0)
        assert.ok(!moves.getNeighbors(side).some(n => n.x === x + z && n.z === z + x))
        assert.ok(!moves.safeToBreak(moves.getBlock(start, x, -1, z)))
        for (const y of [64,65]) put(x, y, z, 'air')
      }
    }
    for (const open of [false, true]) {
      put(1, 64, 0, 'oak_fence_gate', { facing: 'west', open, in_wall: false, powered: false })
      const result = plan(3, 0)
      assert.ok(result.path[0].passage)
      assert.equal(result.path[0].toPlace.length, 0)
    }
    if (version === '1.21.11') {
      door('oxidized_copper_door', 'east', false)
      assert.ok(plan(3, 0).path[0].passage)
    }
  })

  test(version + ' closed iron doors, denied doors, trapdoors and their supports stay intact', async () => {
    const { bot, moves, door, put, plan, start } = room(version)
    for (const name of ['iron_door', 'oak_door']) {
      door(name, 'east', false)
      if (name === 'oak_door') moves.blockedDoors.set('1,64,0', Date.now() + 12000)
      const result = plan(3, 0)
      assert.equal(result.status, 'success')
      assert.ok(result.path.every(n => !n.passage && !n.toBreak.length && !(n.x === 1 && n.z === 0)))
      door(name, 'east', true)
      assert.ok(plan(3, 0).path[0].passage)
    }
    const job = { until: Date.now() + 3000, controller: new AbortController() }
    const skills = new Skills({ bot, job, cfg: { allow_dig: true }, ready: true }, job)
    for (const name of ['oak_trapdoor', 'oak_door', 'oak_fence_gate', 'iron_door']) {
      put(1, 64, 0, name)
      const block = moves.getBlock(start, 1, 0, 0)
      assert.ok(SENSITIVE.test(name))
      assert.equal(moves.safeToBreak(block), false)
      assert.equal(moves.safeToBreak(moves.getBlock(start, 1, -1, 0)), false)
      await assert.rejects(skills.dig(block), /受保护/)
    }
  })

  test(version + ' rejects hazards on the floor, at body height and on diagonal corners even with building enabled', () => {
    const { moves, start, plan, put } = room(version)
    start.remainingBlocks = 12
    for (const name of DANGER) {
      for (const y of [63, 64, 65]) {
        put(1, y, 0, name)
        const neighbors = moves.getNeighbors(start)
        assert.ok(!neighbors.some(n => n.x === 1 && Math.abs(n.z) <= 1 && n.y === 64), name + ' at ' + y)
        assert.ok(!neighbors.some(n => n.toBreak.some(p => p.equals(new Vec3(1, y, 0)))), name)
        const result = plan(3, 0)
        assert.equal(result.status, 'success', name)
        assert.ok(result.path.every(n => n.x !== 1 || n.z !== 0), name + ' at ' + y)
        put(1, y, 0, y === 63 ? 'stone' : 'air')
      }
    }
  })
}

test('does not parkour over lava, land on magma, dig below a door or block escape from danger', () => {
  const { moves, put, start } = room()
  put(1, 63, 0, 'air')
  assert.ok(moves.getNeighbors(start).some(n => n.parkour && n.x === 2))
  put(1, 62, 0, 'lava')
  assert.ok(!moves.getNeighbors(start).some(n => n.parkour && n.x === 2))
  put(1, 62, 0, 'magma_block')
  assert.ok(!moves.getNeighbors(start).some(n => n.x === 1 && n.z === 0 && n.y === 63))
  put(0, 63, 0, 'magma_block')
  assert.ok(moves.getNeighbors(start).some(n => n.x === -1 && n.z === 0 && n.y === 64))
})

test('a moving follow target cannot double-click a gate before the server acknowledges it', async () => {
  const { bot, put, plan } = room()
  const gate = open => put(1, 64, 0, 'oak_fence_gate', { open, facing: 'east', powered: false, in_wall: false })
  gate(false)
  const events = []
  bot.world = { raycast: () => null }
  bot.lookAt = async () => {}
  let clicks = 0
  bot.activateBlock = async () => { clicks++ }
  const dispose = watchRoute(bot, text => events.push(text))
  const onTick = bot.listeners('physicsTick').at(-1)
  for (const x of [3, 4, 5]) {
    bot.pathfinder.setGoal(new goals.GoalBlock(x, 64, 0))
    bot.emit('path_update', plan(x, 0))
    onTick()
    await new Promise(resolve => setImmediate(resolve))
  }
  assert.equal(clicks, 1)
  gate(true)
  onTick()
  assert.deepEqual(events, ['门已打开，继续通行'])
  dispose()
})

test('a new hazard in the direction of travel brakes and forces a replan', () => {
  const { bot, put, plan } = room()
  const events = []
  const dispose = watchRoute(bot, text => events.push(text))
  const onTick = bot.listeners('physicsTick').at(-1)
  bot.pathfinder.setGoal(new goals.GoalBlock(3, 64, 0))
  bot.emit('path_update', plan(3, 0))
  put(1, 63, 0, 'magma_block')
  bot.controlState.forward = true
  bot.entity.velocity.x = 0.28
  onTick()
  assert.ok(!bot.controlState.forward)
  assert.deepEqual(events, ['前方有岩浆块，正在绕行'])
  assert.ok(bot.pathfinder.goal)
  dispose()
})

test('replanning invalidates an unsent door click and removing a route watcher leaves no listeners', async () => {
  const { bot, door, plan } = room()
  door('oak_door', 'east', false)
  const result = plan(3, 0)
  const counts = bot.eventNames().map(n => [n, bot.listenerCount(n)])
  bot.world = { raycast: () => null }
  bot.pathfinder.setGoal(new goals.GoalBlock(3, 64, 0))
  const dispose = watchRoute(bot, () => {})
  let release, clicks = 0
  bot.lookAt = () => new Promise(resolve => { release = resolve })
  bot.activateBlock = async () => { clicks++ }
  bot.emit('path_update', result)
  const onTick = bot.listeners('physicsTick').at(-1)
  onTick()
  bot.pathfinder.setGoal(null)
  release()
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(clicks, 0)
  dispose()
  assert.deepEqual(bot.eventNames().map(n => [n, bot.listenerCount(n)]), counts)
})
