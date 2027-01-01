'use strict'

const $ = id => document.getElementById(id)
const api = window.AstrBotPluginView || window.AstrBotPluginPage
const icons = {
  list: 'M3 6l2 2 4-5M12 6h9M3 14l2 2 4-5m3 3h9M4 21h3m5 0h9',
  chart: 'M3 4v17h18M8 16v-5m5 5V4m5 12V8',
  save: 'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  compass: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM16.5 7.5l-3 6-6 3 3-6Z',
  server: 'M4 3h16a1 1 0 0 1 1 1v5H3V4a1 1 0 0 1 1-1ZM3 15h18v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1ZM6 6h.1M6 18h.1M12 9v6',
  spark: 'M10 4c.5 6 2 7.5 8 8-6 .5-7.5 2-8 8-.5-6-2-7.5-8-8 6-.5 7.5-2 8-8ZM19 2v5m-2.5-2.5h5M19 17v4m-2-2h4',
  box: 'M12 2l9 5v10l-9 5-9-5V7ZM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5',
  chat: 'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 4V6a2 2 0 0 1 2-2ZM7 9h10M7 13h6',
  shield: 'M12 2 3 6v6q0 6 9 10 9-4 9-10V6ZM8 12l3 3 5-6',
  square: 'M5 5h14v14H5Z', play: 'M6 4l14 8-14 8Z', arrow: 'M4 12h16m-6-6 6 6-6 6',
  heart: 'M12 21 3.8 13a6 6 0 0 1 8.2-8 6 6 0 0 1 8.2 8Z',
  bag: 'M8 7V5a4 3 0 0 1 8 0v2M5 21V10a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v11ZM5 14h14M9 14v2M2 13v6m20-6v6',
  clock: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 6v6l4 2',
  pin: 'M20 10q0 5-8 12-8-7-8-12a8 8 0 0 1 16 0ZM15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  food: 'M4 3v6q4 6 8 0V3M8 3v18M20 3q-6 0-5 11h5V3v18',
  rotate: 'M3 11a9 9 0 1 1 2 7M3 4v7h7'
}
const groups = {
  server: 'transport forge_route auth host port username version view_distance relay_port paper_channel legacy_chat auto_connect reconnect',
  chat: 'private_public_mode',
  brain: 'alias persona worldtree_mode worldtree_visitors visitor_chat companion_mode autonomy_mode autonomy_interval followup_seconds followup_turns scene_interval scene_calls_hour max_calls_hour local_survival goal_assist chat_provider visitor_provider scene_provider autonomy_provider goal_provider plan_provider build_provider replan_provider model_timeout scene_timeout fallback_provider routine_fallback_provider max_reply_tokens history_lines memory_minutes allow_replan native_tool native_snapshot official_push',
  rules: 'follow_distance follow_memory retreat_hp max_range max_blocks auto_eat auto_defend allow_dig allow_build allow_path_dig allow_path_build allow_storage allow_commands confirm_commands command_mode command_types report_tasks log_days'
}
const replies = {
  public: '在公屏喊旅伴的名字，再说「跟着我」，旅伴会跟上并在公屏回答。采用独立的游戏记录，不读取 QQ 私聊称呼、聊天或地标。',
  whisper: '在公屏点名也能安排任务。旅伴会参考你的专属私聊记录，答复和任务结果只发游戏私信。只有点名的请求会进入 QQ 私聊记录。',
  visitor: '公屏点名只按访客聊天，关掉访客聊天后公屏不回复。想安排任务，请用 /msg 游戏名 跟着我。'
}
const options = { off: '关闭', follow: '跟随世界树设定和模型', context: '只用设定，保留模型分工', assist: '智能同行', survival: '自由生存', whitelist: '白名单', blacklist: '黑名单', quiet: '安静', natural: '自然', lively: '活跃', local: '本地引擎 · AstrBot 主机', connector: '内网连接器 · 电脑', forge: 'Forge 1.20.1 · 服务端伙伴', offline: '离线账号', microsoft: '微软正版账号', tiny: '极小', short: '较小', normal: '普通' }
const labels = { prospect: '开矿道找矿', exit: '出屋', organize: '整理背包', obtain: '备齐物品', enter: '进屋', bedspawn: '设置重生点', seek: '寻找目标', door: '安装门', hunt: '狩猎', nearby: '在身边', clear: '清理敌怪', retreat: '撤退', disengage: '脱战', revisit: '重访地点', contents: '查看箱子', store: '存入', take: '取出', smelt: '烧炼', jump: '跳跃', wait: '等待', face: '注视', pickup: '拾取', ride: '乘坐', dismount: '下车', wake: '起床', use: '使用物品', activate: '使用开关', interact: '交互', command: '发送指令', gear: '整备', equip: '装备', follow: '跟随', guard: '护卫', attack: '战斗', collect: '采集', place: '放置', go: '移动', build: '建造', design: '定制施工', give: '交付', craft: '合成', make: '连锁合成', prepare: '备料', eat: '进食', sleep: '睡眠', dig: '挖掘', come: '靠近', wave: '挥手', dance: '跳舞', fish: '钓鱼', look: '看向', tend: '农作' }
const blueprints = { cabin: '林间小屋', pavilion: '观景亭', camp: '营地', bridge: '木桥', tower: '瞭望塔', wall: '城墙' }
labels.obtain = '备齐物资'
labels.supply = '自动备齐建材'
const materials = { oak_log: ['橡木原木', '#93663f'], oak_planks: ['橡木木板', '#c8985a'], cobblestone: ['圆石', '#808e97'], glass: ['玻璃', '#92e3df'], stone_bricks: ['石砖', '#9ba7ac'], oak_fence: ['橡木栅栏', '#bb7f46'] }
const roles = { visitor: 'MC 访客对话', autonomy: '自主决策', scene: '主动发言判断', lines: '角色台词', command: '指令建议', chat: '指定对话', game: '游戏对话', plan: '任务规划', build: '建筑设计', replan: '失败重规划' }
let current = 'home', selected = 'cabin', rotation = 2, slice = 6, state, config, timer, roomCache, busy = false, pending = false, epoch = 0, stale = false
const dirty = new Set()
let editingProfile = null
roles.goal = '待办拆解'
roles.detour = '待办纠错'
function el (tag, text, cls) {
  const x = document.createElement(tag)
  if (text != null) x.textContent = String(text)
  if (cls) x.className = cls
  return x
}
function icon (name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('viewBox', '0 0 24 24')
  svg.setAttribute('aria-hidden', 'true')
  const path = document.createElementNS(svg.namespaceURI, 'path')
  path.setAttribute('d', icons[name])
  svg.append(path)
  return svg
}
function btn (name, fn, cls = '') {
  const node = el('button', name, cls)
  node.type = 'button'
  node.onclick = fn
  return node
}
function div (cls, ...nodes) { const x = el('div', null, cls); x.append(...nodes); return x }
function line (left, right) { return div('line', typeof left === 'string' ? el('span', left) : left, typeof right === 'string' ? el('strong', right) : right) }
function blank (text, picture = false) {
  const x = div('blank', el('span', text))
  if (picture) { const img = el('img'); img.src = './scout.png'; img.alt = ''; x.prepend(img) }
  return x
}
function toast (text, fail = false) {
  clearTimeout(timer)
  $('toast').textContent = text
  $('toast').classList.toggle('fail', fail)
  $('toast').hidden = false
  timer = setTimeout(() => { $('toast').hidden = true }, fail ? 5400 : 2700)
}
function ask (title, message, confirm = '确认', secret = '') {
  if ($('dialog').open) return Promise.resolve(false)
  $('dialogTitle').textContent = title
  $('dialogText').textContent = message
  $('confirm').textContent = confirm
  $('secret').value = secret
  $('secret').rows = secret.includes('\n') ? 9 : 2
  $('secret').setAttribute('aria-label', secret.includes('\n') ? 'Forge 配对配置' : '连接器密钥')
  $('secret').hidden = !secret
  $('cancel').hidden = Boolean(secret)
  $('dialog').showModal()
  if (secret) $('secret').select()
  return new Promise(resolve => {
    let accepted = false
    $('dialog').onclose = () => {
      $('secret').value = ''
      $('dialog').onclose = null
      resolve(accepted)
    }
    $('confirm').onclick = () => { accepted = true; $('dialog').close() }
    $('cancel').onclick = () => $('dialog').close()
  })
}
function nav (name) {
  current = name
  for (const section of document.querySelectorAll('main > section')) section.hidden = section.id !== name
  for (const b of document.querySelectorAll('nav button')) {
    if (b.dataset.page === name) b.setAttribute('aria-current', 'page')
    else b.removeAttribute('aria-current')
  }
  if (name === 'build') draw()
  if (name === 'report') loadReport()
  if (name === 'history') syncHistory()
  window.scrollTo(0, 0)
}
function select (values, value) {
  const x = el('select')
  for (const [id, title] of Object.entries(values)) x.add(new Option(title, id))
  x.value = value
  return x
}
function renderForm (id) {
  const form = $(id + 'Form')
  const keys = groups[id].split(' ')
  form.replaceChildren()
  const notice = el('small', '')
  const preset = id === 'server' && editingProfile
  if (id === 'server') {
    $('serverHeading').textContent = preset ? (preset.name ? '编辑服务器' : '新增服务器') : '当前连接与账号'
    if (preset) {
      const label = el('label', '服务器名称', 'wide')
      const name = el('input')
      Object.assign(name, { id: 'profile', maxLength: 20, value: preset.name, placeholder: '如 家里的生存服', required: true })
      label.append(name, el('small', '保存只会更新列表。可以先录入多个服务器，再从列表选择。'))
      form.append(label)
    }
  }
  for (const k of keys) {
    if (k === 'allow_dig') {
      form.append(div('wide formHeading row between', el('span', '行动权限'), btn('全部开启', () => {
        for (const name of ['allow_dig', 'allow_build', 'allow_path_dig', 'allow_path_build', 'allow_storage', 'allow_commands']) {
          form.elements.namedItem(name).checked = true
        }
        form.oninput()
      }, 'link')))
    }
    const heading = { companion_mode: '同行时怎样聊天', chat_provider: '模型分工', model_timeout: '等待时间与备用模型', max_reply_tokens: '回复与记忆', native_tool: 'QQ 自然聊天' }[k]
    if (heading) form.append(el('h3', heading, 'wide formHeading'))
    if (k === 'scene_calls_hour') {
      const unlimited = () => {
        for (const name of ['scene_calls_hour', 'max_calls_hour', 'max_reply_tokens']) {
          const field = form.elements.namedItem(name)
          field.value = config.schema[name].default
          field.dispatchEvent(new Event('input', { bubbles: true }))
        }
      }
      form.append(div('wide formHeading row between', el('span', '调用次数与输出'),
        btn('恢复不限', unlimited, 'link')))
    }
    const spec = config.schema[k]
    const value = preset ? (preset.values[k] ?? config.settings[k]) : config.settings[k]
    let input
    if (spec.options) {
      input = select(Object.fromEntries(spec.options.map((v, i) => [v, options[v] || spec.labels?.[i] || v])), value)
    } else if (spec._special) {
      const list = k === 'persona' ? config.personas : config.providers
      const fallback = k === 'fallback_provider' ? '关闭备用模型' : k === 'routine_fallback_provider' ? '沿用通用备用' : ['scene_provider', 'visitor_provider'].includes(k) ? '跟随角色对话' : ['build_provider', 'replan_provider', 'autonomy_provider', 'goal_provider'].includes(k) ? '跟随任务规划' : '跟随当前会话'
      const values = Object.fromEntries([['', fallback], ...list.map(v => [v, v])])
      if (value && !Object.hasOwn(values, value)) values[value] = value + '（未加载）'
      input = select(values, value)
    } else {
      input = el('input')
      input.type = spec.type === 'int' ? 'number' : spec.type === 'bool' ? 'checkbox' : 'text'
      if (input.type === 'checkbox') input.checked = value
      else input.value = value
      if (input.type === 'number') {
        Object.assign(input, spec.slider || { min: spec.min, step: 1 })
        input.required = true
        input.oninput = () => input.setCustomValidity(input.value && !Number.isSafeInteger(input.valueAsNumber) ? '请输入浏览器可精确表示的整数' : '')
      }
      if (k === 'username') {
        input.required = true
        input.pattern = '[A-Za-z0-9_]{1,16}'
        input.title = spec.hint
        input.oninput = () => input.setCustomValidity(input.validity.patternMismatch || !input.value ? spec.hint : '')
        input.oninput()
      }
      if (k === 'alias') input.placeholder = '留空，沿用人设与游戏名'
      if (k === 'version') input.placeholder = '自动识别'
      if (k === 'host') { input.required = true; input.placeholder = 'mc.example.org' }
    }
    input.name = k
    if (k === 'auth') input.required = true
    const label = el('label', null, spec.type === 'bool' ? 'toggle' : ['command_types', 'companion_mode', 'private_public_mode', 'fallback_provider'].includes(k) ? 'wide' : '')
    const title = el('span', spec.description)
    if (spec.hint && spec.type === 'bool') title.append(el('small', spec.hint))
    if (spec.type === 'bool') label.append(input, title)
    else {
      label.append(title, input)
      if (k === 'private_public_mode') {
        const tip = el('small', replies[value])
        tip.setAttribute('aria-live', 'polite')
        input.onchange = () => { tip.textContent = replies[input.value] }
        label.append(tip)
      } else if (spec.hint && (!spec._special || ['persona', 'fallback_provider', 'routine_fallback_provider', 'chat_provider', 'goal_provider'].includes(k))) label.append(el('small', spec.hint))
    }
    form.append(label)
  }
  if (id === 'server') {
    const field = key => form.elements.namedItem(key)
    let original = [field('auth').value, field('version').value]
    const note = el('small', '仅用于独立 Forge 1.20.1 服。游戏名须与服内角色一致。首次使用请先保存设置，再生成配对配置。', 'wide forgeNote')
    form.prepend(note)
    const toggleForge = () => {
      const forge = field('transport').value === 'forge'
      note.hidden = !forge
      if (forge) {
        const route = field('forge_route').value
        note.textContent = {
          pc: '电脑分别连接 AstrBot 和游戏服，无需家庭公网地址。保存后下载服主和电脑各自的配对文件。',
          host: '由 AstrBot 所在主机直接连接游戏服。保存后下载服主的配对文件，加入时建立连接。',
          reverse: '游戏服主动连接 AstrBot。需要从游戏服可达的 WSS 入口，同机可用回环地址。'
        }[route]
      }
      const username = field('username').closest('label')
      username.querySelector('span').textContent = forge ? '伙伴游戏名' : config.schema.username.description
      username.querySelector('small').textContent = forge ? '自定 1–16 位字母、数字或下划线。同服名称不能重复，改名会使用另一份存档。' : config.schema.username.hint
      field('forge_route').closest('label').hidden = !forge
      field('relay_port').closest('label').hidden = forge && field('forge_route').value === 'host'
      field('transport').closest('label').classList.toggle('wide', forge)
      for (const key of ['auth', 'version', 'paper_channel', 'legacy_chat', 'view_distance']) {
        field(key).closest('label').hidden = forge
      }
      if (forge) {
        if (!field('auth').closest('label').dataset.forge) original = [field('auth').value, field('version').value]
        field('auth').value = 'offline'
        field('version').value = '1.20.1'
      } else if (field('auth').closest('label').dataset.forge) {
        field('auth').value = original[0]
        field('version').value = original[1]
      }
      field('auth').closest('label').dataset.forge = forge ? '1' : ''
    }
    field('transport').addEventListener('change', toggleForge)
    field('forge_route').addEventListener('change', toggleForge)
    toggleForge()
  }
  const save = el('button', preset ? '保存到列表' : '保存设置', 'solid')
  save.type = 'submit'
  const revert = btn(preset ? '取消编辑' : '还原', () => {
    if (id === 'server') editingProfile = null
    renderForm(id)
  })
  const foot = div('row wide foot', notice, revert, save)
  if (id === 'server' && !preset) foot.insertBefore(btn('另存到列表', () => {
    editProfile('', readForm(form, keys))
  }), save)
  form.append(foot)
  dirty.delete(id)
  if (id === 'brain') renderRouting()
  form.oninput = () => {
    dirty.add(id)
    notice.textContent = '有未保存的更改'
    if (id === 'brain') renderRouting()
  }
  form.onsubmit = async e => {
    e.preventDefault()
    const settings = readForm(form, keys)
    if (preset) {
      const name = $('profile').value.trim()
      if (Object.hasOwn(config.profiles, name) && name !== preset.name && !await ask('覆盖同名服务器？', name)) return
      if (await control('bookmark', { name, server: settings, previous: preset.name })) {
        editingProfile = null
        renderForm(id)
        renderProfiles(name)
        $('serverShelf').scrollIntoView({ block: 'center' })
      }
      return
    }
    if (settings.allow_commands && !config.settings.allow_commands && !await ask('启用游戏指令？', '启用后 AstrBot 管理员可以让角色发送指令。名单留空会放行所有指令，请确认符合服规。')) return
    if (settings.legacy_chat && !config.settings.legacy_chat && !await ask('开启旧服聊天识别？', '格式化消息无法验证发信人。请确认该服务器的公屏格式不会混入私信或其他敏感内容。')) return
    if (await control('save', { settings })) renderForm(id)
  }
}
function readForm (form, keys) {
  const values = {}
  for (const k of keys) {
    const v = form.elements.namedItem(k)
    values[k] = v.type === 'checkbox' ? v.checked : v.type === 'number' ? v.valueAsNumber : v.value.trim()
  }
  return values
}
function serverTitle (s = config.settings) {
  return (s.host.includes(':') ? '[' + s.host + ']' : s.host) + ':' + s.port
}
function editProfile (name, values) {
  editingProfile = { name, values }
  renderForm('server')
  $('serverForm').oninput()
  $('profile').focus()
}
async function discardDraft () {
  return !dirty.has('server') || await ask('放弃未保存的连接设置？', '已保存的服务器列表不会丢失。')
}
async function chooseProfile (name, join) {
  if (!await discardDraft()) return
  const preset = config.profiles[name]
  const live = state.desired || state.connecting || state.state.online
  const changing = config.active_profile !== name
  if ((live && changing) || join) {
    const effect = live && changing ? '会离开当前世界并停止原任务。' : ''
    const login = preset.legacy_chat ? '该档案已开启旧版公屏识别。' : ''
    if (!await ask(join ? '加入「' + name + '」？' : '切换到「' + name + '」？',
      effect + preset.username + ' · ' + serverTitle(preset) + '。' + login, join ? '加入游戏' : '切换')) return
  }
  if (await control('select_profile', { name, join })) {
    editingProfile = null
    renderForm('server')
    if (join) nav('home')
  }
}
function renderProfiles (selected = '') {
  const profiles = config.profiles
  const current = config.active_profile
  const names = Object.keys(profiles)
  $('currentServer').textContent = '当前使用　' + (current ? current + ' · ' : '') + serverTitle() + ' · ' + config.settings.username
  if (!names.length) {
    $('profiles').replaceChildren(blank('添加常用服务器，或将下方的连接设置另存到列表。'))
    return
  }
  const picker = select(Object.fromEntries(names.map(n => [n, n === current ? n + ' · 当前' : n])), selected || current || names[0])
  picker.id = 'serverSelect'
  picker.setAttribute('aria-label', '选择服务器')
  const info = el('small')
  const set = btn('设为当前', () => chooseProfile(picker.value, false))
  const join = btn('切换并加入', () => chooseProfile(picker.value, true), 'solid')
  const edit = btn('编辑', async () => {
    if (await discardDraft()) editProfile(picker.value, profiles[picker.value])
  })
  const remove = btn('移除', async () => {
    const name = picker.value
    if (await ask('移除「' + name + '」？', '仅移除列表记录，当前连接、会话绑定与地标保留。')) {
      if (await control('remove_bookmark', { name }) && editingProfile?.name === name) {
        editingProfile = null
        renderForm('server')
      }
    }
  })
  picker.onchange = () => {
    const p = profiles[picker.value]
    info.textContent = [serverTitle(p), p.username, p.version || '自动版本', p.transport === 'forge' ? routeName(p) : options[p.transport]].join(' · ')
    set.disabled = picker.value === current
    join.textContent = set.disabled ? '加入游戏' : '切换并加入'
  }
  picker.onchange()
  $('profiles').replaceChildren(div('profileInfo', picker, info), div('row actions', edit, remove, set, join))
}
let forgeUrl = '', forgeProfile = '', forgeView = ''
function routeName (settings) {
  return { host: 'Forge · 本机直连', pc: 'Forge · 电脑中转', reverse: 'Forge · 反向连接' }[settings.forge_route] || 'Forge'
}

function showPairFiles (files, name) {
  const dialog = $('dialog')
  const block = $('pairFiles')
  const urls = []
  const add = (filename, data, where) => {
    const content = JSON.stringify(data, null, 2)
    const url = URL.createObjectURL(new Blob([content], { type: 'application/json' }))
    urls.push(url)
    const save = el('a', '下载 ' + filename)
    save.href = url
    save.download = filename
    const copy = btn('查看并复制', () => {
      $('secret').value = content
      $('secret').hidden = false
      $('secret').rows = 6
      $('secret').setAttribute('aria-label', filename)
      $('secret').select()
    }, 'link')
    block.append(div('fileItem', el('p', where), div('row', save, copy)))
  }
  $('dialogTitle').textContent = name + ' 的配对文件'
  $('dialogText').textContent = '关闭后将清空本页内容。文件含私钥，请分别保管。'
  block.replaceChildren()
  block.hidden = false
  if (files.server) add('mp-server-' + name + '.json', files.server, '交给服主，放进 config/minepartner-bots/。同名旧文件只留一份，再执行 minepartner reload。')
  if (files.pc) add('forge-pc-' + name + '.json', files.pc, '仅留在自己电脑。把文件拖到 Forge 连接器启动脚本上导入，再双击启动。请勿上传游戏服。')
  $('secret').value = ''
  $('secret').hidden = $('cancel').hidden = true
  $('confirm').textContent = '已保存，关闭'
  dialog.onclose = () => {
    for (const url of urls) URL.revokeObjectURL(url)
    $('secret').value = ''
    block.replaceChildren()
    block.hidden = true
    dialog.onclose = null
  }
  $('confirm').onclick = () => dialog.close()
  dialog.showModal()
}

async function pairGame (existing = false) {
  if (dirty.has('server') || editingProfile) return toast('请先保存并选中要配对的服务器档案。', true)
  const { revision, settings } = config
  if (state.paired && !await ask(existing ? '重新导出电脑配置？' : '更换 ' + settings.username + ' 的配对？',
    existing ? '旧电脑配对码会失效。游戏服文件保持不变。' : '需要替换游戏服的对应文件。其他伙伴不受影响。')) return
  if (config.revision !== revision || config.settings.transport !== 'forge') return toast('服务器已切换，请重新生成。', true)
  const result = await control(existing ? 'export_pc' : 'pair_forge')
  if (result?.server || result?.pc) showPairFiles(result, settings.username)
}
async function pairForge () {
  if (dirty.has('server')) return toast('请先保存服务器设置，再生成配置。', true)
  const revision = config.revision
  const raw = $('forgeUrl').value.trim()
  let url
  try {
    url = new URL(raw)
    if (!(url.protocol === 'wss:' || (url.protocol === 'ws:' && ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname))) ||
        url.username || url.password || raw.includes('?') || raw.includes('#') || url.port === '0') throw new Error()
  } catch { return toast('请填可从游戏服访问的 WSS 地址，例如 wss://mc.example.org/minepartner', true) }
  if (url.pathname === '/') url.pathname = '/minepartner'
  if (state.paired && !await ask('重新生成本服配置？', '当前 Forge 模组将断开。其他服务器档案和电脑连接器的密钥不变。')) return
  if (config.revision !== revision || config.settings.transport !== 'forge') return toast('服务器已切换，请重新生成。', true)
  const { host, port, username } = config.settings
  const result = await control('rotate')
  if (result?.token) {
    const json = JSON.stringify({ url: url.href, host, port, username, token: result.token }, null, 2)
    await ask('保存到 config/minepartner-forge.json', '整段复制到游戏服配置文件，再在服主控制台输入 minepartner reload。密钥只展示一次，请勿外传。', '已保存', json)
  }
}
function renderRuntime () {
  const local = config.settings.transport === 'local'
  const root = $('runtime')
  $('server').classList.toggle('forgeProfile', config.settings.transport === 'forge')
  const profile = JSON.stringify([config.settings.transport, config.settings.forge_route, serverTitle(), config.settings.username])
  if (forgeProfile !== profile) {
    forgeUrl = ''
    forgeView = ''
    forgeProfile = profile
  }
  const view = JSON.stringify([state.paired, state.listening, state.connector, state.mod_version,
    state.forge_actions, state.state?.forge, state.state?.home_protected, state.desired, state.login_error, config.settings.relay_port])
  if (config.settings.transport === 'forge' && forgeView === view) return
  const open = root.querySelector('details')?.open && Boolean(forgeView)
  const previous = forgeView && root.querySelector('#forgeUrl')
  const editing = document.activeElement === previous
  root.replaceChildren()
  forgeView = ''
  let hint = ''
  if (local) {
    root.append(line('Node.js 22+', state.node ? '已找到运行时' : '未找到'), line('游戏依赖', state.dependencies ? '已安装' : '待安装'))
    const button = btn(state.installing ? '正在安装…' : state.dependencies ? '重新安装引擎依赖' : '安装引擎依赖', async () => {
      if (await ask('安装引擎依赖？', '将按锁文件运行 npm ci，替换本插件的 node_modules，跳过安装脚本并精简基岩版数据。安装时请预留 1 GB。')) await control('install')
    }, 'compact')
    button.disabled = state.installing || state.desired || !state.node
    root.append(el('p', state.install_message || '仅在加入游戏时启动引擎。'), button)
    if (!state.dependencies || !state.node) hint = '本地游戏引擎尚未就绪，请前往服务器设置完成安装。'
  } else if (config.settings.transport === 'forge') {
    forgeView = view
    const pc = config.settings.forge_route === 'pc'
    const direct = config.settings.forge_route === 'host'
    const pending = !state.paired ? '尚未配对' : direct ? '加入时建立连接' : pc ? '等待电脑连接器' : '等待游戏服接入'
    root.append(line('接入线路', routeName(config.settings)),
      line(config.settings.username, state.connector ? '已接通 · ' + state.mod_version : pending))
    if (!direct) root.append(line('回环端口', state.listening ? String(config.settings.relay_port) : '未监听'))
    if (state.connector) {
      const mods = state.state?.forge || {}
      root.append(line('可执行动作', String(state.forge_actions?.length || 0) + ' 项'))
      if (!state.forge_actions?.includes('exit')) {
        root.append(el('p', '出屋、疾跑、整理背包和开矿道需要 Forge 伙伴 0.1.4 或以上。停服替换伙伴 JAR，原配对和 Forge 电脑连接器可沿用。', 'forgeNote'))
      }
      const home = state.state?.home_protected
      if (typeof home === 'boolean') {
        root.append(line('伙伴当前位置', home ? '家园保护范围内' : '范围外 · 自动识别建筑'))
      }
      if (mods.version) {
        const list = div('forgeMods', line('Forge', mods.version), line('植物魔法', mods.botania || '未加载'), line('YSM', mods.ysm || '未检测到'))
        root.append(list)
        for (const [field, title] of Object.entries({
          patchouli: '帕秋莉手册', curios: '饰品栏', aiotbotania: '植物魔法全能工具',
          mythicbotany: '神话植物学', libx: 'LibX', sophisticatedbackpacks: '精妙背包', sophisticatedcore: '精妙核心',
          ftbultimine: 'FTB Ultimine', ftblibrary: 'FTB Library', architectury: 'Architectury API',
          dynamiclights: '动态光源', voicechat: '语音聊天', terralith: 'Terralith', ending: 'True Ending',
          oreharvester: 'Ore Harvester', collective: 'Collective', veinminer: 'VeinMiner'
        })) {
          if (mods[field]) list.append(line(title, mods[field]))
        }
        root.append(el('p', '可查询 ' + mods.items + ' 种物品和 ' + mods.blocks + ' 种方块。皮肤以游戏内显示为准，伙伴使用文字交流。'))
        const details = el('details')
        details.open = Boolean(open)
        details.append(el('summary', '查看本服支持的动作'), el('p', (state.forge_actions || []).map(k => labels[k] || k).join('、')))
        if (state.forge_actions?.includes('enter') && state.forge_actions.includes('bedspawn')) {
          details.append(el('p', '对我说「进屋」「跟着我进屋，然后找张床设重生点」。想指定床时，指着它说「用这张床设重生点」。'))
          details.append(el('p', '同服有多个伙伴时，游戏内私信用 /mpmsg ' + config.settings.username + ' 跟着我，公屏用 !mp @' + config.settings.username + ' 进屋。'))
        }
        if (state.forge_actions?.includes('exit')) {
          details.append(el('p', '说「跑过来」「快跟上我」「从我指的这扇门出去」。走直路会自动疾跑，临近门槛会减速。整理背包只合并同类物品。'))
        }
        if (state.forge_actions?.includes('prospect')) {
          details.append(el('p', '「去挖铁」会找矿收集粗铁。「往地下挖，找铁」才会开阶梯矿道，遇到危险或保护区域会换方向或停下。'))
        }
        if (mods.dynamiclights) details.append(el('p', '说「副手拿火把」可以腾出主手挖矿或战斗。「收起副手火把」会把火把放回背包。副手已有物品时会保留原物。'))
        if (mods.sophisticatedbackpacks) details.append(el('p', config.settings.allow_storage
          ? '用 /mp backpacks 查看伙伴携带的精妙背包。仅列出包内物品，跳过链接背包。'
          : '查看精妙背包前，请在规则中允许容器与物品交互。'))
        if (mods.mythicbotany) details.append(el('p', '可查询精灵钢的材料及魔力用量，精灵凝聚板由玩家投料。'))
        if (mods.aiotbotania) details.append(el('p', '采掘时会避开已开启范围模式的泰拉和精灵钢全能工具。'))
        if (typeof home === 'boolean') details.append(el('p', '在家里对伙伴说「保护这里 16 格」，以你绑定角色的站位为中心。说「查看这里的保护」或「取消这里的保护」管理自己的标记。指定拆除和定点施工仍可用。'))
        root.append(details)
        if (mods.ftbultimine) root.append(el('p', '玩家连锁挖矿需要客户端同步安装 FTB Ultimine、FTB Library 和 Architectury API。伙伴沿矿脉逐块采掘。', 'forgeNote'))
      }
    }
    if (pc || direct) {
      root.append(el('p', pc ? '电脑主动连接游戏服和 AstrBot。玩家退出游戏后，保持电脑连接器运行即可。' : '加入时由 AstrBot 直接连接游戏端口，无需电脑连接器。'))
      root.append(el('p', '需要服务端伙伴 0.1.2+ 和支持透传的游戏端口。每位伙伴用不同游戏名，分别生成配对。同名切换这两条线路可复用服端文件。', 'forgeNote'))
      const pair = btn(state.paired ? '重新配对' : '生成配对文件', () => pairGame(), 'compact')
      pair.disabled = state.desired || (pc && !state.listening) || !!state.login_error
      const row = div('row', pair)
      if (pc && state.paired) {
        const download = btn('重新导出电脑配置', () => pairGame(true), 'link')
        download.disabled = pair.disabled
        row.append(download)
      }
      root.append(row)
      if (state.desired) root.append(el('small', '先离开游戏，再更改配对。', 'forgeHelp'))
      if (!state.paired) hint = '请生成配对文件，服主为每个伙伴安装一份服务端配置。'
      else if (pc && !state.connector) hint = '等待 Forge 电脑连接器。玩家客户端可以关闭。'
      else if (direct && !state.connector && state.desired) hint = state.reason
    } else {
      root.append(el('p', '将伙伴 JAR 放入游戏服 mods。填写该服能访问的 WSS 地址，反向代理至 AstrBot 的回环端口和 /minepartner。'))
      const input = previous || el('input')
      Object.assign(input, { id: 'forgeUrl', type: 'url', value: forgeUrl, placeholder: 'wss://域名/minepartner', autocomplete: 'off' })
      input.setAttribute('aria-label', 'AstrBot 连接器 WSS 地址')
      input.oninput = () => { forgeUrl = input.value }
      const pair = btn(state.paired ? '重新生成本服配置' : '生成本服配对配置', pairForge, 'compact')
      pair.disabled = state.desired || !state.listening || !!state.login_error
      const form = el('label', 'AstrBot 连接器地址', 'forgeAddress')
      form.append(input)
      root.append(form, pair)
      if (editing) input.focus({ preventScroll: true })
      if (state.desired) root.append(el('small', '请先离开游戏，再重新生成配置。', 'forgeHelp'))
      if (!state.connector) hint = state.paired ? '等待 Forge 模组接入。可在游戏服控制台输入 minepartner status 查看状态。' : '在服务器设置中生成本服配对配置。'
    }
  } else {
    root.append(line('回环端口', state.listening ? String(config.settings.relay_port) : '未监听'), line('连接器', state.connector ? '已连接' : '等待设备'))
    const rotate = btn(state.paired ? '轮换连接器密钥' : '生成连接器密钥', async () => {
      if (state.paired && !await ask('轮换密钥？', '当前设备会立即断开，旧密钥将失效。')) return
      const result = await control('rotate')
      if (result?.token) await ask('连接器密钥', '复制到电脑的 connector.json 中。只显示一次，请勿发给他人。', '已保存', result.token)
    }, 'compact')
    rotate.disabled = state.desired
    root.append(el('p', '仅监听 127.0.0.1。连接器配置中的地址须指向本机隧道或 WSS 反代。'), rotate)
    if (!state.connector) hint = '内网连接器尚未上线，请在游戏所在网络启动连接器。'
    else if (state.provision === false) {
      hint = '自动备料需要 v1.6.0 或更新的电脑连接器。现有功能仍可使用。'
      root.append(el('p', hint))
    } else if (state.smart_work === false) {
      hint = '请将电脑连接器更新至 v1.7.0 或以上，以启用物品核对和新版建筑识别。'
      root.append(el('p', hint))
    } else if (state.mobility_capable === false) {
      hint = '出屋、疾跑和整理背包需要原版电脑连接器 v1.8.0-beta.4 或以上。'
      root.append(el('p', hint))
    } else root.append(line('自动备料与物品核对', '支持'))
  }
  if (state.login_error) hint = state.login_error
  $('setup').hidden = !hint
  if (hint) $('setup').replaceChildren(hint, btn('查看设置', () => nav('server')))
}
function renderRooms () {
  const key = JSON.stringify([state.pending, state.rooms, config.settings.private_public_mode])
  if (key === roomCache) return
  roomCache = key
  $('pendingCount').textContent = state.pending.length
  $('pendingCount').hidden = !state.pending.length
  $('requests').replaceChildren()
  if (state.pending.length) {
    const box = div('card', el('h2', '待审批 · 15 分钟内有效'))
    for (const p of state.pending) box.append(line(p.title, div('row', btn('拒绝', () => control('reject', { key: p.key })), btn('批准接入', () => control('approve', { key: p.key }), 'solid'))))
    $('requests').append(box)
  }
  const nodes = state.rooms.map(room => {
    const key = room.key
    const card = div('card', div('heading', el('h2', room.title), el('small', room.platform + (room.enabled ? ' · 已启用' : ' · 已暂停'))))
    const relay = select({ prefix: '指定消息同步', all: '全部文本同步', off: '关闭同步' }, room.relay)
    const permission = select({ bound: '已绑定用户', admin: '仅管理员', all: '会话全员' }, room.control)
    relay.setAttribute('aria-label', '同步方式')
    permission.setAttribute('aria-label', '控制权限')
    const enabled = el('input')
    enabled.type = 'checkbox'
    enabled.checked = room.enabled
    const label = el('label', '启用会话')
    label.prepend(enabled)
    card.append(div('roomform', label, relay, permission, btn('保存', async () => {
      if ((relay.value === 'all' && room.relay !== 'all') || (permission.value === 'all' && room.control !== 'all')) {
        if (!await ask('扩大同步或操作范围？', '全文模式会把普通文字和模型回复转到游戏，全员控制允许未绑定的群成员下达动作。请确保成员知情。')) return
      }
      await control('edit', { key, relay: relay.value, control: permission.value, enabled: enabled.checked })
    }, 'solid')))
    const info = el('p')
    const explain = () => {
      const grants = permission.value === 'admin' ? '仅 QQ 管理员能指挥，游戏消息没有管理员权限。' : permission.value === 'all' && !room.private ? '群成员可从 QQ 指挥，游戏里的动作仍需绑定。' : '绑定角色后可指挥。'
      const relayText = relay.value === 'all' ? '普通文字也会同步。' : '从 QQ 发往游戏可用 #mc 或 /mp say。'
      info.textContent = !enabled.checked ? '会话已暂停，不提供控制权或转发。' : relay.value === 'off' ? '已关闭同步。这条绑定不提供游戏内控制权，QQ 仍按控制权限处理。' : [room.private ? 'QQ 私聊只发往游戏私信。' : 'QQ 群与游戏公屏互通。', relayText, grants].join('')
    }
    enabled.onchange = relay.onchange = permission.onchange = explain
    explain()
    card.append(info)
    if (room.platform.startsWith('qq_official')) card.append(el('p', '官方机器人受平台主动消息权限限制。需要时发送 /mp log 补看。'))
    for (const l of room.links) card.append(line(div('', el('strong', l.name + ' ↔ ' + l.player), el('small', l.uid)), btn('解绑', async () => {
      if (await ask('解除绑定？', l.name + ' 和 ' + l.player + ' 将不再共享游戏身份。')) await control('unlink', { key, uid: l.uid })
    })))
    if (!room.links.length) card.append(blank('尚未绑定角色。'))
    for (const [name, mark] of Object.entries(room.marks)) card.append(line('地标 · ' + name, el('small', mark.dimension + ' ' + mark.pos.join(' '))))
    card.append(div('row', btn('清除临时记录', async () => {
      if (await ask('清除聊天记录？', '只清除这个会话在插件内存中的记录。')) await control('purge', { key })
    }, 'link'), btn('移除会话', async () => {
      if (await ask('移除会话？', '同步、绑定和本会话的地标都会移除。')) await control('forget', { key })
    }, 'stop compact')))
    return card
  })
  $('rooms').replaceChildren(...(nodes.length ? nodes : [div('card', blank('当前服务器还没有接入 QQ 会话。', true))]))
}
function stat (title, image, value) {
  const label = el('span', title)
  label.prepend(icon(image))
  return div('stat', label, el('b', value))
}
function progress (value, max, title) {
  const bar = el('progress')
  bar.setAttribute('aria-label', title)
  bar.max = Math.max(1, max)
  bar.value = value
  return bar
}
function quotaText (limit) {
  return limit === -1 ? '次 · 不限' : limit === 0 ? '次 · 已关闭' : '/ ' + limit + ' 次'
}
const eventLabels = { progress: '进度', receipt: '回执', task: '行动', control: '行动', success: '结果', connection: '连接', config: '设置', game: '游戏', chat: '对话', model: '模型', tool: '工具', warning: '警告', error: '错误' }
const eventGroups = { action: ['control', 'task', 'success', 'tool', 'progress', 'receipt'], model: ['model'], chat: ['chat'], system: ['connection', 'config', 'game'] }
let eventCache = '', pausedNotes = null, logWorld = ''
function renderEvents () {
  const revision = state.revision || ''
  if (logWorld !== revision) {
    logWorld = revision
    pausedNotes = null
    $('logPause').textContent = '暂停刷新'
    $('logPause').setAttribute('aria-pressed', 'false')
  }
  const notes = pausedNotes || state.events || []
  const query = $('logSearch').value.trim().toLowerCase()
  const category = $('logFilter').value
  const cache = JSON.stringify([notes, category, query, Boolean(pausedNotes)])
  if (cache === eventCache) return
  const reset = eventCache && ($('events').dataset.query !== category + '/' + query)
  eventCache = cache
  const list = $('events')
  list.dataset.query = category + '/' + query
  const entries = []
  for (const note of notes) {
    const level = note.level || note.kind
    const issue = level === 'warning' || level === 'error'
    if (category === 'issue' ? !issue : category !== 'all' && !eventGroups[category]?.includes(note.kind)) continue
    const label = eventLabels[note.kind] || '游戏'
    if (query && ![note.trace, label, note.text].join(' ').toLowerCase().includes(query)) continue
    const entry = el('li')
    const timestamp = new Date(note.time * 1000)
    const time = el('time', timestamp.toLocaleTimeString('zh-CN', { hour12: false }))
    time.title = timestamp.toLocaleString('zh-CN', { hour12: false })
    const kind = issue && !['warning', 'error'].includes(note.kind) ? label + '异常' : label
    const tone = issue ? level : note.kind === 'success' ? 'ok' : ''
    const head = div('eventHead', time, el('strong', kind, tone))
    if (note.trace) {
      const trace = btn(note.trace, () => {
        $('logSearch').value = note.trace
        $('logFilter').value = 'all'
        renderEvents()
      }, 'link eventTrace')
      trace.title = '查看同一次请求'
      head.append(trace)
    }
    entry.append(head, el('span', note.text, tone))
    entries.push(entry)
  }
  $('logCount').textContent = (pausedNotes ? '已暂停 · ' : '') + entries.length + ' / ' + notes.length + ' 条'
  $('logReset').disabled = category === 'all' && !query
  list.replaceChildren(...(entries.length ? entries : [blank(notes.length ? '没有匹配的记录，试试清除筛选。' : '还没有旅途记录。连接、行动和异常会显示在这里。', !notes.length)]))
  if (reset) list.scrollTop = 0
}
function renderRouting () {
  // Preview the same inheritance and duplicate-provider rules as Brain.
  const preview = dirty.has('brain')
  const cfg = preview ? readForm($('brainForm'), groups.brain.split(' ')) : config.settings
  const general = cfg.plan_provider || ''
  const chat = cfg.chat_provider || ''
  const rows = [
    ['自主决策', cfg.autonomy_provider || general, true],
    ['任务规划', general],
    ['待办拆解', cfg.goal_provider || general, false, !cfg.goal_assist && '仅本地解析'],
    ['设计建筑', cfg.build_provider || general],
    ['失败纠错', cfg.replan_provider || general, false, !cfg.allow_replan && '已关闭'],
    ['游戏对话', chat],
    ['访客对话', cfg.visitor_provider || chat, true, !cfg.visitor_chat && '已关闭'],
    ['主动发言', cfg.scene_provider || chat, true, cfg.scene_calls_hour === 0 && '已关闭']
  ]
  const badge = $('routingMode')
  badge.textContent = preview ? '预览中 · 保存后生效' : '已保存的分工'
  badge.classList.toggle('warning', preview)
  const item = (title, value, note, warn) => {
    const details = div('routeDetails', el('strong', value))
    if (note) details.append(el('small', note, warn ? 'warning' : ''))
    return line(title, details)
  }
  $('routing').replaceChildren(
    item('普通 QQ 聊天', 'AstrBot 当前会话'),
    ...rows.map(([title, provider, light, disabled]) => {
      if (disabled || cfg.max_calls_hour === 0) return item(title, disabled || '插件直调已关闭')
      let backup = (light && cfg.routine_fallback_provider) || cfg.fallback_provider
      if (light && backup === provider && cfg.fallback_provider) backup = cfg.fallback_provider
      const duplicate = !!backup && backup === provider
      const note = duplicate ? '主备相同，不会重复调用' : backup ? '备用 · ' + backup : ''
      return item(title, provider || '跟随当前会话', note, duplicate)
    })
  )
}

function render () {
  const b = state.state
  renderGoals()
  syncHistory()
  const cfg = config.settings
  const online = b.online
  const active = state.desired || state.connecting || online
  const action = b.task || {}
  const nickname = online ? b.name : cfg.auth === 'offline' ? cfg.username : '游戏角色'
  const mode = online ? '已连接' : !active ? '游戏离线' : state.retry ? '重连中' : '正在连接'
  $('connection').textContent = mode
  $('connection').classList.toggle('online', !!online)
  $('edition').textContent = 'JAVA ' + (b.version || cfg.version || 'EDITION')
  $('hello').textContent = online ? nickname + ' 正在冒险' : active ? nickname + ' 正准备出发' : nickname + ' 在营地待命'
  $('reason').textContent = (config.active_profile ? config.active_profile + ' · ' : '') + serverTitle() + '　·　' + (online ? (b.name + '　' + b.time + (b.rain ? '，下雨' : '')) : state.login_error ? '请检查登录设置' : state.reason + (state.retry ? '（' + state.retry + ' 秒）' : ''))
  $('connect').querySelector('span').textContent = active ? '离开游戏' : '加入游戏'
  $('connect').querySelector('i').replaceChildren(icon(active ? 'square' : 'play'))
  $('connect').disabled = !active && (state.login_error || state.installing || (cfg.transport === 'local' ? !state.node || !state.dependencies : !state.paired))
  $('panic').disabled = !online && !state.thinking
  $('login').hidden = !state.login?.code
  $('login').querySelector('code').textContent = state.login?.code || ''
  $('place').textContent = online ? [b.dimension, b.indoors === true ? '有屋顶' : '', b.sprinting ? '疾跑中' : '', b.ping != null ? b.ping + ' ms' : ''].filter(Boolean).join(' · ') : '等待加入游戏'
  $('stats').replaceChildren(stat('生命值', 'heart', online ? Math.round(b.hp) + ' / 20' : '—'), stat('饱食度', 'food', online ? b.food + ' / 20' : '—'), stat('坐标 XYZ', 'pin', b.pos?.join('  ') || '—'))
  const task = b.reflex || (b.suspended ? '急停中' : labels[action.op] || action.op || (b.escort ? labels[b.escort.mode] + ' ' + b.escort.player + (b.escort.lost ? ' · 等待队友' : b.escort.searching ? ' · 返回最后见面处' : '') : state.thinking ? '规划中' : '待命'))
  $('task').replaceChildren(div('row between', el('b', online ? (action.autonomous ? '自主行动　' : '当前行动　') + task : '暂无进行中的行动'), el('small', action.progress ? action.progress.done + ' / ' + action.progress.total : b.danger ? '附近 · ' + b.danger : online ? '在线玩家 ' + (b.player_count ?? b.players?.length ?? 0) : '离线')))
  if (action.progress) $('task').append(progress(action.progress.done, action.progress.total, '任务进度'))
  if (action.op === 'prospect' && Number.isInteger(action.progress?.advanced)) {
    const { advanced, y, mined } = action.progress
    $('task').append(el('small', '矿道推进 ' + advanced + ' 格 · 当前高度 ' + y + ' · 已开采 ' + mined + ' 块矿石'))
  }
  for (const item of document.querySelectorAll('#action input,#action button')) item.disabled = !online
  for (const item of document.querySelectorAll('#quick button')) {
    const op = item.dataset.op
    let hint = ''
    if (online && cfg.transport === 'forge' && op !== 'stay' && !state.forge_actions?.includes(op)) {
      hint = '当前伙伴未提供此动作，请在服务器页检查伙伴 JAR 版本。'
    } else if (online && cfg.transport === 'connector' &&
      ((op === 'enter' && !state.rooms_capable) || (['exit', 'organize'].includes(op) && !state.mobility_capable))) {
      hint = '请更新原版电脑连接器至 v1.8.0-beta.4 或以上。'
    }
    item.disabled = !online || Boolean(hint)
    item.title = hint
  }
  $('hand').textContent = [Number.isInteger(b.freeSlots) ? '空位 ' + b.freeSlots + ' 格' : '', b.hand ? '手持 · ' + b.hand : ''].filter(Boolean).join('　')
  const stacks = Object.entries(b.inventory || {}).map(([name, qty]) => div('chip', materials[name]?.[0] || name, el('b', '×' + qty)))
  $('inventory').replaceChildren(...(stacks.length ? stacks : [blank(online ? '背包是空的。' : '进入世界后可查看随身物品。')]))
  const joined = state.rooms.filter(r => r.enabled)
  $('relay').replaceChildren(joined.length ? line('已启用 ' + joined.length + ' 个会话', '转发 ' + state.forwarded + ' 条 · 跳过 ' + state.skipped + ' 条') : blank('尚未接入 QQ。发送 /mp apply 开始配对。'))
  const u = state.usage
  const meter = el('div', u.hour, 'meter')
  meter.append(el('small', quotaText(u.limit) + ' · 近一小时插件直调'))
  const today = u.today
  const tokens = !today ? u.tokens.toLocaleString() : today.reported ? today.total.toLocaleString() : today.records ? '未报告' : '—'
  $('usage').replaceChildren(meter)
  if (u.limit > 0) $('usage').append(progress(u.hour, u.limit, '插件直接调用次数'))
  $('usage').append(div('usageGrid', div('', el('small', '本次本地处理'), el('b', state.local + ' 次')), div('', el('small', today ? '今日已报告 Token' : '本次已报告 Token'), el('b', tokens))))
  if (today?.error || today?.records > today?.reported || today?.partial) $('usage').append(el('small', today.error ? '用量存储异常，详见明细' : '今日有未完整报告的用量', 'warning'))
  if (current === 'report') loadReport()
  $('modelUsage').replaceChildren(...Object.entries(roles).map(([k, v]) => line(v, (u.calls[k] || 0) + ' 次')), line('报告用量的请求', u.reported + ' 次'), line('已报告 Token', u.tokens.toLocaleString()))
  renderRouting()
  $('localWork').textContent = '本次运行由本地安排了 ' + (state.local_routines || 0) + ' 次生存行动，场景未变跳过了 ' + (state.idle_skips || 0) + ' 次空闲判断。' + (cfg.worldtree_mode === 'follow' ? '世界树条目可指定游戏请求的模型。待办拆解和纠错使用这里的分工。' : '')
  const latest = u.latest || []
  $('modelResults').replaceChildren(...(latest.length ? latest.map(item => {
    const time = new Date(item.at).toLocaleTimeString('zh-CN', { hour12: false })
    const title = (roles[item.role] || item.role) + (item.fallback ? ' · 备用' : ' · 主模型')
    return line(div('', el('strong', title), el('small', [time, item.provider, item.model].filter(Boolean).join(' · '))), el('span', item.result + ' · ' + item.seconds + ' 秒'))
  }) : [blank('本次运行还没有模型请求记录。')]))
  const tree = state.worldtree || {}
  const modes = { ready: '已接入', off: '联动已关闭', disabled: '世界树已停用', excluded: '当前配置未启用', missing: '未安装世界树', loading: '加载中', unavailable: '暂不可用', unsupported: '版本不兼容' }
  $('loreStatus').textContent = [modes[tree.state] || '等待状态', tree.version].filter(Boolean).join(' · ')
  $('loreStats').replaceChildren(line('联动方式', options[cfg.worldtree_mode] || '关闭'),
    line('处理请求 / 注入设定', (tree.turns || 0) + ' / ' + (tree.injected || 0)),
    line('采用条目模型设置', (tree.overrides || 0) + ' 次'), line('重规划复用', (tree.reused || 0) + ' 次'),
    line('异常回退', (tree.errors || 0) + ' 次'))
  const social = u.social || {}
  const sceneLimit = u.scene_limit ?? cfg.scene_calls_hour
  const sceneUsage = (u.scene_hour || 0) + ' ' + (u.limit === 0 ? '次 · 直调已关闭'
    : sceneLimit === -1 && u.limit > 0 ? '次 · 仅受总额限制' : quotaText(sceneLimit))
  const chatMode = options[state.companion_mode || cfg.companion_mode] || '自然'
  const auto = options[state.autonomy_mode || cfg.autonomy_mode] || '关闭'
  $('social').replaceChildren(line('当前陪伴模式', chatMode),
    line('自主模式', auto + (state.autonomy_paused ? ' · 已暂停' : state.autonomy_mode && state.autonomy_mode !== cfg.autonomy_mode ? ' · 临时' : '')),
    ...(state.autonomy_priority ? [line('本次生存重点', state.autonomy_priority)] : []),
    ...(state.autonomy_review?.length ? [line('自主行动待核对', state.autonomy_review.join('、') + ' · 请检查现场后重新交代目标，其他生存活动照常')] : []),
    line('收到游戏聊天', (social.heard || 0) + ' 条'), line('绑定玩家回复', (social.replies || 0) + ' 次'),
    line('重生后接话', (social.respawn_replies || 0) + ' 次'),
    line('MC 访客对话', cfg.visitor_chat ? (social.visitors || 0) + ' 次回复' : '关闭'), line('近一小时主动判断', sceneUsage),
    line('主动开口', (social.spoken || 0) + ' 次'), line('本地即时提醒', (social.instant || 0) + ' 次'),
    line('免点名接话', (social.followup || 0) + ' 句'), line('合并连发', (social.merged || 0) + ' 句'),
    line('保持沉默或已打断', ((social.silent || 0) + (social.interrupted || 0)) + ' 次'))
  const tools = state.tools || []
  const activeTools = tools.filter(x => x.state === 'active').length
  $('toolStatus').textContent = !cfg.native_tool ? '自然聊天工具已关闭' : !online ? '离线 · 可约定上号任务、管理待办和补查回执' : !joined.length ? '等待会话接入' : '已在线 · 按会话和人设授权'
  $('registered').textContent = activeTools + ' / ' + tools.length + ' 启用'
  $('tools').replaceChildren(...tools.map(x => line(div('', el('strong', x.title), el('small', x.name)), x.state === 'active' ? x.calls + ' 次' : x.state === 'disabled' ? '已停用' : '未注册')))
  renderEvents()
  renderRuntime()
  renderRooms()
  if (current === 'build') draw()
  $('fresh').textContent = '更新于 ' + new Date().toLocaleTimeString('zh-CN', { hour12: false })
}
function draw () {
  const bp = config.templates[selected]
  if (!bp) return
  const depth = bp.layers[0].length, width = bp.layers[0][0].length
  const cells = [], totals = {}
  bp.layers.forEach((layer, y) => layer.forEach((row, z) => [...row].forEach((letter, x) => {
    if (letter === '.') return
    const mat = bp.palette[letter]
    totals[mat] = (totals[mat] || 0) + 1
    let a = x - (width - 1) / 2, b = z - (depth - 1) / 2
    for (let n = 0; n < rotation; n++) [a, b] = [-b, a]
    cells.push({ x: a, y, z: b, mat })
  })))
  const shown = Math.min(slice,bp.layers.length)
  $('layers').max = bp.layers.length
  $('layers').value = shown
  $('sliceTitle').textContent = shown === bp.layers.length ? '完整预览 · 共 ' + shown + ' 层' : '剖面 · 底部 ' + shown + ' / ' + bp.layers.length + ' 层'
  const canvas = $('preview'), ctx = canvas.getContext('2d')
  const unit = Math.min(650 / (width + depth), 420 / ((width + depth) / 2 + bp.layers.length))
  const poly = (points, shade) => {
    ctx.beginPath()
    for (const [x, y] of points) ctx.lineTo(x, y)
    ctx.closePath()
    ctx.fillStyle = shade
    ctx.fill()
    ctx.strokeStyle = '#18333139'
    ctx.stroke()
  }
  ctx.clearRect(0, 0, canvas.width, canvas.height)
  cells.sort((a, b) => a.y - b.y || a.x + a.z - b.x - b.z).forEach(({ x, y, z, mat }) => {
    if (y >= shown) return
    const px = 380 + (x - z) * unit, py = 250 + ((x + z) / 2 - y + bp.layers.length / 2 - 1) * unit
    const c = materials[mat]?.[1] || '#ae906b'
    const w = unit * (mat.endsWith('fence') ? 0.53 : 1), h = unit
    ctx.save(); ctx.translate(px, py)
    const left = [[-w,0],[0,w/2],[0,w/2+h],[-w,h]], right = [[w,0],[0,w/2],[0,w/2+h],[w,h]]
    poly(left, c); poly(left, '#233a4825'); poly(right, c); poly(right, '#14283652')
    poly([[0,-w/2],[w,0],[0,w/2],[-w,0]], c)
    ctx.restore()
  })
  $('templateName').textContent = blueprints[selected] + ' · ' + cells.length + ' 块'
  $('size').textContent = [width, bp.layers.length, depth].join(' × ') + '　宽 × 高 × 深'
  $('cost').replaceChildren(...Object.entries(totals).map(([mat, qty]) => {
    const swatch = el('span', null, 'swatch')
    swatch.style.backgroundColor = materials[mat]?.[1]
    const title = el('span', materials[mat]?.[0] || mat)
    title.prepend(swatch)
    const held = state.state.inventory?.[mat] || 0
    return line(title, state.state.online ? '持有 ' + held + ' / 需要 ' + qty : '×' + qty)
  }))
  $('prepare').disabled = !config.settings.allow_build || !state.state.online || state.state.mode === 'creative' || cells.length > config.settings.max_blocks
  $('queueBuild').disabled = !config.settings.allow_build || cells.length > config.settings.max_blocks
  $('supply').disabled = $('prepare').disabled
  $('startBuild').disabled = !state.state.online || cells.length > config.settings.max_blocks || !config.settings.allow_build
  $('startBuild').textContent = !state.state.online ? '加入游戏后可施工' : !config.settings.allow_build ? '建造已关闭' : cells.length > config.settings.max_blocks ? '超出方块预算' : '检查工地并确认施工'
  const cp = state.checkpoint
  $('resumeBuild').hidden = !cp
  if (cp) {
    $('resumeBuild').textContent = '续建' + (blueprints[cp.name] || '') + ' · ' + cp.pos.join(' ')
    $('resumeBuild').disabled = !state.state.online || !config.settings.allow_build || cp.dimension !== state.state.dimension || !!state.state.task
  }
  for (const button of $('templates').children) button.classList.toggle('selected', button.dataset.name === selected)
}
async function refresh (force = false) {
  if (pending && !force) return
  const id = ++epoch
  pending = true
  try {
    const snapshot = await api.apiGet('state')
    if (id !== epoch) return
    if (!config || config.revision !== snapshot.revision) {
      if (config && dirty.size) {
        stale = true
        throw new Error('设置已从其他页面更新，请刷新页面后再保存。')
      }
      const data = await api.apiGet('settings')
      if (id !== epoch) return
      config = data
      for (const name in groups) renderForm(name)
      renderProfiles()
    }
    state = snapshot
    $('error').hidden = true
    render()
    if (!$('waiting').hidden) { $('waiting').hidden = true; nav(current) }
  } catch (e) {
    $('error').textContent = e.message || '未能读取状态，请稍后再试。'
    $('error').hidden = false
  } finally { if (id === epoch) pending = false }
}
async function control (op, fields = {}) {
  const priority = ['stop', 'disconnect'].includes(op)
  if (!priority && (busy || stale)) { toast(stale ? '请刷新页面' : '上一个操作尚未完成', true); return }
  if (!priority) busy = true
  try {
    const result = await api.apiPost('control', { op, revision: config?.revision, ...fields })
    if (result?.revision) {
      config.revision = result.revision
      Object.assign(config.settings, result.settings || fields.settings)
      if (Object.hasOwn(result, 'active_profile')) config.active_profile = result.active_profile
      if (fields.settings?.host) renderProfiles()
    }
    if (result?.profiles) { config.profiles = result.profiles; renderProfiles() }
    if (result?.message && !result.token) toast(result.message)
    return result
  } catch (e) { toast(e.message || '操作失败', true) } finally {
    if (!priority) busy = false
    await refresh(true)
  }
}
async function init () {
  for (const node of document.querySelectorAll('[data-icon]')) node.append(icon(node.dataset.icon))
  if (!api) { $('waiting').textContent = '请从 AstrBot 的插件页面打开方块旅伴。'; return }
  await api.ready()
  initReport()
  initGoals()
  initHistory()
  for (const node of document.querySelectorAll('[data-page],[data-nav]')) node.onclick = () => { if (config) nav(node.dataset.page || node.dataset.nav) }
  $('panic').onclick = () => control('stop')
  $('supply').onclick = async () => {
    const name = selected, rev = config.revision
    if (!await ask('自动备齐' + blueprints[name] + '的建材？', '接替当前行动。将清点整张图的用料，缺少的材料会尝试采集、合成和烧炼，可放置必要的工作台和熔炉。材料齐了就停。', '开始备料')) return
    if (rev !== config.revision) return toast('设置发生变化，请重新确认。', true)
    await control('action', { action: 'supply ' + name })
  }
  $('queueBuild').onclick = async () => {
    if ($('origin').value.trim()) return toast('排队施工会在备料后自动选址。若要指定起点，请用上面的检查工地。', true)
    const name = selected, rev = config.revision, board = state.goals.revision
    if (!await ask('安排建造' + blueprints[name] + '？', '将备齐建材和自动选址施工依次加入队尾。可以采集与放置设施。离线时先保存，进服后在待办中点继续。', '加入待办')) return
    if (rev !== config.revision) return toast('设置发生变化，请重新确认。', true)
    const result = await control('goals', { kind: 'append', action: 'supply ' + name + ' -> build ' + name, goals_revision: board })
    if (result) nav('goals')
  }
  $('prepare').onclick = async () => {
    if (await ask('为' + blueprints[selected] + '备料？', '将使用背包内的原材料合成缺少的木板、木棍等，只在能备齐整张图纸时开始。不会采掘或放置方块。', '开始备料')) await control('action', { action: 'prepare ' + selected })
  }
  $('connect').onclick = async () => {
    if (state.desired || state.connecting || state.state.online) return control('disconnect')
    if (dirty.has('server')) { nav('server'); toast('请先保存或还原服务器设置。', true); return }
    if (await ask('加入 ' + serverTitle() + '？', '将使用 ' + config.settings.username + ' 发起连接。请确认服主允许机器人，并遵守服务器规则。', '加入游戏')) await control('connect')
  }
  $('addProfile').onclick = async () => {
    if (await discardDraft()) editProfile('', { host: '', port: 25565, version: '', legacy_chat: false, paper_channel: false })
  }
  for (const [op, name] of Object.entries({ stay: '原地待命', eat: '吃饭', gear: '整备', pickup: '拾取', enter: '进屋', exit: '出屋', organize: '整理背包', sleep: '睡觉', dance: '跳舞' })) {
    const button = btn(name, () => control('action', { action: op }))
    button.dataset.op = op
    $('quick').append(button)
  }
  $('action').onsubmit = async e => {
    e.preventDefault()
    const action = $('actionLine').value.trim()
    if (action && await control('action', { action })) $('actionLine').value = ''
  }
  for (const [key, title] of Object.entries(blueprints)) {
    const b = btn(title, () => { selected = key; rotation = 2; slice = 6; draw() })
    b.dataset.name = key
    $('templates').append(b)
  }
  $('layers').oninput = e => { slice = Number(e.target.value); draw() }
  $('rotateView').onclick = () => { rotation = (rotation + 1) % 4; draw() }
  $('construct').onsubmit = async e => {
    e.preventDefault()
    const value = $('origin').value.trim()
    if (value && !/^-?\d+\s+-?\d+\s+-?\d+$/.test(value)) return toast('坐标必须是以空格分隔的三个整数', true)
    const name = selected, rev = config.revision
    const result = await control('site', {name, pos: value ? value.split(/\s+/).map(Number) : null})
    if (!result?.site) return
    const { origin, dimension, remaining, total, missing, grounded, wood } = result.site
    const cost = Object.entries(missing).map(([mat, n]) => (materials[mat]?.[0] || mat) + ' ×' + n).join('、')
    if (!remaining) return toast('这个位置的图纸已经完整。')
    if (cost) return toast('还缺 ' + cost + '。可以先点「自动备齐建材」。', true)
    const line = origin.join(' ')
    const prompt = (wood ? '木材 ' + wood + '。' : '') + '起点 ' + line + '，还需放置 ' + remaining + ' / ' + total + ' 块。底层待建位置中有 ' + grounded + ' 格下方有支撑。将替换当前行动，旋转预览仅改变视角。'
    if (await ask('开始建造' + blueprints[name] + '？', prompt, '开始施工')) {
      if (rev !== config.revision || dimension !== state.state.dimension) return toast('世界或设置发生变化，请重新检查。', true)
      await control('action', {action: ['build', name, wood, line].filter(Boolean).join(' '), dimension})
    }
  }
  $('resumeBuild').onclick = async () => {
    const cp = state.checkpoint
    if (cp && await ask('继续施工？', (blueprints[cp.name] || '蓝图') + ' · ' + cp.dimension + ' · ' + cp.pos.join(' ') + '。将检查并跳过已有方块。', '继续施工')) {
      if (JSON.stringify(cp) !== JSON.stringify(state.checkpoint)) return toast('施工记录已变化，请重新确认。', true)
      await control('resume', {checkpoint: cp})
    }
  }
  $('logSearch').oninput = $('logFilter').onchange = renderEvents
  $('logReset').onclick = () => {
    $('logFilter').value = 'all'
    $('logSearch').value = ''
    renderEvents()
  }
  $('logPause').onclick = () => {
    pausedNotes = pausedNotes ? null : (state.events || []).slice()
    $('logPause').textContent = pausedNotes ? '恢复刷新' : '暂停刷新'
    $('logPause').setAttribute('aria-pressed', String(Boolean(pausedNotes)))
    renderEvents()
  }
  await refresh(true)
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh() })
  setInterval(() => { if (!document.hidden && !busy) refresh() }, 3000)
}
init().catch(e => { $('waiting').textContent = e.message || '无法打开管理页' })
