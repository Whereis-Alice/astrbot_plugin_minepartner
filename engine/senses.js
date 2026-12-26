'use strict'

const { clean, validName, uuidOf, findPlayer } = require('./safety')
const CHANNEL = 'minepartner:chat'

// Never infer privileges, private recipients or UUIDs from a formatted string.
function attachChat (bot, config, send) {
  const recent = new Map()
  function chat (player, text, dm, trusted, source) {
    if (!player || !validName(player.username) || player.username === bot.username) return
    text = clean(text, 300)
    if (!text || text.startsWith('[QQ]') || text.startsWith('【QQ】')) return
    const uuid = trusted ? uuidOf(player.uuid) : ''
    const key = [player.username, text, dm].join('/')
    const now = Date.now()
    if (now - (recent.get(key) || 0) < 1500) return
    if (recent.size >= 256) recent.delete(recent.keys().next().value)
    recent.set(key, now)
    send('chat', { player: player.username, text, private: dm, uuid, source })
  }
  bot._client.on('playerChat', packet => {
    if (!packet.sender) return
    const uuid = uuidOf(packet.sender)
    const player = Object.values(bot.players).find(p => uuidOf(p.uuid) === uuid)
    const id = packet.type?.chatType ?? packet.type
    const kind = bot.registry.chatFormattingById?.[id]?.name
    if (kind === 'minecraft:msg_command_incoming') chat(player, packet.plainMessage, true, true, 'whisper')
    if (!packet.targetName && (kind === 'minecraft:chat' || (!kind && id === 0))) {
      chat(player, packet.plainMessage, false, true, 'player')
    }
  })
  if (config.legacy_chat) {
    bot.on('messagestr', (line, pos, obj, sender) => {
      if (sender || pos === 'game_info') return
      const m = clean(line, 360).match(/^(?:\[[^\]]{1,24}\]\s*){0,3}(?:<([a-zA-Z0-9_]{1,16})>|([a-zA-Z0-9_]{1,16})\s*[:：»])\s*(.+)$/)
      if (!m) return
      const p = findPlayer(bot, m[1] || m[2])
      if (p) chat(p, m[3], false, false, 'formatted')
    })
  }
  if (config.paper_channel) {
    bot.once('spawn', () => {
      bot._client.writeChannel('minecraft:register', [CHANNEL])
    })
    bot._client.on('custom_payload', packet => {
      if (packet.channel !== CHANNEL || !Buffer.isBuffer(packet.data) || packet.data.length > 2048) return
      const [kind, uuid, name, body] = packet.data.toString('utf8').split('\n', 4)
      if (!['chat', 'dm'].includes(kind) || !body || !uuid) return
      const player = findPlayer(bot, name)
      if (player && uuidOf(player.uuid) === uuidOf(uuid)) chat(player, body, kind === 'dm', true, 'paper')
    })
  }
}
module.exports = { attachChat, CHANNEL }
