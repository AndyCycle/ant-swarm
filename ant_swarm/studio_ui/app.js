const $ = (s) => document.querySelector(s),
  all = (s) => [...document.querySelectorAll(s)]
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => '&#' + c.charCodeAt(0) + ';')
const copy = (o) => structuredClone(o),
  num = (i) => 'Worker 0' + (i + 1)
const tint = (i) => '--accent:' + colors[i][1] + ';--tint:' + colors[i][2]
const avatar = (i) => '<span class="avatar">' + ant(i) + '</span>'
const opt = (value, label, sel) =>
  '<option value="' + esc(value) + '" ' + (value === sel ? 'selected' : '') + '>' + esc(label) + '</option>'
let settings,
  cfg,
  run,
  tab = 'events',
  zoom = 1,
  currentPage = 'home',
  name = '默认编队',
  busy = false,
  timer,
  notice
let presets = JSON.parse(localStorage.getItem('ant-formations') || '[]')
const labels = {
  candidate_delivered: '已交付',
  model_error: '模型异常',
  running: '运行中',
  call_budget_exhausted: '预算用尽',
  wall_time_exhausted: '运行超时',
  stopped: '已停止',
  interrupted: '已中断',
  internal_error: '运行异常',
}
const status = (r) => (r ? (r.sample ? '离线演示 · ' : '') + (labels[r.status] || r.status) : '待运行')
const badge = (r) =>
  '<span class="status ' +
  (r && !['running', 'candidate_delivered'].includes(r.status) ? 'warning' : '') +
  '">' +
  esc(status(r)) +
  '</span>'
const tag = (s, i) =>
  '<span class="who" style="' +
  (i ? tint(i - 1) : '--accent:#5e7165;--tint:#f0f4f1') +
  '">' +
  esc(s) +
  '</span>'
const keys = () => Object.keys(settings.providers)
const ready = (p) => settings.providers[p].configured
function toast(t) {
  clearTimeout(notice)
  $('#toast').textContent = t
  $('#toast').style.display = 'block'
  notice = setTimeout(() => ($('#toast').style.display = 'none'), 3600)
}
async function api(path, body) {
  const response = await fetch(
    path,
    body
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Studio': '1' },
          body: JSON.stringify(body),
        }
      : {},
  )
  const result = await response.json()
  if (!response.ok) throw Error(result.error || '服务异常')
  return result
}
function error(e) {
  if ($('#dlg').open) $('#error').textContent = e.message
  else toast(e.message)
}
window.addEventListener('unhandledrejection', (e) => error(e.reason))
const close = () => $('#dlg').close()
function modal(title, html, buttons = '') {
  $('#modal').innerHTML =
    '<div class="row"><h2>' +
    esc(title) +
    '</h2><div class="push"></div><button id="close" class="square" aria-label="关闭">' +
    icon('close') +
    '</button></div>' +
    html +
    '<div class="error" id="error" role="alert"></div><div class="row">' +
    buttons +
    '</div>'
  $('#close').onclick = close
  if (!$('#dlg').open) $('#dlg').showModal()
}
function ok(label = '保存') {
  return (
    '<div class="push"></div><button id="cancel" class="outline">取消</button><button class="primary" id="ok">' +
    label +
    '</button>'
  )
}
function saveAction(fn) {
  $('#cancel').onclick = close
  $('#ok').onclick = async () => {
    try {
      await fn()
    } catch (e) {
      error(e)
    }
  }
}
function lock() {
  return busy || run?.status === 'running'
}
function changed() {
  run = null
  close()
  render()
}
async function page(p) {
  if (editing && p !== 'home') exitEditor(false)
  currentPage = p
  for (const s of all('main>section')) s.hidden = s.id !== p
  reveal($('#' + p))
  all('nav button').forEach((b) => b.classList.toggle('sel', b.dataset.page === p))
  if (p === 'network') paintFlow()
  if (p === 'providers') catalog()
  if (p === 'history') await historyPage()
}
function metrics(r) {
  const ev = r?.events || [],
    calls = ev.filter((e) => e.event === 'model_replied'),
    bytes = ev.filter((e) => e.event === 'evidence_view').reduce((a, b) => a + b.bytes, 0)
  const checks = r?.checks || []
  const billable = calls.filter((e) => r.config.workers[e.worker - 1].provider !== 'demo')
  const token =
    billable.length && billable.every((e) => e.usage?.total_tokens != null)
      ? billable.reduce((a, b) => a + b.usage.total_tokens, 0)
      : null
  return {
    calls: calls.length,
    bytes,
    hand: ev.filter((e) => e.event === 'handoff').length,
    pass: checks.filter((c) => c.status === 'pass').length,
    token,
  }
}
function draw() {
  const m = metrics(run)
  $('#state').innerHTML = badge(run)
  $('#start').innerHTML = lock() ? icon('stop') + '停止运行' : icon('play') + '运行任务'
  $('#start').className = lock() ? 'danger' : 'primary'
  const active = run?.events.filter((e) => e.event === 'claimed').at(-1)?.worker
  document.querySelectorAll('.terrain animateMotion').forEach((animation) => {
    const svg = animation.ownerSVGElement
    if (lock() && !matchMedia('(prefers-reduced-motion: reduce)').matches) svg.unpauseAnimations()
    else {
      svg.setCurrentTime(0.12)
      svg.pauseAnimations()
    }
  })
  all('.node').forEach((el, i) => el.classList.toggle('active', lock() && active === i + 1))
  $('#metrics').innerHTML = [
    ['call', '模型调用', m.calls, '/ ' + cfg.budget],
    ['flow', '任务交接', m.hand, '次'],
    ['pulse', '证据传递', (m.bytes / 1024).toFixed(2), 'KB'],
    ['check', '公开检查', m.pass, '/ ' + cfg.task.items.length],
  ]
    .map(
      ([i, t, v, u]) =>
        '<div class="stat"><label>' +
        icon(i, 16) +
        t +
        '</label><strong>' +
        v +
        '</strong><small>' +
        u +
        '</small></div>',
    )
    .join('')
  $('#download').disabled = !run
  all('aside button,aside select,aside input,#preset,#save,.node').forEach((el) => (el.disabled = lock()))
  feed()
}
function render() {
  $('#preset').innerHTML = esc(name) + icon('down', 15)
  $('#task').innerHTML = '<h3>' + esc(cfg.task.title) + '</h3><p>' + esc(cfg.task.goal) + '</p>'
  $('#count').textContent = cfg.workers.length + ' / 3'
  $('#add').hidden = cfg.workers.length === 3
  $('#strategy').value = cfg.strategy
  $('#budget').value = cfg.budget
  $('#compact').checked = cfg.compact
  $('#quantumRow').hidden = cfg.demo
  $('#quantum').value = cfg.quantum
  const worker = (w, i, small) =>
    '<button data-worker="' +
    i +
    '" class="' +
    (small ? 'node n' + i : 'member') +
    '" style="' +
    tint(i) +
    '">' +
    '<span class="identity">' +
    avatar(i) +
    logo(w.provider) +
    '</span>' +
    '<span class="membertext"><strong>' +
    num(i) +
    '</strong><small>' +
    esc(
      w.provider === 'demo'
        ? '离线模拟'
        : small
          ? w.model
          : settings.providers[w.provider].name + ' · ' + w.model,
    ) +
    '</small></span>' +
    (small ? '' : icon('right', 16)) +
    '</button>'
  $('#members').innerHTML = cfg.workers.map((w, i) => worker(w, i, false)).join('')
  $('#scene').innerHTML =
    terrain() +
    trails(cfg.workers.length) +
    '<button class="center" id="hub">' +
    hub +
    '<span>共享环境</span></button>' +
    cfg.workers.map((w, i) => worker(w, i, true)).join('')
  all('[data-worker]').forEach((el) => (el.onclick = () => member(+el.dataset.worker)))
  $('#hub').onclick = () => {
    selectTab('evidence')
    $('.feed').scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }
  draw()
}
function selectTab(t) {
  tab = t
  all('.tabs [data-tab]').forEach((b) => b.classList.toggle('sel', b.dataset.tab === t))
  feed()
}
function feed() {
  const e = run?.events || [],
    m = metrics(run),
    f = $('#feed')
  const empty = (t) => '<p class="hint" style="padding:20px 0">' + t + '</p>'
  if (tab === 'usage') {
    f.innerHTML =
      cfg.workers
        .map((w, i) => {
          const events = e.filter((x) => x.worker === i + 1),
            calls = events.filter((x) => x.event === 'model_replied')
          const sum = (k) =>
            calls.length && calls.every((x) => x.usage?.[k] != null)
              ? calls.reduce((s, x) => s + x.usage[k], 0).toLocaleString()
              : '—'
          const bytes = events.filter((x) => x.event === 'evidence_view').reduce((s, x) => s + x.bytes, 0)
          return (
            '<div class="event">' +
            tag(num(i), i + 1) +
            '<div class="membertext"><strong>' +
            esc(settings.providers[w.provider].name + ' · ' + w.model) +
            '</strong><p class="hint">' +
            calls.length +
            ' 次调用 · ' +
            bytes +
            ' B 证据 · 输入 ' +
            sum('prompt_tokens') +
            ' / 输出 ' +
            sum('completion_tokens') +
            ' tokens</p></div></div>'
          )
        })
        .join('') + empty('仅统计领取时新增的视图，未计历史重传。— 表示无用量数据。')
    return
  }
  if (tab === 'evidence') {
    f.innerHTML =
      e
        .filter((x) => x.event === 'evidence')
        .reverse()
        .map(
          (x) =>
            '<details><summary>#' +
            x.id +
            '　' +
            (x.worker ? num(x.worker - 1) : '公开检查') +
            ' · ' +
            esc(x.payload.name || '环境操作') +
            '</summary><pre>' +
            esc(JSON.stringify(x.payload, null, 2)) +
            '</pre></details>',
        )
        .join('') || empty('运行后查看环境观察与公开检查。')
    return
  }
  if (tab === 'outputs') {
    f.innerHTML = run?.data
      ? '<div class="row" style="margin-top:12px"><span class="hint">检查仅覆盖公开条件，请核对内容。</span><button class="link" id="copy">' +
        icon('copy') +
        '复制全部</button></div>' +
        run.data
          .map(
            (s, i) =>
              '<h3 style="margin-top:12px">' +
              esc(cfg.task.items[i]) +
              '</h3><pre>' +
              esc(s || '尚无内容') +
              '</pre>',
          )
          .join('')
      : empty('任务结束后可在这里查看交付物。')
    if ($('#copy'))
      $('#copy').onclick = async () => {
        await navigator.clipboard.writeText(run.data.map((s, i) => cfg.task.items[i] + '\n' + s).join('\n\n'))
        toast('已复制交付物')
      }
    return
  }
  const rows = []
  function line(w, t, meta = '') {
    rows.push(
      '<div class="event"><time>' +
        String(rows.length + 1).padStart(2, '0') +
        '</time>' +
        tag(w ? num(w - 1) : '系统', w) +
        '<p>' +
        esc(t) +
        '</p><small>' +
        esc(meta) +
        '</small></div>',
    )
  }
  for (const x of e) {
    if (x.event === 'started') line(0, '已创建共享环境', cfg.workers.length + ' 个成员')
    if (x.event === 'claimed')
      line(
        x.worker,
        x.signal === 'advance-goal'
          ? x.revision
            ? '领取交付检查'
            : '领取初始任务'
          : '领取信号 · ' + x.signal.slice(6),
        '版本 ' + x.revision,
      )
    if (x.event === 'evidence' && x.kind === 'observation')
      line(
        x.worker,
        (x.payload.exit ? '操作失败 · ' : '已执行 · ') + x.payload.command.split('\n')[0],
        '证据 #' + x.id,
      )
    if (x.event === 'handoff')
      line(0, num(x.previous - 1) + ' → ' + num(x.worker - 1) + '　通过环境交接', '版本 ' + x.shared_revision)
    if (x.event === 'model_error') line(0, '请求中止 · ' + x.reason)
    if (x.event === 'delivery_requested')
      line(x.worker, x.accepted ? '公开检查通过，已交付' : '检查未通过，继续修订')
  }
  if (run && run.status !== 'running')
    line(
      0,
      status(run) + ' · ' + (m.token === null ? '无 Token 用量' : m.token.toLocaleString() + ' tokens'),
      (run.seconds ?? '—') + ' s',
    )
  f.innerHTML = rows.reverse().join('') || empty('配置已就绪，运行后将在此显示任务流转。')
}
function member(i) {
  const w = cfg.workers[i] || {
    provider: cfg.demo ? 'demo' : 'ollama',
    model: cfg.demo ? 'Mock' : 'qwen3:8b',
  }
  modal(
    cfg.workers[i] ? num(i) : '添加成员',
    '<label>模型供应商<div class="selectBrand"><span id="choiceMark"></span><select id="provider">' +
      keys()
        .map((k) => opt(k, settings.providers[k].name, w.provider))
        .join('') +
      '</select></div></label><label>模型 ID / 接入点 ID<input id="model" maxlength="180" value="' +
      esc(w.model) +
      '"></label><div id="providerHint" class="hint"></div><button class="link" style="margin-top:14px" id="toSettings">配置连接</button>',
    (cfg.workers[i] && cfg.workers.length > 1 ? '<button id="remove" class="remove">移除成员</button>' : '') +
      ok(),
  )
  if (cfg.workers.length > 1 && cfg.workers[i])
    $('#error').insertAdjacentHTML(
      'beforebegin',
      '<label style="display:flex;align-items:center;gap:10px"><input id="allWorkers" style="width:36px;margin:0" type="checkbox">应用到所有成员</label>',
    )
  const update = () => {
    const k = $('#provider').value
    $('#choiceMark').innerHTML = logo(k)
    $('#model').disabled = k === 'demo'
    $('#toSettings').hidden = ['demo', 'codex'].includes(k)
    $('#providerHint').textContent =
      k === 'demo'
        ? '离线模型仅支持排行榜示例。'
        : ready(k)
          ? '已具备本地连接配置，请核对实际可用的模型 ID。'
          : '需要配置连接后才能运行。'
  }
  update()
  $('#provider').onchange = (e) => {
    $('#model').value = settings.providers[e.target.value].example
    update()
  }
  $('#toSettings').onclick = () => {
    let item = { provider: $('#provider').value, model: $('#model').value }
    connection(item.provider, () => {
      member(i)
      $('#provider').value = item.provider
      $('#model').value = item.model
      update()
    })
  }
  if ($('#remove'))
    $('#remove').onclick = () => {
      cfg.workers.splice(i, 1)
      changed()
    }
  saveAction(() => {
    const model = $('#model').value.trim()
    if (!model) throw Error('请填写模型 ID')
    cfg.workers[i] = { provider: $('#provider').value, model }
    if ($('#allWorkers')?.checked) cfg.workers = cfg.workers.map(() => copy(cfg.workers[i]))
    changed()
  })
}
function task() {
  modal(
    '编辑任务',
    '<label>任务类型<select id="type">' +
      opt('demo', '排行榜字段迁移 · 演示', cfg.demo ? 'demo' : '') +
      opt('real', '自定义文本任务', cfg.demo ? '' : 'real') +
      '</select></label><div id="custom"><label>任务名称<input id="title" maxlength="80"></label><label>任务目标<textarea id="goal" rows="4" maxlength="8000" placeholder="描述任务背景、约束与验收要求"></textarea></label><label>交付物 · 每行一项，最多 12 项<textarea id="items" rows="3" placeholder="需求分析&#10;执行方案&#10;验证清单"></textarea></label></div><p class="hint" id="hint"></p>',
    ok(),
  )
  const update = () => {
    const demo = $('#type').value === 'demo'
    $('#custom').hidden = demo
    $('#hint').textContent = demo
      ? '模拟修改三个字段，演示模式每轮调用一次。'
      : '模型只能读写任务内的文本。公开检查仅验证非空。请为全部成员配置真实模型。'
  }
  $('#type').onchange = update
  update()
  if (!cfg.demo) {
    $('#title').value = cfg.task.title
    $('#goal').value = cfg.task.goal
    $('#items').value = cfg.task.items.join('\n')
  }
  saveAction(() => {
    const demo = $('#type').value === 'demo',
      task = demo
        ? copy(settings.defaults.task)
        : {
            title: $('#title').value.trim(),
            goal: $('#goal').value.trim(),
            items: $('#items')
              .value.split('\n')
              .map((s) => s.trim())
              .filter(Boolean),
          }
    if (
      !task.title ||
      !task.goal ||
      !task.items.length ||
      task.items.length > 12 ||
      task.items.some((s) => s.length > 100)
    )
      throw Error('请填写标题、任务目标和 1 至 12 项交付物，每项不超过 100 字')
    cfg.task = task
    cfg.demo = demo
    changed()
  })
}
function catalog() {
  $('#catalog').innerHTML = [...new Set(Object.values(settings.providers).map((p) => p.group))]
    .map(
      (g) =>
        '<h2>' +
        g +
        '</h2><div class="cards">' +
        keys()
          .filter((k) => settings.providers[k].group === g)
          .map((k) => {
            const p = settings.providers[k]
            return (
              '<button class="panel" data-p="' +
              k +
              '"><div class="row">' +
              logo(k) +
              '<h3>' +
              esc(p.name) +
              '</h3><div class="push"></div><span class="tag ' +
              (ready(k) ? '' : 'warning') +
              '">' +
              (k === 'demo'
                ? '可用'
                : k === 'codex'
                  ? ready(k)
                    ? '已安装'
                    : '未安装'
                  : p.session
                    ? '进程配置'
                    : ready(k)
                      ? '已预设'
                      : '待配置') +
              '</span></div><p class="hint">' +
              esc(p.url || p.example || 'OpenAI 兼容接口') +
              '</p></button>'
            )
          })
          .join('') +
        '</div>',
    )
    .join('')
  all('[data-p]').forEach((el) => (el.onclick = () => connection(el.dataset.p, catalog)))
}
function connection(k, back) {
  const p = settings.providers[k],
    fixed = ['demo', 'codex'].includes(k)
  modal(
    p.name,
    fixed
      ? '<p class="hint">' +
          (k === 'demo'
            ? '内置模拟模型，无需网络与密钥。'
            : '请先在本机运行 codex login。使用 Codex CLI 独立会话，模型 ID 在编队成员中选择。') +
          '</p>'
      : '<label>API 基址<input id="url" value="' +
          esc(p.url) +
          '" autocomplete="off" placeholder="https://…/v1"></label><label>API 密钥<input id="secret" type="password" autocomplete="new-password" placeholder="' +
          (p.session ? '更换时输入新密钥' : esc(p.key || '本地免密钥')) +
          '"></label><p class="hint">仅保存在本服务进程中，重启失效。' +
          (p.key ? '也可在服务端设置 ' + esc(p.key) + '。' : '') +
          '修改基址需重新提供密钥。保存后再测试。</p>',
    fixed ? '' : (p.session ? '<button class="remove" id="reset">清除配置</button>' : '') + ok('保存连接'),
  )
  if (k !== 'demo') {
    $('#error').insertAdjacentHTML(
      'beforebegin',
      '<label>测试模型 ID<input id="testModel" value="' +
        esc(p.example) +
        '"></label><button class="link" id="test">测试已保存连接 · 1 次调用</button>',
    )
    $('#test').onclick = async (e) => {
      const btn = e.currentTarget
      btn.disabled = true
      btn.textContent = '正在测试…'
      try {
        await api('/probe', { provider: k, model: $('#testModel').value.trim() })
        $('#error').textContent = ''
        btn.textContent = '连接成功'
      } finally {
        btn.disabled = false
        if (btn.textContent === '正在测试…') btn.textContent = '重新测试已保存连接'
      }
    }
  }
  if (fixed) return
  const apply = async (reset) => {
    settings.providers = await api('/configure', {
      provider: k,
      url: $('#url').value,
      key: $('#secret').value,
      reset,
    })
    $('#secret').value = ''
    close()
    back()
    toast(reset ? '已清除进程配置' : '连接已保存到本服务进程')
  }
  saveAction(() => apply(false))
  if ($('#reset')) $('#reset').onclick = () => apply(true)
}
async function historyPage() {
  const allRuns = (await api('/api')).history
  $('#runs').innerHTML = ''
  for (const h of allRuns) {
    if (currentPage !== 'history') return
    const r = await api('/run/' + h.id),
      m = metrics(r),
      row = document.createElement('div')
    row.className = 'panel run'
    row.innerHTML =
      '<div><h3>' +
      esc(h.config.task.title) +
      '</h3><div class="hint">' +
      h.time.replace('T', ' ') +
      ' · ' +
      h.config.workers.length +
      ' 个成员 · ' +
      (h.config.compact ? '紧凑' : '标准') +
      '</div></div>' +
      badge(r) +
      '<span>' +
      m.calls +
      ' 次调用</span><span>' +
      m.hand +
      ' 次交接</span><span>' +
      m.bytes +
      ' B</span><span>检查 ' +
      m.pass +
      '/' +
      h.config.task.items.length +
      '</span><span>' +
      (m.token ?? '—') +
      ' tokens</span><button class="outline">查看记录</button>'
    row.querySelector('button').onclick = () => {
      if (lock()) return toast('请等待当前运行结束')
      load(r)
    }
    $('#runs').append(row)
  }
}
function load(r) {
  localStorage.setItem('ant-last-run', r.id)
  run = r
  cfg = copy(r.config)
  name = r.sample ? '默认编队' : '历史编队'
  page('home')
  render()
  if (r.status === 'running') poll(r.id)
}
async function poll(id) {
  clearTimeout(timer)
  try {
    const r = await api('/run/' + id)
    run = r
    draw()
    if (r.status === 'running') timer = setTimeout(() => poll(id), 500)
    else if (currentPage === 'history') historyPage()
  } catch (e) {
    toast('无法读取运行记录，请刷新连接')
  }
}
async function launch() {
  if (busy) return
  if (flowBusy()) return toast('请先等待编排运行结束')
  if (run?.status === 'running') {
    await api('/stop', { id: run.id })
    toast('已请求停止，正在等待当前调用返回')
    return
  }
  if (
    cfg.workers.some((w) => w.provider !== 'demo') &&
    !confirm('将向所选模型发送任务和共享证据，最多调用 ' + cfg.budget + ' 次，按供应商规则计费。确认运行？')
  )
    return
  busy = true
  draw()
  try {
    const data = await api('/start', cfg)
    localStorage.setItem('ant-last-run', data.id)
    selectTab('events')
    await poll(data.id)
  } finally {
    busy = false
    draw()
  }
}
function storeFormation() {
  modal(
    '保存编队',
    '<label>编队名称<input id="newName" maxlength="32" placeholder="例如：本地与云端混编"></label><p class="hint">将成员、模型和协作参数保存到本浏览器，不保存任务与密钥。</p>',
    ok(),
  )
  saveAction(() => {
    const n = $('#newName').value.trim()
    if (!n || n === '默认编队') throw Error('请输入新的编队名称')
    const { task, demo, ...rest } = copy(cfg)
    if (presets.some((x) => x.name === n) && !confirm('覆盖同名编队？')) return
    presets = [{ name: n, value: rest }, ...presets.filter((x) => x.name !== n)]
    localStorage.setItem('ant-formations', JSON.stringify(presets))
    name = n
    close()
    render()
  })
}
function choose() {
  modal(
    '切换编队',
    '<button class="list" id="default">默认编队 · 离线演示</button>' +
      presets
        .map(
          (p, i) =>
            '<div class="row"><button class="list" style="flex:1" data-pick="' +
            i +
            '">' +
            esc(p.name) +
            ' · ' +
            p.value.workers.length +
            ' 个成员</button><button class="remove" data-del="' +
            i +
            '">删除</button></div>',
        )
        .join(''),
  )
  $('#default').onclick = () => {
    name = '默认编队'
    cfg = copy(settings.defaults)
    changed()
  }
  all('[data-pick]').forEach(
    (el) =>
      (el.onclick = () => {
        let p = presets[+el.dataset.pick]
        name = p.name
        Object.assign(cfg, copy(p.value))
        changed()
      }),
  )
  all('[data-del]').forEach(
    (el) =>
      (el.onclick = () => {
        if (!confirm('删除此编队配置？')) return
        presets.splice(+el.dataset.del, 1)
        localStorage.setItem('ant-formations', JSON.stringify(presets))
        choose()
      }),
  )
}
async function boot() {
  $('#mark').innerHTML = ant(0, true)
  all('[data-i]').forEach((e) => (e.innerHTML = icon(e.dataset.i, 18)))
  all('[data-page]').forEach((b) => (b.onclick = () => page(b.dataset.page)))
  all('[data-tab]').forEach((b) => (b.onclick = () => selectTab(b.dataset.tab)))
  $('#start').onclick = launch
  $('#add').onclick = () => member(cfg.workers.length)
  $('#save').onclick = storeFormation
  $('#preset').onclick = choose
  $('#editTask').onclick = task
  $('#quantum').innerHTML = Array.from({ length: 6 }, (_, i) => opt(i + 1, i + 1 + ' 次')).join('')
  $('#strategy').onchange = (e) => {
    cfg.strategy = e.target.value
    changed()
  }
  $('#compact').onchange = (e) => {
    cfg.compact = e.target.checked
    changed()
  }
  $('#quantum').onchange = (e) => {
    cfg.quantum = +e.target.value
    changed()
  }
  function budget(n) {
    cfg.budget = Math.max(1, Math.min(36, Math.round(n) || 1))
    changed()
  }
  $('#budget').onchange = (e) => budget(+e.target.value)
  $('#less').onclick = () => budget(cfg.budget - 1)
  $('#more').onclick = () => budget(cfg.budget + 1)
  for (const [k, d] of Object.entries({ plus: 0.1, minus: -0.1, fit: 0 }))
    $('#' + k).onclick = () => {
      zoom = d ? Math.max(0.75, Math.min(1.3, zoom + d)) : 1
      $('#scene').style.transform = 'scale(' + zoom + ')'
    }
  $('#help').onclick = () =>
    modal(
      '工作台指南',
      '<p class="hint">首次启动会运行一次本地模拟。点击成员选择模型，点击任务编辑目标。自定义文本任务需要所有成员使用真实模型。云端成员会收到任务和共享证据。</p><p class="hint">信号轮换按工作段更换成员。自适应续领允许有进展的成员继续一轮。演示每轮一次调用。紧凑模式用结构化记录与引用传递证据。</p><p class="hint">证据传递统计领取工作时新增的证据视图大小，未计历史重传。模型调用统计已返回的决策。公开检查只验证演示字段或文本非空。运行记录保存在本机，导出前请检查敏感内容。</p>',
    )
  $('#download').onclick = () => {
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([JSON.stringify(run, null, 2)], { type: 'application/json' }))
    a.download = 'ant-' + run.id + '.json'
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 5000)
  }
  settings = await api('/api')
  const last = settings.history.find((r) => r.id === localStorage.getItem('ant-last-run'))
  const fallback = settings.history.find((r) => r.sample) || settings.history[0]
  const flowId = settings.flows.find((x) => x.id === settings.active)?.id
  load(await api('/run/' + ((!flowId && settings.active) || last?.id || fallback.id)))
  initFlow(flowId)
  if (!settings.active || flowId) page('network')
  if (location.hash === '#smoke' && all('.groupNode').length >= 2) await fetch('/rendered')
}
boot()
