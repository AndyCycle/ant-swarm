let flow,
  focusId,
  snapshot,
  editing,
  posting = false,
  flowTimer
const flowBusy = () => posting || snapshot?.status === 'running'
function logo(key) {
  const p = settings.providers[key]
  return (
    '<span class="vendor" title="' +
    esc(p.name) +
    '">' +
    (key === 'demo'
      ? ant(0, true)
      : key === 'custom'
        ? icon('layers')
        : '<img src="/' + key + '.svg" alt="' + esc(p.name) + '">') +
    '</span>'
  )
}
function reveal(el) {
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches)
    el.animate(
      [
        { opacity: 0.25, transform: 'translateY(6px) scale(.99)' },
        { opacity: 1, transform: 'none' },
      ],
      { duration: 240, easing: 'cubic-bezier(.2,.7,.2,1)' },
    )
}
function sampleFlow() {
  const nodes = ['字段定义', '接口迁移', '文档同步', '榜单验收'].map((title, i) => {
    let config = copy(settings.defaults)
    config.task = {
      title,
      goal: [
        '将 score 字段统一改为 points。',
        '根据新字段更新 API。',
        '根据新字段更新文档。',
        '核对两个分支并交付榜单字段。',
      ][i],
      items: [['字段', 'API', '文档', '排行榜'][i]],
    }
    config.workers.length = [2, 3, 2, 2][i]
    return { id: 's' + i, config, inputs: [[], ['s0:1'], ['s0:1'], ['s1:1', 's2:1']][i] }
  })
  return { title: '排行榜迁移 · 离线示例', budget: 36, mode: 'auto', nodes }
}
const findNode = (id) => flow.nodes.find((n) => n.id === id)
const upstream = (ref) => ref.split(':')[0]
const parents = (n) => [...new Set(n.inputs.map(upstream))]
const statusNames = { queued: '等待上游', blocked: '上游未交付', incomplete: '部分未交付' }
const stateName = (s) => labels[s] || statusNames[s] || '待运行'
const nick = (n) => esc(n.config.task.title)
function routes() {
  const depths = {}
  function depth(n, path = []) {
    if (path.includes(n.id)) throw Error('这条连线会形成循环，请调整来源')
    if (n.id in depths) return depths[n.id]
    return (depths[n.id] = Math.max(0, ...parents(n).map((k) => depth(findNode(k), [...path, n.id]) + 1)))
  }
  flow.nodes.forEach((n) => depth(n))
  return depths
}
function resetFlow() {
  snapshot = null
  close()
  paintFlow()
}
function assign(plan) {
  flow = copy(plan)
  focusId = flow.nodes[0].id
  resetFlow()
}
function paintFlow() {
  if (!flow) return
  $('#plans').innerHTML = esc(flow.title) + icon('down', 15)
  const depth = routes(),
    levels = 1 + Math.max(...Object.values(depth))
  const ranks = Array.from({ length: levels }, (_, i) => flow.nodes.filter((n) => depth[n.id] === i))
  const width = Math.max($('#stage').clientWidth, levels * 221 + 12)
  const height = Math.max($('#stage').clientHeight, Math.max(...ranks.map((r) => r.length)) * 165)
  const paper = $('#paper')
  paper.style.width = width + 'px'
  paper.style.height = height + 'px'
  const xy = {}
  ranks.forEach((nodes, i) =>
    nodes.forEach((n, j) => (xy[n.id] = [(width * (i + 0.5)) / levels, (height * (j + 0.5)) / nodes.length])),
  )
  $('#groups').innerHTML = flow.nodes
    .map((n, i) => {
      const [x, y] = xy[n.id],
        cfg = n.config,
        list = cfg.workers
      const brands = [...new Set(list.map((w) => w.provider))]
      return (
        '<button class="groupNode c' +
        (i % 4) +
        (n.id === focusId ? ' chosen' : '') +
        '" data-group="' +
        n.id +
        '" style="left:' +
        x +
        'px;top:' +
        y +
        'px"><div class="row"><span class="index">S' +
        String(i + 1).padStart(2, '0') +
        '</span><small data-status></small></div><strong>' +
        nick(n) +
        '</strong><div class="row"><span class="crowd">' +
        list.map((w, j) => avatar(j)).join('') +
        '</span><span class="vendors">' +
        brands.map(logo).join('') +
        '</span></div></button>'
      )
    })
    .join('')
  $('#edges').innerHTML =
    '<defs><marker id="arrow" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0 0 7 3.5 0 7" fill="#439c78"/></marker></defs>' +
    flow.nodes
      .map((n) =>
        parents(n)
          .map((p) => {
            const [a, b] = xy[p],
              [c, d] = xy[n.id],
              mid = (a + c) / 2
            return (
              '<path data-to="' +
              n.id +
              '" d="M' +
              (a + 86) +
              ' ' +
              b +
              ' C' +
              mid +
              ' ' +
              b +
              ' ' +
              mid +
              ' ' +
              d +
              ' ' +
              (c - 92) +
              ' ' +
              d +
              '" fill="none" stroke="#64ab8d" stroke-width="2" marker-end="url(#arrow)"/>'
            )
          })
          .join(''),
      )
      .join('')
  all('.groupNode').forEach((el) => {
    el.onclick = () => {
      focusId = el.dataset.group
      all('.groupNode').forEach((x) => x.classList.toggle('chosen', el === x))
      inspectNode()
      reveal($('#inspector'))
    }
    el.ondblclick = () => {
      if (!flowBusy()) editNode()
    }
  })
  $('#wireCount').textContent = flow.nodes.reduce((s, n) => s + parents(n).length, 0) + ' 条连接'
  inspectNode()
  progress()
}
function inspectNode() {
  const n = findNode(focusId),
    cfg = n.config
  const step = flow.nodes.indexOf(n) + 1
  $('#inspector').innerHTML =
    '<div class="panel pad"><div class="row"><h2>群设置</h2><span class="tag">S' +
    String(step).padStart(2, '0') +
    '</span><button class="link" id="renameNode">' +
    icon('edit') +
    '编辑任务</button></div><h3>' +
    nick(n) +
    '</h3><p class="hint">' +
    esc(cfg.task.goal) +
    '</p><button id="team" class="lineBtn"><span>' +
    cfg.workers.length +
    ' 个成员</span><span class="vendors">' +
    cfg.workers.map((w) => logo(w.provider)).join('') +
    '</span>' +
    icon('right') +
    '</button><button id="connect" class="lineBtn"><span>上游产物</span><small>' +
    n.inputs.length +
    ' 项</small>' +
    icon('right') +
    '</button><div class="sources">' +
    (n.inputs
      .map((ref) => {
        const [k, i] = ref.split(':')
        let a = findNode(k)
        return '<span>' + nick(a) + ' · ' + esc(a.config.task.items[i - 1]) + '</span>'
      })
      .join('') || '<small>无依赖，可直接启动</small>') +
    '</div><div class="row"><button class="link" id="downstream">＋ 添加下游</button><div class="push"></div><button class="remove" id="deleteNode">移除群</button></div></div>' +
    '<div class="panel pad strategy"><h2>全局调度</h2><label>跨群传递<select id="mode">' +
    [
      ['dynamic', '动态成本'],
      ['auto', '固定阈值'],
      ['index', '按需读取'],
      ['inline', '全文传递'],
    ]
      .map(([k, s]) => opt(k, s, flow.mode))
      .join('') +
    '</select></label><p class="hint" id="modeHint"></p><label>共享调用预算<input id="flowLimit" type="number" min="1" max="36" value="' +
    flow.budget +
    '"></label><label>路径信息素<input id="learn" type="checkbox" role="switch"></label>' +
    '<label>自主调度<input id="autonomous" type="checkbox" role="switch"></label>' +
    '<p class="hint">信息素在本次应用会话内更新。自主调度优先执行能解锁更多下游的群，并为后续任务预留调用。不会添加未经授权的连线。</p></div>'
  for (const key of ['learn', 'autonomous']) {
    $('#' + key).checked = !!flow[key]
    $('#' + key).onchange = (e) => {
      flow[key] = e.target.checked
      resetFlow()
    }
  }
  $('#modeHint').textContent = {
    dynamic: '根据正文长度、读取概率和额外决策开销比较直传与索引。下方展开记录可查看估算。',
    auto: '不超过 600 字节的产物随任务发送，长内容按需读取。',
    index: '只发送产物索引。读取正文需要模型执行操作。',
    inline: '将所选产物的完整正文写入下游任务。',
  }[flow.mode]
  $('#renameNode').onclick = editTaskNode
  $('#team').onclick = editNode
  $('#connect').onclick = connect
  $('#downstream').onclick = () => addNode(true)
  $('#deleteNode').disabled = flow.nodes.length <= 2
  $('#deleteNode').onclick = () => {
    if (!confirm('移除此群及其相关连线？')) return
    flow.nodes = flow.nodes.filter((x) => x !== n)
    for (const x of flow.nodes) x.inputs = x.inputs.filter((ref) => upstream(ref) !== n.id)
    focusId = flow.nodes[0].id
    resetFlow()
  }
  $('#flowLimit').onchange = (e) => {
    flow.budget = Math.min(36, Math.max(1, Math.round(+e.target.value) || 1))
    resetFlow()
  }
  $('#mode').onchange = (e) => {
    flow.mode = e.target.value
    resetFlow()
  }
  if (flowBusy()) all('#inspector :is(button,input,select)').forEach((x) => (x.disabled = true))
}
function editTaskNode() {
  const n = findNode(focusId),
    c = n.config
  modal(
    '群任务',
    '<label>群名称<input maxlength="80" id="groupTitle" value="' +
      nick(n) +
      '"></label><label>运行方式<select id="groupKind">' +
      opt('demo', '字段迁移演示', c.demo ? 'demo' : '') +
      opt('text', '自定义文本任务', c.demo ? '' : 'text') +
      '</select></label><label>任务目标<textarea id="groupGoal" rows="3" maxlength="8000">' +
      esc(c.task.goal) +
      '</textarea></label><label>交付物 · 每行一项<textarea id="groupItems" rows="3">' +
      esc(c.task.items.join('\n')) +
      '</textarea></label><p class="hint">演示目标固定为 points。修改交付物列表会断开该群的输出连线，需重新选择。文本任务请配真实模型。</p>',
    ok(),
  )
  saveAction(() => {
    const title = $('#groupTitle').value.trim(),
      goal = $('#groupGoal').value.trim(),
      items = $('#groupItems')
        .value.split('\n')
        .map((s) => s.trim())
        .filter(Boolean)
    if (!title || !goal || !items.length || items.length > 12 || items.some((s) => s.length > 100))
      throw Error('填写名称、任务和 1 至 12 项交付物，每项最多 100 字')
    if (JSON.stringify(items) !== JSON.stringify(c.task.items))
      for (const x of flow.nodes) x.inputs = x.inputs.filter((r) => upstream(r) !== n.id)
    c.task = { title, goal, items }
    c.demo = $('#groupKind').value === 'demo'
    resetFlow()
  })
}
function addNode(link) {
  if (flow.nodes.length >= 12) return toast('单流程最多 12 个群')
  const config = copy(settings.defaults)
  config.task = {
    title: '新群 ' + (flow.nodes.length + 1),
    goal: '将目标字段更新为 points。',
    items: ['字段'],
  }
  const node = { id: 's' + Date.now(), inputs: link ? [focusId + ':1'] : [], config }
  flow.nodes.push(node)
  focusId = node.id
  resetFlow()
  $('.chosen').scrollIntoView({ block: 'nearest', inline: 'nearest' })
  editTaskNode()
}
function connect() {
  const n = findNode(focusId)
  modal(
    '选择上游产物',
    '<p class="hint">勾选即可连线。只分享已选交付物，取消勾选会移除对应依赖。</p>' +
      flow.nodes
        .filter((x) => x !== n)
        .map(
          (x) =>
            '<h3>' +
            nick(x) +
            '</h3>' +
            x.config.task.items
              .map((s, i) => {
                let id = x.id + ':' + (i + 1)
                return (
                  '<label class="wire"><input type="checkbox" value="' +
                  id +
                  '" ' +
                  (n.inputs.includes(id) ? 'checked' : '') +
                  '>' +
                  esc(s) +
                  '</label>'
                )
              })
              .join(''),
        )
        .join(''),
    ok('更新连线'),
  )
  saveAction(() => {
    const old = n.inputs
    n.inputs = all('.wire input:checked').map((e) => e.value)
    try {
      routes()
    } catch (e) {
      n.inputs = old
      throw e
    }
    resetFlow()
  })
}
function editNode() {
  if (lock() || flowBusy()) return toast('请等待当前任务结束')
  editing = { cfg, name, run, tab }
  cfg = copy(findNode(focusId).config)
  name = '载入编队'
  run = null
  tab = 'events'
  $('#returnRow').hidden = false
  $('#editingTitle').textContent = cfg.task.title
  $('#home').classList.add('editing')
  page('home')
  render()
  selectTab('events')
}
function exitEditor(apply) {
  if (apply) {
    const node = findNode(focusId)
    node.config = { ...copy(cfg), task: node.config.task, demo: node.config.demo }
    snapshot = null
  }
  ;({ cfg, name, run, tab } = editing)
  editing = null
  $('#returnRow').hidden = true
  $('#home').classList.remove('editing')
  render()
  selectTab(tab)
}
function progress() {
  const stages = snapshot?.stages || {},
    running = flowBusy()
  $('#launchFlow').className = running ? 'danger' : 'primary'
  $('#launchFlow').innerHTML = running ? icon('stop') + '停止编排' : icon('play') + '运行编排'
  $('#flowState').textContent = stateName(snapshot?.status)
  for (const k of ['#newNode', '#plans', '#saveFlow', '#archives']) $(k).disabled = running
  for (const el of all('.groupNode')) {
    const s = stages[el.dataset.group]?.status
    el.querySelector('small').textContent = stateName(s)
    el.querySelectorAll('.avatar').forEach((avatar, i) =>
      avatar.classList.toggle('claiming', s === 'running' && stages[el.dataset.group].worker === i + 1),
    )
    el.classList.toggle('working', s === 'running')
    el.classList.toggle('done', s === 'candidate_delivered')
  }
  for (const path of all('[data-to]'))
    path.classList.toggle('sending', stages[path.dataset.to]?.status === 'running')
  const completed = Object.values(stages).filter((s) => s.status === 'candidate_delivered').length
  $('#totals').innerHTML = [
    ['grid', '已交付群', completed, '/ ' + flow.nodes.length],
    ['call', '模型调用', snapshot?.calls || 0, '/ ' + flow.budget],
    ['flow', '跨群载荷', snapshot?.bytes || 0, 'B'],
    ['clock', '运行耗时', Math.round(snapshot?.seconds || 0), 's'],
  ]
    .map(
      ([ic, t, v, u]) =>
        '<div class="stat"><label>' +
        icon(ic, 16) +
        t +
        '</label><strong>' +
        v +
        '</strong> <small>' +
        u +
        '</small></div>',
    )
    .join('')
  const open = all('#deliveries details[open]').map((e) => e.dataset.id)
  $('#deliveries').innerHTML = flow.nodes
    .map((n) => {
      const st = stages[n.id] || {}
      return (
        '<details data-id="' +
        n.id +
        '" ' +
        (open.includes(n.id) ? 'open' : '') +
        '><summary>' +
        nick(n) +
        '<span>' +
        stateName(st.status) +
        ' · ' +
        (st.calls || 0) +
        ' 次调用</span></summary><p class="hint">跨群载荷 ' +
        (st.bytes || 0) +
        ' B · 按需读取 ' +
        (st.reads || 0) +
        ' 次 · 群内交接 ' +
        (st.handoffs || 0) +
        ' 次 · ' +
        (st.tokens ?? '—') +
        ' tokens</p>' +
        Object.entries(st.routes || {})
          .map(
            ([ref, r]) =>
              '<p class="hint">' +
              esc(ref) +
              ' · ' +
              (r.inline ? '直传' : '索引') +
              ' · 需求估计 ' +
              Math.round(r.probability * 100) +
              '% · 直传 ' +
              r.send +
              ' / 按需 ' +
              r.fetch +
              ' 估算增量 token</p>',
          )
          .join('') +
        n.config.task.items
          .map(
            (s, i) => '<p class="hint">' + esc(s) + '</p><pre>' + esc(st.data?.[i] || '暂无交付') + '</pre>',
          )
          .join('') +
        '</details>'
      )
    })
    .join('')
}
async function watchFlow(id) {
  clearTimeout(flowTimer)
  try {
    snapshot = await api('/flow/' + id)
    if (snapshot.status === 'running') flowTimer = setTimeout(() => watchFlow(id), 450)
    else inspectNode()
    progress()
  } catch (e) {
    toast(e.message)
  }
}
async function startFlow() {
  if (posting) return
  if (flowBusy()) {
    await api('/stop', { id: snapshot.id })
    return toast('已请求停止')
  }
  if (lock()) return toast('请先等待单群任务结束')
  for (const n of flow.nodes)
    if (!n.config.demo && n.config.workers.some((w) => w.provider === 'demo'))
      return toast(n.config.task.title + ' 需先配置真实模型')
  if (
    flow.nodes.some((n) => n.config.workers.some((w) => w.provider !== 'demo')) &&
    !confirm(
      '所选供应商将接收各群任务及连线指定的产物。最多调用 ' +
        flow.budget +
        ' 次，按供应商规则计费。确认运行？',
    )
  )
    return
  posting = true
  inspectNode()
  progress()
  try {
    const info = await api('/flow', flow)
    snapshot = { id: info.id, status: 'running' }
  } finally {
    posting = false
    inspectNode()
    progress()
  }
  await watchFlow(snapshot.id)
}
function savedFlows() {
  return JSON.parse(localStorage.getItem('ant-flows') || '[]')
}
function plans() {
  const saved = savedFlows()
  modal(
    '切换流程',
    '<button id="exampleFlow" class="list">排行榜迁移 · 离线示例</button>' +
      saved
        .map(
          (v, i) =>
            '<div class="row"><button class="list" data-plan="' +
            i +
            '">' +
            esc(v.title) +
            '</button><button class="remove" data-drop="' +
            i +
            '">删除</button></div>',
        )
        .join(''),
  )
  $('#exampleFlow').onclick = () => assign(sampleFlow())
  all('[data-plan]').forEach((b) => (b.onclick = () => assign(saved[+b.dataset.plan])))
  all('[data-drop]').forEach(
    (b) =>
      (b.onclick = () => {
        if (confirm('删除此流程？')) {
          saved.splice(+b.dataset.drop, 1)
          localStorage.setItem('ant-flows', JSON.stringify(saved))
          plans()
        }
      }),
  )
}
function initFlow(active) {
  flow = sampleFlow()
  focusId = flow.nodes[0].id
  $('#backFlow').onclick = () => {
    exitEditor(false)
    page('network')
  }
  $('#applyNode').onclick = () => {
    exitEditor(true)
    page('network')
  }
  $('#plans').onclick = plans
  $('#launchFlow').onclick = startFlow
  $('#newNode').onclick = () => addNode(false)
  $('#arrange').onclick = () => {
    paintFlow()
    $('#stage').scrollTo(0, 0)
    reveal($('#paper'))
  }
  $('#saveFlow').onclick = () => {
    modal(
      '保存流程',
      '<label>流程名称<input id="flowTitle" maxlength="80" value="' +
        esc(flow.title) +
        '"></label><p class="hint">任务正文、模型与连接保存在当前设备，不含密钥。</p>',
      ok(),
    )
    saveAction(() => {
      const title = $('#flowTitle').value.trim()
      if (!title) throw Error('请填写流程名称')
      const saved = savedFlows()
      if (saved.some((p) => p.title === title) && !confirm('覆盖同名流程？')) return
      flow.title = title
      localStorage.setItem('ant-flows', JSON.stringify([flow, ...saved.filter((p) => p.title !== title)]))
      close()
      paintFlow()
      toast('已保存')
    })
  }
  $('#archives').onclick = async () => {
    const list = (await api('/api')).flows
    modal(
      '编排记录',
      list
        .map(
          (v, i) =>
            '<button class="list" data-archive="' +
            i +
            '">' +
            esc(v.plan.title) +
            ' · ' +
            v.time.replace('T', ' ') +
            '</button>',
        )
        .join('') || '<p class="hint">尚未运行编排。</p>',
    )
    all('[data-archive]').forEach(
      (b) =>
        (b.onclick = async () => {
          const v = list[+b.dataset.archive]
          assign(v.plan)
          await watchFlow(v.id)
        }),
    )
  }
  if (active) {
    flow = settings.flows.find((f) => f.id === active).plan
    focusId = flow.nodes[0].id
    snapshot = { id: active, status: 'running' }
    watchFlow(active)
  }
  let wait
  window.addEventListener('resize', () => {
    clearTimeout(wait)
    wait = setTimeout(() => {
      if (currentPage === 'network') paintFlow()
    }, 150)
  })
}
