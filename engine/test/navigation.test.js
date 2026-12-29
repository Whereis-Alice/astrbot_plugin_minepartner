'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const { Vec3 } = require('vec3')
const { goals, pathfinder } = require('mineflayer-pathfinder')
const Move = require('mineflayer-pathfinder/lib/move')
const { SafeMovements, watchRoute } = require('../navigation')
const { DANGER, SENSITIVE } = require('../safety')
const { Skills } = require('../skills')
const { doorway, frontDoor, chooseDoor } = require('../doors')
const { viewpoints } = require('../exploration')
const { canClear, canScaffold, recordPlacement, resource, watchConstruction } = require('../terrain')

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
    }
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
