'use strict'

const { findPlayer, uuidOf, visible } = require('./safety')

// Public Java packets contain no reliable thrower field. Correlate only new drops
// beside us during the toss, and report what we saw, not ownership or inventory.
function watchDelivery (bot, target, name, count) {
  const player = Object.values(bot.players).find(p => p.entity === target)
  const uuid = uuidOf(player?.uuid)
  const start = bot.entity.position.clone()
  const until = Date.now() + 1500
  const candidates = new Map()
  const matched = new Map()
  let total = 0, collected = 0, other = false, ambiguous = false
  let complete
  const finished = new Promise(resolve => { complete = resolve })
  const spawn = e => {
    if (Date.now() > until || candidates.size >= 16 || !['item', 'Item', 'item_stack'].includes(e?.name)) return
    if (e.position?.distanceTo(start.offset(0, 1.25, 0)) <= 1.45) candidates.set(e.id, e)
  }
  const identify = e => {
    if (Date.now() > until || candidates.get(e?.id) !== e || matched.has(e.id)) return
    let stack
    try { stack = e.getDroppedItem?.() } catch { return }
    if (stack?.name !== name || !Number.isSafeInteger(stack.count) || stack.count < 1) return
    total += stack.count
    if (total > count) { ambiguous = true; complete(); return }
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
module.exports = { watchDelivery }
