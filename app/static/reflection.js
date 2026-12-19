import {renderAnswer} from './render.js'

const $ = id => document.getElementById(id)
const day = value => new Date(value).toLocaleDateString('ja-JP')
export function readingState(r) {
  return r ? '読解完了　'+day(r.completedAt)+'\n作品 ★'+r.workRating+'　読書体験 ★'+r.experienceRating : '読解中'
}

function stars(id) {
  const group = $(id)
  const inputs = []
  for (let i=1;i<=5;i++) {
    const label = document.createElement('label')
    const input = document.createElement('input')
    input.type = 'radio'
    input.name = id
    input.value = String(i)
    input.required = true
    input.setAttribute('aria-label',i+'点（5点満点）')
    label.title = i+' / 5'
    const icon = document.createElement('span')
    icon.textContent = '★'
    label.append(input,icon)
    group.append(label)
    inputs.push(input)
  }
  return {
    set(value) { inputs.forEach((input,i)=>input.checked = i+1 === value) },
    get() { return inputs.findIndex(input=>input.checked)+1 },
    disable(busy) { group.disabled = busy }
  }
}

export function setupReflection(api,changed,canSearch) {
  const dialog = $('reflection'), work = stars('workStars'), experience = stars('experienceStars')
  const impression = $('impression'), status = $('reflectionStatus')
  const analyze = $('analyzeReflection'), save = $('saveReflection')
  let book, busy = false, online = false
  const values = () => ({workRating:work.get(),experienceRating:experience.get(),impression:impression.value.trim()})
  function dirty() {
    if (!dialog.open) return false
    const r = book.reflection || {workRating:0,experienceRating:0,impression:''}
    return Object.entries(values()).some(([k,v])=>r[k] !== v)
  }
  function showRecord() {
    const r = book.reflection
    const turns = book.topics.flatMap(t=>t.messages).filter(m=>m.role==='assistant' && m.status==='done').length
    $('readingStats').textContent = (r ? day(r.completedAt)+' 読解完了　' : '') +
      '完了した議題 '+book.topics.filter(t=>t.state==='完了').length+' 件　AIの回答 '+turns+' 件　考察 '+book.output.length+' 字'
    save.textContent = r ? '変更を保存' : '保存して完了'
    $('analysisBox').hidden = !r?.analysis
    $('analysisBody').replaceChildren()
    if (r?.analysis) {
      $('analysisHeading').textContent = 'AIによる振り返り　'+day(r.analyzedAt)+(r.limited?'（長文を抜粋）':'')+
        (r.webRequested ? (r.searched ? ' · Web検索あり' : ' · Web検索の実行は未確認') : '')
      $('analysisBody').append(renderAnswer(r.analysis))
    }
  }
  function updateSearch() {
    const enabled = online && canSearch()
    $('webCheckLabel').hidden = !online
    $('checkPapers').disabled = busy || !enabled
    if (!enabled) $('checkPapers').checked = false
    $('reflectionHint').textContent = online ?
      'AIと振り返る場合は、評価・感想、資料名、登録本文、読書メモ、考察、非表示を含む全議題の対話ログ、添付から抽出したテキストを選択中のAIに送ります。長文は抜粋します。'+
      (enabled ? 'Web確認では検索語も外部に送ります。' : '選択中の接続先・モデルではWeb確認は使えません。') :
      'AI未接続でも評価と感想を保存できます。'
  }
  function open(target,ai) {
    book = target
    online = ai
    work.set(book.reflection?.workRating)
    experience.set(book.reflection?.experienceRating)
    impression.value = book.reflection?.impression || ''
    $('reflectionBook').textContent = book.title
    analyze.disabled = !ai
    $('checkPapers').checked = false
    updateSearch()
    status.textContent = ''
    showRecord()
    dialog.showModal()
    dialog.scrollTop = 0
  }
  const leave = () => !busy && (!dirty() || confirm('振り返りの未保存の変更を破棄しますか？'))
  dialog.oncancel = e => { if (!leave()) e.preventDefault() }
  $('closeReflection').onclick = () => { if (leave()) dialog.close() }
  function lock(value) {
    busy = value
    work.disable(value)
    experience.disable(value)
    impression.readOnly = save.disabled = $('closeReflection').disabled = value
    analyze.disabled = value || !online
    $('reflectionGear').disabled = value || !online
    updateSearch()
  }
  $('reflectionForm').onsubmit = async e => {
    e.preventDefault()
    if (busy) return
    const withAI = e.submitter === analyze
    const data = values()
    if (!data.impression || !data.workRating || !data.experienceRating) {
      status.textContent = '2つの満足度と感想を入力してください。'
      return
    }
    if (book.reflection?.analysis && withAI &&
        !confirm('再分析に成功すると、前のAI分析を新しい結果に置き換えます。続けますか？')) return
    lock(true)
    let saved = false
    try {
      status.textContent = '保存中…'
      const result = await api('saveReflection',{id:book.id,revision:book.reflection?.revision || 0,...data})
      book.reflection = result.reflection
      saved = true
      changed(book)
      showRecord()
      if (!withAI) { dialog.close(); return }
      status.textContent = '評価と感想を保存しました。AIが振り返っています…'
      const report = await api('analyzeReflection',{id:book.id,revision:book.reflection.revision,web:$('checkPapers').checked})
      book.reflection = report.reflection
      changed(book)
      showRecord()
      status.textContent = '振り返りを保存しました。'
      $('analysisBox').scrollIntoView({block:'start'})
    } catch(err) {
      status.textContent = (saved ? '評価と感想は保存済みです。' : '') + err.message
    } finally { lock(false) }
  }
  return {open,dirty,updateSearch}
}
