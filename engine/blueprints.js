'use strict'

const { Vec3 } = require('vec3')
const { buildingSite, terrainAt, intersects } = require('./terrain')
const { ensure, ITEM, FORBIDDEN, AIR, checkPoint } = require('./safety')

// Rows run west to east, the first row faces north. Layers are bottom-up.
const templates = require('./blueprints.json')

function blueprint (step, limit) {
  const data = step.op === 'design' ? step.design : (Object.hasOwn(templates, step.name) && templates[step.name])
  ensure(data?.palette && Array.isArray(data.layers) && data.layers.length > 0, '无效蓝图')
  const cells = []
  const totals = {}
  const depth = data.layers[0]?.length
  const width = data.layers[0]?.[0]?.length
  ensure(depth > 0 && width > 0, '建筑底面不能为空')
  data.layers.forEach((layer, y) => {
    ensure(Array.isArray(layer) && layer.length === depth, '每层行数应相同')
    const level = []
    layer.forEach((row, z) => {
      ensure(typeof row === 'string' && row.length === width, '每行长度应相同')
      for (let x = 0; x < width; x++) {
        const letter = row[x]
        if (letter === '.') continue
        let item = data.palette[letter]
        if (step.op !== 'design' && step.wood && typeof item === 'string' && item.startsWith('oak_')) {
          ensure(/^(?:oak|spruce|birch|dark_oak|acacia|cherry|jungle|mangrove|pale_oak)$/.test(step.wood), '不支持这种图纸木材')
          item = step.wood + item.slice(3)
        }
        ensure(/^[A-Z]$/.test(letter) && Object.hasOwn(data.palette, letter) && typeof item === 'string' && ITEM.test(item) && !FORBIDDEN.test(item) && !Object.hasOwn(Object.prototype, item), '蓝图中有无效或受限材料')
        ensure(cells.length + level.length < limit, '建筑超出单次方块配额 ' + limit)
        level.push({ x, y, z, item })
        totals[item] = (totals[item] || 0) + 1
      }
    })
    // Start the roof at a supporting edge. Walk each layer in alternating rows.
    level.sort((a, b) => a.z - b.z || (a.z % 2 ? b.x - a.x : a.x - b.x))
    for (const cell of level) cells.push(cell)
  })
  ensure(cells.length && cells.length <= limit, '建筑超出单次方块配额 ' + limit)
  return { cells, totals, width, depth, height: data.layers.length }
}
// Build a staircase out of *planned* wall blocks. Use it to start the top
// layer, return to the ground, then place the roof before closing the walls.
// Never place temporary scaffold blocks or break the terrain to gain height.
function buildOrder (cells, height, name) {
  if (height < 3) return cells
  const has = new Map(cells.map(c => [[c.x,c.y,c.z].join(','), c]))
  const roof = cells.filter(c => c.y === height - 1)
  if (!roof.length || cells.length < height * (height - 1) / 2 + 1) return cells
  for (const start of cells) {
    if (start.y !== 0) continue
    for (const [dx,dz] of [[0,1],[1,0],[0,-1],[-1,0]]) {
      const steps = []
      for (let i = 0; i < height - 1; i++) {
        const x = start.x + dx * i, z = start.z + dz * i
        const column = []
        for (let j = 0; j <= i; j++) {
          const c = has.get([x,j,z].join(','))
          if (!c) break
          column.push(c)
        }
        if (column.length !== i + 1) break
        steps.push(...column)
        if (i !== height - 2) continue
        const anchor = roof.find(c => c.x === x && c.z === z)
        if (!anchor) break
        const dist = c => Math.abs(x - c.x) + Math.abs(z - c.z)
        roof.sort((a,b) => dist(a) - dist(b))
        const staircase = new Set(steps)
        const wall = cells.filter(c => c.y !== height - 1 && !staircase.has(c))
        // Fill downward from the roof. Leaving the ground layer for last lets
        // us stand below corners while placing their upper wall blocks.
        wall.sort((a,b) => b.y - a.y)
        // Tall, crenellated roofs require a walkable rim. Keep the space over
        // our stairs open until the bot has climbed back down.
        if (height >= 5) {
          const landings = name === 'tower' ? wall.filter(c => c.x > 0 && c.x < 4 && c.z > 0 && c.z < 4)
            .sort((a,b) => a.x - b.x || a.z - b.z || a.y - b.y) : []
          const rim = wall.filter(c => c.y === height - 2 && !steps.some(s => s.x === c.x && s.z === c.z))
          const high = roof.filter(c => c !== anchor)
          const upper = [anchor]
          let prev = anchor
          while (rim.length) {
            const near = c => Math.abs(prev.x - c.x) + Math.abs(prev.z - c.z)
            rim.sort((a,b) => near(a) - near(b))
            prev = rim.shift()
            upper.push(prev)
          }
          // Complete supported parapets, including cantilevered corners,
          // from the top before taking the stairs back down.
          while (high.length) {
            const next = high.findIndex(c => upper.some(u =>
              Math.abs(c.x - u.x) + Math.abs(c.z - u.z) + Math.abs(c.y - u.y) === 1))
            if (next === -1) break
            upper.push(high.splice(next, 1)[0])
          }
          upper[upper.length - 1] = { ...upper.at(-1), descend: true }
          const rest = [...roof, ...wall].filter(c => !upper.some(u => u.x === c.x && u.y === c.y && u.z === c.z))
          return [...landings, ...steps, ...upper, ...rest.filter(c => !landings.includes(c))]
        }
        return [...steps, { ...anchor, descend: true }, ...roof.slice(1), ...wall]
      }
    }
  }
  return cells
}
// Probe open sites in a stable order. A manual origin (including resume)
// remains exact. Never silently move an explicitly positioned player build.
function selectSite (bot, cfg, step, width, depth, height) {
  const center = bot.entity.position.floored()
  const left = -Math.floor(width / 2), back = -Math.floor(depth / 2)
  const at = terrainAt(bot)
  function fits (p) {
    if (p.distanceTo(center) > cfg.max_range ||
        p.offset(width - 1, height - 1, depth - 1).distanceTo(center) > cfg.max_range) return false
    for (let x = 0; x < width; ++x) {
      for (let z = 0; z < depth; ++z) {
        const foot = p.offset(x, 0, z)
        if (!buildingSite(bot, foot, at, height, step.name === 'bridge')) return false
        for (let y = 0; y < Math.max(2, height); ++y) {
          const pos = foot.offset(0, y, 0)
          if (!AIR.has(at(pos.x, pos.y, pos.z)?.name) || intersects(bot, pos)) return false
        }
      }
    }
    return true
  }
  if (step.pos) {
    const p = new Vec3(...step.pos)
    if ((!step.autonomous && !step.autoSite) || fits(p)) return p
    ensure(step.autoSite && !step.autonomous, '未找到能避开建筑和通道的空地')
  }
  for (const gap of [3, 5, 7, 9]) {
    for (const offset of [0, -3, 3]) {
      for (const [x, z] of [[left + offset, gap], [gap, back + offset],
        [left + offset, 1 - depth - gap], [1 - width - gap, back + offset]]) {
        for (const dy of [0, 1, -1]) {
          const p = center.offset(x, dy, z)
          if (fits(p)) return p
        }
      }
    }
  }
  throw new Error('未找到能避开建筑和通道的空地，请指定工地或换个位置')
}

function survey (bot, cfg, step) {
  const { cells, totals, width, depth, height } = blueprint(step, cfg.max_blocks)
  const origin = selectSite(bot, cfg, step, width, depth, height)
  const missing = {}
  const todo = []
  let descend = false
  for (const c of buildOrder(cells, height, step.name)) {
    const pos = origin.offset(c.x, c.y, c.z)
    checkPoint(bot, cfg, [pos.x, pos.y, pos.z])
    const b = bot.blockAt(pos)
    ensure(b, '工地尚未加载，请先走近')
    ensure(bot.registry.blocksByName[c.item] && bot.registry.itemsByName[c.item], '服务器上没有 ' + c.item)
    if (b.name === c.item) {
      if (c.descend) descend = true
      continue
    }
    ensure(AIR.has(b.name), '工地被 ' + b.name + ' 占用 ' + pos + '，不会强拆')
    missing[c.item] = (missing[c.item] || 0) + 1
    todo.push({ pos, item: c.item, descend: c.descend })
  }
  if (bot.game.gameMode !== 'creative') {
    for (const it of bot.inventory.items()) if (missing[it.name]) missing[it.name] -= it.count
    for (const [key, n] of Object.entries(missing)) if (n <= 0) delete missing[key]
  } else {
    for (const key of Object.keys(missing)) delete missing[key]
  }
  return { todo, origin, missing, descend, size: [width, height, depth], totals, total: cells.length }
}
module.exports = { blueprint, survey, templates, buildOrder }
