// Paths are selected on the local server. Picking a path never applies it.
const $ = id => document.getElementById(id)
const size = bytes => {
  const units = ['B','KiB','MiB','GiB','TiB']
  let index = 0
  while (bytes >= 1024 && index < units.length-1) { bytes /= 1024; index++ }
  return bytes.toLocaleString('ja-JP',{maximumFractionDigits:1})+' '+units[index]
}
const stages = {prepare:'ファイルを確認中',scan:'読書データを点検中',copy:'ZIP を作成中',verify:'ZIP を照合中',
  extract:'新しいフォルダに展開中', recheck:'復元したファイルを照合中'}
const problems = {
  missing:'ファイルまたはフォルダが見つかりません', unreadable:'読み込めません',
  invalid:'形式または内容を確認してください', unfinished:'未完了の応答があります。資料を開いて確認してください',
  invalid_memo_reference:'メモの参照先が不正です', duplicate_id:'資料の ID が重複しています',
  inaccessible:'フォルダを開けません'
}

export function setupBackups(api, switchLibrary, openCurrent) {
  const result = $('backupResult'), error = $('backupError')
  const path = $('path'), folder = $('backupFolder'), zip = $('backupZip')
  const restoreZip = $('restoreZip'), destination = $('restoreFolder')
  let previewId = '', restoredId = ''
  let parent = '', ready = false, busy = false, job = '', estimated = ''
  function lock(value) {
    busy = value
    for (const id of ['path','chooseLibrary','applyLibrary','renameFolders','verifyBackup','backupFolder',
                      'firstRestore','restoreBackup','restoreZip','chooseRestoreZip','previewRestore',
                      'restoreFolder','chooseRestoreFolder','runRestore','useRestored','keepLibrary',
                      'chooseBackup','estimateBackup','writeBackup','backupZip','chooseZip','checkBackup','closeBackup']) {
      $(id).disabled = value
    }
    $('scanLibrary').disabled = $('createBackup').disabled = value || !ready
  }
  function resetSize() {
    estimated = ''
    $('backupSize').textContent = ''
    $('writeBackup').hidden = true
    $('estimateBackup').hidden = false
  }
  function resetPreview() {
    previewId = ''
    $('previewRestore').hidden = false
    $('restoreDestination').hidden = true
    $('restoreInfo').textContent = ''
    error.textContent = ''
  }
  function show(mode) {
    error.textContent = ''
    result.replaceChildren()
    $('backupCreate').hidden = mode !== 'create'
    $('backupVerify').hidden = mode !== 'verify'
    $('backupRestore').hidden = mode !== 'restore'
    $('restoreChoice').hidden = true
    restoredId = ''
    resetPreview()
    $('closeBackup').hidden = !mode
    resetSize()
  }
  function receipt(last) {
    $('lastBackup').textContent = last ? '前回の作成　'+new Date(last.created).toLocaleString('ja-JP')+'（作成時に照合済み）'
      : ready ? 'この保存先の前回の作成日時は記録されていません。' : ''
    folder.value = last?.folder || ''
    zip.value = last?.path || ''
    restoreZip.value = zip.value
  }
  function summary(title, text) {
    const heading = document.createElement('strong')
    heading.textContent = title
    result.replaceChildren(heading,document.createTextNode(text))
  }
  function counts({books,healthy,topics,messages,notes,attachments}) {
    return '資料 '+books+' 件（正常 '+healthy+' 件）　議題 '+topics+' 件　発言 '+messages+
      ' 件　考察 '+notes+' 件　添付 '+attachments+' 件'
  }
  function report(data, creating) {
    const {books,needsReview,issues} = data
    const title = needsReview ? '資料 '+books+' 件のうち '+needsReview+' 件に確認が必要です'
      : '点検した範囲で問題は見つかりませんでした'
    summary(title,counts(data))
    if (!needsReview) return
    const list = document.createElement('ul')
    for (const item of issues.slice(0,50)) {
      const entry = document.createElement('li')
      entry.textContent = '「'+item.folderName+'」 '+item.file+'　'+(problems[item.code] || '要確認')
      list.append(entry)
    }
    result.append(list)
    if (issues.length>50) result.append('ほか '+(issues.length-50)+' 件')
    result.append((creating ? 'ZIP の作成を中止しました。' : '')+
      '欠損や破損がある場合は、アプリを終了して DeepYomiData 全体を別の場所にコピーし、以前のバックアップを確認してください。')
  }
  function finish(state) {
    if (state.kind === 'restorePreview' || state.kind === 'restore') show('restore')
    else if (state.kind !== 'estimate') show('result')
    if (state.failure) { error.textContent = state.failure; return }
    if (state.cancelled) { result.textContent = '処理を中止しました。'; return }
    if (state.preview) {
      const info = state.preview
      previewId = state.id
      $('restoreInfo').textContent = 'ZIP の照合が完了しました\n'+new Date(info.created).toLocaleString('ja-JP')+
        ' 作成　DeepYomi '+info.version+'\n資料 '+info.books+' 件　'+info.files+' ファイル　'+size(info.bytes)+
        '\n必要な空き容量の目安　'+size(info.required)
      $('previewRestore').hidden = true
      $('restoreDestination').hidden = false
      return
    }
    if (state.restored) {
      show('result')
      restoredId = state.id
      const {parent:restored,report:checked} = state.restored
      summary('復元が完了しました',counts(checked)+'\n復元先　'+restored+'\n保存先はまだ切り替えていません。')
      $('restoreChoice').hidden = false
      $('closeBackup').hidden = true
      $('keepLibrary').textContent = ready ? '現在のライブラリを使い続ける' : 'あとで切り替える'
      $('restoreChoice').scrollIntoView({block:'nearest'})
      return
    }
    if (state.report) return report(state.report, state.kind === 'create')
    if (state.estimate) {
      const info = state.estimate
      estimated = folder.value.trim()
      $('backupSize').textContent = '読書データ '+size(info.bytes)+'　必要な空き容量の目安 '+size(info.required)+
        '　空き '+size(info.free)+(info.sameDrive ? '\n同じドライブです。故障に備えるには別のドライブをおすすめします。' : '')
      const enough = info.free >= info.required
      $('writeBackup').hidden = !enough
      $('estimateBackup').hidden = enough
      if (!enough) error.textContent = '空き容量が足りません。別の保存先を選んでください。'
      return
    }
    const a = state.archive
    if (state.last) receipt(state.last)
    summary(state.kind==='create' ? '作成と照合が完了しました' : '作成時の記録と一致しました',
      '資料 '+a.books+' 件　'+a.files+' ファイル　'+size(a.bytes)+'\n'+a.path)
    if (state.warning) error.textContent = state.warning
  }
  async function watch(state) {
    job = state.id
    $('stopBackup').disabled = false
    while (state.running) {
      $('backupProgress').hidden = false
      const bar = $('backupBar')
      $('backupStage').textContent = stages[state.stage] || '処理中'
      if (state.total) { bar.max = state.total; bar.value = state.done }
      else bar.removeAttribute('value')
      await new Promise(resolve=>setTimeout(resolve,300))
      state = await api('backupState',{id:job})
    }
    finish(state)
  }
  async function run(kind, target='', existing=null) {
    if (busy) return
    error.textContent = ''
    result.replaceChildren()
    if (['scan','create','estimate'].includes(kind) && !existing && path.value.trim() !== parent) {
      error.textContent = '読書データの保存先を変更中です。先に保存先を確定してください。'
      return
    }
    if (kind==='create' && target !== estimated) return resetSize()
    if (kind==='restore' && !existing && !destination.value.trim()) {
      error.textContent = '復元先の親フォルダを選んでください。'
      return
    }
    lock(true)
    try {
      const data = {kind,parent,target}
      if (kind==='restore') Object.assign(data,{previewId,destination:destination.value.trim()})
      await watch(existing || await api('backupStart',data))
    } catch (err) {
      if (kind==='restore') resetPreview()
      error.textContent = err.message
    } finally {
      job = ''
      $('backupProgress').hidden = true
      lock(false)
      if (previewId) destination.focus()
    }
  }
  $('stopBackup').onclick = async () => {
    $('stopBackup').disabled = true
    try { await api('backupCancel',{id:job}) }
    catch (err) { error.textContent = err.message }
  }
  for (const [button,input,kind] of [['chooseLibrary',path,'library'],['chooseBackup',folder,'backup'],
    ['chooseZip',zip,'zip'],['chooseRestoreZip',restoreZip,'zip'],['chooseRestoreFolder',destination,'restore']]) {
    $(button).onclick = async () => {
      const notice = kind === 'library' ? $('setupError') : error
      const previous = notice.textContent
      notice.textContent = ''
      lock(true)
      try {
        const selected = await api('choosePath',{kind})
        if (selected.path) {
          input.value = selected.path
          if (input === folder) resetSize()
          if (input === restoreZip) resetPreview()
        } else notice.textContent = previous
      } catch (err) { notice.textContent = err.message }
      finally { lock(false) }
      input.focus()
    }
  }
  folder.oninput = () => { resetSize(); error.textContent = '' }
  $('scanLibrary').onclick = () => { show('result'); return run('scan') }
  $('createBackup').onclick = () => { show('create'); folder.focus() }
  $('verifyBackup').onclick = () => { show('verify'); zip.focus() }
  $('estimateBackup').onclick = () => run('estimate',folder.value.trim())
  $('writeBackup').onclick = () => run('create',folder.value.trim())
  $('checkBackup').onclick = () => run('verify',zip.value.trim())
  $('firstRestore').onclick = $('restoreBackup').onclick = () => {
    $('backupPanel').open = true
    show('restore')
    restoreZip.focus()
  }
  restoreZip.oninput = resetPreview
  $('previewRestore').onclick = () => run('restorePreview',restoreZip.value.trim())
  $('runRestore').onclick = () => run('restore',restoreZip.value.trim())
  $('useRestored').onclick = async () => {
    lock(true)
    try { await switchLibrary('useRestored',{id:restoredId}) }
    catch (err) { error.textContent = err.message }
    finally { lock(false) }
  }
  $('keepLibrary').onclick = () => {
    show('')
    if (ready) return openCurrent()
    $('backupPanel').open = false
    path.focus()
  }
  $('closeBackup').onclick = () => show('')
  return {
    busy:()=>busy,
    configure(data, active) {
      parent = data.path || ''
      ready = active
      $('restoreWelcome').hidden = ready
      destination.value = ''
      $('backupSource').textContent = ready ? '点検・作成の対象　'+parent+' の DeepYomiData'
        : '保存先が未設定でも、ZIP の確認と復元ができます。'
      receipt(data.lastBackup)
      show('')
      lock(false)
      $('backupPanel').open = !!data.backupJob
      if (data.backupJob) {
        if (data.backupJob.kind==='estimate') {
          show('create')
          folder.value = data.backupJob.target
        }
        if (['restorePreview','restore'].includes(data.backupJob.kind)) {
          show('restore')
          restoreZip.value = data.backupJob.target
        }
        run(data.backupJob.kind,'',data.backupJob)
      }
    }
  }
}
