'use strict'

// Keep a stable cutoff while browsing earlier pages or exporting a filtered result.
const journal = {
  world: '', request: 0, revision: null, live: true, reading: false, data: null,
  filters: null, order: 'desc', cursors: [0], more: false, previous: null, exporting: null
}
const historyInputs = ['Range', 'Kind', 'Level', 'Search', 'Goal', 'Trace', 'Role', 'Model', 'Since', 'Until']
const historyLevels = { info: '普通', warning: '警告', error: '错误' }
const historySize = 40
let historyDelay
function goalHistory (row) {
  const b = btn('查日志', () => followEvent('Goal', row.id), 'link')
  b.setAttribute('aria-label', '查看待办 #' + row.id + ' 的日志')
  b.dataset.kind = 'history'
  return b
}
function traceHistory (row) {
  const b = btn('完整过程', () => followEvent('Trace', row.trace), 'link')
  b.setAttribute('aria-label', '查看同一请求的执行过程 ' + row.trace)
  b.dataset.kind = 'trace'
  return b
}
function goalLinks (row) {
  return row.trace ? [goalHistory(row), traceHistory(row)] : [goalHistory(row)]
}
function timeline (steps) {
  const panel = $('timeline')
  const focused = panel.contains(document.activeElement) && document.activeElement.dataset.goal
  panel.replaceChildren()
  panel.hidden = !steps?.length
  if (panel.hidden) return
  const trace = journal.filters.trace
  const heading = trace ? '同一请求' : '待办 #' + journal.filters.goal
  panel.append(div('row between', el('h2', heading + '的执行过程'), el('small', '按首次记录排列 · 保留期内的全部阶段')))
  const list = el('ol', null, 'stages')
  for (const step of steps) {
    const row = el('li', null, 'historyStage')
    const result = step.action
    const status = result?.kind === 'success' ? 'done' : result && result.level !== 'info' ? 'issue' : 'open'
    row.classList.add(status)
    const title = step.request?.text.startsWith('已加入待办 · ') ? step.request.text.slice(8).trim() : ''
    const first = el('strong', [step.goal ? '#' + step.goal : '本次行动', title].filter(Boolean).join(' · '))
    const line = div('row between', first, el('small', eventTime(step.updated) + ' 更新'))
    if (trace && step.goal) {
      const only = btn('只看 #' + step.goal, () => followEvent('Goal', step.goal), 'link')
      only.dataset.goal = step.goal
      line.append(only)
    }
    row.append(line)
    for (const [label, entry] of [['进展', result], ['现场', step.decision], ['回执', step.receipt], ['游戏', step.game]]) {
      if (!entry || (title && entry === result && entry.text === step.request.text)) continue
      const extra = entry === step.receipt && step.retries ? ' · 拒收 ' + step.retries + ' 次' : ''
      row.append(div('stageDetail ' + entry.level, el('span', label), el('span', entry.text + extra)))
    }
    list.append(row)
  }
  panel.append(list)
  if (steps.some(s => s.receipt)) panel.append(el('small', '提交给 QQ 适配器后，无法确认对方是否收到。可在原会话用 /mp 回执 补查。'))
  if (focused) list.querySelector('[data-goal="' + focused + '"]')?.focus({ preventScroll: true })
}
function historyMessage (message, retry = false) {
  const box = $('historyStatus')
  box.replaceChildren(message)
  if (retry) box.append(btn('重试', () => readHistory(false)))
  box.hidden = !message
}
function historyControls () {
  $('historyDates').hidden = $('historyRange').value !== 'custom'
  $('historyExtra').hidden = !journal.more
  $('historyMore').setAttribute('aria-expanded', String(journal.more))
  $('historyMore').textContent = journal.more ? '收起筛选' : '更多筛选'
  const live = $('historyLive')
  const watching = journal.live && journal.cursors.length === 1
  live.textContent = watching ? '暂停刷新' : '恢复实时'
  live.setAttribute('aria-pressed', String(watching))
  $('historyOrder').textContent = journal.order === 'asc' ? '最早在前' : '最新在前'
  $('historyPrev').disabled = journal.reading || journal.cursors.length < 2
  $('historyNext').disabled = journal.reading || !journal.data?.next
  $('historyExport').disabled = !journal.exporting && (journal.reading || !journal.data?.items.length)
  $('historyExport').classList.toggle('removeGoal', !!journal.exporting)
  const focus = $('historyFocus')
  const chips = []
  if (journal.previous) chips.push(btn('← 返回原筛选', () => resetHistory(journal.previous), 'link'))
  for (const [key, name] of [['Goal', '待办 #'], ['Trace', '请求 '], ['Role', '用途 '], ['Model', '模型 ']]) {
    const field = $('history' + key)
    if (!field.value) continue
    const label = name + (key === 'Role' ? roles[field.value] : field.value)
    const chip = btn(label + ' ×', () => { field.value = ''; readHistory(true) }, 'goalTag')
    chip.setAttribute('aria-label', '取消筛选 ' + label)
    chips.push(chip)
  }
  focus.replaceChildren(...chips)
  focus.hidden = !chips.length
}
function readFilters () {
  const value = key => $('history' + key).value.trim()
  const range = value('Range')
  const params = { world: journal.world, kind: value('Kind'), level: value('Level'), order: journal.order }
  if (range === 'custom') {
    if (value('Since')) params.since = Math.floor(Date.parse(value('Since')) / 1000)
    if (value('Until')) params.until = Math.floor(Date.parse(value('Until')) / 1000) + 60
    if (params.since && params.until && params.since >= params.until) throw new Error('请将开始时间设在结束时间之前。')
  } else if (Number(range)) params.since = Math.floor(Date.now() / 1000) - Number(range) * 3600
  if (value('Search')) params.q = value('Search')
  if (value('Goal')) {
    const id = value('Goal').replace(/^#/, '')
    if (!/^[1-9]\d{0,11}$/.test(id)) throw new Error('待办编号请填正整数。')
    params.goal = id
  }
  if (value('Trace') && !/^T[a-zA-Z0-9-]{1,32}$/.test(value('Trace'))) throw new Error('请填写以 T 开头的完整请求编号。')
  for (const key of ['Trace', 'Role', 'Model']) if (value(key)) params[key.toLowerCase()] = value(key)
  return params
}
function resetHistory (snapshot = null) {
  clearTimeout(historyDelay)
  historyDelay = null
  $('historyForm').reset()
  journal.order = snapshot?.order || 'desc'
  journal.more = snapshot?.more || false
  journal.previous = null
  journal.live = snapshot?.live ?? true
  if (snapshot) for (const key of historyInputs) $('history' + key).value = snapshot[key]
  return readHistory(true)
}
function followEvent (key, value) {
  if (current === 'history' && !journal.previous) {
    journal.previous = { order: journal.order, more: journal.more, live: journal.live }
    for (const k of historyInputs) journal.previous[k] = $('history' + k).value
  }
  clearTimeout(historyDelay)
  historyDelay = null
  $('historyForm').reset()
  $('historyRange').value = '0'
  $('history' + key).value = value
  journal.order = 'asc'
  journal.more = false
  journal.live = true
  if (current !== 'history') {
    journal.revision = null
    journal.data = null
    journal.cursors = [0]
    nav('history')
  } else {
    readHistory(true)
    window.scrollTo(0, 0)
  }
}
function initHistory () {
  for (const [role, title] of Object.entries(roles)) $('historyRole').add(new Option(title, role))
  $('historyForm').onsubmit = e => { e.preventDefault(); readHistory(true) }
  for (const key of historyInputs) {
    const field = $('history' + key)
    if (field.tagName === 'SELECT' || field.type === 'datetime-local') field.onchange = () => readHistory(true)
    else field.oninput = () => {
      clearTimeout(historyDelay)
      historyDelay = null
      Object.assign(journal, { request: journal.request + 1, reading: false, data: null, filters: null, revision: null, cutoff: 0, cursors: [0] })
      $('historyRows').removeAttribute('aria-busy')
      historyControls()
      historyDelay = setTimeout(() => {
        historyDelay = null
        if (current === 'history') readHistory(true)
      }, 320)
    }
  }
  $('historyMore').onclick = () => { journal.more = !journal.more; historyControls() }
  $('historyReset').onclick = () => resetHistory()
  $('historyRefresh').onclick = () => readHistory(true)
  $('historyLive').onclick = () => {
    journal.live = !journal.live || journal.cursors.length > 1
    if (journal.live) readHistory(true)
    else historyControls()
  }
  $('historyOrder').onclick = () => {
    journal.order = journal.order === 'asc' ? 'desc' : 'asc'
    readHistory(true)
  }
  $('historyPrev').onclick = () => moveHistory(-1)
  $('historyNext').onclick = () => moveHistory(1)
  $('historyExport').onclick = () => journal.exporting ? stopExport() : exportHistory()
}
function syncHistory () {
  const world = state?.log_world || state?.revision
  if (world !== journal.world) {
    stopExport()
    clearTimeout(historyDelay)
    historyDelay = null
    Object.assign(journal, { world, data: null, filters: null, previous: null, revision: null, live: true,
      request: journal.request + 1, reading: false, cursors: [0], order: 'desc', more: false })
    journal.cutoff = 0
    delete $('historyModel').dataset.list
    $('historyRows').removeAttribute('aria-busy')
    $('historyModel').replaceChildren(new Option('全部模型', ''))
    $('historyForm').reset()
    $('historyRows').replaceChildren()
    $('historyStats').replaceChildren()
    timeline()
    $('historyPosition').textContent = ''
    historyMessage('')
    historyControls()
  }
  if (current !== 'history' || journal.reading || historyDelay || document.hidden) return
  const days = config.settings.log_days
  $('historyWorld').textContent = (config.active_profile || config.settings.username) + ' · 保留 ' + days + ' 天 · 本地时间'
  const rev = [state.log_revision, state.log_error, Math.floor(Date.now() / 60000)].join('|')
  if (!journal.data || (journal.live && journal.cursors.length === 1 && !journal.exporting && journal.revision !== rev)) {
    if (journal.revision !== rev) readHistory(true, rev)
  }
}
async function moveHistory (direction) {
  if (journal.reading) return
  if (direction === 1 && journal.data?.next) journal.cursors.push(journal.data.next)
  else if (direction === -1 && journal.cursors.length > 1) journal.cursors.pop()
  else return
  if (await readHistory(false)) $('historyRows').scrollIntoView({ block: 'start' })
}
async function readHistory (reset, rev) {
  clearTimeout(historyDelay)
  historyDelay = null
  const seq = ++journal.request
  if (reset) journal.cursors = [0]
  journal.reading = true
  journal.revision = rev || [state.log_revision, state.log_error, Math.floor(Date.now() / 60000)].join('|')
  historyControls()
  $('historyRows').setAttribute('aria-busy', 'true')
  let validated = false
  try {
    const query = reset || !journal.filters ? readFilters() : journal.filters
    validated = true
    const cut = reset || !journal.filters ? 0 : journal.cutoff || 0
    const data = await api.apiGet('history', { ...query, before: journal.cursors.at(-1), ceiling: cut, limit: historySize })
    if (seq !== journal.request) return false
    if (!data?.counts || !Array.isArray(data.items) || data.world !== journal.world) throw new Error()
    journal.filters = query
    journal.cutoff = data.ceiling
    journal.data = data
    renderHistory(data)
    return true
  } catch (err) {
    if (seq !== journal.request) return false
    journal.data = null
    if (reset) { journal.filters = null; journal.cutoff = 0 }
    $('historyRows').replaceChildren()
    $('historyStats').replaceChildren()
    timeline()
    $('historyPosition').textContent = ''
    historyMessage(validated ? '未能读取日志，请检查插件版本、数据目录或稍后重试。' : err.message, validated)
    return false
  } finally {
    if (seq === journal.request) {
      journal.reading = false
      $('historyRows').removeAttribute('aria-busy')
      historyControls()
    }
  }
}
function eventTime (seconds) {
  return new Date(seconds * 1000).toLocaleString('sv-SE', { hour12: false })
}
function renderHistory (data) {
  timeline(data.timeline)
  const warnings = []
  if (data.error) warnings.push(data.error)
  if (data.dropped) warnings.push('存储繁忙，本次运行有 ' + data.dropped + ' 条未能写入。')
  historyMessage(warnings.join(' '), !!data.error)
  const model = $('historyModel')
  const previous = model.value
  const models = [...new Set([...(data.models || []), previous].filter(Boolean))]
  if (JSON.stringify(models) !== model.dataset.list) {
    model.replaceChildren(new Option('全部模型', ''), ...models.map(x => new Option(x, x)))
    model.value = previous
    model.dataset.list = JSON.stringify(models)
  }
  const summary = data.counts
  $('historyStats').replaceChildren(...[['匹配记录', 'total'], ['行动成功', 'successes'], ['模型直调', 'models'], ['警告与错误', 'issues']].map(([label, name]) =>
    div('historyStat ' + name, el('span', label), el('b', fmt(summary[name] || 0)))))
  const start = (journal.cursors.length - 1) * historySize
  $('historyPosition').textContent = data.items.length ? (start + 1) + '–' + (start + data.items.length) + ' / ' + fmt(summary.total) + ' 条' : ''
  const list = $('historyRows')
  const focused = list.contains(document.activeElement) ? document.activeElement : null
  const buttons = []
  const items = data.items.map(row => {
    const item = el('li', null, 'historyEvent ' + row.level)
    const date = eventTime(row.time)
    const stamp = el('time', date.slice(11))
    stamp.dateTime = new Date(row.time * 1000).toISOString()
    stamp.append(el('small', date.slice(0, 10)))
    const tags = div('historyTags', el('span', eventLabels[row.kind] || '游戏', 'historyBadge ' + row.kind))
    if (row.level !== 'info' && row.kind !== row.level) tags.append(el('small', historyLevels[row.level], row.level))
    const actions = div('row historyLinks')
    for (const [key, label, title] of [['Goal', '#' + row.goal, '待办'], ['Trace', row.trace, '请求']]) {
      const val = row[key.toLowerCase()]
      if (!val) continue
      const button = btn(label, () => followEvent(key, val), 'link')
      button.dataset.action = key + row.id
      button.title = '查看' + title + ' ' + label + ' 的全部事件'
      button.setAttribute('aria-label', button.title)
      actions.append(button)
      buttons.push(button)
    }
    item.append(stamp, tags, el('span', row.text, 'historyText'), actions)
    return item
  })
  if (!items.length) {
    const empty = el('li')
    empty.append(blank('没有匹配的记录。可以换个时间范围，或重置筛选。', true))
    items.push(empty)
  }
  list.replaceChildren(...items)
  if (focused) buttons.find(b => b.dataset.action === focused.dataset.action)?.focus({ preventScroll: true })
}
function stopExport () {
  journal.exporting = null
  $('historyExport').replaceChildren(icon('save'), '导出 CSV')
  historyControls()
}
async function exportHistory () {
  if (!journal.data?.items.length || journal.reading) return
  const run = {}
  journal.exporting = run
  historyControls()
  const filter = { ...journal.filters, limit: 500, ceiling: journal.cutoff, rows_only: 1 }
  const columns = [['日志编号', '本地时间', '类型', '级别', '待办编号', '请求编号', '模型用途', '模型', '说明']]
  const chunks = []
  let cursor = 0
  let count = 0
  try {
    do {
      $('historyExport').textContent = '取消导出 · ' + fmt(count)
      const result = await api.apiGet('history', { ...filter, before: cursor })
      if (journal.exporting !== run) return
      if (result.world !== filter.world || result.ceiling !== filter.ceiling || !Array.isArray(result.items) ||
          (result.next && (result.next === cursor || !result.items.length))) throw new Error()
      if (result.items.length) chunks.push(csvText(result.items.map(r => [
        r.id, eventTime(r.time), eventLabels[r.kind], historyLevels[r.level], r.goal || '', r.trace, roles[r.role] || '', r.model, r.text
      ])))
      count += result.items.length
      cursor = result.next
    } while (cursor)
    downloadCSV(columns, 'MinePartner_日志_' + eventTime(Date.now() / 1000).replace(/[-: ]/g, ''), chunks)
    toast('已导出 ' + fmt(count) + ' 条日志')
  } catch {
    if (journal.exporting === run) toast('日志导出中断，未生成不完整的文件。请重试。', true)
  } finally { if (journal.exporting === run) stopExport() }
}
