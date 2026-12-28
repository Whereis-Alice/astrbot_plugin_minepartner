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
