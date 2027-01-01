'use strict'

const { reserved } = require('./products')
const { separation, indoors, feet } = require('./shelter')

const { goals: G } = require('mineflayer-pathfinder')
const { SafeMovements, watchRoute } = require('./navigation')
const { Vec3 } = require('vec3')
const { DANGER, HOSTILE, HUNTABLE, SENSITIVE, ensure, findPlayer, readable, uuidOf, visible } = require('./safety')
const { weaponFor, sameStack, effectsOf } = require('./equipment')
const { resetSight, glance } = require('./perception')
const { terrainAt, watchConstruction } = require('./terrain')
const { Skills, food, inventory, tuple } = require('./skills')
const { beginProduct, endProduct } = require('./delivery')
const { bowFor, hostile: isThreat, hurtBy, observeApproach, ordinaryArrow, shot, surrounded } = require('./combat')

function safeExit (bot, enemy, distance = 8, dead = null) {
  const p = bot.entity.position.floored()
  let result = null
  let best = -Infinity
  const away = enemy ? p.minus(enemy.position) : new Vec3(0, 0, 0)
  // A retreat from one creeper can lead straight into the next. Score both the
  // destination and the initial direction, using a bounded list of visible mobs.
  const others = Object.values(bot.entities || {}).filter(e => e && e !== enemy && e.isValid &&
    isThreat(bot, e) && !dead?.has(e) && p.distanceTo(e.position) <= distance + 8)
    .sort((a, b) => p.distanceTo(a.position) - p.distanceTo(b.position)).slice(0, 16)
    .filter(e => visible(bot, e)).map(e => ({
      pos: e.position, radius: ['creeper', 'warden'].includes(e.name) ? 6 : 3,
      start: p.distanceTo(e.position), delta: e.position.minus(p)
    }))
  for (const radius of [distance, Math.floor(distance / 2), 2]) {
    for (let i = 0; i < 12; i++) {
      const theta = i * Math.PI / 6
      const v = p.offset(Math.round(radius * Math.sin(theta)), 0, Math.round(radius * Math.cos(theta)))
      for (const dy of [0, 1, -1]) {
        const t = v.offset(0, dy, 0)
        const floor = bot.blockAt(t.offset(0, -1, 0))
        if (!floor || floor.boundingBox !== 'block' || DANGER.has(floor.name)) continue
        const feet = bot.blockAt(t)
        const head = bot.blockAt(t.offset(0, 1, 0))
        if (!feet || !head || [feet, head].some(b => b.boundingBox !== 'empty' || DANGER.has(b.name) || b.name === 'water')) continue
        const move = t.minus(p)
        let score = enemy ? t.distanceTo(enemy.position) + away.dot(move) * 0.06 - Math.abs(dy) : -radius - Math.abs(dy)
        for (const other of others) {
          const end = t.distanceTo(other.pos)
          const along = Math.min(1, Math.max(0, move.dot(other.delta) / move.dot(move)))
          const closest = move.scaled(along).distanceTo(other.delta)
          score -= Math.max(0, other.radius + 1 - end) * 4
          score -= Math.max(0, Math.min(other.start, other.radius) - closest) * 5
        }
        if (score > best) { result = t; best = score }
        break
      }
    }
  }
  return result
}

class Controller {
  constructor (bot, cfg, emit) {
    this.bot = bot
    this.cfg = cfg
    this.emit = emit
    this.ready = false
    this.job = null
    this.escort = null
    this.sequence = 0
    this.reflex = ''
    this.lastAttack = this.lastExit = this.lastEat = this.lastLook = this.lastPath = this.lastState = this.lastProgress = 0
    this.defending = false
    this.eating = false
    this.escapeUntil = 0
    this.suspended = false
    this.oxygenJump = false
    this.followEntity = this.pursuing = null
    this.stillSince = 0
    this.lastPosition = null
    this.tickN = 0
    this.lastError = 0
    this.lastCue = new Map()
    this.dead = new WeakSet()
    this.battle = null
    this.peaceUntil = 0
    this.attackCooldown = 660
    this.blocking = false
    this.scene = null
    this.lastScene = 0
    this.escapedAt = 0
    this.attacker = null
    this.pursuit = null
    this.previousHand = this.drawing = null
    this.lastShot = 0
    watchConstruction(bot)
    bot.on('entityHurt', (victim, source) => this.onHurt(victim, source))
    bot.on('entityDead', entity => { if (entity) this.dead.add(entity) })
  }

  onHurt (victim, source) {
    const b = this.bot
    if (!this.ready || this.suspended || !victim || !b.isAlive) return
    if (victim === b.entity) {
      hurtBy(source)
      return
    }
    if (!this.escort) return
    const player = findPlayer(b, this.escort.player)
    if (!player || player.entity !== victim || uuidOf(player.uuid) !== this.escort.uuid ||
        b.entity.position.distanceTo(victim.position) > 12 || !visible(b, victim)) return
    const now = Date.now()
    // A damage animation alone says nothing about the attacker. Never infer a player target.
    if ((this.escort.mode === 'guard' || (this.escort.mode === 'follow' && this.cfg.auto_defend)) &&
        source?.type !== 'player' && source?.isValid && HOSTILE.has(source.name) && visible(b, source)) {
      hurtBy(source)
      this.attacker = { entity: source, until: now + 5000 }
    }
    this.cue('hurt', now)
  }

  spawn () {
    const bot = this.bot
    this.previousHand = this.drawing = null
    resetSight(bot)
    const moves = new SafeMovements(bot)
    moves.canDig = this.cfg.allow_path_dig ?? !!this.cfg.allow_dig
    moves.allow1by1towers = this.cfg.allow_path_build ?? !!this.cfg.allow_build
    moves.allowParkour = true
    moves.canSwim = true
    moves.allowSprinting = true
    moves.maxDropDown = 4
    if (!moves.allow1by1towers) moves.scafoldingBlocks = []
    if (moves.blocksCantBreak) {
      for (const [name, block] of Object.entries(bot.registry.blocksByName || {})) {
        if (block && (name === 'bedrock' || name === 'obsidian' || name === 'crying_obsidian' || SENSITIVE.test(name))) {
          moves.blocksCantBreak.add(block.id)
        }
      }
    }
    // Keep ordinary travel independent from work at a building site. A shortcut
    // through a finished wall or a scaffold in the blueprint ruins the build.
    this.travelMoves = moves
    this.buildMoves = Object.assign(Object.create(moves), {
      canDig: false, allow1by1towers: false, scafoldingBlocks: []
    })
    bot.pathfinder.setMovements(moves)
    this.unwatchRoute?.()
    this.unwatchRoute = watchRoute(bot, text => this.emit('notice', { text, id: this.job?.id }))
    bot.pathfinder.thinkTimeout = 4000
    bot.pathfinder.tickTimeout = 25
    bot.pathfinder.searchRadius = this.cfg.max_range
    this.ready = true
    this.state()
  }

  snapshot () {
    const b = this.bot
    if (!this.ready) return { online: false }
    const items = inventory(b)
    const players = Object.keys(b.players).filter(n => n !== b.username)
    const near = this.threat(12)
    const companion = this.escort && findPlayer(b, this.escort.player)
    const together = companion && uuidOf(companion.uuid) === this.escort.uuid && companion.entity?.isValid &&
      b.entity.position.distanceTo(companion.entity.position) <= 12 && !separation(b, companion.entity) && visible(b, companion.entity)
    return {
      online: true, sleeping: !!b.isSleeping, riding: !!b.vehicle, name: b.username, version: b.version, mode: b.game.gameMode,
      pos: tuple(b.entity.position), dimension: b.game.dimension, hp: b.health, food: b.food,
      sprinting: !!b.controlState?.sprint, indoors: !!b.blockAt && indoors(terrainAt(b), feet(b)),
      oxygen: b.oxygenLevel ?? 20, time: b.time?.isDay ? '白天' : '夜晚', rain: !!b.isRaining,
      players: players.slice(0, 36), player_count: players.length,
      inventory: items, freeSlots: b.inventory.emptySlotCount?.(), hand: b.heldItem?.name || '',
      danger: near ? near.name : '', reflex: this.reflex, suspended: this.suspended,
      escort: this.escort && { mode: this.escort.mode, player: this.escort.player, uuid: this.escort.uuid, near: !!together, lost: !!this.escort.lost, searching: !!this.escort.searching },
      task: this.job && { id: this.job.id, op: this.job.actions[this.job.index]?.op, autonomous: this.job.autonomous, step: this.job.index + 1,
        total: this.job.actions.length, progress: this.job.progress, origin: this.job.actions[this.job.index]?.pos, wood: this.job.actions[this.job.index]?.wood },
      ping: b.player?.ping ?? null
    }
  }

  state () { this.lastState = Date.now(); this.emit('state', this.snapshot()) }

  logTool (action, target) {
    // Only vanilla identifiers and relevant enchants. Never log item display
    // names, lore, chat or every hit in a long fight.
    const held = this.bot.heldItem
    const effects = effectsOf(this.bot, held)
    const labels = { sharpness: '锋利', smite: '亡灵杀手', bane_of_arthropods: '节肢杀手', impaling: '穿刺',
      fortune: '时运', silk_touch: '精准采集', efficiency: '效率', power: '力量', infinity: '无限' }
    const mods = Object.entries(labels).filter(([id]) => effects[id] > 0).map(([id, label]) => label + effects[id])
    const text = action + ' ' + target + ' · ' + (held?.name || '空手') + (mods.length ? ' · ' + mods.join('、') : '')
    const key = (this.job?.id || '') + ':' + text
    if (this.toolReport?.key === key && Date.now() < this.toolReport.until) return
    this.toolReport = { key, until: Date.now() + 30000 }
    this.emit('notice', { text, id: this.job?.id })
  }

  progress (done, total, note) {
    if (!this.job) return
    this.job.until = Date.now() + 900000
    this.job.progress = { done, total, note }
    if (done === total || Date.now() - this.lastProgress > 600) {
      this.lastProgress = Date.now()
      this.state()
    }
  }

  clearMotion () {
    const b = this.bot
    this.followEntity = this.pursuing = null
    this.oxygenJump = false
    b.pathfinder?.setGoal(null)
    if (this.buildMoves && b.pathfinder.movements === this.buildMoves) b.pathfinder.setMovements(this.travelMoves)
    b.clearControlStates()
    if (b.targetDigBlock) b.stopDigging()
    if (this.drawing) this.abortDraw()
    else if (b.usingHeldItem || this.blocking) b.deactivateItem()
    this.blocking = false
    if (b.currentWindow) b.currentWindow.close()
  }

  cancel (reason, clearEscort = true) {
    ++this.sequence
    const old = this.job
    this.job = null
    if (old) {
      old.controller.abort(new Error(reason))
      if (old.actions[old.index]?.op === 'fish' && this.ready) this.bot.activateItem()
      this.emit('result', { id: old.id, ok: false, cancelled: true, detail: reason, index: old.index, origin: old.actions[old.index]?.pos, wood: old.actions[old.index]?.wood })
    }
    this.pursuit = null
    if (clearEscort) {
      this.previousHand = null
      this.escort = this.scene = this.battle = this.attacker = null
      this.escapedAt = 0
      this.lastCue.clear()
    }
    this.clearMotion()
    this.defending = this.eating = false
    this.reflex = ''
    this.escapeUntil = 0
  }

  stop (hard = true) {
    this.cancel('已停止')
    this.suspended = hard
    this.state()
  }

  setEscort (mode, name, expected) {
    const p = findPlayer(this.bot, name)
    ensure(p?.uuid && (!expected || uuidOf(p.uuid) === expected) && p.entity?.isValid, '找不到跟随目标或身份已变化')
    this.scene = this.battle = this.attacker = this.pursuit = null
    this.escapedAt = 0
    this.lastScene = 0
    if (mode === 'guard') this.peaceUntil = 0
    this.escort = { mode, player: p.username, uuid: uuidOf(p.uuid), dimension: this.bot.game.dimension, lost: 0 }
    this.followEntity = this.pursuing = null
    this.stillSince = 0
    this.lastPosition = null
    this.lastPath = 0
  }

  meet (name, expected) {
    // Arriving together allows conversation but does not grant permission to follow.
    if (!expected || (this.escort && this.escort.mode !== 'nearby')) return
    const p = findPlayer(this.bot, name)
    if (!p?.entity || uuidOf(p.uuid) !== expected || !visible(this.bot, p.entity) ||
        this.bot.entity.position.distanceTo(p.entity.position) > 4) return
    this.setEscort('nearby', name, expected)
    this.escort.until = Date.now() + 300000
  }

  start (args) {
    ensure(this.ready && Array.isArray(args.actions) && args.actions.length, '无可用任务')
    const autonomous = args.autonomous === true
    if (autonomous) {
      ensure(!this.suspended && !this.job && !this.reflex && !this.defending && !this.bot.isSleeping && !this.bot.vehicle,
        '自主计划已过期')
      ensure(!args.admin && !args.actions.some(a => ['command', 'follow', 'guard', 'stop', 'stay', 'disengage', 'give', 'take', 'store', 'come', 'ride', 'bedspawn'].includes(a.op)), '自主计划不能代替玩家授权')
      ensure(!args.actions.some(a => ['enter', 'exit'].includes(a.op) && a.player), '自主任务不能代替玩家授权')
      const escort = this.escort?.mode === 'nearby' ? null : this.escort
      ensure((args.escort || null) === (escort?.player || null), '同行状态已改变')
      if (escort) {
        const p = findPlayer(this.bot, escort.player)
        ensure(escort.uuid === uuidOf(p?.uuid) && (!args.escort_uuid || args.escort_uuid === escort.uuid) &&
          !escort.lost && !escort.searching && p?.entity?.isValid && this.bot.entity.position.distanceTo(p.entity.position) <= 12 &&
          visible(this.bot, p.entity), '队友已走远，继续跟随')
      }
    }
    const first = args.actions[0].op
    if (first === 'stop' || first === 'stay') { this.stop(first === 'stop'); return { stopped: true } }
    ensure(!this.eating && Date.now() >= this.escapeUntil, '正在避险或进食，稍后再试')
    this.cancel('被新任务接替', !autonomous && (args.handover === true || ['follow', 'guard', 'go', 'come', 'sleep', 'enter', 'exit', 'bedspawn', 'ride', 'retreat', 'revisit', 'seek'].includes(first)))
    this.suspended = false
    const job = { id: args.id, autonomous, admin: args.admin === true, actions: args.actions, index: 0,
      progress: null, controller: new AbortController(), until: Date.now() + 900000 }
    this.job = job
    this.state()
    void this.run(job)
    return { accepted: job.id }
  }

  async run (job) {
    const skills = new Skills(this, job)
    let ok = false, unconfirmed
    const notes = []
    try {
      for (let i = 0; i < job.actions.length; i++) {
        skills.check()
        job.index = i
        job.until = Date.now() + 900000
        job.progress = null
        job.proof = null
        if (this.buildMoves && ['build', 'design', 'place', 'door', 'enter', 'exit', 'bedspawn', 'sleep'].includes(job.actions[i].op)) {
          this.bot.pathfinder.setMovements(this.buildMoves)
        }
        const step = job.actions[i]
        const making = ['craft', 'make', 'obtain'].includes(step.op)
        if (making && (step.op !== 'obtain' || step.fresh)) {
          const next = job.actions.slice(i + 1).find(a => a.item === step.item && ['give', 'make', 'craft', 'obtain'].includes(a.op))
          if (next?.op === 'give' && !next.select) {
            step.product = job.id + '-' + i
            next.product = step.product
          }
        }
        if (making && step.product) beginProduct(this.bot, step)
        const result = await skills.perform(step)
        skills.check()
        if (making && step.product) endProduct(this.bot, step)
        if (['supply', 'prepare'].includes(step.op) && step.wood) {
          const next = job.actions.slice(i + 1).find(a => a.name === step.name && ['prepare', 'supply', 'build'].includes(a.op))
          if (next?.op === 'build' && !next.wood) next.wood = step.wood
        }
        if (['attack', 'clear', 'hunt'].includes(step.op)) await this.restoreHand(() => skills.check())
        // A later follow or build must not mask an unverified handover.
        if (job.actions[i].op === 'give' && job.proof?.count !== job.actions[i].count) unconfirmed ??= i
        if (result) notes.push(result)
        this.clearMotion()
      }
      ok = true
    } catch (e) { notes.push(readable(e)) }
    if (this.job !== job) return
    this.job = null
    this.clearMotion()
    this.state()
    this.emit('result', { id: job.id, index: job.index, ok,
      ...(unconfirmed != null ? { unconfirmed } : {}),
      ...(ok && job.proof ? { proof: job.proof } : {}), detail: notes.join('；').slice(-420),
      origin: job.actions[job.index]?.pos, wood: job.actions[job.index]?.wood })
  }

  liveMob (e, allowHunt = false, designated = '') {
    return !!e?.isValid && e.type !== 'player' && !this.dead.has(e) &&
      (isThreat(this.bot, e) || (e.name === designated && HOSTILE.has(e.name)) || (allowHunt && HUNTABLE.has(e.name)))
  }

  threat (range, origin = this.bot.entity.position, urgent = false, select = null, hunting = false, designated = '') {
    let best = null
    let nearest = range
    for (const e of Object.values(this.bot.entities)) {
      if (!this.liveMob(e, hunting, designated) || (select && !select(e))) continue
      if (urgent && !['creeper', 'warden'].includes(e.name)) continue
      const d = origin.distanceTo(e.position)
      if (d <= nearest && visible(this.bot, e)) { best = e; nearest = d }
    }
    return best
  }

  // Never aim through a teammate or a wall. Recheck after awaiting item swaps and turns.
  canStrike (e, hunting = false, designated = '') {
    const b = this.bot
    if (!this.liveMob(e, hunting, designated) || ['creeper', 'warden'].includes(e.name) || b.health <= this.cfg.retreat_hp ||
        b.entity.position.distanceTo(e.position) >= 3.35 || !visible(b, e)) return false
    const from = b.entity.position.offset(0, 1.55, 0)
    const aim = e.position.offset(0, Math.min(e.height * 0.65 || 0.8, 1.45), 0).minus(from)
    const len = aim.norm()
    if (len < 0.01) return false
    const dir = aim.normalize()
    for (const p of Object.values(b.players)) {
      if (!p.entity?.isValid || p.entity === b.entity) continue
      const relative = p.entity.position.offset(0, 1, 0).minus(from)
      const along = dir.dot(relative)
      if (along <= 0 || along > len + 0.25) continue
      const off = relative.minus(dir.scaled(along))
      if (Math.abs(off.y) < 1.1 && Math.hypot(off.x, off.z) < 0.56) return false
    }
    return true
  }

  lowerShield () {
    if (!this.blocking) return
    this.blocking = false
    this.bot.deactivateItem()
  }

  async arm (item, check, shield = false) {
    const b = this.bot
    if (!item && reserved(b, b.heldItem)) {
      // A new weapon can land directly in the selected slot. Avoid
      // unequip, which can drop items when the inventory is full.
      const free = Array.from({ length: 9 }, (_, i) => i).find(i => !b.inventory.slots[36 + i])
      if (free != null && b.setQuickBarSlot) {
        this.previousHand ??= { item: b.heldItem, slot: b.heldItem.slot }
        b.setQuickBarSlot(free)
      } else item = b.inventory.items().find(i => !i.maxDurability && !reserved(b, i))
    }
    if (shield && b.inventory.slots && !b.inventory.slots[45]) {
      const spare = b.inventory.items().find(i => i.name === 'shield' && !reserved(b, i) && (i.durabilityUsed || 0) < (i.maxDurability || Infinity) - 1)
      if (spare) { await b.equip(spare, 'off-hand'); check() }
    }
    if (item && !sameStack(item, b.heldItem)) {
      if (!this.previousHand && b.heldItem) this.previousHand = { item: b.heldItem, slot: b.heldItem.slot }
      await b.equip(item, 'hand')
      check()
    }
  }

  async restoreHand (check) {
    const b = this.bot
    const old = this.previousHand
    this.previousHand = null
    if (!old || b.currentWindow || b.usingHeldItem) return
    const item = b.inventory.items().find(i => i === old.item ||
      (i.slot === old.slot && i.name === old.item.name && i.durabilityUsed === old.item.durabilityUsed))
    if (!item || sameStack(item, b.heldItem)) return
    check()
    try { await b.equip(item, 'hand') } catch { return }
    check()
    this.emit('notice', { text: '战后恢复 · ' + item.name, id: this.job?.id })
  }

  abortDraw () {
    const b = this.bot
    if (!this.drawing) return
    this.drawing = null
    // A RELEASE_USE_ITEM packet would fire. Changing the selected slot
    // instead cancels a bow draw, just like switching tools in the client.
    if (b.heldItem?.name === 'bow') b.setQuickBarSlot((b.quickBarSlot + 1) % 9)
    b.usingHeldItem = false
  }

  async shoot (e, check, designated = '') {
    const b = this.bot
    const bow = bowFor(b)
    const valid = () => this.liveMob(e, false, designated) && b.health > this.cfg.retreat_hp &&
      !this.threat(4) && shot(b, e)
    if (!bow || !b.setQuickBarSlot || !valid() || Date.now() - this.lastShot < 1350) return false
    this.lastShot = Date.now()
    this.lowerShield()
    await this.arm(bow, check)
    check()
    const armed = () => b.heldItem?.name === 'bow' && !reserved(b, b.heldItem) && ordinaryArrow(b)
    const aim = valid()
    if (!aim || !armed()) return false
    await b.lookAt(aim, true)
    check()
    if (!valid() || !armed()) return false
    const drawing = this.drawing = {}
    try {
      b.activateItem()
      for (let i = 0; i < 5; i++) {
        await b.waitForTicks(4)
        check()
        if (drawing !== this.drawing || !armed() || !valid()) return false
      }
      const final = valid()
      if (!final) return false
      await b.lookAt(final, true)
      check()
      const confirm = valid()
      if (drawing !== this.drawing || !confirm || confirm.distanceTo(final) > 0.45 || !armed()) return false
      this.drawing = null
      b.deactivateItem()
      this.lastAttack = Date.now()
      this.attackCooldown = 450
      this.logTool('远射', e.name)
      return true
    } finally {
      if (drawing === this.drawing) this.abortDraw()
    }
  }

  async strike (e, check, hunting = false, designated = '') {
    const b = this.bot
    if (!this.canStrike(e, hunting, designated) || Date.now() - this.lastAttack < this.attackCooldown) return false
    this.lowerShield()
    const choice = weaponFor(b, e.name)
    await this.arm(choice?.item, check, true)
    check()
    if (reserved(b, b.heldItem) || !this.canStrike(e, hunting, designated)) return false
    await b.lookAt(e.position.offset(0, Math.min(e.height * 0.65 || 0.8, 1.45), 0), true)
    check()
    if (reserved(b, b.heldItem) || !this.canStrike(e, hunting, designated)) return false
    b.attack(e)
    this.logTool('近战', e.name)
    this.attackCooldown = choice?.cooldown || 660
    this.lastAttack = Date.now()
    if (this.escort && !hunting) {
      this.escapedAt = 0
      this.battle = { mob: e.name, at: this.lastAttack }
      this.cue('defend', this.lastAttack, { mob: e.name })
    }
    if (b.inventory.slots?.[45]?.name === 'shield' && b.activateItem) {
      b.activateItem(true)
      this.blocking = true
    }
    return true
  }

  async retreat (skills) {
    const b = this.bot
    this.peaceUntil = Date.now() + 20000
    const enemy = this.threat(16)
    if (!enemy) return '已停止追击，附近暂未发现敌怪'
    const next = safeExit(b, enemy, Math.min(8, this.cfg.max_range), this.dead)
    ensure(next && next.distanceTo(enemy.position) > b.entity.position.distanceTo(enemy.position), '未找到安全退路')
    await skills.walk(new G.GoalNear(...tuple(next), 1), 8500)
    return '已后撤至 ' + tuple(b.entity.position).join(' ')
  }

  async fight (skills, step) {
    const b = this.bot
    const hunting = step.op === 'hunt'
    const designated = !skills.job.autonomous && !hunting && step.engage ? step.mob : ''
    if (hunting) ensure(HUNTABLE.has(step.mob), '请明确指定普通猎物')
    const limit = step.op === 'clear' || hunting ? (step.count ?? 1) : 1
    ensure(Number.isSafeInteger(limit) && limit >= 1, '目标数量无效')
    const anchor = b.entity.position.clone()
    const radius = Math.min(14, this.cfg.max_range)
    const seen = new Set()
    const end = skills.job.until
    let deaths = 0, hits = 0, picked = 0
    for (let i = 0; i < limit && Date.now() < end; i++) {
      skills.check()
      const mob = this.threat(radius, b.entity.position, false, e => !seen.has(e) &&
        anchor.distanceTo(e.position) <= radius && e.name !== 'warden' &&
        (e.name !== 'creeper' || designated === 'creeper') && (!step.mob || step.mob === e.name), hunting, designated)
      if (!mob) break
      seen.add(mob)
      if (hunting) skills.job.prey = mob
      const deadline = Math.min(end, Date.now() + 16500)
      const before = hunting && inventory(b)
      const oldItems = hunting && new Set(Object.values(b.entities).filter(e => e.name === 'item'))
      if (!hunting) this.cue('engage', Date.now(), { mob: mob.name })
      let path = false, blocked = 0
      try {
        while (this.liveMob(mob, hunting, designated) && Date.now() < deadline) {
          skills.check()
          ensure(b.health > this.cfg.retreat_hp && !this.threat(6, b.entity.position, true), '需要先避险，停止追击')
          ensure(anchor.distanceTo(mob.position) <= radius && anchor.distanceTo(b.entity.position) <= radius + 1,
            '目标已离开防守区域，不再追赶')
          if (!visible(b, mob)) {
            if (path) { b.pathfinder.setGoal(null); path = false }
            this.lowerShield()
            if (++blocked >= 10) break
            await skills.wait(new Promise(resolve => setTimeout(resolve, 100)), 600)
            continue
          }
          const distance = b.entity.position.distanceTo(mob.position)
          if (!hunting && distance >= 5.5 && bowFor(b) && shot(b, mob)) {
            if (path) { b.pathfinder.setGoal(null); path = false }
            if (await skills.wait(this.shoot(mob, () => skills.check(), designated), 3500)) hits++
          } else if (mob.name === 'creeper') {
            throw new Error('苦力怕距离太近或没有安全射线，保持距离')
          } else if (distance > 2.9) {
            if (!path) {
              this.lowerShield()
              b.pathfinder.setGoal(new G.GoalFollow(mob, 2), true)
              path = true
            }
          } else {
            if (path) { b.pathfinder.setGoal(null); path = false }
            if (Date.now() - this.lastAttack >= this.attackCooldown) {
              if (await skills.wait(this.strike(mob, () => skills.check(), hunting, designated), 3000)) { hits++; blocked = 0 }
              else if (++blocked >= 12) throw new Error('队友或方块挡住攻击路线，已停手')
            }
          }
          await skills.wait(new Promise(resolve => setTimeout(resolve, 100)), 600)
        }
      } finally {
        if (this.job === skills.job) { this.lowerShield(); if (path) b.pathfinder.setGoal(null) }
      }
      ensure(!this.liveMob(mob, hunting, designated) || !visible(b, mob), '目标仍在附近，已到追击时间上限')
      if (this.dead.has(mob)) {
        deaths++
        if (hunting) picked += await this.collectPrey(skills, mob, before, oldItems, anchor, radius)
      }
      this.progress(seen.size, limit, mob.name)
    }
    ensure(seen.size, hunting ? '附近没看到 ' + step.mob : '附近没有符合条件的普通敌怪')
    return '交手 ' + seen.size + ' 只，出手 ' + hits + ' 次，确认死亡 ' + deaths + ' 只' +
      (deaths < seen.size ? '，其余离开视野' : '') +
      (hunting ? (picked ? '，相关物品增加 ' + picked + ' 件' : '，未确认拾取') : '')
  }

  async collectPrey (skills, mob, before, oldItems, anchor, radius) {
    const b = this.bot
    const drops = {
      cow: ['beef', 'cooked_beef', 'leather'], mooshroom: ['beef', 'cooked_beef', 'leather'],
      hoglin: ['porkchop', 'cooked_porkchop', 'leather'], pig: ['porkchop', 'cooked_porkchop'],
      sheep: ['mutton', 'cooked_mutton'], chicken: ['chicken', 'cooked_chicken', 'feather'],
      rabbit: ['rabbit', 'cooked_rabbit', 'rabbit_hide', 'rabbit_foot']
    }
    const match = name => drops[mob.name].includes(name) || (mob.name === 'sheep' && name?.endsWith('_wool'))
    // Server death, item spawn and the inventory update arrive independently.
    await skills.wait(new Promise(resolve => setTimeout(resolve, 280)), 1200)
    skills.check()
    const nearby = Object.values(b.entities).filter(e => e.name === 'item' && e.isValid && !oldItems.has(e) &&
      e.position.distanceTo(mob.position) < 3.5 && e.position.distanceTo(anchor) <= radius &&
      match(e.getDroppedItem?.()?.name) && visible(b, e))
    for (const drop of nearby) {
      skills.check()
      if (!drop.isValid || !visible(b, drop) || this.threat(5) || DANGER.has(b.blockAt(drop.position)?.name)) continue
      try {
        await skills.walk(new G.GoalNear(...tuple(drop.position), 0), 4200)
        await skills.wait(new Promise(resolve => setTimeout(resolve, 320)), 1200)
      } catch {
        skills.check()
        b.pathfinder.setGoal(null)
        break
      }
    }
    return Object.entries(inventory(b)).reduce((n, [item, count]) => n +
      (match(item) ? Math.max(0, count - (before[item] || 0)) : 0), 0)
  }

  react (kind, work) {
    const epoch = this.sequence
    const check = () => ensure(this.ready && epoch === this.sequence && !this.suspended, '动作已过期')
    this.reflex = kind
    void work(check).catch(() => {}).finally(() => {
      if (epoch === this.sequence) {
        this.eating = this.defending = false
        this.reflex = ''
        this.followEntity = null
      }
    })
  }

  cue (kind, now, detail = {}) {
    if (!this.escort || this.suspended || now - (this.lastCue.get(kind) || 0) < 5000) return
    this.lastCue.set(kind, now)
    // Do not let a stale 2.5 s snapshot suppress a reunion or announce safety mid-fight.
    if (['found', 'calm', 'rescue', 'diamond', 'dusk', 'dawn', 'rain', 'journey'].includes(kind)) this.state()
    this.emit('reaction', { ...detail, kind, uuid: this.escort.uuid, player: this.escort.player })
  }

  observeScene (now, target, hostile) {
    const b = this.bot
    if (!this.escort || !target?.isValid || b.entity.position.distanceTo(target.position) > 12 ||
        now - this.lastScene < 4500) return
    this.lastScene = now
    const old = this.scene
    const point = b.entity.position.clone()
    const stock = inventory(b)
    const scene = this.scene = { point, day: b.time?.isDay, rain: b.isRaining,
      diamond: stock.diamond || 0, distance: 0, at: old?.at ?? now }
    if (!old || hostile) return
    // Horizontal travel only, ignore teleports and never chatter on an idle timer.
    const d = Math.hypot(point.x - old.point.x, point.z - old.point.z)
    scene.distance = old.distance + (d > 1 && d < 50 ? d : 0)
    if (scene.diamond > old.diamond) this.cue('diamond', now)
    else if (old.day === true && scene.day === false) this.cue('dusk', now)
    else if (old.day === false && scene.day === true) this.cue('dawn', now)
    else if (old.rain === false && scene.rain === true) this.cue('rain', now)
    else if (scene.distance > 110 && now - scene.at > 100000) {
      scene.at = now; scene.distance = 0
      this.cue('journey', now)
    }
  }

  follow (now, target) {
    const b = this.bot
    const escort = this.escort
    if (!escort) return
    if (!target?.isValid || b.entity.position.distanceTo(target.position) > this.cfg.max_range) {
      if (!escort.lost) {
        this.clearMotion()
        escort.lost = now
        escort.searching = false
        this.cue('lost', now, { last: escort.lastSeen && tuple(escort.lastSeen) })
        const seconds = this.cfg.follow_memory ?? 90
        this.emit('notice', { text: '跟随目标暂时不可见，原地等候' + (seconds ? ' ' + seconds + ' 秒' : '') })
      } else if (this.cfg.follow_memory !== 0 && now - escort.lost > (this.cfg.follow_memory ?? 90) * 1000) { this.escort = null; this.emit('notice', { text: '等待超时，结束跟随' }) }
      return
    }
    const reunited = !!escort.lost
    escort.lost = 0
    escort.searching = false
    if (reunited) this.cue('found', now)
    const distance = b.entity.position.distanceTo(target.position)
    const crossing = separation(b, target)
    const range = crossing ? 0 : this.cfg.follow_distance
    if (crossing || distance > range + 1) {
      if (!this.lastPosition || this.lastPosition.distanceTo(b.entity.position) > 0.7) {
        this.lastPosition = b.entity.position.clone()
        this.stillSince = now
      }
      const stuck = now - this.stillSince > 2800 && now - this.lastPath > 2600
      if (target !== this.followEntity || !b.pathfinder.goal || stuck || this.crossing !== crossing) {
        // Replan instead of jumping blindly at a closed door or a hazardous ledge.
        if (stuck) this.stillSince = now
        const moves = crossing === 'room' ? this.buildMoves : this.travelMoves
        if (moves && b.pathfinder.movements !== moves) b.pathfinder.setMovements(moves)
        this.crossing = crossing
        b.pathfinder.setGoal(new G.GoalFollow(target, range), true)
        this.followEntity = target
        this.lastPath = now
      }
    } else if (distance <= range + 0.25) {
      if (this.followEntity) this.clearMotion()
      if (now - this.lastLook > 1350) {
        this.lastLook = now
        void b.lookAt(target.position.offset(0, 1.4, 0), false).catch(() => {})
      }
    }
  }

  tick () {
    const now = Date.now()
    const b = this.bot
    if (!this.ready || !b.entity || !b.isAlive) return
    if (now - this.lastState >= 2500) this.state()
    if (this.suspended || b.isSleeping || b.vehicle || ++this.tickN % 2) return
    if (this.job && now >= this.job.until) this.cancel('任务超时', false)
    const pos = b.entity.position
    const companion = this.escort && findPlayer(b, this.escort.player)
    const friend = companion && uuidOf(companion.uuid) === this.escort.uuid ? companion.entity : null
    for (const e of Object.values(b.entities)) observeApproach(b, e, now, friend)
    const urgent = this.threat(6, pos, true)
    const hostile = urgent || this.threat(9)
    const hp = b.health
    const burning = b.entity.isInLava || DANGER.has(b.blockAt(pos)?.name) ||
      DANGER.has(b.blockAt(pos.offset(0, -0.1, 0))?.name)
    const drowning = b.entity.isInWater && (b.oxygenLevel ?? 20) < 12
    const crowded = hostile && surrounded(b, this.dead)
    const dangerous = burning || drowning || urgent || crowded || (hostile && hp <= this.cfg.retreat_hp)
    if (dangerous) {
      if (now - this.lastExit > 1450) {
        this.cancel('遇到危险，已中断任务并避险', false)
        this.lastExit = now
        this.escapeUntil = now + 2400
        this.escapedAt = this.escort ? now : 0
        this.battle = this.attacker = null
        this.cue('danger', now, { mob: hostile?.name, reason: drowning ? 'water' : burning ? 'heat' : urgent ? 'mob' : 'health' })
        this.reflex = drowning ? '上浮' : burning ? '脱离火源' : '避险'
        if (crowded) this.emit('notice', { text: '多方向遭遇敌怪，先撤出包围' })
        const point = safeExit(b, hostile, Math.min(8, this.cfg.max_range), this.dead)
        if (point) b.pathfinder.setGoal(new G.GoalNear(...tuple(point), 1))
      }
      if (drowning || burning) { b.setControlState('jump', true); this.oxygenJump = true }
      return
    }
    if (this.oxygenJump) { b.setControlState('jump', false); this.oxygenJump = false }
    if (now < this.escapeUntil) return
    if (this.escapeUntil) { this.clearMotion(); this.escapeUntil = 0; this.reflex = '' }
    if (this.blocking && now - this.lastAttack >= this.attackCooldown - 80) this.lowerShield()
    if (this.defending || this.eating) return
    const op = this.job?.actions[this.job.index].op
    if (this.job?.autonomous && this.escort && this.escort.mode !== 'nearby') {
      const player = findPlayer(b, this.escort.player)
      if (!player?.entity?.isValid || uuidOf(player.uuid) !== this.escort.uuid ||
          pos.distanceTo(player.entity.position) > Math.max(12, this.cfg.follow_distance + 4)) {
        this.cancel('队友走远，结束自主行动并跟上', false)
      }
    }
    if (this.job && ['attack', 'clear', 'retreat'].includes(op)) return
    const p = this.escort && findPlayer(b, this.escort.player)
    const samePlayer = p && uuidOf(p.uuid) === this.escort.uuid && this.escort.dimension === b.game.dimension
    const partner = samePlayer ? p.entity : null
    const inRange = partner?.isValid && pos.distanceTo(partner.position) <= this.cfg.max_range
    const target = inRange && (this.escort?.mode !== 'nearby' || visible(b, partner)) ? partner : null
    if (this.escort?.mode === 'nearby' && (!target || now >= this.escort.until || pos.distanceTo(target.position) > 12)) {
      this.escort = this.scene = this.battle = this.attacker = null
      this.escapedAt = 0
      this.state()
    }
    if (target && this.escort) {
      if (visible(b, target)) {
        this.escort.lastSeen = target.position.floored()
        this.escort.seenAt = now
      }
      if (this.escort.searching) { this.clearMotion(); this.escort.searching = false }
    }
    const guarding = (this.escort?.mode === 'guard' || (this.escort?.mode === 'follow' && this.cfg.auto_defend && hp > this.cfg.retreat_hp + 2)) && target?.isValid
    const imminent = guarding && this.threat(6, target.position, true)
    if (imminent) {
      this.cue('warning', now, { mob: imminent.name })
      if (this.pursuing || this.followEntity) this.clearMotion()
      if (!hostile || ['creeper', 'warden'].includes(hostile.name)) return
    }
    const ordinary = e => e !== this.job?.prey && !['creeper', 'warden'].includes(e.name)
    if (this.attacker && (now > this.attacker.until || !this.liveMob(this.attacker.entity))) this.attacker = null
    const recent = this.attacker?.entity
    // Self-defence never chases. A guard only closes on threats to the protected player.
    const close = this.threat(3, pos, false, ordinary)
    const guarded = !imminent && guarding && pos.distanceTo(target.position) < 12 &&
      ((recent && ordinary(recent) && target.position.distanceTo(recent.position) <= 5 && visible(b, recent))
        ? recent : this.threat(5, target.position, false, ordinary))
    const danger = (guarded && guarded === recent && hp > this.cfg.retreat_hp + 2) ? guarded : close || guarded
    if (!guarded || this.pursuit?.entity !== guarded) this.pursuit = null
    if (!close && !imminent && (this.cfg.auto_defend || guarding) && now >= this.peaceUntil &&
        now - this.lastShot >= 1350 && (!this.job || guarded) && bowFor(b)) {
      const ranged = guarded || this.threat(14, pos, false, e =>
        ['skeleton', 'stray', 'bogged', 'pillager', 'blaze', 'ghast', 'creeper'].includes(e.name))
      if (ranged && shot(b, ranged)) {
        if (this.job) this.cancel('正在防御，原任务已中断', false)
        this.clearMotion()
        this.defending = true
        this.react('远程防御', check => this.shoot(ranged, check))
        return
      }
    }
    if (danger && now >= this.peaceUntil && (this.cfg.auto_defend || guarding)) {
      const d = pos.distanceTo(danger.position)
      if (d <= 3 || (guarded && d < 10)) {
        if (this.job) this.cancel('正在防御，原任务已中断', false)
        if (d > 2.9 && danger === guarded) {
          if (!this.pursuit) this.pursuit = { entity: danger, since: now }
          // Give up a blocked chase and return to the companion before trying again.
          if (now - this.pursuit.since > 8000) {
            if (this.pursuing) this.clearMotion()
            if (now - this.pursuit.since > 16000) this.pursuit = null
            this.follow(now, target)
            return
          }
          if (this.pursuing !== danger || now - this.lastPath > 900) {
            b.pathfinder.setGoal(new G.GoalFollow(danger, 2), true)
            this.lastPath = now
            this.followEntity = null
            this.pursuing = danger
          }
          return
        }
        if (this.pursuing || this.followEntity) this.clearMotion()
        if (now - this.lastAttack >= this.attackCooldown && this.canStrike(danger)) {
          this.clearMotion()
          this.defending = true
          this.react('防御', check => this.strike(danger, check))
        }
        return
      }
    }
    if (this.pursuing) this.clearMotion()
    if (this.job) return
    if (!hostile && this.previousHand && now - this.lastAttack > 1250) {
      this.defending = true
      this.react('恢复工具', check => this.restoreHand(check))
      return
    }
    if (this.cfg.auto_eat && b.food <= (hp < 16 ? 17 : 14) && now - this.lastEat > 6500 && !hostile) {
      const item = food(b)
      if (item) {
        this.lastEat = now
        this.clearMotion()
        this.eating = true
        this.react('进食', async check => { await b.equip(item, 'hand'); check(); await b.consume() })
        return
      }
      if (b.food <= 6 && target && pos.distanceTo(target.position) < 12) this.cue('hungry', now)
    }
    if (this.escapedAt && now - this.escapedAt > 60000) this.escapedAt = 0
    if (this.escapedAt && !hostile && hp > this.cfg.retreat_hp && !this.battle &&
        target && !this.escort.lost && pos.distanceTo(target.position) < 8 && now - this.escapedAt > 20000) {
      this.escapedAt = 0
      this.cue('rescue', now)
    }
    if (this.battle && !hostile && now - this.battle.at > 3800) {
      if (target?.isValid && pos.distanceTo(target.position) < 18 && now - this.battle.at < 30000) {
        this.cue('calm', now, { mob: this.battle.mob })
      }
      this.battle = null
    }
    if (!hostile) glance(b, now)
    this.observeScene(now, target, hostile)
    if (this.escort?.mode === 'nearby') return
    // A turn around a corner is common. Check the last visible location briefly,
    // without tracking through walls, changing dimensions or following a replacement account.
    const e = this.escort
    if (!target && samePlayer && !partner?.isValid && e?.lastSeen && !e.lost &&
        (e.searching ? now < e.searchUntil : now - e.seenAt < 6500) &&
        pos.distanceTo(e.lastSeen) <= this.cfg.max_range && pos.distanceTo(e.lastSeen) > 1.8) {
      if (!e.searching || (!b.pathfinder.goal && now - this.lastPath > 1200)) {
        if (!e.searching) e.searchUntil = now + Math.max(6500, pos.distanceTo(e.lastSeen) * 450)
        this.lastPath = now
        this.clearMotion()
        b.pathfinder.setGoal(new G.GoalNear(...tuple(e.lastSeen), 1))
        e.searching = true
      }
      return
    }
    this.follow(now, target)
  }
}
module.exports = { Controller, safeExit }
