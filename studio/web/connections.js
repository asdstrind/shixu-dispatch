import { $, api, esc, icon, badge, kv, options, modal } from './ui.js'
import { web, device } from './platform.js'
import { tab } from './session.js'
export const active = (vm) => vm.boot.connections.profiles.find((p) => p.id === vm.boot.connections.active)
export const available = (vm) => !vm.boot.connections.offline && (active(vm).has_key || (!web && !active(vm).builtin))
const protocols = { openai: 'OpenAI 兼容 · Chat Completions', anthropic: 'Anthropic · Messages' }
const outputs = {
  auto: '自动 · 工具优先',
  tools: '工具调用',
  json: 'JSON 对象',
  schema: 'JSON Schema',
  prompt: '提示生成 JSON',
}
export function modeMenu(vm) {
  const p = active(vm)
  modal(
    '选择分析方式',
    `<div class="method-options">
    <button data-act="set-mode" data-id="live" ${available(vm) ? '' : 'disabled'}>${icon('cpu', 22)}<span><b>真实模型</b><small>${esc(p.name)} · ${esc(p.model)}</small><small>发送本轮文字、必要的现场数据及规则，使用服务商额度。</small></span>${vm.mode === 'live' ? icon('check') : ''}</button>
    <button data-act="set-mode" data-id="offline">${icon('device', 22)}<span><b>离线试算</b><small>使用本地中文规则、调度算法与独立校验，不发起模型请求。</small></span>${vm.mode === 'offline' ? icon('check') : ''}</button>
    <button data-act="settings">${icon('setting', 20)}管理模型与 API ${icon('right', 16)}</button>
  </div>`,
  )
}
export function connections(vm, pick) {
  const config = vm.boot.connections
  const p = config.profiles.find((x) => x.id === (pick ?? config.active)) || {
    id: '',
    ...(web ? device.defaults : {
      url: '', name: '', protocol: 'openai', model: '',
      stream: true, output: 'auto', timeout: 50, retries: 1,
    }),
  }
  const builtin = p.builtin
  modal(
    '模型与 API',
    `<div class="connection-layout"><div class="profile-list">
    ${config.profiles
      .map(
        (row) => `<button data-act="profile" data-id="${row.id}" class="${row.id === p.id ? 'selected' : ''}">
      <span>${esc(row.name)}${config.active === row.id ? badge('当前', 'green') : ''}</span><small>${esc(row.model)}</small></button>`,
      )
      .join('')}
      <button data-act="add-profile" class="new-profile">${icon('plus', 16)}添加连接</button>
    </div><div class="profile-editor">
     <div class="line-title"><h3>${builtin ? '预置连接' : p.id ? '编辑连接' : '添加连接'}</h3>${p.id ? badge(p.has_key ? '已配置密钥' : builtin ? '未读取到凭证' : '未设置密钥', p.has_key ? 'green' : 'amber') : ''}</div>
     <form id="profile-form" autocomplete="off" data-id="${p.id}"><fieldset ${builtin ? 'disabled' : ''}>
     ${web ? '<button type="button" id="use-bailian" class="small-button wide-field">恢复百炼默认配置</button>' : ''}
     <label>连接名称<input required name="name" maxlength="46" placeholder="服务商或用途" value="${esc(p.name)}"></label>
     <label>API 协议<select name="protocol">${options(protocols, p.protocol)}</select></label>
     <label class="wide-field">Base URL<input name="url" required type="${builtin ? 'text' : 'url'}" value="${esc(p.url)}" maxlength="280" placeholder="https://…/v1" spellcheck="false"></label>
     <label class="wide-field">Model ID<input name="model" required value="${esc(p.model)}" maxlength="128" placeholder="服务商提供的模型名称" spellcheck="false"></label>
     <label class="wide-field" id="embedding-field">向量检索模型 ID · 可选<input name="embedding" value="${esc(p.embedding || '')}" maxlength="128" placeholder="同地址 /embeddings，留空使用本地关键词检索" spellcheck="false"></label>
     ${
       builtin
         ? ''
         : `<label class="wide-field">API Key<input type="password" name="key" ${web && !p.has_key ? 'required minlength="8"' : ''} spellcheck="false" autocomplete="new-password" maxlength="4096" placeholder="${p.has_key ? '留空保留现有密钥' : web ? '填写你自己的 API 密钥' : '本地无鉴权服务可留空'}"></label>
     ${p.has_key && !web ? '<label class="check-label wide-field"><input type="checkbox" name="clearKey">清除已保存密钥</label>' : ''}`
     }
     <label>输出方式<select name="output">${options(outputs, p.output)}</select></label>
     <label class="check-label"><input name="stream" type="checkbox" ${p.stream ? 'checked' : ''}>流式响应</label>
     <label>单次超时 / 秒<input required name="timeout" type="number" min="3" max="180" step="1" value="${p.timeout}"></label>
     <label>失败重试 / 次<input required name="retries" type="number" min="0" max="3" step="1" value="${p.retries}"></label>
     </fieldset>
     <p class="subtext">${web ? device.notice : p.id === 'course' ? esc(p.notice) + ' 只向课程指定地址请求清单内的模型，首次语义检索会向量化第三题规则。' : builtin ? '此项只使用本地规则。调用真实模型请先添加自己的连接。' : '密钥由 Windows 按当前用户加密。仅本机地址支持 HTTP。向量检索会把规则和检索语句发给同一服务。'}</p>
     <div class="connection-actions">
       ${p.id && !builtin ? '<button type="button" class="danger-link" data-act="delete-profile">删除</button>' : ''}
       ${p.id && !builtin ? `<button type="button" class="small-button" data-act="probe">测试连接</button>${p.id !== config.active ? '<button type="button" class="small-button" data-act="select-profile">切换到此模型</button>' : ''}` : ''}
       ${!builtin ? '<button class="primary" type="submit">保存并启用</button>' : ''}
     </div><div id="probe-result" role="status"></div></form>
     <p class="subtext">测试会发送最小结构化请求，并检测已配置的向量模型，可能消耗额度。切换只影响后续请求。</p>
    </div></div>`,
    'config',
  )
  const f = $('#profile-form')
  const toggle = () => {
    const a = f.elements.protocol.value === 'anthropic',
      output = f.elements.output
    $('#embedding-field').style.display = a || p.id === 'go' ? 'none' : 'grid'
    f.elements.embedding.disabled = a
    $('option[value=schema]', output).disabled = a
    $('option[value=prompt]', output).disabled = a
    if (a && ['schema', 'prompt'].includes(output.value)) output.value = 'tools'
  }
  if (web) {
    $('#use-bailian').onclick = () => {
      const defaults = device.defaults
      const changed = ['url', 'protocol'].some((k) => f.elements[k].value.trim() !== defaults[k])
      if (changed) f.elements.key.value = ''
      for (const [name, value] of Object.entries(defaults)) {
        if (name === 'stream') f.elements.stream.checked = value
        else f.elements[name].value = value
      }
      toggle()
      f.elements.model.dispatchEvent(new Event('input', { bubbles: true }))
      f.elements.key.placeholder = p.has_key ? '留空保留现有密钥' : '填写你自己的 API 密钥'
      if (p.url !== defaults.url || p.protocol !== defaults.protocol) {
        f.elements.key.placeholder = '服务已更换，请重新填写 API Key'
        $('#probe-result').textContent = '请填写百炼密钥，再保存并启用。'
      }
    }
  }
  f.elements.protocol.onchange = toggle
  toggle()
  f.oninput = (event) => {
    if (web && ['url', 'protocol'].includes(event.target.name)) {
      f.elements.key.value = ''
      const needsKey = !p.has_key || p.url !== f.elements.url.value.trim() ||
        p.protocol !== f.elements.protocol.value
      f.elements.key.placeholder = needsKey ? '请填写对应服务的 API Key' : '留空保留现有密钥'
    }
    f.dataset.dirty = 'yes'
    for (const btn of f.querySelectorAll('[data-act="probe"],[data-act="select-profile"]'))
      btn.disabled = true
    $('#probe-result').textContent = '请先保存更改，再测试或切换。'
  }
}
export async function changeConnection(vm, act, refresh) {
  const f = $('#profile-form'),
    id = f.dataset.id
  const revision = vm.boot.connections.profiles.find((p) => p.id === id)?.revision
  const box = $('#probe-result')
  if (act === 'probe') {
    const btn = $('[data-act="probe"]')
    btn.disabled = true
    box.className = ''
    box.textContent = '正在测试连接与结构化输出…'
    try {
      const r = await api('connections/test', { id, revision })
      box.className = 'success'
      box.textContent =
        `连接成功 · ${r.model} · ${r.elapsed_ms} ms · ${outputs[r.output]}${r.stream ? ' · 流式' : ''}` +
        (r.embedding ? ` · ${r.embedding.model}（${r.embedding.dimension} 维）` : '')
    } catch (error) {
      box.className = 'danger-link'
      box.textContent = error.message
    } finally {
      btn.disabled = !!f.dataset.dirty
    }
    return
  }
  let request
  if (act === 'select-profile') request = { action: 'select', id }
  else if (act === 'delete-profile') {
    if (!confirm(web && vm.boot.connections.profiles.length === 1 ? '删除最后一个连接和密钥？本机历史保留，下次需要重新填写。' : '确认删除此模型连接和本机保存的密钥？历史记录会保留。')) return
    request = { action: 'delete', id }
  } else {
    if (!f.reportValidity()) return
    const d = new FormData(f)
    const profile = Object.fromEntries(
      ['name', 'model', 'protocol', 'url', 'output'].map((k) => [k, String(d.get(k)).trim()]),
    )
    Object.assign(profile, {
      embedding: String(d.get('embedding') || '').trim(),
      stream: d.has('stream'),
      timeout: Number(d.get('timeout')),
      retries: Number(d.get('retries')),
    })
    request = {
      action: 'save',
      profile,
      id: id || null,
      secret: d.get('key').trim(),
      clear_key: d.has('clearKey'),
      activate: true,
    }
    f.elements.key.value = ''
  }
  try {
    const removedActive = act === 'delete-profile' && id === vm.boot.connections.active
    vm.boot.connections = await api('connections', { ...request, revision })
    if (web && !vm.boot.connections.profiles.length) return device.lock()
    vm.mode =
      available(vm) && !removedActive && (act !== 'delete-profile' || vm.mode === 'live') ? 'live' : 'offline'
    tab.setItem('dispatch-mode', vm.mode)
    refresh()
    connections(vm)
    const note = $('#probe-result')
    note.className = 'success'
    note.textContent = act === 'delete-profile' ? '已删除连接' : '当前模型已更新，可测试连接。'
  } catch (error) {
    box.className = 'danger-link'
    box.textContent = error.message
  }
}
export function systemInfo(vm) {
  if (web) {
    modal('浏览器与数据', `
      <div class="facts">${kv('应用版本', vm.boot.version)}${kv('运行位置', '本机浏览器 · WebAssembly')}${kv('模型连接', device.persistent ? '浏览器加密保存' : '本次使用')}${kv('知识条目', vm.boot.documents + ' 条')}</div>
      <h3>模型与 API</h3><p>${device.notice}</p>
      <button class="small-button" data-act="settings">${icon('setting')}管理连接与密钥</button>
      <h3>调度记录与沙盘</h3>
      <p>${device.storage && device.persistent ? '运行记录和已保存分支保存在当前浏览器，不会自动同步。清理网站数据将删除这些内容。' : '本次连接与新记录只保留在当前页，关闭或刷新后将丢失。'}备份包含对话和已保存分支，不含密钥。可用公开桌面版恢复。</p>
      <button class="small-button" data-act="backup">${icon('database')}下载历史备份</button>
      <p class="subtext" id="backup-result"></p>
      <h3>退出此设备</h3><p>清除连接后，本浏览器下次访问需要重新填写 API 密钥。</p>
      <button class="small-button" id="forget-credentials">忘记所有连接与密钥</button>
      <button class="danger-link" id="forget-workspace">清除本机数据与密钥</button>`)
    $('#forget-credentials').onclick = () => device.forget(false)
    $('#forget-workspace').onclick = () => device.forget(true)
    return
  }
  modal(
    '工作台与数据',
    `<div class="facts">${kv('软件版本', vm.boot.version)}${kv('运行位置', '本机 · 127.0.0.1')}${kv('原始资料', '第三题 03_车间动态调度')}${kv('知识条目', vm.boot.documents + ' 条')}</div>
    <p>课程快照保持只读。修订、方案和事件记录保存在项目运行库，所有调整仅供评估。</p>
    <h3>历史备份</h3><p>备份运行历史、验证凭据和通过复算的已保存沙盘分支，存于项目 backups/dispatch。连接密钥与标签页草稿不入包。恢复前停止服务，双击“维护工作台”。恢复旧格式时，原分支另存。</p>
    <button class="small-button" data-act="backup">${icon('database')}备份历史</button>
    <p class="subtext" id="backup-result"></p><h3>模型连接</h3><button data-act="settings" class="small-button">${icon('setting')}配置模型与 API</button>`,
  )
}
