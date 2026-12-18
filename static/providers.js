// Keep credentials out of browser storage, drafts and the application status.
const $ = id => document.getElementById(id)
const message = text => { $('checkStatus').textContent = text }
const apiVendors = {
  api: {name:'OpenAI API', vendor:'OpenAI', prefix:/^sk-(?:proj|svcacct)-/},
  gemini: {name:'Gemini API', vendor:'Google', prefix:/^(?:AIza|AQ\.)/},
  claude: {name:'Claude API', vendor:'Anthropic', prefix:/^sk-ant-/}
}
export const providerName = mode => apiVendors[mode]?.name || (mode === 'chatgpt' ? 'ChatGPT' : 'Codex')

export function setupProviders(api, onUpdate) {
  let current, polling, generation = 0, busy = false
  const panel = $('provider')
  const actions = ['provider', 'verifyChat', 'profile', 'login', 'cancelLogin',
                   'apiKey', 'connectApi', 'refreshModels', 'disconnect']

  function welcome(profile) {
    const key = 'deepyomi.planSeen.' + (profile || 'default')
    try { if (localStorage.getItem(key)) return } catch {}
    $('welcomePlan').showModal()
    try { localStorage.setItem(key, '1') } catch {}
  }
  $('dismissPlan').onclick = () => $('welcomePlan').close()

  function lock(value) {
    busy = value
    for (const id of actions) $(id).disabled = value
    if (current?.connection?.pending) panel.disabled = true
  }

  function render(data) {
    clearTimeout(polling)
    generation++
    current = data
    const mode = data.provider || 'codex'
    const c = data.connection || {}
    const codex = mode === 'codex', chat = mode === 'chatgpt'
    panel.value = mode
    $('apiKey').value = ''
    $('aiPanel').hidden = false
    $('connectionCheck').hidden = !codex || data.ai
    $('chatgptPanel').hidden = !chat
    const target = apiVendors[mode]
    $('apiPanel').hidden = !target
    $('geminiNote').hidden = mode !== 'gemini'
    $('claudeNote').hidden = mode !== 'claude'
    $('apiKeyLabel').textContent = target ? target.name+'キー' : ''
    $('apiBilling').textContent = target ? 'AIへの入力は '+target.vendor+' に送信します。APIの料金はチャットサービスの契約とは別です。' : ''
    $('planUsage').hidden = !chat || !data.ai
    $('apiUsage').hidden = !target || !data.ai
    $('apiUsage').textContent = target ? target.name+' · '+(mode === 'gemini' ? 'API利用枠を使用' : '従量課金') : ''
    $('codexSession').hidden = !codex
    $('loginActions').hidden = !!(c.connected || c.pending)
    $('cancelLogin').hidden = !c.pending
    $('apiCredentials').hidden = !!c.connected
    $('providerActions').hidden = codex || !!c.pending || !(c.connected || c.account)
    $('refreshModels').hidden = !c.connected
    $('disconnect').textContent = chat ? 'ログアウト' : 'キーを解除'
    $('refreshModels').textContent = data.ai ? 'モデルを更新' : 'モデルを取得'
    const profiles = c.profiles || []
    $('profile').hidden = !profiles.length || !!c.account
    $('profile').replaceChildren(...profiles.map(p=>new Option(p.label, p.id)),
                                 new Option('別のアカウントを追加', ''))
    $('profile').value = c.profile || profiles[0]?.id || ''
    lock(busy)
    if (chat && c.pending) {
      message('ブラウザでログインと利用許可を完了してください。')
      const ticket = generation
      polling = setTimeout(async () => {
        try {
          const status = await api('status')
          if (ticket !== generation) return
          if (status.provider !== mode) throw Error('接続方法が変更されました。画面を再読み込みしてください。')
          if (status.connection?.pending) return render(status)
          onUpdate(status)
          if (status.connection?.connected && !status.connection.error) {
            welcome(status.connection.profile)
            if (!status.ai) await run('refresh')
          }
        } catch (e) {
          if (ticket === generation) message(e.message)
        }
      }, 1200)
      return
    }
    const status = []
    if (c.connected || data.ai || c.account) {
      status.push(c.account ? c.account + ' でログイン中' : '接続済み')
      if (chat && c.persistent === false) status.push('認証情報は起動中のみ保持します。')
      if (!data.ai && !c.error && c.connected) status.push('モデルを取得してください。')
    }
    if (c.error) status.push(c.error)
    message(status.join('　'))
  }

  async function run(action, extra = {}) {
    if (busy) return
    clearTimeout(polling)
    generation++
    lock(true)
    message(action === 'refresh' ? 'モデルを取得中…' : '接続情報を更新中…')
    let refresh = false
    try {
      const result = await api('provider', {provider:panel.value, action, ...extra})
      onUpdate(result)
      if (action === 'login' && result.connection?.connected && !result.connection.pending) {
        welcome(result.connection.profile)
        refresh = !result.ai
      }
    } catch (error) {
      // Refresh may have invalidated the model catalog or expired credentials.
      if (action === 'refresh') {
        try { onUpdate(await api('status')) } catch { render(current) }
      } else render(current)
      message(error.message)
    } finally { lock(false) }
    if (refresh) await run('refresh')
  }

  panel.onchange = () => {
    $('apiKey').value = ''
    return run('select')
  }
  $('connectApi').onclick = () => {
    const key = $('apiKey').value.trim()
    $('apiKey').value = ''
    const target = apiVendors[current.provider]
    if (!target || panel.value !== current.provider) return message('接続先を選び直してください。')
    if (!key) return message('APIキーを入力してください。')
    const other = Object.values(apiVendors).find(item=>item!==target && item.prefix.test(key))
    if (other) return message(other.name+'のキーの可能性があるため送信していません。接続先とキーを確認してください。')
    return run('connect', {key})
  }
  $('apiKey').onkeydown = e => {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault()
      $('connectApi').click()
    }
  }
  $('login').onclick = () => run('login', {profile:$('profile').value})
  $('cancelLogin').onclick = $('disconnect').onclick = () => run('logout')
  $('refreshModels').onclick = () => run('refresh')
  return render
}
