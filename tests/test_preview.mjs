import assert from 'node:assert/strict'
import {noteBlocks,setupPreview} from '../app/static/preview.js'

const topic = {id:'a',title:'疑問',messages:[
  {id:'1',role:'user',text:'質問\nの続き'},
  {id:'2',role:'assistant',text:'回答\n\n> 引用'},
  {id:'3',role:'assistant',text:'次の回答'}
]}
let text='自分の考察\n\n> 引用\n\n~~~\n> **AI**\n>\n> 例\n~~~'
text+='\n\n### 疑問\n\n> 質問\n> の続き\n\n> **AI**\n>\n> 回答\n> \n> > 引用\n\n> **AI**\n>\n> 次の回答\n\n'
const blocks=noteBlocks(text,[topic])
assert.deepEqual(blocks.map(b=>b.type),['note','note','prompt','ai','ai'])
assert.equal(blocks[1].at,text.indexOf('### 疑問'))
assert.equal(blocks[3].body,topic.messages[1].text)
const lazy=noteBlocks('> **AI**\n>\n> 答え\n自分の考察',[])
assert.deepEqual(lazy.map(b=>b.body.trim()),['答え','自分の考察'])
class Node {
  constructor(tag) {this.tag=tag; this.style={}; this.children=[]}
  append(...nodes) {this.children.push(...nodes)}
  replaceChildren(...nodes) {this.children=nodes}
  setAttribute(){}
  focus(){}
}
const togglePreview=new Node('button'), notePreview=new Node('div')
global.document={createElement:tag=>new Node(tag),getElementById:id=>({togglePreview,notePreview})[id]}
const editor=new Node('textarea')
editor.value=text
const api=setupPreview(editor,()=>{},()=>[topic])
togglePreview.onclick()
const answers=notePreview.children.filter(n=>n.tag==='details')
assert.equal(answers.length,2)
assert(answers.every(a=>!a.open))
const [filter,all] = notePreview.children[0].children
all.onclick()
assert(answers.every(a=>a.open))
all.onclick()
assert(answers.every(a=>!a.open))
const prompt=notePreview.children.find(n=>n.className==='previewPrompt')
filter.value='mine'
filter.onchange()
assert(answers.every(a=>a.hidden) && !prompt.hidden)
filter.value='notes'
filter.onchange()
assert(prompt.hidden)
togglePreview.onclick()
assert.equal(editor.value,text)
assert.equal(editor.style.display,'')
api.reset(true)
assert.equal(togglePreview.hidden,true)
console.log('Note preview tests OK')
