import {renderAnswer} from './render.js'
import {setupPreview} from './preview.js'
import {setupReflection,readingState} from './reflection.js'
import {insertHeading,dialogueLog,locationOf,relocate} from './notes.js'
import {setupProviders,providerName} from './providers.js'
import {setupBackups} from './backup.js'

const $ = id => document.getElementById(id)
for (const pane of ['chat','note']) {
  const slider = $(pane+'Size'), button = $(pane+'SizeButton'), menu = $(pane+'Sizes')
  const key = 'deepyomi.'+pane+'Size'
  function applySize(value) {
    const px = Number.isInteger(value) && value >= 12 && value <= 28 ? value : 15
    slider.value = String(px)
    $(pane+'Pixels').textContent = px+'px'
    $('split').style.setProperty('--'+pane+'-size',px+'px')
  }
  let saved
  try { saved = Number(localStorage.getItem(key)) } catch {}
  applySize(saved)
  slider.oninput = () => {
    applySize(Number(slider.value))
    try { localStorage.setItem(key,slider.value) } catch {}
  }
  $(pane+'Reset').onclick = () => { slider.value='15'; slider.oninput() }
  button.onclick = () => {
    const rect = button.getBoundingClientRect()
    menu.style.left = Math.max(8,Math.min(rect.left,window.innerWidth-268))+'px'
    menu.style.top = Math.max(8,Math.min(rect.bottom+6,window.innerHeight-176))+'px'
  }
}
const origins = {self:'● 自分の疑問', ai:'◆ AIによる整理', proposal:'✦ AIからの提案', derived:'↗ 議論から派生'}
const states = ['未着手','議論中','完了','保留']
const date = time => new Date(time).toLocaleString('ja-JP')
const asText = (id, value) => { $(id).textContent = value }
function el(tag, text, cls) {
  const node = document.createElement(tag)
  if (text != null) node.textContent = text
  if (cls) node.className = cls
  return node
}
function box(cls, ...nodes) {
  const div = el('div', '', cls)
  div.append(...nodes)
  return div
}
function btn(text, action, cls) {
  const b = el('button', text, cls)
  b.type = 'button'
  b.onclick = action
  return b
}
function choices(select, pairs, value) {
  select.replaceChildren(...pairs.map(([id,title]) => new Option(title, id)))
  select.value = value
}
let toastTimer
function dismissToast() {
  $('toast').hidePopover?.()
  $('toast').hidden = true
}
function showToast() {
  // Outside an active modal even a visible popover is inert: clicks would
  // reach the controls behind it. Keep the toast inside that dialog.
  const host = [...document.querySelectorAll('dialog[open]')].at(-1) || document.body
  if (host && $('toast').parentNode !== host) host.append($('toast'))
  $('toast').hidden = false
  $('toast').showPopover?.()
}
document.addEventListener('close', e => {
  if (!$('toast').hidden && $('toast').parentNode === e.target) showToast()
}, true)
function alertUser(text) {
  clearTimeout(toastTimer)
  asText('toast', text)
  showToast()
  toastTimer = setTimeout(dismissToast, 6500)
}
$('toast').onclick = dismissToast
window.addEventListener('unhandledrejection', event => {
  event.preventDefault()
  if (event.reason?.notified) return
  const msg = event.reason?.message || '処理できませんでした。'
  if ($('modal').open) asText('modalError', msg)
  else alertUser(msg)
})
async function api(action, data = {}) {
  let response, result
  try {
    response = await fetch('/api/' + action, {
      method:'POST', headers:{'Content-Type':'application/json','X-ReadingLab':'1'},
      body:JSON.stringify({...data, expectedLibrary:libraryView,
        expectedProvider:action === 'status' ? undefined : config?.provider})
    })
    result = await response.json()
  } catch {
    throw Error('アプリと通信できません。起動状態を確認して再試行してください。')
  }
  if (response.ok && !result.error) {
    if (result.reviewRequired) {
      const review = result.reviewRequired
      if (data.reviewToken || review.provider !== config.provider) throw Error('接続先と送信内容を再確認してください。')
      if (!await showReview(review,true)) throw Error('送信を取りやめました。AIには送っていません。')
      return api(action,{...data,reviewToken:review.token})
    }
    if (action === 'analyzeReflection' && result.reflection?.limited) {
      alertUser('100万文字を超えたため、長い箇所の冒頭と末尾を抜粋して振り返りました。元の記録はそのままです。')
    }
    return result
  }
  if (action !== 'status' && needsAuthCheck(result.failure)) await checkConnection()
  const error = Error(result.error || '処理できませんでした。')
  error.code = result.failure?.code
  if (error.code === 'policy_blocked') {
    if (book?.id === data.id) book.policyProtected = true
    error.message += ' 再送を停止しました。この拒否だけではアカウント制限の有無は分かりません。'
  }
  // Only a local character limit is labelled as such. Models and images have separate limits.
  if (result.failure?.limit === 1_000_000) {
    const detail = {
      saveChatInstructions:'指示を保存できませんでした。短くしてから保存してください。',
      analyzeReflection:'振り返りが完了しませんでした。振り返り画面のメッセージを確認してください。',
      reviewRelated:'会話は完了しました。関連議題の判定は行っていません。',
      suggest:'問いの提案は行っていません。手入力で追加できます。'
    }[action] || 'AIには送信していません。発言や資料、指示を短くしてください。'
    alertUser('100万文字を超えました。' + detail)
    error.notified = true
  }
  throw error
}
function upload(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve({name:file.name, data:reader.result.split(',')[1]})
    reader.onerror = () => reject(Error(file.name + ' を読み込めません。'))
    reader.readAsDataURL(file)
  })
}
const uploads = files => Promise.all([...files].map(upload))

// A modal submission holds the dialog open on failure, including the proposed title.
function modal(title, content, ok, submit) {
  const dlg = $('modal')
  $('modalBody').replaceChildren(el('h2',title), ...content)
  asText('modalError','')
  const cancel = btn('キャンセル', () => dlg.close())
  const apply = btn(ok, async () => {
    apply.disabled = cancel.disabled = true
    asText('modalError','')
    try {
      await submit()
      dlg.close()
    } catch(e) {
      asText('modalError', e.message)
    } finally {
      cancel.disabled = apply.disabled = false
    }
  }, 'primary')
  dlg.oncancel = e => { if (cancel.disabled) e.preventDefault() }
  $('actions').replaceChildren(cancel,apply)
  dlg.showModal()
  return apply
}

let config, libraryView, page, book, selected, filter = '', formDirty = false, editing = false
const drafts = new Map(), positions = new Map()
const draft = () => {
  if (!drafts.has(selected)) drafts.set(selected,{text:'',files:[],ref:'',fresh:false,material:true})
  return drafts.get(selected)
}
const canCompact = () => !!config.compactionView && ['chatgpt','api'].includes(config.provider)
const topic = id => book.topics.find(t => t.id === id)
const active = () => topic(selected)
const priority = {'議論中':0,'未着手':1,'保留':2,'完了':3}
const ranked = () => [...book.topics].sort((a,b) =>
  priority[a.state] - priority[b.state] || (b.score || 0) - (a.score || 0))
const theme = $('theme')
theme.value = 'dark'
try {
  const saved = localStorage.getItem('deepyomi.theme')
  if (['light','paper','night','forest'].includes(saved)) theme.value = saved
} catch {}
document.documentElement.dataset.theme = theme.value
theme.onchange = () => {
  document.documentElement.dataset.theme = theme.value
  try { localStorage.setItem('deepyomi.theme',theme.value) }
  catch { alertUser('テーマはこの画面だけに適用しました。') }
}
function show(id) {
  hideTip()
  if (page === 'setup' && id !== page) $('apiKey').value = ''
  page = id
  for (const s of document.querySelectorAll('main > section')) s.hidden = s.id !== page
  $('home').classList.toggle('on', page === 'library')
  $('infoLink').classList.toggle('on', page === 'info')
  $('add').classList.toggle('on', page === 'register' && !editing)
  document.title = (page === 'talk' ? active().title + ' · ' : page === 'topics' ? book.title + ' · ' : '') + 'DeepYomi'
  window.scrollTo(0,0)
}
async function canLeave() {
  if (backups.busy()) return alertUser('点検・バックアップ・復元の処理が終わるまでお待ちください。')
  if (sending.size) return false
  if (savingBook) return false
  if (formDirty && !confirm('保存していない資料の変更を破棄しますか？')) return false
  if (page === 'talk') {
    recordPosition()
    await flush()
    recordPosition()
  }
  return true
}
function ratioExample() {
  const total = Number($('genAmount').value)
  const memo = Math.round(total * Number($('genRatio').value) / 100)
  asText('ratioExample', total+'件生成する場合の例　読書メモからの問い '+memo+'件 ／ AIからの新しい視点 '+(total-memo)+'件')
}
const modelOption = m => [m.id,m.name || m.id]
const defaultLabel = () => providerName(config.provider)+'の既定値'
const reviewEnabled = () => config.generation?.review ?? (config.provider !== 'chatgpt')
function generationOptions() {
  $('genGear').disabled = !config.ai
  $('reviewSettings').hidden = !config.ai
  $('reflectionGear').disabled = !config.ai
  $('generationActions').hidden = !config.ai
  if (!config.ai) return
  const pref = config.generation
  resetGeneration()
  $('reviewEnabled').checked = reviewEnabled()
  const review = config.models.find(m=>m.id === (pref?.reviewModel || 'gpt-6.3-astra')) || config.models[0]
  choices($('reviewModel'),config.models.map(modelOption),review.id)
  reviewOptions(pref?.reviewEffort)
  asText('reviewStatus',pref === null || (pref?.reviewModel && (review.id !== pref.reviewModel || !review.efforts.includes(pref.reviewEffort))) ?
    '保存した判定設定が利用できません。再選択してください。' : '')
}
$('reflectionGear').onclick = () => {
  const pref = config.generation
  const saved = config.models.find(m=>m.id === pref?.reflectionModel)
  const first = config.models[0]
  choices($('reflectionModel'),[['',defaultLabel()+'（'+(first.name || first.id)+'）'],...config.models.map(modelOption)],saved?.id || '')
  reflectionEfforts(pref?.reflectionEffort)
  const unavailable = pref?.reflectionModel ? !saved?.efforts.includes(pref.reflectionEffort) :
    pref?.reflectionEffort && !first.efforts.includes(pref.reflectionEffort)
  asText('reflectionSettingsStatus',unavailable ?
    '保存した振り返り設定が利用できません。選び直して保存してください。' : '')
  $('reflectionSettings').showModal()
}
$('cancelReflectionSettings').onclick = () => $('reflectionSettings').close()
$('reflectionSettings').oncancel = e => { if ($('saveReflectionSettings').disabled) e.preventDefault() }
function reflectionEfforts(preferred) {
  const m = config.models.find(m=>m.id === $('reflectionModel').value)
  const current = m || config.models[0]
  const levels = current.efforts.map(v=>[v,v])
  if (!m) levels.unshift(['','自動（'+current.default+'）'])
  choices($('reflectionEffort'),levels,current.efforts.includes(preferred) ? preferred : m?.default || '')
  $('reflectionEffort').disabled = false
}
$('reflectionEffort').onchange = () => asText('reflectionSettingsStatus','未保存')
$('reflectionModel').onchange = () => {
  reflectionEfforts()
  asText('reflectionSettingsStatus','未保存')
}
$('saveReflectionSettings').onclick = async () => {
  const model = $('reflectionModel'), effort = $('reflectionEffort')
  $('cancelReflectionSettings').disabled = $('saveReflectionSettings').disabled = model.disabled = effort.disabled = true
  try {
    const result = await api('setGeneration',{scope:'reflection',model:model.value,effort:effort.value})
    config.generation = result.generation
    reflection.updateSearch()
    $('reflectionSettings').close()
    alertUser('次のAI振り返りから設定を適用します。')
  } catch(e) {
    asText('reflectionSettingsStatus',e.message)
  } finally {
    $('cancelReflectionSettings').disabled = $('saveReflectionSettings').disabled = model.disabled = false
    effort.disabled = false
  }
}
function resetGeneration() {
  const pref = config.generation
  $('genAmount').value = String(pref?.amount ?? 10)
  $('genRatio').value = String(pref?.memoPercent ?? 50)
  ratioExample()
  const model = config.models.find(m => m.id === pref?.model)
  choices($('genModel'),[['',defaultLabel()],...config.models.map(modelOption)],model?.id || '')
  generationEfforts(pref?.effort)
  if (pref === null || (pref?.model && !model?.efforts.includes(pref.effort)))
    asText('generationStatus','保存した設定が利用できません。再選択して保存してください。')
}
function generationEfforts(preferred) {
  const model = config.models.find(m=>m.id === $('genModel').value)
  const levels = model?.efforts || []
  choices($('genEffort'),model ? levels.map(v=>[v,v]) : [['','自動']],
    levels.includes(preferred) ? preferred : model?.default || '')
  $('genEffort').disabled = !model
  asText('generationStatus',model ? '' : '現在の既定値　' + config.models[0].id + ' · ' + config.models[0].default)
}
function reviewOptions(preferred) {
  const m = config.models.find(m=>m.id === $('reviewModel').value)
  choices($('reviewEffort'),m.efforts.map(v=>[v,v]),m.efforts.includes(preferred) ? preferred :
    m.efforts.includes('low') ? 'low' : m.default)
  $('reviewModel').disabled = $('reviewEffort').disabled = !$('reviewEnabled').checked
}
for (const id of ['reviewEnabled','reviewModel','reviewEffort','genRatio','genAmount']) {
  $(id).onchange = () => {
    if (id === 'genAmount' || id === 'genRatio') ratioExample()
    if (id === 'reviewModel' || id === 'reviewEnabled') reviewOptions(id === 'reviewEnabled' ? $('reviewEffort').value : null)
    asText(id.startsWith('review') ? 'reviewStatus' : 'generationStatus','未保存')
  }
}
$('genModel').onchange = () => generationEfforts()
$('genEffort').onchange = () => asText('generationStatus','未保存')
$('genGear').onclick = () => {
  resetGeneration()
  $('generationSettings').showModal()
}
$('cancelGeneration').onclick = () => $('generationSettings').close()
$('generationSettings').oncancel = e => { if ($('saveGeneration').disabled) e.preventDefault() }
$('saveGeneration').onclick = async () => {
  const controls = ['saveGeneration','cancelGeneration','genModel','genEffort','genAmount','genRatio']
  for (const id of controls) $(id).disabled = true
  try {
    const result = await api('setGeneration',{scope:'generation',model:$('genModel').value,effort:$('genEffort').value,
      amount:Number($('genAmount').value),memoPercent:Number($('genRatio').value)})
    config.generation = result.generation
    $('generationSettings').close()
    alertUser('議題生成の設定を保存しました。')
  } catch(e) {
    asText('generationStatus',e.message)
  } finally {
    for (const id of controls) $(id).disabled = false
    $('genEffort').disabled = !$('genModel').value
  }
}
$('saveReview').onclick = async () => {
  $('saveReview').disabled = true
  try {
    const result = await api('setGeneration',{scope:'review',review:$('reviewEnabled').checked,
      reviewModel:$('reviewModel').value,reviewEffort:$('reviewEffort').value})
    config.generation = result.generation
    asText('reviewStatus','判定設定を保存しました。')
  } finally { $('saveReview').disabled = false }
}
let providerAction = '', checkingAuth = false, checkFailed = false
const providers = setupProviders(api, refreshConnection, (action,error) => {
  providerAction = action
  if (error && config.connection?.pending) checkFailed = true
  if (page === 'talk') {
    if (error) alertUser(error)
    activity()
  }
})
const backups = setupBackups(api, switchLibrary, start)
const needsLogin = failure => ['auth_required','invalid_key'].includes(failure?.code)
// A renewed token can lose plan access. Check local status before offering login.
const needsAuthCheck = failure => needsLogin(failure) ||
  (config?.provider === 'chatgpt' && failure?.code === 'permission')
async function checkConnection() {
  // Re-read local state only. Never re-send a prompt or switch another tab's provider.
  const previous = config
  const state = await api('status')
  if (previous !== config) return
  if (state.libraryView !== libraryView || state.provider !== config.provider)
    throw Error('保存先または接続方法が変更されました。下書きを退避し、画面を再読み込みしてください。')
  refreshConnection(state)
}
async function recheckAuth() {
  if (checkingAuth) return
  checkingAuth = true
  if (page === 'talk') activity()
  try { await checkConnection() }
  catch (error) {
    checkFailed = true
    alertUser(error.message)
  } finally {
    checkingAuth = false
    if (page === 'talk') activity()
  }
}
function refreshConnection(data) {
  checkFailed = false
  config = data
  generationOptions()
  providers.render(data)
  asText('aiInfo', config.notice)
  $('light').classList.toggle('ready',config.ai)
  // Keep the current editor, dialogue, attachments and scroll positions intact.
  if (page === 'talk' && book && active()) {
    topicModels(active())
    activity()
  }
}
function configure(data) {
  if (data.libraryView) libraryView = data.libraryView
  asText('appVersion',data.appVersion ? 'DeepYomi v'+data.appVersion : 'DeepYomi（バージョン不明）')
  refreshConnection(data)
  const ready = !!config.path && !config.errorMessage
  for (const b of document.querySelectorAll('[data-go]')) b.disabled = !ready
  $('firstSetup').hidden = ready
  $('legacyFolders').hidden = !ready || !config.books.some(item=>item.legacyFolder)
  $('path').value = config.path || ''
  backups.configure(data, ready)
  asText('setupError', config.errorMessage)
  if (ready && !data.backupJob) library()
  else show('setup')
}
$('verifyChat').onclick = async () => {
  const button = $('verifyChat')
  button.disabled = $('provider').disabled = true
  asText('checkStatus','ダミー資料で接続を確認中です。数分かかる場合があります。')
  try {
    const result = await api('verifyChat')
    Object.assign(config,result,{ai:true})
    refreshConnection(config)
    alertUser('接続を確認しました。')
    asText('aiInfo',result.notice)
    asText('checkStatus','接続を確認しました。')
  } catch (error) {
    asText('checkStatus',error.message)
  } finally { button.disabled = $('provider').disabled = false }
}
async function start() {
  writing.readOnly = true
  try {
    configure(await api('status'))
  } catch(e) {
    configure({errorMessage:e.message,path:'',ai:false,notice:''})
  } finally { writing.readOnly = false }
}
$('firstSetup').onclick = () => $('path').focus()
$('renameFolders').onclick = async () => {
  if ($('path').value.trim() !== config.path) return alertUser('先に保存先を確定してください。')
  if (!confirm(config.path+' の DeepYomiData 内で、ID形式の資料フォルダをタイトルに変更します。外部のリンクは古いパスを参照できなくなります。続けますか？')) return
  $('renameFolders').disabled = true
  try {
    const result = await api('renameFolders',{path:config.path,confirmed:true})
    config.books = result.books
    $('legacyFolders').hidden = !result.books.some(item=>item.legacyFolder)
    alertUser(result.renamed+' 件の資料フォルダ名を変更しました。')
  } finally { $('renameFolders').disabled = false }
}
async function switchLibrary(action, data) {
  const moving = action === 'useRestored' || data.path !== config.path
  if (moving && [...drafts.values()].some(d => d.text || d.files.length)
      && !confirm('保存先を変更すると未送信の下書きが失われます。続けますか？')) return
  const result = await api(action, data)
  if (moving) {
    positions.clear()
    drafts.clear()
    clearTimeout(pollTimer)
    book = selected = null
  }
  configure(result)
}
$('setupForm').onsubmit = async e => {
  e.preventDefault()
  const submit = e.submitter
  submit.disabled = true
  try {
    await switchLibrary('configure',{path:$('path').value.trim()})
  } catch(err) {
    asText('setupError', err.message)
  } finally { submit.disabled = false }
}
for (const b of document.querySelectorAll('[data-go]')) b.onclick = async () => {
  if (!await canLeave()) return
  if (b.dataset.go === 'library') await start()
  else register()
}
$('settings').onclick = async () => {
  if (!await canLeave()) return
  if (page !== 'setup') await checkConnection()
  formDirty = false
  show('setup')
}
function cover(item) {
  if (!item.cover) return el('span','No Image')
  const image = el('img')
  image.alt = item.title + 'の表紙'
  image.src = '/cover/' + encodeURIComponent(item.id)
  return image
}
function reflectionSearch() {
  const id = config.generation?.reflectionModel
  const model = id ? config.models.find(m=>m.id===id) : config.models[0]
  return model?.search !== false
}
const reflection = setupReflection(api, updated => {
  const summary = config.books.find(x=>x.id === updated.id)
  if (summary) summary.reflection = updated.reflection
  if (page === 'library') library()
  else if (book === updated) asText('reflect','読書を振り返る')
},reflectionSearch)
$('reflect').onclick = () => reflection.open(book,config.ai)
async function downloadNotes(id) {
  // Static files can be newer than the running Python process.
  const {title,output} = await api(config.supportsNotesDownload ? 'downloadNotes' : 'book',{id})
  if (typeof output !== 'string' || typeof title !== 'string') throw Error('保存済みの考察メモを取得できませんでした。')
  downloadMarkdown(title,'考察メモ',output)
}
async function downloadLog(id) {
  const {title,topics} = await api('book',{id})
  const log = dialogueLog(topics,true)
  if (!log) return alertUser('この資料にはまだ対話がありません。')
  downloadMarkdown(title,'対話ログ','# '+title.replace(/[\r\n]+/g,' ')+' — 対話ログ\n\n'+log+'\n')
}
function downloadMarkdown(title,kind,output) {
  const name = Array.from(title.replace(/[<>:"/\\|?*\x00-\x1f]/g,'_')).slice(0,84).join('').replace(/[. ]+$/,'')
  const link = el('a')
  link.download = (name || 'DeepYomi')+' - '+kind+'.md'
  link.href = URL.createObjectURL(new Blob([output],{type:'text/markdown;charset=utf-8'}))
  try { link.click() } finally { setTimeout(()=>URL.revokeObjectURL(link.href),30000) }
}
function library() {
  book = null
  formDirty = false
  const items = config.books
  asText('libraryInfo',items.length + ' 件の資料　/　資料を選ぶと議題が開きます')
  $('shelf').replaceChildren()
  if (!items.length) {
    $('shelf').append(box('empty', el('h2','最初の読書メモを登録'),
      el('p','タイトルと読書メモがあれば、議論を始められます。'),btn('＋ 資料を登録', () => register(), 'primary')))
  }
  for (const item of items) {
    if (item.loadError) {
      $('shelf').append(box('card',el('b',item.title),el('small','フォルダ：'+item.folderName),el('p',item.loadError,'error')))
      continue
    }
    const card = btn('', async () => {
      const result = await api('book',{id:item.id})
      if (page === 'library') openBook(result)
    },'card')
    const meta = item.author || '著者未登録'
    const footer = el('footer', item.count + ' 議題　·　議論中 ' + item.active + ' 件')
    footer.append(el('span','開く →','end'))
    card.append(box('cover',cover(item)),el('small',meta),el('b',item.title),
      item.reflectionError ? el('small','振り返りを読み込めません','error') :
        el('small',readingState(item.reflection),'readingState'),footer)
    const entry = box('shelfEntry',card)
    const actions = box('shelfActions')
    if (item.reflection) actions.append(btn('振り返りを見る',async () => {
      const result = await api('book',{id:item.id})
      if (page !== 'library' || $('reflection').open) return
      if (result.reflectionError) return alertUser(result.reflectionError)
      reflection.open(result,config.ai)
    },'compact'))
    const download = btn('↓ 考察メモ',()=>downloadNotes(item.id),'compact')
    download.title = '考察メモをダウンロード（Markdown）'
    download.setAttribute('aria-label',item.title+'の考察メモをダウンロード')
    const log = btn('↓ 対話ログ',()=>downloadLog(item.id),'compact')
    log.title = '全議題の対話ログをダウンロード（非表示を含む・Markdown）'
    log.setAttribute('aria-label',item.title+'の対話ログをダウンロード')
    actions.append(download,log)
    entry.append(actions)
    $('shelf').append(entry)
  }
  show('library')
}

let coverFile, keep, objectURL, savingBook = false
// Keep snapshots keyed by the exact line, even during partial edits. A changed
// URL must never inherit another page's text or trigger a request on its own.
let sourceDrafts = new Map()
const sourceUrls = () => [...new Set($('urls').value.split('\n').map(url => url.trim()).filter(Boolean))]
const selectedSources = () => sourceUrls().map(url => sourceDrafts.get(url)).filter(Boolean)
const sourceSizes = new WeakMap()
function sourceSize(item) {
  if (!sourceSizes.has(item)) sourceSizes.set(item,[...item.text].length)
  return sourceSizes.get(item)
}
const sourceLength = items => items.reduce((n,item) => n + sourceSize(item), 0)

function confirmSource(url) {
  const status = el('p','Cookieやログイン情報を使わず、転送先を含むサイトにアクセスします。閲覧・保存してよい公開資料か確認してください。')
  status.setAttribute('role','status')
  const action = sourceDrafts.has(url) ? '再取得' : '本文を取得'
  modal('公開ページの本文を取得', [el('pre',url,'sourceAddress'),status,
    el('small','取得した本文はここではAIへ送りません。抄録や本文の一部だけが取得される場合があります。')],
  action, async () => {
    const others = selectedSources().filter(item => item.url !== url)
    if (others.length >= 10) throw Error('保存できる本文は10件までです。不要な本文を外してください。')
    status.textContent = '取得中…'
    const item = await api('fetchSource',{url}).finally(() => {
      status.textContent = '再度操作すると、転送先を含むサイトにもう一度アクセスします。'
    })
    if (item.url !== url || !item.text) throw Error('取得結果を確認できませんでした。')
    if (sourceLength([...others,item]) > 1_000_000) throw Error('取得した本文が合計100万字を超えるため、追加できません。')
    sourceDrafts.set(url,item)
    formDirty = true
    drawSources(url)
  })
}

function drawSources(openUrl) {
  const list = $('sourceList')
  list.replaceChildren()
  for (const url of sourceUrls()) {
    const item = sourceDrafts.get(url)
    const row = box('row',el('small',url,'sourceAddress'))
    if (/^https:\/\//i.test(url)) {
      row.append(btn(item ? '再取得' : '本文を取得',() => confirmSource(url),'compact'))
    } else {
      row.append(el('small','本文の取得にはHTTPSが必要です。'))
    }
    const card = box('sourceEntry',row)
    if (item) {
      row.append(btn('本文を外す',() => {
        sourceDrafts.delete(url)
        formDirty = true
        drawSources()
      },'compact'))
      const preview = el('details')
      const size = sourceSize(item).toLocaleString('ja-JP')
      preview.append(el('summary',`本文を確認　${item.kind.toUpperCase()} · ${size}字 · ${date(item.fetchedAt)} 取得`))
      if (item.finalUrl !== url) preview.append(el('small','取得先　'+item.finalUrl,'sourceAddress'))
      const text = el('textarea')
      text.readOnly = true
      text.rows = 8
      text.setAttribute('aria-label','取得した本文')
      preview.append(text)
      preview.open = url === openUrl
      if (preview.open) text.value = item.text
      else preview.ontoggle = () => { if (preview.open && !text.value) text.value = item.text }
      if (item.notice) card.append(el('small',item.notice))
      card.append(preview)
    }
    list.append(card)
  }
  const selected = selectedSources()
  const removed = sourceDrafts.size - selected.length
  asText('sourceStatus', (selected.length ? `本文 ${selected.length}件 · 合計${sourceLength(selected).toLocaleString('ja-JP')}字` : '') +
    (removed ? `　URLを変更・削除した${removed}件の本文は保存時に外れます。` : ''))
}
$('urls').oninput = () => drawSources()

function previewCover() {
  if (objectURL) URL.revokeObjectURL(objectURL)
  const image = el('img')
  if (coverFile) image.src = objectURL = URL.createObjectURL(coverFile)
  const current = editing && coverFile === undefined && book.cover
  $('preview').replaceChildren(coverFile ? image : current ? cover(book) : el('span','No Image'))
  $('removeCover').disabled = !coverFile && !current
}
function register(existing = null) {
  editing = !!existing
  $('bookForm').reset()
  formDirty = false
  coverFile = undefined
  previewCover()
  $('extras').open = false
  asText('registerTitle',editing ? '資料を編集' : '資料を登録')
  asText('registerHelp',editing ? 'メモの旧版と既存の議題は残ります。追加生成は保存後に行えます。' : '保存後に議題を生成するか、手動で追加できます。')
  for (const id of ['title','author','source','urls','extra']) $(id).value = existing?.[id] || ''
  sourceDrafts = new Map((existing?.urlSources || []).map(item => [item.url,item]))
  drawSources()
  $('notes').value = existing?.memo || ''
  $('oldFiles').replaceChildren()
  keep = new Set()
  for (const f of existing?.attachments || []) {
    keep.add(f.id)
    const remove = btn('解除', () => {
      keep.delete(f.id)
      row.remove()
      formDirty = true
    },'compact end')
    const row = box('row',el('small',f.name + (f.warning ? '　' + f.warning : '')),remove)
    $('oldFiles').append(row)
  }
  show('register')
}
$('bookForm').oninput = () => { formDirty = true }
$('cover').onchange = e => { coverFile = e.target.files[0]; previewCover() }
$('removeCover').onclick = () => {
  $('cover').value = ''
  coverFile = null
  formDirty = true
  previewCover()
}
for (const [input,target] of [['loadNotes','notes'],['loadSource','source']]) {
  $(input).onchange = async e => {
    const file = e.target.files[0]
    if (!file) return
    try {
      const text = new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer())
      if (e.target.files[0] === file) $(target).value = text
    } catch { throw Error('UTF-8 形式のファイルを指定してください。') }
    finally { e.target.value = '' }
  }
}
$('cancelBook').onclick = async () => {
  if (!await canLeave()) return
  formDirty = false
  if (editing) list()
  else await start()
}
$('bookForm').onsubmit = async e => {
  e.preventDefault()
  const data = {title:$('title').value.trim(),author:$('author').value,memo:$('notes').value,
    source:$('source').value,urls:$('urls').value,extra:$('extra').value,keep:[...keep]}
  if (!data.title || !data.memo.trim()) throw Error('タイトルと読書メモは必須です。')
  data.urlSources = selectedSources()
  if (sourceDrafts.size > data.urlSources.length && !confirm('URLを変更・削除した資料の取得本文を外して保存しますか？')) return
  if (editing) data.id = book.id
  const controls = [...$('bookForm').elements].filter(n => !n.disabled)
  savingBook = true
  controls.forEach(n => n.disabled = true)
  try {
    data.cover = coverFile ? await upload(coverFile) : coverFile
    data.files = await uploads($('files').files)
    const result = await api('saveBook',data)
    formDirty = false
    openBook(result)
  } finally {
    savingBook = false
    controls.forEach(n => n.disabled = false)
  }
}
$('edit').onclick = () => register(book)
function openBook(data) {
  reviews.clear()
  book = data
  selected = null
  filter = ''
  $('showHidden').checked = false
  $('writing').value = book.output
  book.output = $('writing').value // Normalize CRLF the same way as the editor.
  book.links ||= {}
  trackedText = book.output
  saveError = ''
  $('memo').value = book.memo
  savedState = '保存済み'
  list()
  poll()
}
function list() {
  $('topicCover').replaceChildren(...(book.cover ? [cover(book)] : []))
  asText('bookTitle',book.title)
  $('reflect').disabled = !!book.reflectionError
  asText('reflect',book.reflectionError ? '振り返り利用不可' : book.reflection ? '読書を振り返る' : '読解を完了する')
  drawCards()
  show('topics')
}
let previousPage, previousScroll
$('showPrivacy').onclick = $('infoLink').onclick = async () => {
  if (!page || page === 'info' || savingBook) return
  if (page === 'talk' && !await canLeave()) return
  previousPage = page
  previousScroll = window.scrollY
  show('info')
}
$('infoBack').onclick = () => {
  if (previousPage === 'talk') talk(selected)
  else if (previousPage === 'topics') list()
  else show(previousPage)
  window.scrollTo(0,previousScroll)
}
function tag(t) {
  return el('span',origins[t.origin] + (t.manual ? ' · 手動' : ''),'tag ' + t.origin)
}
function explanation(t) {
  const section = (label,value) => box('',el('strong',label),el('div',value || '未生成'))
  return box('topicExplanation',section('なぜこの議題を生成したのか',t.rationale),
    section('この議題で何を考えるのか',t.focus))
}
function hideTip() { $('topicTip').hidden = true }
function showTip(card,t) {
  const tip = $('topicTip')
  tip.replaceChildren(explanation(t))
  tip.hidden = false
  tip.scrollTop = 0
  const r = card.getBoundingClientRect()
  const left = Math.max(12, Math.min(r.left,window.innerWidth-tip.offsetWidth-12))
  const below = r.bottom+6
  const top = below+tip.offsetHeight+12 <= window.innerHeight ? below : r.top-tip.offsetHeight-6
  tip.style.left = left+'px'
  tip.style.top = Math.max(12,Math.min(top,window.innerHeight-tip.offsetHeight-12))+'px'
}
function fullExplanation(t) {
  hideTip()
  const dlg = $('modal')
  const body = explanation(t)
  body.tabIndex = 0
  $('modalBody').replaceChildren(el('h2',t.title),body)
  asText('modalError','')
  $('actions').replaceChildren(btn('閉じる',()=>dlg.close()))
  dlg.oncancel = null
  dlg.showModal()
  dlg.scrollTop = 0
  body.focus({preventScroll:true})
}
window.addEventListener('scroll',hideTip)
window.addEventListener('resize',hideTip)
function drawCards() {
  hideTip()
  drawRelated()
  const visible = ranked().filter(t => !t.hidden || $('showHidden').checked)
  const stats = states.map(s => s + ' ' + visible.filter(t => t.state === s).length).join('　/　')
  asText('counts','議題一覧　·　' + visible.length + ' 件　　' + stats)
  $('warnings').replaceChildren()
  if (book.reflectionError) $('warnings').append(el('p',book.reflectionError,'error'))
  if (!config.ai) $('warnings').append(el('p',config.notice + '　議題は手動で追加できます。','notice'))
  for (const file of book.attachments) {
    if (file.warning) $('warnings').append(el('p',file.name + '　' + file.warning,'notice'))
  }
  $('generate').disabled = !config.ai || generating.has(book.id)
  asText('generate',generating.has(book.id) ? '生成中…' : book.topics.length ? '議題を追加生成' : '議題を生成')
  $('filters').replaceChildren()
  for (const [kind,label] of Object.entries({'':'すべて',...origins})) {
    const button = btn(label, () => { filter = kind; drawCards() }, (kind === filter ? 'on ' : '') + kind)
    if (kind) button.dataset.origin = kind
    button.setAttribute('aria-pressed', String(kind === filter))
    $('filters').append(button)
  }
  $('cards').replaceChildren()
  for (const t of visible.filter(t => !filter || t.origin === filter)) {
    const stars = t.score ? el('span','★'.repeat(t.score),'end stars') : el('small','未評価','end')
    if (t.score) stars.setAttribute('aria-label','興味深さ 5段階中 ' + t.score)
    const open = btn('', () => talk(t.id),'open')
    open.append(box('row',tag(t),stars),el('b',t.title))
    const foot = el('footer',(t.hidden ? '非表示 · ' : '') + (t.busy ? '応答待ち' : t.state))
    const card = box('card rank' + (t.score || 0),open,foot)
    if (!t.manual && !t.parent) {
      card.onmouseenter = () => showTip(card,t)
      card.onmouseleave = open.onblur = hideTip
      open.onfocus = () => showTip(card,t)
      open.onkeydown = e => {
        const tip = $('topicTip')
        if (tip.hidden || tip.scrollHeight <= tip.clientHeight) return
        const step = {ArrowUp:-40,ArrowDown:40,PageUp:-tip.clientHeight*.85,PageDown:tip.clientHeight*.85}[e.key]
        if (step) {
          e.preventDefault()
          tip.scrollTop += step
        }
      }
      open.setAttribute('aria-describedby','topicTip')
      const more = btn('説明',()=>fullExplanation(t),'compact')
      more.setAttribute('aria-haspopup','dialog')
      more.title = '議題の説明を全文表示'
      foot.append(more)
    }
    foot.append(btn('改名', () => titleDialog(t),'compact end'),btn(t.hidden ? '再表示' : '非表示', () => update(t,{hidden:!t.hidden}),'compact'))
    $('cards').append(card)
  }
  if (!$('cards').childElementCount) {
    $('cards').append(book.topics.length ? box('empty',el('p','この条件に合う議題はありません。')) :
      box('empty',el('h2','何について話しますか？'),el('p','メモから議題を生成するか、自分で問いを書いて追加します。'),btn('＋ 問いを書く',() => titleDialog(),'primary')))
  }
}
$('showHidden').onchange = drawCards
const generating = new Set()
$('generate').onclick = async () => {
  const target = book
  generating.add(target.id)
  drawCards()
  try {
    const result = await api('generate',{id:target.id})
    if (book?.id === target.id) {
      filter = ''
      sync(result)
    }
  } finally {
    generating.delete(target.id)
    if (book?.id === target.id && page === 'topics') drawCards()
  }
}
$('manual').onclick = () => titleDialog()
function titleDialog(rename = null, message = null) {
  const title = el('textarea')
  title.rows = 3
  title.placeholder = '話し合いたい問いを書く'
  title.value = rename?.title || ''
  title.required = true
  const info = el('p',message ? '元の発言とその前後から問いを提案します。確定すると同じ資料に追加されます。' : rename ? '' : 'この問いが新しい議題になります。')
  const preview = el('small',message?.text || '','preserve')
  const source = selected
  const fields = [preview,info,title]
  const scoring = el('input')
  scoring.type = 'checkbox'
  if (!rename && config.ai && config.provider === 'chatgpt' && !book.policyProtected) {
    const label = el('label')
    label.append(scoring,' 読書メモと問いをChatGPTに送り、利用枠を使って採点する')
    fields.push(label)
  }
  const apply = modal(rename ? '議題を改名' : message ? '発言から議題を作成' : '議題を追加',fields,rename ? '保存' : '追加', async () => {
    const value = title.value.trim()
    if (!value) throw Error('問いを入力してください。')
    if (rename) return update(rename,{title:value})
    const data = {id:book.id,title:value}
    if (scoring.checked) data.scoreWithAI = true
    if (message) Object.assign(data,{topic:source,mid:message.id})
    asText('modalError','')
    apply.textContent = '追加中…'
    try {
      const result = await api('add',data)
      filter = ''
      sync(result)
      if (!result.warning) alertUser('議題を追加しました。')
    } finally { apply.textContent = '追加' }
  })
  title.focus()
  if (message && config.ai && !book.policyProtected) {
    info.textContent = '問いを提案中…　自分で入力することもできます。'
    api('suggest',{id:book.id,topic:source,mid:message.id}).then(result => {
      if (!title.value) title.value = result.title
      info.textContent = '編集してから追加できます。'
    }).catch(e => { info.textContent = e.message + '　問いを手入力してください。' })
  } else if (message) info.textContent = '元の発言をもとに、問いを手入力してください。'
}


// The right pane belongs to the material. Only the left pane is replaced
// when switching directly between topics.
let savedState = '保存済み', timer, saving, saveError = ''
const writing = $('writing')
const previewNotes = setupPreview(writing, closeFind, () => book.topics)
let trackedText = ''
for (const id of ['followHeading']) {
  const control = $(id)
  control.checked = true
  try { control.checked = localStorage.getItem('deepyomi.'+id) !== 'off' } catch {}
  control.onchange = () => {
    try { localStorage.setItem('deepyomi.'+id,control.checked ? 'on':'off') } catch {}
  }
}
function followTopic(id) {
  if (!$('followHeading').checked || writing.hidden || page !== 'talk' || selected !== id) return
  const at = locationOf(writing.value, book.links[id])
  if (previewNotes.follow(at)) return
  if (at < 0 || !writing.clientWidth) return
  scrollToText(writing,at,18)
}
function scrollToText(editor,at,offset) {
  if (!editor.clientWidth) return
  const mirror = el('div',editor.value.slice(0,at))
  const style = getComputedStyle(editor)
  Object.assign(mirror.style,{position:'absolute',visibility:'hidden',top:'0',left:'0',
    boxSizing:'border-box',width:editor.clientWidth+'px',whiteSpace:'pre-wrap',overflowWrap:'anywhere',
    font:style.font,lineHeight:style.lineHeight,padding:style.padding,letterSpacing:style.letterSpacing})
  const marker = el('span','◆')
  mirror.append(marker)
  document.body.append(mirror)
  editor.scrollTop = Math.max(0,marker.offsetTop - offset)
  mirror.remove()
}
async function appendHeading(t) {
  const change = insertHeading(writing.value,book.links,t)
  if (!change) return
  const {at,block} = change
  const top = writing.scrollTop
  const cursor = positions.get(book.id)
  const shift = n => n >= at ? n + block.length : n
  if (writing.hidden && cursor) {
    cursor.start = shift(cursor.start)
    cursor.end = shift(cursor.end)
  }
  writing.setRangeText(block,at,at,'preserve')
  previewNotes.refresh()
  if (!writing.hidden && !findBar.hidden) closeFind()
  trackedText = writing.value
  writing.scrollTop = top
  followTopic(t.id)
  await flush()
}
const dirty = () => !!book && writing.value !== book.output
function recordPosition() {
  const prev = positions.get(book.id) || {}
  positions.set(book.id,{
    tab:!$('dialogueLog').hidden ? 'log' : !$('memo').hidden,
    logTop:$('dialogueLog').hidden ? prev.logTop : $('dialogueLog').scrollTop,
    start:writing.selectionStart, end:writing.selectionEnd, direction:writing.selectionDirection,
    outputTop:writing.hidden ? prev.outputTop : writing.scrollTop,
    memoTop:$('memo').hidden ? prev.memoTop : $('memo').scrollTop
  })
}
function updateLog() {
  const log = $('dialogueLog')
  if (log.hidden) return
  const next = dialogueLog(book.topics)
  if (next === log.value) return
  const top = log.scrollTop
  log.value = next
  if (!findBar.hidden && query.value) searchNote()
  else log.scrollTop = top
}
function tab(mode) {
  const memo = mode === true, log = mode === 'log'
  previewNotes.reset(memo || log)
  closeFind()
  $('findText').value = ''
  $('memo').hidden = !memo
  $('dialogueLog').hidden = !log
  writing.hidden = memo || log
  $('logTab').classList.toggle('on',log)
  $('outputTab').classList.toggle('on',!writing.hidden)
  updateLog()
  $('notesTab').classList.toggle('on',memo)
  const p = positions.get(book.id)
  writing.setSelectionRange(p?.start || 0,p?.end || 0,p?.direction)
  writing.scrollTop = p?.outputTop || 0
  $('dialogueLog').scrollTop = p?.logTop || 0
  $('memo').scrollTop = p?.memoTop || 0
  count()
}
$('outputTab').onclick = () => { recordPosition(); tab(false) }
$('logTab').onclick = () => { recordPosition(); tab('log') }
$('notesTab').onclick = () => { recordPosition(); tab(true) }
function count() {
  const label = !$('dialogueLog').hidden ? '対話ログ · 読み取り専用' : writing.hidden ? '読書メモ · 読み取り専用' : 'Markdown · ' + writing.value.length + ' 字'
  const state = saveError ? '保存失敗　' + saveError : savedState
  $('count').replaceChildren(el('span',label + '　/　全議題で共通'),el('span',state,saveError ? 'error' : 'end'))
  asText('save',saveError ? '再試行' : '保存')
}
writing.oninput = () => {
  if (!findBar.hidden) closeFind()
  relocate(book.links,trackedText,writing.value)
  trackedText = writing.value
  clearTimeout(timer)
  if (!dirty()) saveError = ''
  savedState = dirty() ? '未保存' : '保存済み'
  count()
  timer = setTimeout(() => flush().catch(() => {}),1100)
}
// Never send a second revision until the first write has returned.
// Re-snapshot after each write to include edits made while saving.
async function flush() {
  clearTimeout(timer)
  while (saving || dirty()) {
    if (saving) {
      await saving
      continue
    }
    const target = book
    const output = writing.value
    saveError = ''
    savedState = '保存中…'
    count()
    saving = api('save',{id:target.id,output,revision:target.revision,links:target.links}).then(result => {
      target.output = output
      target.revision = result.revision
      savedState = '保存済み ' + new Date().toLocaleTimeString()
    }).catch(e => {
      saveError = e.message
      throw Error('考察が保存されていません。' + e.message + '　原稿を保持しています。再試行してください。')
    }).finally(() => {
      saving = null
      count()
    })
    await saving
  }
}
$('save').onclick = flush
window.addEventListener('beforeunload',e => {
  if (backups.busy() || instructionsDirty() || reflection.dirty() || sending.size || formDirty || saving || dirty() || [...drafts.values()].some(d => d.text || d.files.length)) {
    e.preventDefault()
    e.returnValue = ''
  }
})
const findBar = $('findBar'), query = $('findText')
const noteEditor = () => !$('dialogueLog').hidden ? $('dialogueLog') : writing.hidden ? $('memo') : writing
let matchIndex = 0
function searchNote(step = 0) {
  const editor = noteEditor()
  const pattern = query.value.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')
  const hits = pattern ? Array.from(editor.value.matchAll(new RegExp(pattern,'gi')),m => m.index) : []
  const n = hits.length
  matchIndex = n && step ? (matchIndex + step + n) % n : 0
  $('findCount').textContent = n ? (matchIndex+1)+' / '+n : pattern ? '一致なし' : ''
  $('findNext').disabled = $('findPrev').disabled = !n
  if (!n) {
    editor.setSelectionRange(editor.selectionStart,editor.selectionStart)
    return
  }
  const at = hits[matchIndex]
  editor.setSelectionRange(at,at+query.value.length)
  scrollToText(editor,at,editor.clientHeight/2)
}
function closeFind() {
  findBar.hidden = true
}
function openFind() {
  previewNotes.reset(writing.hidden)
  findBar.hidden = false
  query.placeholder = !$('dialogueLog').hidden ? '対話ログを検索' : writing.hidden ? '読書メモを検索' : '考察を検索'
  query.focus()
  query.setSelectionRange(0,query.value.length)
  if (query.value) searchNote()
  else {
    $('findCount').textContent = ''
    $('findNext').disabled = $('findPrev').disabled = true
  }
}
query.oninput = () => searchNote()
query.onkeydown = e => {
  if (e.key === 'Enter' && !e.isComposing) {
    e.preventDefault()
    searchNote(e.shiftKey ? -1 : 1)
  }
}
$('findNext').onclick = () => searchNote(1)
$('findPrev').onclick = () => searchNote(-1)
$('findClose').onclick = () => {
  closeFind()
  noteEditor().focus()
}
$('right').onkeydown = e => {
  if (e.isComposing || e.altKey) return
  if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'f') {
    e.preventDefault()
    openFind()
  } else if (e.key === 'Escape' && !findBar.hidden) {
    e.preventDefault()
    $('findClose').onclick()
  }
}
document.addEventListener('keydown',e => {
  if (e.key === 'Escape') hideTip()
  if (!(e.ctrlKey || e.metaKey) || page !== 'talk' || $('modal').open || e.isComposing) return
  if (e.key.toLowerCase() === 's') {
    e.preventDefault()
    if ($('chatOptions').open) {
      if (instructionsDirty()) $('closeOptions').click()
      return
    }
    flush()
  }
  if (e.key === 'Enter' && e.target === $('msg')) {
    e.preventDefault()
    $('send').click()
  }
})
$('restore').onclick = async () => {
  if (sending.size) return alertUser('送信が終わってから過去版を開いてください。')
  const target = book
  await flush()
  const {backups} = await api('backups',{id:target.id})
  if (target !== book || page !== 'talk') return
  if (dirty() || saving) return alertUser('考察が編集中です。保存してからもう一度開いてください。')
  if (!backups.length) return alertUser('復元できる過去版はまだありません。')
  const select = el('select')
  choices(select,backups.map((b,i) => [b.id,date(b.time) + '　#' + (i+1)]),backups[0].id)
  const content = el('pre','','preserve')
  let preview
  const apply = modal('考察の過去版',[el('p','復元する内容を確認してください。現在の考察も過去版として残ります。'),select,content],
    'この版を復元', async () => {
      if (!preview) return
      // Save the candidate first. A failed restore must not replace the editor.
      const {revision} = await api('save',{id:target.id,output:preview.output,revision:target.revision,links:preview.links})
      target.links = preview.links || {}
      writing.value = preview.output
      trackedText = writing.value
      historyView()
      target.output = writing.value
      target.revision = revision
      positions.delete(target.id)
      savedState = '復元・保存済み'
      tab(false)
    })
  select.onchange = async () => {
    const backup = select.value
    apply.disabled = true
    content.textContent = '読み込み中…'
    const data = await api('preview',{id:target.id,backup})
    if (select.value !== backup) return
    preview = data
    content.textContent = data.output || '（空の考察）'
    apply.disabled = false
  }
  await select.onchange()
}
const bar = $('bar')
function resize(width) {
  const percent = Math.max(0,Math.min(100,width))
  $('left').style.width = 'clamp(310px, calc(' + percent + '% - ' + percent / 5 + 'px), calc(100% - 330px))'
  bar.setAttribute('aria-valuenow', Math.round(percent))
}
bar.ondblclick = () => resize(50)
bar.onpointerdown = e => { if (e.button === 0) bar.setPointerCapture(e.pointerId) }
bar.onpointermove = e => {
  if (!bar.hasPointerCapture(e.pointerId)) return
  const rect = $('split').getBoundingClientRect()
  const room = rect.width - bar.offsetWidth
  const left = Math.max(310, Math.min(room - 310, e.clientX - rect.left - bar.offsetWidth / 2))
  resize(left * 100 / room)
}
bar.onkeydown = e => {
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') resize((Number(bar.getAttribute('aria-valuenow')) || 52) + (e.key === 'ArrowRight' ? 3 : -3))
}

let pollTimer, version = 0
// Streaming updates change messages several times per second. Keep the existing
// card nodes (including their focus and tooltip) until a displayed field changes.
function cardState(topics) {
  return JSON.stringify(topics.map(t=>[t.id,t.title,t.state,t.busy,t.hidden,t.origin,t.manual,
    !!t.parent,t.score,t.rationale,t.focus]))
}
function sync(data, polling = false) {
  if (!book || book.id !== data.id) return
  version++
  const previous = active()
  const authFailed = config.ai && data.topics.some(t => {
    const last = t.messages.at(-1)
    return needsAuthCheck(last?.failure) && topic(t.id)?.busy
  })
  const redraw = page === 'topics' && (!polling || cardState(book.topics) !== cardState(data.topics))
  book.topics = data.topics
  book.policyProtected = data.policyProtected
  if (authFailed) recheckAuth()
  if (data.warning) alertUser(data.warning)
  if (redraw) drawCards()
  if (page === 'talk') {
    updateLog()
    if (!polling) topicControls()
    if (JSON.stringify(previous?.messages) !== JSON.stringify(active().messages)) historyView()
    activity()
  }
  if (!polling) poll()
}
function poll() {
  clearTimeout(pollTimer)
  if (!book?.topics.some(t => t.busy)) return
  const target = book
  pollTimer = setTimeout(async () => {
    if (book !== target) return
    const snapshot = version
    try {
      const result = await api('book',{id:target.id})
      if (snapshot === version && target === book) sync(result,true)
    } catch(e) {
      alertUser(e.message)
    }
    if (target === book) poll()
  },650)
}
async function update(t,fields) {
  const target = book
  try {
    const result = await api('update',{id:target.id,topic:t.id,...fields})
    if (target === book) {
      sync(result)
      if (fields.state === '議論中' && t.state !== '議論中') await appendHeading(topic(t.id))
    }
  } catch(e) {
    if (target === book && page === 'talk') topicControls()
    throw e
  }
}
$('back').onclick = async () => { if (await canLeave()) list() }
const reviews = new Map()
function drawRelated() {
  const area = $('related')
  area.replaceChildren()
  for (const [source,job] of reviews) {
    if (job.book !== book) continue
    if (!book.topics.some(t=>t.id === source && t.state === '完了')) {
      reviews.delete(source)
      continue
    }
    if (!job.matches) {
      area.append(el('p','関連議題を確認中…','subtle'))
      continue
    }
    const matches = job.matches.filter(m=>book.topics.some(t=>t.id === m.id && t.title === m.title &&
      !t.hidden && !t.busy && t.state === '未着手'))
    if (!matches.length) { reviews.delete(source); continue }
    const panel = box('notice',el('strong','「'+job.title+'」で議論した可能性のある議題'))
    for (const m of matches) {
      const apply = async fields => {
        if (job.book !== book || m.pending) return
        m.pending = true
        try { await update(m,{reviewTitle:m.title,...fields}) }
        finally { m.pending = false }
      }
      panel.append(el('p',m.title),el('small',m.reason),box('row',
        btn('完了にする',()=>apply({state:'完了'})),btn('非表示にする',()=>apply({hidden:true})),
        btn('そのまま残す',()=>{ job.matches = job.matches.filter(x=>x !== m); drawRelated() })))
    }
    area.append(panel)
  }
  area.hidden = !area.childElementCount
}
async function reviewRelated(target,t) {
  if (!config.ai || !reviewEnabled() || t.state === '完了' ||
      !t.messages.some(m=>m.role === 'assistant' && m.status === 'done') ||
      !target.topics.some(x=>!x.hidden && x.state === '未着手' && !x.busy)) return
  const job = {book:target,title:t.title}
  reviews.set(t.id,job)
  drawRelated()
  try {
    const result = await api('reviewRelated',{id:target.id,topic:t.id})
    job.matches = result.matches
    if (result.warning && target === book) alertUser(result.warning)
  } catch(e) {
    if (reviews.get(t.id) === job) reviews.delete(t.id)
    if (target === book && !e.notified) alertUser('会話は完了しました。関連議題の判定に失敗しました。'+e.message)
  }
  if (target === book) drawRelated()
  else if (reviews.get(t.id) === job) reviews.delete(t.id)
}
const finishing = new Set()
$('finish').onclick = async () => {
  const t = active(), target = book
  const current = () => page === 'talk' && target === book && selected === t.id
  if (t.busy || sending.has(t.id) || finishing.has(t.id)) return
  finishing.add(t.id)
  activity()
  try {
    if (!await canLeave() || !current()) return
    await update(t,{state:'完了'})
    if (current() && await canLeave() && current()) {
      list()
      void reviewRelated(target,t)
    }
  } finally {
    finishing.delete(t.id)
    if (current()) activity()
  }
}
$('jump').onchange = e => talk(e.target.value)
$('status').onchange = e => update(active(),{state:e.target.value})
$('msg').oninput = e => { draft().text = e.target.value }
const styles = {
  standard:['標準','質問に合わせて自然に回答します。'],
  ask:['問いかけ','考えを引き出す問いを一つずつ投げかけます。'],
  critique:['反論・批判','前提や反例、主張が成立する条件を検討します。'],
  expand:['発想・発展','異分野の事例や意外なつながりを探ります。'],
  verify:['調査・検証','根拠や一次資料を重視し、未確認事項を区別します。'],
  free:['雑談・自由対話','結論を急がず、短めのやりとりで連想を楽しみます。']
}
function chatStyle() {
  const prior = active().messages.findLast(m=>m.role === 'user')?.style
  return draft().style || prior || 'standard'
}
function styleHint() {
  const style = chatStyle()
  const model = config.models.find(m=>m.id===active().model)
  const hint = style !== 'verify' ? '' :
    model?.search === false ? ' この接続ではWeb検索は使えません。' :
    config.provider === 'claude' ? ' Web検索には追加料金がかかる場合があります。' : ''
  asText('styleHint',styles[style][1]+hint+' この議題の次の発言から適用し、送信時に記録します。')
}
$('chatStyle').onchange = () => { draft().style = $('chatStyle').value; styleHint() }
const instructionField = $('chatInstructions')
let savedInstructions = ''
function instructionsDirty() {
  return $('chatOptions').open && instructionField.value !== savedInstructions
}
function instructionState() {
  const changed = instructionsDirty()
  asText('instructionState',changed ? '未保存' : savedInstructions ? '適用中' : '未設定')
  $('undoInstructions').hidden = !changed
  asText('closeOptions',changed ? '保存して閉じる' : '閉じる')
}
instructionField.oninput = instructionState
$('undoInstructions').onclick = () => {
  instructionField.value = savedInstructions
  asText('instructionError','')
  instructionState()
}
$('optionsButton').onclick = async () => {
  const current = draft()
  $('urlChoice').hidden = !book.urlSources?.length
  $('urlChoices').replaceChildren()
  for (const item of book.urlSources || []) {
    const input = el('input')
    input.type = 'checkbox'
    input.checked = !!current.sourceUrls?.includes(item.url)
    input.disabled = sending.has(selected) || active().busy
    input.onchange = () => {
      const chosen = new Set(current.sourceUrls)
      if (input.checked) chosen.add(item.url)
      else chosen.delete(item.url)
      current.sourceUrls = [...chosen]
      activity()
    }
    const label = el('label')
    label.append(input,' ' + item.url)
    $('urlChoices').append(label,el('small',sourceSize(item).toLocaleString('ja-JP')+'字 · '+date(item.fetchedAt)+' 取得　'+item.notice))
  }
  $('compactOptions').hidden = !canCompact() || book.policyProtected
  $('compactHistory').checked = canCompact() && draft().compactView === config.compactionView
  choices($('chatStyle'),Object.entries(styles).map(([id,[label]])=>[id,label]),chatStyle())
  styleHint()
  $('instructionPanel').open = false
  savedInstructions = instructionField.value = ''
  instructionField.disabled = true
  asText('instructionError','')
  $('chatOptions').showModal()
  instructionState()
  asText('instructionState','読み込み中')
  $('optionsButton').disabled = true
  try {
    const {text} = await api('chatInstructions')
    savedInstructions = instructionField.value = text
    instructionField.disabled = false
    instructionState()
  } catch (e) {
    asText('instructionState','読み込み失敗')
    asText('instructionError',e.message)
  } finally {
    $('optionsButton').disabled = false
  }
}
$('chatOptions').oncancel = e => {
  if ($('closeOptions').disabled || (instructionsDirty() && !confirm('カスタム指示の変更を破棄しますか？'))) e.preventDefault()
}
$('closeOptions').onclick = async () => {
  if (!instructionsDirty()) return $('chatOptions').close()
  instructionField.disabled = $('undoInstructions').disabled = $('closeOptions').disabled = true
  try {
    await api('saveChatInstructions',{text:instructionField.value,previous:savedInstructions})
    $('chatOptions').close()
  } catch (e) {
    $('instructionPanel').open = true
    asText('instructionError',e.message)
  } finally {
    instructionField.disabled = $('undoInstructions').disabled = $('closeOptions').disabled = false
  }
}
$('fresh').onchange = e => { draft().fresh = e.target.checked }
$('compactHistory').onchange = e => {
  draft().compactView = e.target.checked && canCompact() ? config.compactionView : undefined
}
$('material').onchange = e => { draft().material = e.target.checked }
$('ref').onchange = e => { draft().ref = e.target.value }
$('skill').onchange = e => { draft().skill = e.target.value }
$('attach').onchange = e => {
  draft().files.push(...e.target.files)
  e.target.value = ''
  attached()
}
function attached() {
  $('chatFiles').replaceChildren()
  draft().files.forEach((file,i) => {
    const remove = btn('×', () => { draft().files.splice(i,1); attached() },'compact end')
    remove.title = '添付を外す'
    $('chatFiles').append(box('row',el('small',file.name),remove))
  })
}
const who = role => role === 'user' ? 'あなた' : 'AI'
function talk(id, mid) {
  const entering = page !== 'talk'
  selected = id
  const t = active()
  if (!t) return list()
  asText('currentTitle',book.title)
  $('origin').replaceChildren(tag(t))
  asText('question',t.title)
  $('evidence').open = false
  $('evidence').hidden = !!t.manual && !t.parent
  if (t.parent) {
    const link = t.parent
    const parent = topic(link.topic)
    asText('why','元の発言 · ' + who(link.role))
    $('reason').replaceChildren(el('div',link.text),btn('↗ ' + (parent?.title || '元の議題'), () => talk(link.topic,link.mid),'compact'))
  } else {
    asText('why',t.origin === 'proposal' && !t.rationale ? '提案理由' : '元のメモ' + (t.memoVersion === book.memoVersion ? '' : '（旧版）'))
    $('reason').replaceChildren(el('div',t.evidence),explanation(t))
  }
  $('evidence').scrollTop = 0
  $('msg').value = draft().text
  $('fresh').checked = draft().fresh
  topicControls()
  attached()
  show('talk')
  if (entering) tab(positions.get(book.id)?.tab)
  followTopic(id)
  activity()
  historyView(true)
  if (mid) {
    const message = $('message-' + mid)
    if (message) {
      message.classList.add('highlight')
      message.scrollIntoView({block:'center'})
    }
  }
}
function topicControls() {
  const t = active()
  const options = ranked().filter(q => !q.hidden || q.id === selected)
  choices($('skill'),[['','Skill なし'],...(config.skills || []).map(s=>[s,s])],draft().skill || '')
  choices($('jump'), options.map(q => [q.id,q.title]),selected)
  choices($('ref'), [['','指定なし'],...options.filter(q => q !== t && q.messages.length).map(q => [q.id,q.title])],draft().ref)
  choices($('status'), states.filter(s => s !== '未着手' || t.state === s).map(s => [s,s]),t.state)
  topicModels(t)
}
function topicModels(t) {
  const models = config.models.map(modelOption)
  const model = config.models.find(m => m.id === t.model)
  if (!model) models.unshift(['',config.ai ? 'モデルを選択' : '未接続'])
  choices($('model'),models,model?.id || '')
  setEfforts(t.effort)
}
function setEfforts(preferred) {
  const m = config.models.find(m => m.id === $('model').value)
  const options = m?.efforts.map(value => [value,value]) || []
  const effort = preferred || m?.default
  const valid = m?.efforts.includes(effort)
  if (!valid) options.unshift(['',m ? '再選択してください' : '—'])
  choices($('effort'),options,valid ? effort : '')
}
$('model').onchange = () => {
  const m = config.models.find(m => m.id === $('model').value)
  if (!m) return
  setEfforts(m.efforts.includes($('effort').value) ? $('effort').value : m.default)
  changeModel()
}
$('effort').onchange = () => changeModel()
let changing = new Set()
async function changeModel() {
  const t = active()
  changing.add(t.id)
  activity()
  try { await update(t,{model:$('model').value,effort:$('effort').value}) }
  finally {
    changing.delete(t.id)
    if (page === 'talk') activity()
  }
}
function reviewLines(scope) {
  const lines = [el('strong',providerName(scope.provider)+' へ '+scope.total.toLocaleString('ja-JP')+'字')]
  const parts = Object.entries(scope.counts).filter(([,n]) => n).map(([k,n])=> k+' '+n.toLocaleString('ja-JP')+'字')
  if (parts.length) lines.push(el('small',parts.join('　')))
  scope.documents.forEach(({name,size},i) => lines.push(el('small','資料'+(i+1)+'　'+name+' · '+size.toLocaleString('ja-JP')+'字')))
  for (const name of scope.images) lines.push(el('small','画像　'+name))
  if (scope.resumed) lines.push(el('small','Codexの既存セッションを再開します。以前の送信内容も参照される場合があります。'))
  if (scope.compressed) lines.push(el('small','送信文に加え、AIが圧縮した履歴も引き継ぎます。'))
  for (const note of [...(scope.notices || []),scope.warning]) if (note) lines.push(el('small',note))
  return lines
}
function showReview(review, allow) {
  const dialog = $('sendReview')
  if (dialog.open) throw Error('先に開いている送信内容を確認してください。')
  const summary = $('reviewSummary')
  summary.replaceChildren(...reviewLines(review))
  if (review.guarded) summary.append(el('p',review.repeated ? '以前に拒否された入力のため再送できません。' :
    '入力拒否の履歴があります。拒否された発言とその添付は履歴から外しています。資料やメモも確認してください。','error'))
  $('reviewRaw').open = false
  $('reviewPrompt').value = review.prompt
  $('confirmReview').hidden = !allow || review.repeated
  return new Promise(resolve => {
    function finish(approved) {
      $('reviewPrompt').value = ''
      summary.replaceChildren()
      dialog.close()
      resolve(approved)
    }
    dialog.oncancel = e => { e.preventDefault(); finish(false) }
    $('cancelReview').onclick = () => finish(false)
    $('confirmReview').onclick = () => finish(true)
    dialog.showModal()
    $('cancelReview').focus()
  })
}
const isRejected = m => m?.failure?.code === 'policy_blocked' ||
  (m?.failure?.code === 'invalid_prompt' && m.error?.includes('利用ポリシー'))
function historyView(force = false) {
  const history = $('history')
  const follow = force || history.scrollHeight - history.scrollTop - history.clientHeight < 48
  const scroll = history.scrollTop
  // Streaming updates rebuild the history. Keep a partial answer open while it is being read.
  const opened = new Set([...history.querySelectorAll('details[data-attempt][open]')].map(node => node.dataset.attempt))
  history.replaceChildren()
  for (const [index,m] of active().messages.entries()) {
    const me = m.role === 'user'
    const header = box('row',el('small',who(m.role) + '　' + date(m.time)))
    if (m.skill) header.append(el('small','Skill · '+m.skill))
    if (m.style && m.style !== 'standard') header.append(el('small',styles[m.style]?.[0]))
    if (!me && m.usedCompaction) header.append(el('small','圧縮した履歴を参照'))
    if (!me && m.compacted) header.append(el('small','履歴を圧縮'))
    if (!me && m.model) header.append(el('small',m.model + ' · ' + m.effort,'end'))
    const block = box(me ? 'message me' : 'message',header)
    block.id = 'message-' + m.id
    const body = me ? el('div',m.text,'preserve') : renderAnswer(m.text || '')
    block.append(body)
    if (me && m.sentScope) {
      const scope = el('details',null,'sentScope')
      scope.append(el('summary','送信対象 · '+m.sentScope.total.toLocaleString('ja-JP')+'字'),...reviewLines(m.sentScope))
      block.append(scope)
    }
    if (!me && m.evidenceMatches) {
      const matches = el('details',null,'sentScope')
      matches.append(el('summary',m.evidenceMatches.length ? '本文と一致した引用 '+m.evidenceMatches.length+'件' : '本文と照合できた引用なし'),
        el('small','送信時の本文と引用の文字列を照合しました。解釈や主張の正しさは原文で確認してください。'))
      for (const hit of m.evidenceMatches) {
        matches.append(el('strong','資料'+hit.number+'　'+hit.name+' · '+hit.offset+'文字目'),
          el('blockquote',hit.excerpt,'preserve'))
      }
      block.append(matches)
    }
    for (const f of m.files || []) block.append(el('small','📎 ' + f.name + '　' + (f.warning || '')))
    if (me && Array.isArray(m.failedAttempts)) {
      for (const attempt of m.failedAttempts) {
        if (typeof attempt?.text !== 'string' || !attempt.text.trim()) continue
        const partial = el('details',null,'partialAnswer')
        partial.dataset.attempt = attempt.id
        partial.open = opened.has(attempt.id)
        const time = attempt.time ? '　' + date(attempt.time) : ''
        partial.append(el('summary','再試行前のAIの回答（未完了）' + time),el('div',attempt.text,'preserve'))
        block.append(partial)
      }
    }
    if (m.status === 'stopped') block.append(el('small','中断','notice'))
    if (m.status === 'failed') block.append(el('div',m.error || '応答に失敗しました。','error'))
    if (m.compactAttempt) block.append(el('small','圧縮を指定した送信です。対応していない場合は、対話オプションで圧縮をオフにして再試行できます。'))
    if (m.status !== 'running' && m.text) {
      const actions = box('row',btn('コピー',async () => {
        await navigator.clipboard.writeText(m.text)
        alertUser('コピーしました。')
      },'compact end'))
      if (m.status === 'done' && !isRejected(active().messages[index+1])) {
        actions.append(btn('議題を作成',() => titleDialog(null,m),'compact'))
      }
      block.append(actions)
    }
    history.append(block)
  }
  history.scrollTop = follow ? history.scrollHeight : scroll
}
const sending = new Set()
function reconnect(area, last) {
  const c = config.connection || {}
  const failed = last?.status === 'failed'
  const show = (label, action, text) =>
    area.append(box('row recovery',btn(label,action,'compact'),el('small',text)))
  if (config.provider === 'chatgpt' && c.pending) {
    show('ログインを中止',() => providers.run('cancel'),'ブラウザでログインと利用許可を完了してください。')
  } else if (config.provider === 'chatgpt' && c.connected && !c.blocked && failed) {
    show('モデルを取得',() => providers.run('refresh'),'ChatGPT に接続済みです。モデルを取得すると対話を続けられます。')
  } else if (config.provider === 'chatgpt' && c.profile && !c.blocked && (failed || c.failure || c.error)) {
    show('再ログイン',() => providers.run('login',{profile:c.profile}),
      (c.error || 'ChatGPT への再ログインが必要です。') +
      (failed ? ' 発言は保存済みです。自動で再送されません。' : ''))
  } else if (failed || c.failure) {
    show('保存先・AI設定',() => $('settings').onclick(),c.error || config.notice)
  } else area.append(el('span',config.notice,'subtle'))
}
function retryOptions(area, last, disabled) {
  const code = last.failure?.code
  const mode = config.provider
  if (isRejected(last)) {
    const actions = box('row recovery',el('small','再送を停止しました。この拒否だけではアカウント制限の有無は分かりません。'))
    const policy = el('a','利用ポリシー')
    policy.href = last.provider === 'claude' ? 'https://www.anthropic.com/legal/aup' : 'https://openai.com/policies/usage-policies/'
    policy.target = '_blank'
    policy.rel = 'noreferrer'
    actions.append(policy)
    area.append(actions)
    return
  }
  if (last.provider && last.provider !== mode) {
    area.append(box('row recovery',btn('保存先・AI設定',() => $('settings').onclick(),'compact'),
      el('small','前回と接続先が異なります。再試行するには元の接続先に戻してください。')))
    return
  }
  const fresh = mode === 'codex' && (code === 'session_missing' || code === 'interrupted')
  const retry = btn(fresh ? '新規セッションで再試行' : '再試行',() => {
    if (page === 'talk' && active().messages.at(-1) === last) return send(true,fresh)
  },'compact')
  retry.disabled = disabled
  const actions = box('row recovery',retry)
  let text = '同じ発言を再送します。'
  if (code === 'interrupted') {
    text = last.text ? '前回の回答は途中まで保存されています。' : '前回の回答は受信を完了できませんでした。'
    text += fresh ? '保存済みの確定発言を新規セッションに引き継ぎます。' : '前の発言を再送できます。'
  } else if (fresh) text = '以前のセッションを再開できません。保存済みの対話履歴から続けます。'
  else if (needsLogin(last.failure)) text = providerName(mode)+' に再接続しました。前の発言を再送できます。'
  else if (code === 'network') text = last.text ? '通信が中断しました。途中までの回答は保存されています。' : '通信が中断しました。接続の回復後に再試行してください。'
  else if (code === 'rate_limit') {
    text = '利用上限の可能性があります。時間を置いて再試行してください。'
    if (mode === 'chatgpt') {
      const usage = el('a','利用状況を確認')
      usage.href = 'https://chatgpt.com/settings/usage'
      usage.target = '_blank'
      usage.rel = 'noreferrer'
      actions.append(usage)
    }
  } else if (code === 'service') text = 'AIの応答を完了できませんでした。時間を置いて再試行してください。'
  else if (code === 'invalid_prompt') text = '発言のほかに、読書メモや対話履歴、参照資料も送信対象です。再試行では元の添付と参照設定を使います。'
  else if (code === 'input_too_long') text = '入力が長すぎます。必要な箇所を抜粋して別の議題で続けられます。'
  else if (code === 'model_unavailable' && mode !== 'codex') {
    actions.append(btn('モデルを更新',() => providers.run('refresh'),'compact'))
    text = '利用できるモデルと Thinking を選び直してください。'
  }
  if (last.failure?.uncertain) text += ' 再試行すると利用量が重複する場合があります。'
  actions.append(el('small',text))
  area.append(actions)
}
function activity() {
  const t = active()
  const last = t.messages.at(-1)
  const invalid = !$('model').value || !$('effort').value
  const pending = sending.has(selected) || finishing.has(selected)
  $('finish').disabled = pending || t.busy
  $('status').disabled = pending
  const disabled = !config.ai || t.busy || pending || changing.has(selected) || !!providerAction || checkingAuth || checkFailed
  $('send').disabled = disabled || invalid
  $('previewSend').disabled = disabled || invalid
  const chosen = draft().sourceUrls?.length || 0
  asText('previewSend',chosen ? '送信内容 · URL本文 '+chosen+'件' : '送信内容')
  $('send').hidden = !!t.busy
  $('stop').hidden = !t.busy
  $('stop').disabled = pending
  $('attach').disabled = $('msg').disabled = pending
  $('model').disabled = $('effort').disabled = disabled
  $('materialLabel').hidden = !(book.source || book.attachments.length || t.messages.some(m => m.files.length))
  $('material').checked = !!draft().material
  $('fresh').disabled = $('material').disabled = $('ref').disabled = pending || t.busy
  $('skill').disabled = pending || t.busy
  const area = $('activity')
  area.replaceChildren()
  if (t.busy) area.append(el('span',last?.progress || '応答待ち…'))
  else if (checkingAuth || providerAction) area.append(providerAction === 'refresh' ? 'モデルを取得中…' : '接続状態を確認中…')
  else if (checkFailed) area.append(box('row recovery',btn('接続を再確認',recheckAuth,'compact'),
    el('small','接続状態を確認できませんでした。発言は再送されません。')))
  else if (!config.ai) reconnect(area,last)
  else if (pending) area.append('処理中…')
  else if (invalid) area.append('利用できるモデルと Thinking を再選択してください。')
  else if (last?.status === 'failed') retryOptions(area,last,disabled)
  else if (book.urlSources?.length) area.append(el('small',chosen ? '選んだURL本文を今回だけ送ります。' : 'URL本文は未選択です。歯車から今回使う本文を選べます。'))
}
$('previewSend').onclick = () => send(false,false,true)
$('send').onclick = () => send(false)
$('stop').onclick = async () => {
  const target = book
  const id = selected
  if (sending.has(id)) return
  sending.add(id)
  activity()
  try {
    const response = await api('stop',{id:target.id,topic:id})
    if (book === target) sync(response)
  } finally {
    sending.delete(id)
    if (page === 'talk') activity()
  }
}
async function send(retry, newSession = false, preview = false) {
  const target = book, id = selected, current = draft()
  const style = chatStyle()
  const firstSend = !retry && !active().messages.length
  const retryMessage = retry ? active().messages.at(-1)?.id : undefined
  if (active().busy || sending.has(id)) return
  if (!preview && !retry && !current.text.trim()) throw Error('発言を入力してください。')
  sending.add(id)
  activity()
  try {
    const files = retry ? [] : await uploads(current.files)
    if (target !== book) return
    await flush()
    if (target !== book) return
    // A retry uses the saved user message. The draft belongs to the next turn.
    const request = {id:target.id,topic:id,revision:target.revision,retry,retryMessage,
      ...(retry ? {retryView:config.compactionView} : {}),
      ...(!retry ? {skill:current.skill || '',style,ref:current.ref || undefined,material:!!current.material} : {}),
      ...(canCompact() && current.compactView === config.compactionView
        ? {compact:true,compactionView:current.compactView} : {}),
      text:retry ? '' : current.text,files,fresh:!$('codexSession').hidden && (newSession || current.fresh)}
    let response
    if (!retry && current.sourceUrls?.length) request.sourceUrls = current.sourceUrls
    if (preview) {
      const review = await api('previewSend',request)
      if (target === book && id === selected) await showReview(review,false)
      return
    }
    try {
      response = await api('send',request)
    } catch (error) {
      // Only a rejected local preflight can ask for confirmation. A failed
      // network call must never cause another submission here.
      if (!retry || error.code !== 'verify_retry') throw error
      if (target !== book || id !== selected || !confirm(error.message)) return
      response = await api('send',{...request,confirmRetry:true})
    }
    if (!retry) Object.assign(current,{text:'',files:[],skill:'',fresh:false,material:true,ref:'',sourceUrls:[]})
    if (target !== book) return
    sync(response)
    if (selected === id && page === 'talk') {
      if (!retry) {
        $('msg').value = current.text
        $('fresh').checked = false
        attached()
      }
      historyView(true)
    }
    if (firstSend) await appendHeading(topic(id))
  } finally {
    sending.delete(id)
    if (page === 'talk') activity()
  }
}
start()
