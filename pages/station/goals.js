'use strict'

// Refresh status independently of the task editor, selection and keyboard focus.
const goalPhases = { active: '进行中', waiting: '排队中', paused: '已暂停', blocked: '待处理', review: '待核对' }
let goalSignature = ''

function initGoals () {
  const field = $('goalLine')
  for (const text of ['备齐一把石镐', '备齐16根火把', '去找铁矿', '穿上护甲', '备齐营地材料']) {
    const add = btn('＋ ' + text, () => {
      const next = [field.value.trim(), text].filter(Boolean).join('\n')
      if (next.length <= field.maxLength) field.value = next
      else toast('目标太长，请分批添加。', true)
      field.focus()
    }, 'compact')
    add.type = 'button'
    $('goalExamples').append(add)
  }
  $('goalForm').onsubmit = async e => {
    e.preventDefault()
    const value = field.value
    const action = value.split(/\r?\n/).map(s => s.trim()).filter(Boolean).join(' -> ')
    if (!action) { field.focus(); return }
    const kind = e.submitter?.value || 'append'
    const result = await control('goals', { kind, action, goals_revision: state.goals?.revision })
    if (result && field.value === value) field.value = ''
  }
  $('pauseGoals').onclick = () => changeGoal('pause')
  $('resumeGoals').onclick = () => changeGoal('resume')
  $('clearGoals').onclick = () => changeGoal('clear')
}

async function changeGoal (kind, row) {
  const rev = state.goals?.revision
  const affected = new Set(row ? [row.id] : [])
  const linked = []
  if (row) for (const step of state.goals.items) {
    if (!affected.has(step.requires)) continue
    affected.add(step.id)
    linked.push('#' + step.id + ' ' + step.title)
  }
  const consequences = linked.length ? '还会一并移除依赖它的 ' + linked.join('、') + '。' : ''
  if (kind === 'clear' && !await ask('清空未执行项？', '移除这个世界中排队、暂停和待核对的目标。正在做的事和完成记录会保留。', '清空未执行项')) return
  if (kind === 'remove' && !await ask('移除这项待办？', '#' + row.id + '　' + row.title + '。' + consequences + '其余项将按新顺序执行。', '移除')) return
  if (kind === 'cancel' && !await ask('立即取消当前目标？', '停止并移除 #' + row.id + '，保留已完成的部分。' + consequences + '队列剩余项将暂停，确认后可继续。', '停止并移除')) return
  await control('goals', { kind, id: row?.id, goals_revision: rev })
}

function goalButton (text, kind, row, disabled = false, cls = '') {
  const button = btn(text, () => changeGoal(kind, row), 'compact ' + cls)
  button.disabled = disabled
  button.dataset.kind = kind
  button.setAttribute('aria-label', text + ' · #' + row.id + ' ' + row.title)
  return button
}

function renderGoals () {
  const b = state.state
  const board = state.goals || { items: [], recent: [] }
  const active = board.items.find(r => r.status === 'active')
  const rest = board.items.filter(r => r !== active)
  const next = rest.find(r => r.id === board.next_id)
  const waiting = rest.find(r => r.status === 'waiting')
  const issue = rest.find(r => ['blocked', 'review'].includes(r.status))
  const count = $('goalCount')
  count.hidden = !board.items.length
  count.textContent = board.items.length > 99 ? '99+' : String(board.items.length)
  count.classList.toggle('issue', !!issue)
  const current = active || next || issue || waiting || rest[0]
  $('goalSummary').textContent = current
    ? (current === next ? '下一项' : goalPhases[current.status]) + ' #' + current.id + ' · ' + current.title
    : board.recent.length ? '刚完成 · ' + board.recent[0].title : '可以把下一件事加入待办'
  $('goalWorld').textContent = [config.active_profile || config.settings.username, b.online ? '在线' : '离线', '各服务器分开保存'].filter(Boolean).join(' · ')
  $('goalMode').textContent = options[state.autonomy_mode] || '手动安排'
  $('queueSize').textContent = rest.length + ' 项'
  $('doneSize').textContent = board.recent.length ? '最近 ' + board.recent.length + ' 项' : ''
  $('pauseGoals').disabled = !waiting && (!active || !!active.pause_after)
  const eligible = rest.filter(r => ['paused', 'blocked'].includes(r.status))
  $('resumeGoals').disabled = !b.online || (!eligible.length && !active?.pause_after) || !eligible.every(r => r.authorized)
  $('clearGoals').disabled = !rest.length
  const alert = board.error || (rest.some(r => !r.authorized)
    ? '有玩家待办在等待原会话授权。请原玩家在原会话说「继续待办」。'
    : b.online ? issue ? '#' + issue.id + ' ' + issue.title + ' · ' + (issue.reason || '请核对现场后再继续') : ''
      : waiting ? '正在等本次上号完成。排队中的任务会自动开始，已暂停的待办保持暂停。'
        : '可以先列好目标。进入游戏后点「继续待办」开始。')
  $('goalAlert').textContent = alert
  $('goalAlert').hidden = !alert
  const task = b.task
  const stage = b.reflex || (b.suspended ? '急停中' : task ? labels[task.op] || task.op : b.escort ? (labels[b.escort.mode] || '同行') + ' · ' + b.escort.player : '')
  const headline = active ? active.title : state.awaiting ? '等待引擎核实结果' : stage || (!b.online ? '等待加入游戏' : state.thinking ? '正在规划' : '等待下一件事')
  const now = $('goalLive')
  const liveTitle = div('row between', el('strong', headline), el('span', active ? '#' + active.id + ' · ' + active.source : task?.autonomous ? '自主行动' : b.online ? '在线' : '离线', 'goalTag'))
  const info = task?.progress
  const parts = [liveTitle]
  if (info) {
    parts.push(div('row between goalProgress', el('span', info.note || stage), el('b', info.done + ' / ' + info.total)), progress(info.done, info.total, '当前步骤进度'))
  } else if (active || state.autonomy_priority || rest.length) {
    parts.push(el('small', active ? (b.reflex || '正在确认周围环境和背包')
      : next ? '下一项 · #' + next.id + ' ' + next.title
        : waiting?.reason || (rest.length ? '暂无可执行的待办' : '生存重点 · ' + state.autonomy_priority)))
  }
  if (active?.pause_after) parts.push(el('small', '当前项完成后暂停，点击「继续待办」可恢复调度。'))
  if (state.awaiting) {
    const copy = state.awaiting.observed ? '已看到执行进度，正在等最终结果。' : '尚未收到接单确认，正在核对任务编号。'
    parts.push(el('small', copy + '不会重复下单。', 'goalReason'))
    if (!active && state.awaiting.trace) parts.push(traceHistory(state.awaiting))
  }
  if (state.recovering) parts.push(div('row', el('small', '避险后将重新确认上一项目标，收到新指令就停止恢复。'), traceHistory({ trace: state.recovering })))
  if (active?.fresh_delivery) parts.push(el('small', '只交付本次新增的物品，保留原有装备。'))
  if (active) parts.push(div('row', ...goalLinks(active),
    goalButton(active.pause_after ? '取消暂停' : '做完后暂停', active.pause_after ? 'resume' : 'pause', active),
    goalButton('取消当前项', 'cancel', active, false, 'removeGoal')))
  const previous = document.activeElement?.closest('#goalLive') ? document.activeElement.dataset.kind : ''
  now.replaceChildren(...parts)
  if (previous) now.querySelector('[data-kind="' + previous + '"]')?.focus({ preventScroll: true })

  const signature = JSON.stringify([board.revision, b.online, board.next_id, board.items, board.recent])
  if (signature === goalSignature) return
  goalSignature = signature
  const focused = document.activeElement?.closest('#goalRows li')
  const focusKind = document.activeElement?.dataset.kind
  const entries = rest.map((row, i) => {
    const item = el('li', null, 'goalRow')
    item.dataset.goal = row.id
    const tag = el('span', row === next ? '下一项' : row.status === 'waiting' && !b.online ? '待上线' : goalPhases[row.status] || '等待', 'goalTag ' + row.status)
    const title = div('row goalName', el('b', row.title), tag)
    const copy = div('goalCopy', title, el('small', '#' + row.id + ' · ' + row.source + (row.dimension ? ' · ' + row.dimension : '')))
    if (row.reason) copy.append(el('small', row.reason, ['blocked', 'review'].includes(row.status) ? 'goalReason' : ''))
    if (row.fresh_delivery) copy.append(el('small', '仅交付本次新增的物品', 'freshDelivery'))
    if (row.status === 'review') copy.append(el('small', '请核对已完成的部分，再移除或重新安排。'))
    const actions = div('row goalButtons')
    if (['paused', 'blocked'].includes(row.status)) actions.append(goalButton('继续', 'resume', row, !b.online || !row.authorized, 'solid'))
    if (row.status === 'waiting') actions.append(goalButton('暂停', 'pause', row))
    actions.append(goalButton('置顶', 'top', row, !i || (!!row.requires && row.requires !== active?.id)),
      goalButton('上移', 'up', row, !i || row.requires === rest[i - 1]?.id),
      goalButton('下移', 'down', row, i === rest.length - 1 || rest[i + 1]?.requires === row.id),
      goalButton('移除', 'remove', row, false, 'removeGoal'), ...goalLinks(row))
    item.append(el('span', String(i + 1).padStart(2, '0'), 'goalIndex'), copy, actions)
    return item
  })
  $('goalRows').replaceChildren(...(entries.length ? entries : [el('li', active ? '这是最后一项，完成后会回到原来的模式。' : '队列还是空的。添加目标后，旅伴会逐项完成。', 'emptyGoals')]))
  if (focused && focusKind) {
    entries.find(r => r.dataset.goal === focused.dataset.goal)?.querySelector('[data-kind="' + focusKind + '"]')?.focus({ preventScroll: true })
  }
  $('finishedGoals').replaceChildren(...(board.recent.length ? board.recent.map(r => {
    const date = new Date(r.time * 1000)
    return div('line', div('', el('b', r.title), el('small', '#' + r.id + ' · ' + r.source), div('row', ...goalLinks(r))),
      el('small', date.toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })))
  }) : [blank('完成的目标会留在这里。')]))
}
