// Offline component test, no browser, network or clipboard access.
import {readFileSync} from 'node:fs'
import assert from 'node:assert/strict'
import {insertHeading,dialogueLog,relocate,locationOf} from '../app/static/notes.js'
class Element {
  constructor(tag) {
    Object.assign(this, {tag, children:[], classList:{toggle(){},add(){}}, dataset:{}, style:{},
      value:'', selectionStart:0,selectionEnd:0, scrollTop:0,scrollHeight:50,clientHeight:50})
  }
  get childElementCount() { return this.children.length }
  append(...args) { this.children.push(...args) }
  appendChild(x) { this.append(x) }
  replaceChildren(...items) { this.children = items }
  setAttribute(key,val) { this[key]=val }
  setAttributeNS(_,key,val) { this.setAttribute(key,val) }
  setSelectionRange(s,e) { this.selectionStart=s; this.selectionEnd=e }
  setRangeText(block,start,end) { this.value=this.value.slice(0,start)+block+this.value.slice(end) }
  showModal() { this.open=true }
  close() { this.open=false }
  focus(){}
}
const html = readFileSync(new URL('../app/static/index.html',import.meta.url),'utf8')
const ids = [...html.matchAll(/<([a-z0-9]+)[^>]*\bid="([^"]+)"/g)]
const elements = Object.fromEntries(ids.map(([,tag,id]) => [id,Object.assign(new Element(tag),{id})]))
assert.equal(ids.length,Object.keys(elements).length)
const select = id => {assert(elements[id],id);return elements[id]}
const listeners = {}
const tick = () => new Promise(resolve => setImmediate(resolve))
global.window = {addEventListener(){},scrollTo(){}}
global.document = {
  documentElement:new Element('html'),
  compatMode:'CSS1Compat',
  getElementById:select,createElement:t=>new Element(t),createElementNS:(_,t)=>new Element(t),
  createTextNode:s=>s,createDocumentFragment:()=>new Element('fragment'),
  addEventListener:(k,v)=>{ listeners[k]=v },
  querySelectorAll:q=>q==='[data-go]'?[elements.home]:q==='main > section'?Object.values(elements).filter(e=>e.tag==='section'):[]
}
global.Option = class {constructor(text,id){this.value=id;this.text=text}}
const topics = ['A','B'].map((id,i)=>({id,title:id+'の問い',origin:i?'ai':'self',score:5-i,
  model:'test',effort:'low',state:'未着手',busy:false,messages:[]}))
Object.assign(topics[0],{rationale:'生成理由',focus:'考える目的',evidence:'引用'})
const b = {id:'dummy',title:'検証',memo:'メモ全文',output:'',revision:0,attachments:[],topics}
const status = {books:[b],path:'dummy',models:[{id:'test',default:'low',efforts:['low','high']}],ai:true,provider:'codex'}
const calls=[], sent=[]
let fail=false,copy='',instructions=''
Object.defineProperty(global.navigator,'clipboard',{value:{writeText:text=>{copy=text}}})
global.fetch=async (url,init)=>{
  const action=url.split('/').at(-1), p=JSON.parse(init.body)
  calls.push(action)
  let result
  if(action==='status') result=status
  else if(action==='chatInstructions') result={text:instructions}
  else if(action==='saveChatInstructions'){
    assert.equal(p.previous,instructions)
    if(fail) result={error:'指示を保存できません'}
    else { instructions=p.text.trim();result={} }
  }
  else if(action==='book') result=b
  else if(action==='saveReflection'){
    assert.equal(p.workRating,2)
    assert.equal(p.experienceRating,5)
    b.reflection={...p,revision:1,completedAt:new Date().toISOString()}
    result={reflection:b.reflection}
  }
  else if(action==='analyzeReflection') {
    assert.equal(p.web,true)
    result={error:'検証用エラー'}
  }
  else if(action==='downloadNotes') result={title:'本:その1?',output:'考察のみ'}
  else if(action==='setGeneration' && p.scope==='reflection'){
    assert.deepEqual([p.model,p.effort],[['test','high'],['','high'],['','']][reflectionSaves++])
    result={generation:{reflectionModel:p.model,reflectionEffort:p.effort}}
  }
  else if(action==='setGeneration'){
    assert.equal(p.scope,'generation')
    assert.equal('review' in p,false)
    result={generation:p}
  }
  else if(action==='reviewRelated') result={matches:[{id:'B',title:'Bの問い',reason:'検討済み'}]}
  else if(action==='update'){
    topics.find(t=>t.id===p.topic).state=p.state
    result=b
  }
  else if(action==='save'){
    assert.equal(p.revision,b.revision)
    if(fail) result={error:'保存不可'}
    else { b.output=p.output;result={revision:++b.revision} }
  }else if(action==='send'){
    sent.push(p)
    assert.equal(p.revision,b.revision)
    const messages=topics.find(t=>t.id===p.topic).messages
    if (p.retry) {
      const failed=messages.pop()
      assert.equal(failed.id,p.retryMessage)
      assert.equal(failed.status,'failed')
      ;(messages.at(-1).failedAttempts ||= []).push(failed)
    } else {
      assert.equal(p.material,true)
      messages.push({id:'user',role:'user',text:p.text,files:[],status:'done'})
    }
    messages.push({id:'bot',role:'assistant',text:'答え $x^2$',files:[],status:'done'})
    result=b
  }else if(action==='suggest') result={title:'派生候補'}
  else if(action==='backups') result={backups:[{id:'past',time:new Date().toISOString()}]}
  else if(action==='preview') result={output:'復元本文'}
  else throw Error(action)
  return {ok:!result.error,json:async()=>structuredClone(result)}
}
elements.home.dataset.go='library'
elements.history.querySelectorAll=selector=>{
  assert.equal(selector,'details[data-attempt][open]')
  return elements.history.children.flatMap(m=>m.children.filter(c=>c.tag==='details' && c.open))
}
elements.split.style.setProperty=function(k,v){this[k]=v}
await import('../app/static/app.js')
await tick()
const {shelf,history,cards,filters,msg,writing,notesTab,memo,outputTab,back,jump,save,send,actions,restore}=elements
assert.equal(elements.genAmount.value,'10')
assert.equal(elements.genRatio.value,'50')
assert.match(elements.ratioExample.textContent,/5件.*5件/)
elements.genAmount.value='20'
elements.genRatio.value='25'
elements.genRatio.onchange()
assert.match(elements.ratioExample.textContent,/5件.*15件/)
elements.genAmount.value='10'
elements.genRatio.value='50'
elements.genAmount.onchange()
assert.equal(elements.connectionCheck.hidden,true)
assert.equal(elements.reviewSettings.hidden,false)
assert.equal(elements.generationActions.hidden,false)
for (const enabled of [false,true]) {
  elements.reviewEnabled.checked=enabled
  elements.reviewEnabled.onchange()
  assert.equal(elements.reviewModel.disabled,!enabled)
  assert.equal(elements.reviewEffort.disabled,!enabled)
  assert.equal(elements.reviewEffort.value,'low')
}
assert.equal(elements.firstSetup.hidden,true)
assert.equal(elements.reviewEnabled.checked,true)
assert.equal(elements.reviewEffort.value,'low')
b.cover=true
await shelf.children[0].children[0].onclick()
elements.genGear.onclick()
assert.equal(elements.generationSettings.open,true)
elements.genAmount.value='50'
elements.cancelGeneration.onclick()
elements.genGear.onclick()
assert.equal(elements.genAmount.value,'10')
elements.genAmount.value='20'
await elements.saveGeneration.onclick()
assert.equal(elements.generationSettings.open,false)
elements.genGear.onclick()
assert.equal(elements.genAmount.value,'20')
elements.cancelGeneration.onclick()
assert.equal(calls.includes('generate'),false)
assert.equal(elements.topicCover.children[0].src,'/cover/dummy')
assert.equal(elements.bookTitle.textContent,b.title)
assert.equal(elements.warnings.childElementCount,0)
await elements.infoLink.onclick()
assert.equal(elements.info.hidden,false)
elements.infoBack.onclick()
assert.equal(elements.topics.hidden,false)
assert.deepEqual(cards.children.map(c=>c.className),['card rank5','card rank4'])
filters.children[1].onclick()
assert.equal(cards.children.length,1)
filters.children[0].onclick()
const tip = elements.topicTip
const readExplanation = node => node.children.map(part=>part.children[1].textContent)
for (const [i,card] of cards.children.entries()) {
  card.getBoundingClientRect=()=>({left:10,top:100,bottom:200})
  card.onmouseenter()
  assert.equal(tip.hidden,false)
  assert.deepEqual(readExplanation(tip.children[0]),i ? ['未生成','未生成'] : ['生成理由','考える目的'])
  card.onmouseleave()
  assert.equal(tip.hidden,true)
}
cards.children[0].children[0].onclick()
assert.equal(elements.reason.children[0].textContent,'引用')
assert.deepEqual(readExplanation(elements.reason.children[1]),['生成理由','考える目的'])
assert.equal(history.children.length,0)
await elements.optionsButton.onclick()
assert.equal(elements.chatOptions.open,true)
assert(elements.compactOptions.hidden)
assert.equal(elements.instructionState.textContent,'未設定')
assert.equal(elements.chatStyle.children.length,6)
elements.chatStyle.value='critique'
elements.chatStyle.onchange()
assert.equal(elements.material.checked,true)
elements.material.onchange({target:{checked:false}})
elements.closeOptions.onclick()
assert.equal(elements.chatOptions.open,false)
elements.material.onchange({target:{checked:true}})
assert.equal(elements.activity.childElementCount,0)
const divider = elements.bar
divider.offsetWidth = 20
divider.hasPointerCapture = () => true
elements.split.getBoundingClientRect = () => ({left:16,width:1020})
divider.onpointermove({clientX:626})
assert.equal(divider['aria-valuenow'],60)
divider.ondblclick()
assert.equal(divider['aria-valuenow'],50)
assert.deepEqual(calls,['status','book','setGeneration','chatInstructions'])
await elements.optionsButton.onclick()
const field=elements.chatInstructions
field.value='反例を挙げる'
field.oninput()
assert.equal(elements.closeOptions.textContent,'保存して閉じる')
fail=true
await elements.closeOptions.onclick()
assert.equal(elements.chatOptions.open,true)
assert.equal(elements.instructionError.textContent,'指示を保存できません')
assert.equal(field.value,'反例を挙げる')
fail=false
await elements.closeOptions.onclick()
assert.equal(elements.chatOptions.open,false)
assert.equal(instructions,'反例を挙げる')
msg.value='下書きA'
msg.oninput({target:msg})
writing.value='共通の考察'
writing.oninput()
writing.setSelectionRange(1,3)
writing.scrollTop=47
notesTab.onclick()
assert.equal(memo.value,'メモ全文')
elements.right.onkeydown({key:'f',ctrlKey:true,preventDefault(){}})
assert.equal(elements.findBar.hidden,false)
elements.findText.value='全文'
elements.findText.oninput()
assert.deepEqual([memo.selectionStart,memo.selectionEnd],[2,4])
await back.onclick()
cards.children[1].children[0].onclick()
await elements.optionsButton.onclick()
assert.equal(elements.instructionState.textContent,'適用中')
assert.equal(field.value,'反例を挙げる')
field.value='変更'
field.oninput()
elements.undoInstructions.onclick()
assert.equal(field.value,'反例を挙げる')
field.value=''
field.oninput()
assert.equal(elements.chatStyle.value,'standard')
await elements.closeOptions.onclick()
assert.equal(instructions,'')
assert.deepEqual(readExplanation(elements.reason.children[1]),['未生成','未生成'])
assert.equal(memo.hidden,false)
assert.equal(msg.value,'')
outputTab.onclick()
assert.deepEqual([writing.value,writing.selectionStart,writing.selectionEnd,writing.scrollTop],['共通の考察',1,3,47])
assert.equal(elements.findBar.hidden,true)
elements.right.onkeydown({key:'f',ctrlKey:true,preventDefault(){}})
elements.findText.value='.'
elements.findText.oninput()
assert.equal(elements.findCount.textContent,'一致なし')
writing.value='共通の考察と考察'
elements.findText.value='考察'
elements.findText.oninput()
elements.findText.onkeydown({key:'Enter',preventDefault(){}})
assert.equal(elements.findCount.textContent,'2 / 2')
assert.equal(writing.selectionStart,6)
elements.findNext.onclick()
assert.equal(writing.selectionStart,3)
elements.findClose.onclick()
writing.value='更新後'
writing.oninput()
listeners.keydown({ctrlKey:true,key:'s',preventDefault(){}})
await tick()
assert.equal(b.output,'更新後')
let cmdSaved = false
listeners.keydown({metaKey:true,key:'s',preventDefault(){cmdSaved=true}})
assert(cmdSaved)
jump.onchange({target:{value:'A'}})
assert.equal(msg.value,'下書きA')
writing.value='未保存'
writing.oninput()
fail=true
await assert.rejects(send.onclick(),/保存不可/)
assert.equal(msg.value,'下書きA')
assert.equal(writing.value,'未保存')
assert(!calls.includes('send'))
fail=false
await send.onclick()
assert(!('compact' in sent.at(-1)))
assert.deepEqual(calls.slice(-3),['save','send','save'])
assert.equal(b.output,'未保存\n\n### Aの問い\n\n')
assert(!elements.findNote && !elements.quotePrompt)
const menu=history.children[1].children.at(-1)
assert.equal(menu.children.length,2)
await menu.children[0].onclick()
assert.equal(copy,'答え $x^2$')
elements.logTab.onclick()
assert.equal(elements.dialogueLog.hidden,false)
assert.match(elements.dialogueLog.value,/### Aの問い[\s\S]*あなた[\s\S]*下書きA[\s\S]*AI[\s\S]*答え/)
elements.right.onkeydown({key:'f',ctrlKey:true,preventDefault(){}})
elements.findText.value='答え'
elements.findText.oninput()
assert.equal(elements.dialogueLog.selectionStart,elements.dialogueLog.value.indexOf('答え'))
outputTab.onclick()
menu.children[1].onclick()
await tick()
actions.children[0].onclick()
assert(!calls.includes('add'))
await restore.onclick()
await actions.children[1].onclick()
assert.equal(writing.value,'復元本文')
writing.value='保存ボタン'
writing.oninput()
await save.onclick()
assert.equal(b.output,'保存ボタン')
msg.value='引用しない'
msg.oninput({target:msg})
const savedFetch = global.fetch, notices = []
elements.toast.showPopover = () => notices.push(elements.toast.textContent)
for (const limit of [undefined,1_000_000]) {
  global.fetch = async (url,init) => url !== '/api/send' ? savedFetch(url,init) : {
    ok:false,json:async()=>({error:'入力上限',failure:{code:'input_too_long',limit}})}
  await assert.rejects(send.onclick(), error => error.message==='入力上限' && !!error.notified === !!limit)
  assert.equal(msg.value,'引用しない')
}
assert.equal(notices.length,1)
assert.match(notices[0],/100万文字.*送信していません/)
global.fetch = async (url,init) => {
  const result = await savedFetch(url,init)
  if (url !== '/api/send') return result
  return {ok:true,json:async()=>({...await result.json(),warning:'100万文字を超えたため、直近のみ送信'})}
}
await send.onclick()
global.fetch = savedFetch
assert.equal(notices.length,2)
assert.match(notices[1],/100万文字.*直近/)
elements.toast.onclick()
assert(elements.toast.hidden)
assert.equal(b.output,'保存ボタン')
assert.equal(history.children.at(-2).children.at(-1).children.length,2)
writing.value='完了前の原稿'
writing.oninput()
fail=true
await assert.rejects(elements.finish.onclick(),/保存不可/)
assert.equal(elements.talk.hidden,false)
fail=false
await elements.finish.onclick()
assert.equal(elements.topics.hidden,false)
assert.equal(topics[0].state,'完了')
await tick()
assert.equal(calls.filter(a=>a==='reviewRelated').length,1)
assert.equal(elements.related.hidden,false)
elements.related.children[0].children.at(-1).children[2].onclick()
assert.equal(elements.related.hidden,true)
assert.equal(topics[1].state,'未着手')
assert.equal(b.output,'完了前の原稿')
assert.deepEqual(cards.children.map(c=>c.className),['card rank4','card rank5'])
elements.reflect.onclick()
elements.workStars.children[1].children[0].checked=true
elements.experienceStars.children[4].children[0].checked=true
elements.impression.value='感想'
elements.reflectionGear.onclick()
elements.cancelReflectionSettings.onclick()
assert.equal(elements.reflection.open,true)
assert.equal(elements.impression.value,'感想')
assert.equal(elements.workStars.children[1].children[0].checked,true)
assert.equal(elements.experienceStars.children[4].children[0].checked,true)
assert(!calls.includes('saveReflection'))
await elements.reflectionForm.onsubmit({preventDefault(){},submitter:elements.saveReflection})
assert.equal(elements.reflection.open,false)
assert.equal(calls.at(-1),'saveReflection')
elements.reflect.onclick()
assert.equal(elements.impression.value,'感想')
assert.equal(elements.checkPapers.checked,false)
elements.checkPapers.checked=true
await elements.reflectionForm.onsubmit({preventDefault(){},submitter:elements.analyzeReflection})
assert.deepEqual(calls.slice(-2),['saveReflection','analyzeReflection'])
assert.match(elements.reflectionStatus.textContent,/保存済み/)
elements.analysisBox.scrollIntoView = () => {}
global.fetch = async (url,init) => url !== '/api/analyzeReflection' ? savedFetch(url,init) : {
  ok:true,json:async()=>({reflection:{...b.reflection,analysis:'新しい発見',analyzedAt:new Date().toISOString(),limited:true}})}
await elements.reflectionForm.onsubmit({preventDefault(){},submitter:elements.analyzeReflection})
global.fetch = savedFetch
assert.match(notices.at(-1),/100万文字.*抜粋/)
assert.equal(elements.reflectionStatus.textContent,'振り返りを保存しました。')
elements.closeReflection.onclick()
let reflectionSaves=0
elements.reflectionGear.onclick()
assert.equal(elements.reflectionSettings.open,true)
assert(!elements.reflectionEffort.disabled)
assert.equal(elements.reflectionEffort.value,'')
assert.equal(elements.reflectionEffort.children.length,3)
elements.reflectionModel.value='test'
elements.reflectionModel.onchange()
assert.equal(elements.reflectionEffort.disabled,false)
assert.equal(elements.reflectionEffort.value,'low')
elements.reflectionEffort.value='high'
await elements.saveReflectionSettings.onclick()
assert.equal(elements.reflectionSettings.open,false)
elements.reflectionGear.onclick()
assert.equal(elements.reflectionEffort.value,'high')
elements.reflectionModel.value=''
elements.reflectionModel.onchange()
assert.equal(elements.reflectionEffort.disabled,false)
elements.cancelReflectionSettings.onclick()
elements.reflectionGear.onclick()
assert.equal(elements.reflectionEffort.value,'high')
elements.reflectionModel.value=''
elements.reflectionModel.onchange()
elements.reflectionEffort.value='high'
await elements.saveReflectionSettings.onclick()
elements.reflectionGear.onclick()
assert.equal(elements.reflectionModel.value,'')
assert.equal(elements.reflectionEffort.value,'high')
assert.equal(elements.reflectionEffort.disabled,false)
elements.reflectionEffort.value=''
await elements.saveReflectionSettings.onclick()
elements.reflectionGear.onclick()
assert.equal(elements.reflectionEffort.value,'')
elements.cancelReflectionSettings.onclick()
global.localStorage=new Map()
localStorage.setItem=localStorage.set
elements.theme.value='paper'
elements.theme.onchange()
assert.equal(document.documentElement.dataset.theme,'paper')
assert.equal(localStorage.get('deepyomi.theme'),'paper')
elements.chatSize.value='18'
elements.chatSize.oninput()
elements.noteSize.value='22'
elements.noteSize.oninput()
assert.equal(elements.split.style['--chat-size'],'18px')
assert.equal(elements.split.style['--note-size'],'22px')
elements.chatReset.onclick()
assert.equal(localStorage.get('deepyomi.chatSize'),'15')
assert.equal(localStorage.get('deepyomi.noteSize'),'22')
const links={}
let text='既存の文章'
for (const i of [0,1,0]) {
  const edit=insertHeading(text,links,topics[i])
  if (edit) text+=edit.block
}
assert.equal(text.match(/###/g).length,2)
assert.equal(locationOf(text,links.B),text.indexOf('### B'))
const log=dialogueLog([...topics,{title:'検証',hidden:true,messages:[{role:'assistant',status:'failed',error:'失敗例'}]}])
assert(log.includes('検証（非表示）') && log.includes('失敗例') && log.includes('下書きA'))
const edited=text.replace('Aの問い','Aの新しい問い')
relocate(links,text,edited)
assert.equal(locationOf(edited,links.B),edited.indexOf('### B'))
assert.equal(locationOf(edited,links.A),edited.indexOf('### A'))
cards.children[0].children[0].onclick()
await elements.status.onchange({target:{value:'議論中'}})
assert(b.output.endsWith('### Bの問い\n\n'))
let downloaded
Element.prototype.click=function(){downloaded=this}
await shelf.children[0].children[1].children.at(-2).onclick()
assert.equal(calls.at(-1),'book')
const {resolveObjectURL}=await import('node:buffer')
assert.equal(await resolveObjectURL(downloaded.href).text(),b.output)
status.supportsNotesDownload=true
await elements.home.onclick()
await shelf.children[0].children[1].children.at(-2).onclick()
assert.equal(calls.at(-1),'downloadNotes')
assert.equal(downloaded.download,'本_その1_ - 考察メモ.md')
assert.equal(await resolveObjectURL(downloaded.href).text(),'考察のみ')
topics[1].hidden=true
topics[1].messages.push({role:'user',text:'別の議題の発言',files:[{name:'資料.pdf'}]})
let clicks=0
Element.prototype.click=function(){clicks++;downloaded=this}
await shelf.children[0].children[1].children.at(-1).onclick()
assert.equal(clicks,1)
assert.equal(downloaded.download,b.title+' - 対話ログ.md')
const exported=await resolveObjectURL(downloaded.href).text()
for (const part of ['## Aの問い','## Bの問い（非表示）','**【あなた】**','**【AI】**','下書きA','別の議題の発言','資料.pdf']) assert(exported.includes(part),part)
b.reflection=null
b.reflectionError='reflection.json 読み込み失敗'
await elements.home.onclick()
await shelf.children[0].children[0].onclick()
assert.equal(elements.reflect.disabled,true)
assert.equal(elements.warnings.children[0].textContent,b.reflectionError)
assert(cards.childElementCount>0)
delete b.reflectionError
await elements.home.onclick()
await shelf.children[0].children[0].onclick()
assert.equal(elements.reflect.disabled,false)
// Intercept only the periodic book fetch. Streaming text should not replace the
// focused card, even when a long explanation is scrolled to the middle.
const realTimer = global.setTimeout
let nextPoll
global.setTimeout = (fn,ms,...args) => ms===650 ? (nextPoll=fn,0) : realTimer(fn,ms,...args)
topics[0].busy=true
topics[0].focus='長い説明'.repeat(500)
await elements.home.onclick()
await shelf.children[0].children[0].onclick()
const focusedCard = cards.children[0]
focusedCard.getBoundingClientRect=()=>({top:40,bottom:220,left:52})
Object.assign(window,{innerWidth:330,innerHeight:240})
Object.assign(tip,{offsetWidth:306,offsetHeight:216,scrollHeight:1200,clientHeight:216})
focusedCard.children[0].onfocus()
assert.equal(tip.style.top,'12px')
focusedCard.children[0].onkeydown({key:'PageDown',preventDefault(){}})
assert(tip.scrollTop>0)
topics[0].messages.at(-1).text+='追加の応答'
await nextPoll()
assert.equal(cards.children[0],focusedCard)
assert(!tip.hidden && tip.scrollTop>0)
focusedCard.children[1].children[0].onclick()
assert(elements.modal.open && tip.hidden)
assert.equal(readExplanation(elements.modalBody.children[1])[1],topics[0].focus)
actions.children[0].onclick()
topics[0].busy=false
await nextPoll()
assert.notEqual(cards.children[0],focusedCard)
global.setTimeout=realTimer
// Verify provider state transitions with dummy credentials and a simulated login.
const originalFetch = global.fetch, changes = []
let pollLogin
global.setTimeout = (fn,ms,...args) => ms===1200 ? (pollLogin=fn,0) : realTimer(fn,ms,...args)
let state = structuredClone(status)
const providerModels = [{...status.models[0],name:'Test Model'}]
global.fetch = async (url,init) => {
  if (url === '/api/status') {
    state.connection = {connected:true,profile:'dummy-profile',account:'Dummy'}
  } else if (url === '/api/provider') {
    const data = JSON.parse(init.body)
    changes.push(data)
    if (data.action==='connect') assert.equal(elements.apiKey.value,'')
    const pending = data.action==='login'
    const ai = data.action==='connect' || data.action==='refresh' || data.provider==='codex'
    const models = data.provider === 'claude' ? [...providerModels,
      {...providerModels[0],id:'offline',name:'No Search',search:false}] : providerModels
    state = {...state,provider:data.provider,ai,models:ai ? models : [],compactionView:'view-'+changes.length,
      connection:{pending,connected:ai,profile:'dummy-profile',profiles:[{id:'dummy-profile',label:'Demo'}]}}
  } else if (url === '/api/setGeneration' && state.provider === 'claude') {
    const data = JSON.parse(init.body)
    assert.equal(data.scope,'reflection')
    assert.equal(data.expectedProvider,'claude')
    state.generation = {reflectionModel:data.model,reflectionEffort:data.effort}
  } else return originalFetch(url,init)
  return {ok:true,json:async()=>structuredClone(state)}
}
const {provider,apiKey,connectApi,disconnect,login,cancelLogin,planUsage,welcomePlan} = elements
await elements.settings.onclick()
provider.value='api'
await provider.onchange()
assert.deepEqual(changes.at(-1),{provider:'api',action:'select',expectedProvider:'codex'})
assert(elements.codexSession.hidden && !elements.apiCredentials.hidden)
apiKey.value='dummy-key'
await connectApi.onclick()
assert.deepEqual(changes.at(-1),{provider:'api',action:'connect',key:'dummy-key',expectedProvider:'api'})
assert.equal(apiKey.value,'')
assert(elements.apiCredentials.hidden && !elements.apiUsage.hidden)
assert.equal(elements.reviewModel.children[0].text,'Test Model')
await elements.home.onclick()
await shelf.children[0].children[0].onclick()
cards.children[0].children[0].onclick()
await elements.optionsButton.onclick()
assert(!elements.compactOptions.hidden && !elements.compactHistory.checked)
elements.compactHistory.onchange({target:{checked:true}})
await elements.closeOptions.onclick()
msg.value='長い議論'
msg.oninput({target:msg})
await send.onclick()
assert.equal(sent.at(-1).compact,true)
assert.equal(sent.at(-1).compactionView,state.compactionView)
await elements.optionsButton.onclick()
assert(elements.compactHistory.checked)
await elements.closeOptions.onclick()
jump.onchange({target:{value:sent.at(-1).topic==='A'?'B':'A'}})
await elements.optionsButton.onclick()
assert(!elements.compactHistory.checked)
await elements.closeOptions.onclick()
await elements.settings.onclick()
await disconnect.onclick()
assert.equal(elements.apiUsage.hidden,true)
assert(!html.includes('value="gemini"'))
{
  const mode='claude', label='Claude API', vendor='Anthropic'
  assert(html.includes('value="'+mode+'">'+label+'</option>'))
  const previous = provider.value
  apiKey.value='unfinished-dummy'
  provider.value=mode
  await provider.onchange()
  assert.equal(apiKey.value,'')
  assert.deepEqual(changes.at(-1),{provider:mode,action:'select',expectedProvider:previous})
  assert.equal(elements.apiKeyLabel.textContent,label+'キー')
  assert(elements.apiBilling.textContent.includes(vendor))
  assert.equal(elements.claudeNote.hidden,false)
  assert(!elements.apiPanel.hidden && !elements.apiCredentials.hidden && elements.chatgptPanel.hidden)
  for (const wrong of ['AIza-dummy','sk-proj-dummy']) {
    apiKey.value=wrong
    await connectApi.onclick()
    assert.equal(apiKey.value,'')
    assert.equal(changes.at(-1).action,'select')
    assert.match(elements.checkStatus.textContent,/送信していません/)
  }
  apiKey.value='dummy-'+mode
  await connectApi.onclick()
  assert.deepEqual(changes.at(-1),{provider:mode,action:'connect',key:'dummy-'+mode,expectedProvider:mode})
  assert.equal(apiKey.value,'')
  assert(elements.apiCredentials.hidden && !elements.apiUsage.hidden)
  assert(elements.apiUsage.textContent.includes(label))
  assert.equal(elements.genModel.children[0].text,label+'の既定値')
  await elements.refreshModels.onclick()
  assert.deepEqual(changes.at(-1),{provider:mode,action:'refresh',expectedProvider:mode})
  elements.reflect.onclick()
  assert.equal(elements.checkPapers.disabled,false)
  elements.checkPapers.checked=true
  elements.reflectionGear.onclick()
  elements.reflectionModel.value='offline'
  elements.reflectionModel.onchange()
  await elements.saveReflectionSettings.onclick()
  assert.equal(elements.checkPapers.disabled,true)
  assert.equal(elements.checkPapers.checked,false)
  assert.match(elements.reflectionHint.textContent,/Web確認は使えません/)
  elements.closeReflection.onclick()
  await disconnect.onclick()
  assert.deepEqual(changes.at(-1),{provider:mode,action:'logout',expectedProvider:mode})
  assert(elements.apiUsage.hidden && !elements.apiCredentials.hidden)
}
provider.value='chatgpt'
await provider.onchange()
await elements.showPrivacy.onclick()
assert.equal(elements.info.hidden,false)
elements.infoBack.onclick()
assert.equal(elements.setup.hidden,false)
await login.onclick()
assert.equal(changes.at(-1).profile,'dummy-profile')
assert(provider.disabled && !cancelLogin.hidden)
await cancelLogin.onclick()
assert.equal(changes.at(-1).action,'cancel')
assert(!provider.disabled && cancelLogin.hidden)
elements.profile.value=''
await login.onclick()
assert.equal(changes.at(-1).profile,'')
await pollLogin()
assert(welcomePlan.open && !planUsage.hidden && !provider.disabled)
assert.equal(elements.reviewEnabled.checked,false)
elements.manual.onclick()
const scoringCheckbox=elements.modalBody.children.at(-1).children[0]
assert.equal(scoringCheckbox.type,'checkbox')
assert(!scoringCheckbox.checked)
actions.children[0].onclick()
assert.equal(changes.at(-1).action,'refresh')
elements.dismissPlan.onclick()
// The saved account may still exist after a 401. Settings must offer login.
await elements.home.onclick()
const ordinaryFetch = global.fetch
global.fetch = async (url,init) => url !== '/api/status' ? ordinaryFetch(url,init) : {
  ok:true,json:async()=>({...state,ai:false,models:[],connection:{
    account:'Dummy',connected:false,error:'再ログインしてください。',failure:{code:'auth_required'}}})
}
await elements.settings.onclick()
assert(!elements.loginActions.hidden && elements.refreshModels.hidden)
assert.equal(elements.checkStatus.textContent,'再ログインしてください。')
// Retry controls belong to the last failed reply, not the next draft.
const failedTurn = async (code,mode='chatgpt') => {
  const t = topics[0]
  t.messages = [
    {id:'q',role:'user',text:'最初の発言',files:[],status:'done'},
    {id:'failed-'+code,role:'assistant',text:code==='interrupted'?'<em>未完了</em>':code==='network'?'途中まで':'',files:[],status:'failed',
      provider:mode,failure:{code,uncertain:['network','interrupted'].includes(code)}}
  ]
  await elements.home.onclick()
  await shelf.children[0].children[0].onclick()
  cards.children[0].children[0].onclick()
  jump.onchange({target:{value:t.id}})
}
const recovery = () => elements.activity.children[0].children
const beforeRetry = sent.length
global.fetch = async (url,init) => url !== '/api/status' ? ordinaryFetch(url,init) : {
  ok:true,json:async()=>({...state,ai:false,models:[],connection:{
    profile:'dummy-profile',connected:false,failure:{code:'auth_required'}}})
}
await failedTurn('auth_required')
assert.equal(recovery()[0].textContent,'再ログイン')
assert(send.disabled)
msg.value='未送信の下書き'
msg.oninput({target:msg})
history.scrollTop=37
writing.scrollTop=45
const savedWriting=writing.value
global.fetch = ordinaryFetch
await recovery()[0].onclick()
assert.equal(changes.at(-1).profile,'dummy-profile')
assert.equal(recovery()[0].textContent,'ログインを中止')
const stalePoll = pollLogin
await recovery()[0].onclick()
await stalePoll()
assert.equal(changes.at(-1).action,'cancel')
assert.equal(recovery()[0].textContent,'再ログイン')
await recovery()[0].onclick()
global.fetch = async () => { throw Error('offline') }
await pollLogin()
assert.equal(recovery()[0].textContent,'接続を再確認')
global.fetch = async (url,init) => url === '/api/status'
  ? {ok:true,json:async()=>structuredClone(state)} : ordinaryFetch(url,init)
await recovery()[0].onclick()
assert.equal(recovery()[0].textContent,'ログインを中止')
global.fetch = ordinaryFetch
await pollLogin()
assert.equal(changes.at(-1).action,'refresh')
assert.equal(recovery()[0].textContent,'再試行')
assert.match(recovery().at(-1).textContent,/再接続/)
assert(!recovery()[0].disabled)
assert.deepEqual([msg.value,writing.value,history.scrollTop,writing.scrollTop],
  ['未送信の下書き',savedWriting,37,45])
assert.equal(sent.length,beforeRetry)
const manualRetry=recovery()[0]
await Promise.all([manualRetry.onclick(),manualRetry.onclick()])
assert.equal(sent.length,beforeRetry+1)
assert.equal(sent.at(-1).retryMessage,'failed-auth_required')
assert.equal(sent.at(-1).text,'')
assert.equal(msg.value,'未送信の下書き')
assert.equal(elements.activity.childElementCount,0)
await failedTurn('network')
assert.match(recovery().at(-1).textContent,/途中.*重複/)
await failedTurn('interrupted')
assert.equal(recovery()[0].textContent,'再試行')
assert.match(recovery().at(-1).textContent,/途中.*再送.*重複/)
await failedTurn('rate_limit')
assert.equal(recovery()[1].href,'https://chatgpt.com/settings/usage')
assert.equal(sent.length,beforeRetry+1)
await failedTurn('session_missing','codex')
assert.equal(recovery()[0].textContent,'保存先・AI設定')
await elements.settings.onclick()
await disconnect.onclick()
assert(planUsage.hidden)
provider.value='codex'
await provider.onchange()
assert.equal(elements.codexSession.hidden,false)
await failedTurn('invalid_prompt','codex')
assert.match(recovery().at(-1).textContent,/読書メモ.*対話履歴.*参照資料.*元の添付と参照設定/)
await failedTurn('policy_blocked','codex')
assert(!recovery().some(node=>node.tag==='button'))
assert.match(recovery()[0].textContent,/再送を停止/)
assert.equal(recovery()[1].href,'https://openai.com/policies/usage-policies/')
const beforeCheck=global.fetch
const checkReview={provider:'codex',token:'local',total:90,images:[],counts:{発言:6},
  documents:[{name:'dummy',size:12}],prompt:'送信文プレビュー'}
global.fetch=async (url,init)=>url==='/api/previewSend' ? {ok:true,json:async()=>checkReview} :
  url==='/api/send' ? {ok:true,json:async()=>({reviewRequired:checkReview})} : beforeCheck(url,init)
const checkPending=elements.previewSend.onclick()
await tick()
assert(elements.sendReview.open && elements.confirmReview.hidden)
assert.equal(elements.reviewPrompt.value,checkReview.prompt)
elements.cancelReview.onclick()
await checkPending
assert.equal(elements.reviewPrompt.value,'')
const cancelPending=send.onclick()
await tick()
assert(elements.sendReview.open && !elements.confirmReview.hidden)
elements.cancelReview.onclick()
await assert.rejects(cancelPending,/取りやめ/)
assert.equal(msg.value,'未送信の下書き')
global.fetch=beforeCheck
assert.equal(sent.length,beforeRetry+1)
assert(!send.disabled)
await failedTurn('session_missing','codex')
assert.equal(recovery()[0].textContent,'新規セッションで再試行')
await recovery()[0].onclick()
assert.equal(sent.at(-1).retry,true)
assert.equal(sent.at(-1).fresh,true)
assert.equal(sent.at(-1).expectedProvider,'codex')
await failedTurn('interrupted','codex')
const interruptedRetry=recovery()[0]
assert.equal(interruptedRetry.textContent,'新規セッションで再試行')
assert.match(recovery().at(-1).textContent,/途中.*確定発言.*新規セッション.*重複/)
msg.value='次の発言'
msg.oninput({target:msg})
elements.attach.onchange({target:{files:[{name:'下書き専用.txt'}]}})
elements.material.onchange({target:{checked:false}})
elements.fresh.onchange({target:{checked:true}})
elements.skill.onchange({target:{value:'次のSkill'}})
elements.ref.onchange({target:{value:'B'}})
const beforeInterrupted=sent.length
await Promise.all([interruptedRetry.onclick(),interruptedRetry.onclick()])
assert.equal(sent.length,beforeInterrupted+1)
const retried=sent.at(-1)
assert.equal(retried.retryMessage,'failed-interrupted')
assert.equal(retried.fresh,true)
assert.equal(retried.text,'')
assert.deepEqual(retried.files,[])
for(const option of ['skill','ref','material','style']) assert(!Object.hasOwn(retried,option))
assert.equal(history.children.length,2)
const partial = () => history.children[0].children.find(c=>c.tag==='details')
assert.equal(partial().open,false)
assert.match(partial().children[0].textContent,/再試行前.*未完了/)
assert.equal(partial().children[1].textContent,'<em>未完了</em>')
assert.equal(partial().children[1].childElementCount,0)
partial().open=true
jump.onchange({target:{value:topics[0].id}})
assert(partial().open)
assert.equal(msg.value,'次の発言')
assert.equal(elements.chatFiles.children[0].children[0].textContent,'下書き専用.txt')
assert.equal(elements.material.checked,false)
assert.equal(elements.fresh.checked,true)
assert.equal(elements.skill.value,'次のSkill')
assert.equal(elements.ref.value,'B')
// A local destination check has to finish before the retry can leave the app.
await failedTurn('interrupted','codex')
const guardedFetch=global.fetch
let agreed=false, checks=0
global.confirm = text => {
  assert.match(text,/再送しますか/)
  checks++
  return agreed
}
global.fetch = async (url,init) => {
  const p=JSON.parse(init.body)
  if (url==='/api/send' && p.retry && !p.confirmRetry) {
    return {ok:false,json:async()=>({error:'再送しますか？',failure:{code:'verify_retry'}})}
  }
  return guardedFetch(url,init)
}
const countBefore=sent.length
await recovery()[0].onclick()
assert.equal(checks,1)
assert.equal(sent.length,countBefore)
assert.equal(msg.value,'次の発言')
agreed=true
await recovery()[0].onclick()
assert.equal(checks,2)
assert.equal(sent.length,countBefore+1)
assert.equal(sent.at(-1).confirmRetry,true)
assert.equal(sent.at(-1).retryView,state.compactionView)
assert.equal(sent.at(-1).retryMessage,'failed-interrupted')
delete global.confirm
global.fetch = originalFetch
global.setTimeout = realTimer
status.books.push({title:'破損資料',folderName:'dummy',loadError:'topics.json エラー'})
await elements.home.onclick()
assert.equal(shelf.children.at(-1).children[2].textContent,'topics.json エラー')
console.log('UI and dialogue log tests OK (simulated DOM, API and clipboard)')
process.exit(0)
