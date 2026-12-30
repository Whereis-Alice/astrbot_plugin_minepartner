'use strict'

const { beginProduct, endProduct, gains, identity, reservations, reservedCount, withdrawal } = require('./products')
const { findPlayer, uuidOf, visible, ensure } = require('./safety')
const { effectsOf } = require('./equipment')

function worth (bot, i) {
  const named = i.customName || i.customLore || i.componentMap?.has('custom_name')
  return (named ? 100000 : 0) + Object.keys(effectsOf(bot, i)).length * 1000 +
    (i.maxDurability ? 1 - (i.durabilityUsed || 0) / i.maxDurability : 0)
}

function selectStacks (bot, s, items = bot.inventory.items()) {
  const lot = s.product && reservations.get(bot)?.get(s.product)
  if (s.product) ensure(lot?.delta && lot.item === s.item && lot.dimension === bot.game.dimension,
    '无法核对新制物品，请检查背包后重新指定')
  const current = lot && gains(bot, lot)
  const available = new Map(lot?.delta)
  for (const [key, n] of available) available.set(key, Math.min(n, current.delta.get(key) || 0))
  const preferred = i => lot?.slots.find(x => x.slot === i.slot && x.key === identity(i))
  const candidates = items.filter(i => i.name === s.item && Number.isInteger(i.slot))
    .filter(i => {
      if (lot) return !!preferred(i)
      if (s.select === 'worn') return i.durabilityUsed > 0
      if (s.select === 'plain') return Object.keys(effectsOf(bot, i)).length === 0
      if (s.select === 'enchanted') return Object.keys(effectsOf(bot, i)).length > 0
      if (s.select) return effectsOf(bot, i)[s.select] > 0
      return true
    }).sort((a, b) => worth(bot, a) - worth(bot, b) || b.count - a.count)
  const rows = []
  let left = s.count, pending = 0
  for (const i of candidates) {
    const key = identity(i)
    let free = i.count
    if (lot) {
      const live = current.slots.find(r => r.slot === i.slot && r.key === key)
      free = Math.min(free, preferred(i).gained, live?.gained || 0, available.get(key) || 0)
    } else if (s.op !== 'take') {
      const held = reservedCount(bot, i, inventorySlot(bot, s, i.slot))
      pending += held
      free -= held
    }
    const count = Math.min(left, free)
    if (count <= 0) continue
    rows.push({ key, slot: i.slot, count, size: i.count })
    if (lot) available.set(key, available.get(key) - count)
    left -= count
    if (!left) break
  }
  if (left && pending) ensure(false, '部分指定物品正在等待交付，其他库存不足')
  ensure(left === 0, lot ? '新制物品已变化，不会改用旧装备，请核对背包' : '背包中缺少指定物品')
  return rows
}

function inventorySlot (bot, s, slot) {
  if (s.op !== 'store' || !Number.isInteger(bot.currentWindow?.inventoryStart)) return slot
  return (bot.inventory.inventoryStart ?? 9) + slot - bot.currentWindow.inventoryStart
}

async function tossSelected (skills, s, rows, target, receipt) {
  const b = skills.bot
  let account
  for (const { key, slot, count, size } of rows) {
    // Mode 4 drops directly from the checked slot without using the cursor.
    for (let n = 0; n < count; n++) {
      skills.check()
      const i = b.inventory.slots[slot]
      ensure(!b.currentWindow && !b.inventory.selectedItem && i && identity(i) === key && i.count === size - n,
        '交付槽位已变化，请先核对背包')
      const p = findPlayer(b, s.player)
      ensure(p?.entity === target && (!s.uuid || uuidOf(p.uuid) === uuidOf(s.uuid)) &&
        visible(b, target) && target.position.distanceTo(b.entity.position) <= 3, '接收人走远或被遮挡')
      // Keep the reservation if the player walked away before the first click.
      account ??= withdrawal(b, s.product)
      receipt?.throwing()
      await skills.wait(b.clickWindow(slot, count === size ? 1 : 0, 4))
      if (count === size) break
    }
    account({ key, slot, count, size })
  }
}

// Public Java packets contain no reliable thrower field. Correlate only new drops
// beside us during the toss, and report what we saw, not ownership or inventory.
function watchDelivery (bot, target, name, count, expected = null) {
  const player = Object.values(bot.players).find(p => p.entity === target)
  const uuid = uuidOf(player?.uuid)
  const start = bot.entity.position.clone()
  let until = Date.now() + 1500
  const capacity = 16 + (expected || []).reduce((n, r) => n + (r.count === r.size ? 1 : r.count), 0)
  const candidates = new Map()
  const matched = new Map()
  const seen = new Set()
  const outstanding = new Map()
  for (const row of expected || []) outstanding.set(row.key, (outstanding.get(row.key) || 0) + row.count)
  let total = 0, collected = 0, other = false, ambiguous = false
  let complete
  const finished = new Promise(resolve => { complete = resolve })
  const spawn = e => {
    if (Date.now() > until || candidates.size >= capacity || !['item', 'Item', 'item_stack'].includes(e?.name)) return
    if (e.position?.distanceTo(start.offset(0, 1.25, 0)) <= 1.45) candidates.set(e.id, e)
  }
  const identify = e => {
    if (Date.now() > until || candidates.get(e?.id) !== e || seen.has(e.id)) return
    let stack
    try { stack = e.getDroppedItem?.() } catch { return }
    if (stack?.name !== name || !Number.isSafeInteger(stack.count) || stack.count < 1) return
    if (expected) {
      const key = identity(stack)
      if (!outstanding.has(key)) return
      if (outstanding.get(key) < stack.count) { ambiguous = true; complete(); return }
      outstanding.set(key, outstanding.get(key) - stack.count)
    }
    total += stack.count
    if (total > count) { ambiguous = true; complete(); return }
    seen.add(e.id)
    matched.set(e.id, stack.count)
  }
  const collect = packet => {
    const n = matched.get(packet.collectedEntityId)
    if (!n) return
    matched.delete(packet.collectedEntityId)
    if (packet.pickupItemCount !== n) { ambiguous = true; complete(); return }
    const now = findPlayer(bot, player?.username)
    if (!uuid || !now || uuidOf(now.uuid) !== uuid || now.entity !== target ||
        !target.isValid || !visible(bot, target) || target.position.distanceTo(start) > 5) return
    if (packet.collectorEntityId !== target.id) other = true
    else collected += n
    if (collected === count || other) complete()
  }
  bot.on('entitySpawn', spawn)
  bot.on('itemDrop', identify)
  bot._client.on('collect', collect)
  let timer
  return {
    throwing () { until = Date.now() + 1500 },
    get proof () {
      if (ambiguous || other || collected !== count) return null
      return { op: 'give', player: player.username, uuid, item: name, count: collected }
    },
    async wait () {
      timer = setTimeout(complete, 2450)
      await finished
      if (!ambiguous && other) return '有其他拾取者，未确认交给目标'
      if (!ambiguous && collected === count) return '看到 ' + player.username + ' 拾取了对应物品 ×' + count
      return '未确认对方拾取'
    },
    close () {
      clearTimeout(timer)
      complete()
      bot.off('entitySpawn', spawn)
      bot.off('itemDrop', identify)
      bot._client.off('collect', collect)
    }
  }
}
module.exports = { beginProduct, endProduct, inventorySlot, selectStacks, tossSelected, watchDelivery }
