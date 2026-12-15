import { startWorker, device, send, wipe } from './platform.js'
import { equipment } from './equipment.js'
import sample from './preview.js'

const $ = (s) => document.querySelector(s)
const access = $('#access')
const preset = device.defaults
const endpoints = {
  qwen: [preset.name, preset.url, preset.model, preset.protocol, preset.embedding],
  deepseek: ['DeepSeek', 'https://api.deepseek.com/v1', 'deepseek-chat', 'openai'],
  openai: ['OpenAI', 'https://api.openai.com/v1', 'gpt-4.1-mini', 'openai'],
  anthropic: ['Anthropic', 'https://api.anthropic.com/v1', '', 'anthropic'],
  compatible: ['自定义 · OpenAI 兼容', '', '', 'openai'],
  messages: ['自定义 · Anthropic Messages', '', '', 'anthropic'],
}
const icons = {
  arrow: 'M5 12h14m-6-6 6 6-6 6',
  switch: 'M4 8h15l-4-4m5 12H5l4 4',
  lock: 'M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3m-4 4v3',
  screen: 'M3 4h18v13H3zM8 21h8m-4-4v4',
  layers: 'M12 3 2 8l10 5 10-5-10-5ZM2 12l10 5 10-5M2 16l10 5 10-5',
  eye: 'M2 12Q12-3 22 12 12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  hidden: 'm3 3 18 18M6 6q-2 1-4 6 6 9 14 6m2-2 4-4Q17 4 10 5m-1 4a4 4 0 0 0 6 6',
  link: 'M7 17 18 6M8 6h10v10',
  key: 'M14 14a6 6 0 1 0-4-4L3 17v4h4v-3h3zM16 8h.01',
}
const icon = (name, n = 18) =>
  `<svg width="${n}" height="${n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[name]}"/></svg>`
const clock = (t) => String(Math.floor(t / 60)).padStart(2, '0') + ':' + String(t % 60).padStart(2, '0')
const pos = (t) => (100 * (t - 480)) / 480
let ready = false,
  view = '',
  progressText = '正在检查此浏览器…',
  step = 0,
  sending = false,
  entered = false
let timer

access.innerHTML = `<div class="gate-shell">
  <div class="gate-top">
    <div class="gate-logo"><img src="./mark.svg" alt="" width="34" height="34"><b>时序</b><span>车间动态调度</span></div>
    <div class="gate-links"><a href="https://github.com/asdstrind/shixu-dispatch#网页与密钥" target="_blank" rel="noopener noreferrer">密钥说明</a><a href="https://github.com/asdstrind/shixu-dispatch/blob/main/README.en.md" rel="noopener noreferrer" target="_blank">English README</a>
    <a href="https://github.com/asdstrind/shixu-dispatch" target="_blank" rel="noopener noreferrer">GitHub ${icon('link', 15)}</a></div>
  </div>
  <div class="gate-body">
    <section class="case-preview" aria-label="S2 方案预览">
      <div class="case-overline"><span>${icon('layers', 16)} 案例预览</span><i></i>S2<span class="case-clock">交期 14:00</span></div>
      <h1>铣床停机两小时，<br>如何保住交期？</h1>
      <div class="case-bar"><div role="group" aria-label="预览方案">
        <button type="button" data-case="right_shift" aria-pressed="false">任务右移</button>
        <button type="button" data-case="substitute" aria-pressed="true">设备替代</button>
      </div><span>${icon('switch', 16)} 切换对比</span></div>
      <div id="gate-chart">
        <div class="case-ticks"><span>设备</span><div>${[480, 600, 720, 840, 960].map((t) => `<i style="left:${pos(t)}%">${clock(t)}</i>`).join('')}</div></div>
        ${Object.entries(sample.machines)
          .map(
            ([id, m]) => `<div class="case-lane">
          <div class="case-machine">${equipment(m.skills, id === 'M01' ? 'blocked' : 'idle', id)}<span>${id}<small>${m.name}</small></span></div>
          <div class="case-cells" data-lane="${id}">${id === sample.fault.target ? `<i class="case-fault" style="left:${pos(sample.fault.start)}%;width:${pos(sample.fault.end) - pos(sample.fault.start)}%">故障</i>` : ''}</div>
        </div>`,
          )
          .join('')}
      </div>
      <div id="case-impact" aria-live="polite"></div>
    </section>
    <section class="gate-pane" aria-label="本机模型连接">
      <div id="gate-action"></div>
      <div id="gate-progress" role="status"></div>
    </section>
  </div>
  <div class="gate-footer"><span>${icon('screen', 15)} 浏览器版 · 5.0.0</span><span>教学模拟数据 · 不下发生产指令</span></div>
</div>`
const action = $('#gate-action')

function showPlan(id) {
  const t = sample.tracks[id]
  document
    .querySelectorAll('[data-case]')
    .forEach((el) => el.setAttribute('aria-pressed', String(el.dataset.case === id)))
  document.querySelectorAll('.case-task').forEach((el) => el.remove())
  for (const [key, item] of Object.entries(t.plan)) {
    const el = document.createElement('span')
    el.className =
      'case-task ' + (key === 'T02' ? 'case-transfer' : key === 'T03' || key === 'T06' ? 'case-dependent' : '')
    el.textContent = key
    el.title = key + ' · ' + item.machine + ' · ' + clock(item.start) + '–' + clock(item.end)
    el.style.left = pos(item.start) + '%'
    el.style.width = pos(item.end) - pos(item.start) + '%'
    $('[data-lane="' + item.machine + '"]').append(el)
  }
  const count = Object.keys(t.orders).length
  const late = t.metrics.total_delay
  $('#case-impact').innerHTML = `<div class="case-numbers">
    <span>按期交付<b>${count - t.metrics.late_orders}<small> / ${count} 单</small></b></span>
    <span>J03 完工<b>${clock(t.orders.J03.end)}</b></span>
    <span>总延期<b class="${late ? 'late' : 'saved'}">${late}<small> 分钟</small></b></span>
  </div><p>${id === 'substitute' ? '将 T02 改派到 M02，T03 和 T06 比右移方案早两小时开工。' : '等待 M01 恢复，T03 再等 T02 完工，J03 将晚交 90 分钟。'}</p>`
}
document.querySelectorAll('[data-case]').forEach((el) => (el.onclick = () => showPlan(el.dataset.case)))
showPlan('substitute')

function progress() {
  const target = $('#gate-progress')
  target.hidden = view === 'failure' || view === 'waiting'
  target.innerHTML = `<span class="${step === 4 ? 'available' : ''}"></span><span id="gate-phase"></span>`
  $('#gate-phase').textContent = progressText
  const submit = $('#gate-form button[type=submit]')
  if (submit) submit.disabled = !ready || sending
  if ($('#reset-locked')) $('#reset-locked').disabled = !ready || sending
}
function showError(message) {
  const box = $('#gate-error')
  if (!box) return
  box.textContent = message
  box.hidden = !message
}
function eye() {
  const button = $('#gate-eye'),
    field = $('#gate-secret')
  if (!field) return
  const hide = () => {
    field.type = 'password'
    button.innerHTML = icon('eye')
    button.setAttribute('aria-label', '显示密钥')
  }
  button.onclick = () => {
    clearTimeout(timer)
    if (field.type === 'text') return hide()
    field.type = 'text'
    button.innerHTML = icon('hidden')
    button.setAttribute('aria-label', '隐藏密钥')
    timer = setTimeout(hide, 8000)
  }
  window.addEventListener('blur', hide)
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) hide()
  })
}
function ensureFirst() {
  // A temporary workspace cannot be resumed with a new key after a reload.
  // Strip only the local run id, preserving the scenario in shared links.
  const ref = location.hash.match(/^#desk\/(S[1-3]|E0[1-5]|BASE|EXT_[ABC])(?:\/|$)/)?.[1]
  history.replaceState(null, '', location.pathname + (ref ? '#desk/' + ref : ''))
  device.clearTab()
  action.innerHTML = `<h2>连接你的模型</h2>
  <p class="gate-intro">使用课程配置时，只需填写 API Key。</p>
  <form id="gate-form" autocomplete="off">
    <div class="gate-summary"><strong id="gate-destination"></strong><span id="gate-models"></span><span id="gate-endpoint"></span></div>
    <label>API 密钥<span class="gate-field"><input type="password" id="gate-secret" placeholder="粘贴你的 API Key" required minlength="8" maxlength="4096" autocomplete="new-password" autocapitalize="off" spellcheck="false"><button type="button" id="gate-eye" aria-label="显示密钥">${icon('eye')}</button></span></label>
    <details id="gate-settings">
    <summary>修改服务、模型和保存方式</summary>
    <div class="gate-controls">
      <label>模型服务<select id="gate-provider">${Object.entries(endpoints)
        .map(([k, v]) => `<option value="${k}">${v[0]}</option>`)
        .join('')}</select></label>
      <label>模型 ID<input id="gate-model" required maxlength="128" placeholder="填写模型名称" autocomplete="off" spellcheck="false"></label>
    </div>
    <label>接口地址 · Base URL<input type="url" id="gate-url" required maxlength="280" placeholder="https://…/v1" autocomplete="off" spellcheck="false"></label>
    <label id="gate-vector">向量检索模型 ID · 可选<input id="gate-embedding" maxlength="128" placeholder="留空使用本地关键词检索" autocomplete="off" spellcheck="false"></label>
    <label>密钥保存方式<select id="gate-policy">
      <option value="device">记住此浏览器 · 本机加密</option>
      <option value="passphrase">每次用本地口令解锁</option>
      <option value="session">仅本次使用 · 刷新后忘记</option>
    </select></label>
    <label id="gate-new" hidden>本地口令<input type="password" id="gate-password" minlength="8" maxlength="256" autocomplete="new-password" placeholder="至少 8 位，忘记后需重新填写密钥"></label>
    </details>
    <p class="gate-safe">${icon('lock', 16)}<span id="gate-how"></span></p>
    <p id="gate-error" role="alert" hidden></p>
    <button class="gate-primary" type="submit" disabled>进入工作台 ${icon('arrow', 20)}</button>
  </form>`
  const select = $('#gate-provider'),
    policy = $('#gate-policy')
  const url = $('#gate-url'),
    model = $('#gate-model'),
    embedding = $('#gate-embedding'),
    settings = $('#gate-settings')
  settings.addEventListener('invalid', () => { settings.open = true }, true)
  function summarize() {
    $('#gate-destination').textContent = endpoints[select.value][0]
    $('#gate-models').textContent =
      (model.value.trim() || '请填写模型 ID') + ' · ' + (embedding.value.trim() || '本地关键词检索')
    $('#gate-endpoint').textContent = url.value.trim() || '请填写接口地址'
  }
  model.oninput = embedding.oninput = summarize
  select.onchange = () => {
    const provider = endpoints[select.value]
    model.value = provider[2]
    url.value = provider[1]
    embedding.value = provider[4] || ''
    $('#gate-vector').hidden = embedding.disabled = provider[3] === 'anthropic'
    summarize()
    $('#gate-secret').value = ''
    showError('')
  }
  url.addEventListener('input', () => {
    $('#gate-secret').value = ''
    const provider = endpoints[select.value]
    if (provider[1] && url.value !== provider[1])
      select.value = provider[3] === 'anthropic' ? 'messages' : 'compatible'
    summarize()
  })
  select.onchange()
  if (!device.storage) {
    policy.value = 'session'
    policy.disabled = true
  }
  policy.onchange = () => {
    const password = policy.value === 'passphrase'
    $('#gate-new').hidden = !password
    $('#gate-password').required = password
    $('#gate-password').value = ''
    $('#gate-how').textContent =
      (!device.storage
        ? '当前浏览器禁止持久存储。'
        : password
          ? '口令只用于本机解锁。'
          : policy.value === 'session'
            ? '刷新或关闭时忘记连接与本次记录。'
            : '密钥加密保存在此浏览器。') + '仅直连上方服务，进入工作台不计费。模型调用和向量检索可能计费。'
  }
  policy.onchange()
  eye()
  $('#gate-form').onsubmit = (e) => {
    e.preventDefault()
    const [name, base, , protocol] = endpoints[select.value]
    if (base && base !== url.value) return showError('服务地址与选项不一致，请重新选择。')
    const secret = $('#gate-secret').value.trim()
    if (secret.length < 8 || !/^[\x21-\x7e]+$/.test(secret))
      return showError('请填写有效密钥，不得含空格或换行。')
    const profile = {
      name,
      model: model.value.trim(),
      protocol,
      url: url.value.trim(),
      stream: preset.stream,
      output: preset.output,
      timeout: preset.timeout,
      retries: preset.retries,
      embedding: embedding.disabled ? '' : embedding.value.trim(),
    }
    void submit({
      kind: 'setup',
      setup: { action: 'save', profile, secret, policy: policy.value, passphrase: $('#gate-password').value },
    })
  }
}
async function submit(payload) {
  if (sending || !ready) return
  showError('')
  sending = true
  progress()
  try {
    const r = await send(payload)
    if (r.status !== 200) throw Error(r.value?.error || '未能保存，请刷新重试。')
  } catch (e) {
    showError(e.message)
    if ($('#gate-password')) $('#gate-password').value = ''
  } finally {
    sending = false
    if (!entered) progress()
  }
}

function draw(next, info = {}) {
  view = next
  if (view === 'first') ensureFirst()
  if (view === 'resume' || view === 'boot') {
    action.innerHTML = `<div class="gate-emblem">${icon('layers', 24)}</div><h2>${view === 'resume' ? '欢迎回来' : '时序工作台'}</h2><p class="gate-intro">正在本机准备调度引擎和工作区。</p>`
  }
  if (view === 'unlock') {
    action.innerHTML = `<div class="gate-emblem">${icon('lock', 24)}</div><h2>解锁本机连接</h2>
      <p class="gate-intro">此浏览器已保存你的密钥。输入本地口令即可继续。</p>
      <form id="gate-form" autocomplete="off">
        <label>本地口令<input type="password" id="gate-password" required maxlength="256" autocomplete="off" placeholder="输入设置密钥时使用的口令"></label>
        <p id="gate-error" role="alert" hidden></p>
        <button class="gate-primary" type="submit" disabled>解锁并进入 ${icon('arrow')}</button>
        <button class="gate-alt" id="reset-locked" type="button">忘记口令，清除全部连接后重设</button>
      </form>`
    $('#gate-form').onsubmit = (e) => {
      e.preventDefault()
      void submit({ kind: 'unlock', passphrase: $('#gate-password').value })
    }
    $('#reset-locked').onclick = () => device.forget(false)
  }
  if (view === 'waiting')
    action.innerHTML = `<div class="gate-emblem">${icon('screen', 24)}</div><h2>已有工作台打开</h2><p class="gate-intro">为保护同一份本机调度记录，请继续使用之前的标签页。关闭它后此页会自动接手。</p>`
  if (view === 'failure') {
    action.innerHTML = `<h2>工作台未能打开</h2><p class="gate-intro" id="gate-reason" role="alert"></p>
      <button class="gate-primary" id="gate-retry">重新载入</button>
      ${info.recover ? '<button class="gate-alt" id="gate-reset">清除损坏的密钥记录</button><button class="gate-alt" id="gate-wipe">清除此浏览器的全部时序数据</button>' : ''}`
    $('#gate-reason').textContent = info.message
    $('#gate-retry').onclick = () => location.reload()
    if (info.recover) {
      $('#gate-reset').onclick = () => {
        if (confirm('清除此浏览器保存的密钥并重新配置？')) wipe(false)
      }
      $('#gate-wipe').onclick = () => {
        if (confirm('这会永久清除此浏览器保存的密钥、历史和分支，确定继续？')) wipe(true)
      }
    }
  }
  progress()
}

async function receive(message) {
  if (message.kind === 'warning') return alert(message.message)
  if (entered) {
    if (message.kind === 'failure') alert(message.message)
    return
  }
  if (message.kind === 'progress') {
    step = message.step
    progressText = message.label
    if (step === 4) {
      ready = true
      progressText = view === 'first' ? '本地引擎已就绪 · 尚未测试模型连接' : '本地引擎已就绪'
    }
    progress()
  } else if (message.kind === 'ready') {
    entered = true
    clearTimeout(timer)
    for (const field of access.querySelectorAll('input')) field.value = ''
    try {
      await import('./app.js')
      access.remove()
      document.body.classList.remove('entering')
    } catch {
      entered = false
      draw('failure', { message: '工作台组件加载失败，请刷新后重试。' })
    }
  } else if (message.kind !== 'available') draw(message.kind, message)
}

draw('boot')
if (window.top !== window.self) draw('failure', { message: '请在独立浏览器标签页中打开此工作台。' })
else if (!window.isSecureContext || !globalThis.crypto?.subtle || !globalThis.Worker || !globalThis.WebAssembly)
  draw('failure', { message: '请用 HTTPS 或本机回环地址访问，并启用 WebAssembly 和 Web Crypto。' })
else startWorker(receive)
