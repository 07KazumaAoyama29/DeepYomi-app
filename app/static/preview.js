import { Marked } from './marked.js'
import { renderAnswer } from './render.js'

const lexer = new Marked()
const clean = text => text.replace(/\r\n?/g,'\n').trim()

// Interpret only top-level quotes, not examples inside code or inside an answer.
export function noteBlocks(text, topics) {
  const prompts = new Set()
  for (const t of topics) {
    for (const m of t.messages) if (m.role === 'user') prompts.add(clean(m.text))
  }
  const blocks = []
  let start = 0, cursor = 0
  function prose(end) {
    const body = text.slice(start,end)
    if (body.trim()) blocks.push({type:'note',at:start,body})
    start = end
  }
  try {
    for (const token of lexer.lexer(text)) {
      const at = text.indexOf(token.raw,cursor)
      if (at < 0) break
      cursor = at + token.raw.length
      if (token.type === 'heading' && token.depth <= 3) prose(at)
      if (token.type !== 'blockquote') continue
      // Markdown permits unprefixed continuation lines. Never fold the author's
      // own unprefixed follow-up into an AI disclosure.
      const quote = token.raw.split(/\n(?!>)/,1)[0]
      const body = quote.replace(/^> ?/gm,'')
      const prompt = prompts.has(clean(body))
      const ai = !prompt && /^> \*\*AI\*\*\n> *\n/.test(quote)
      if (!ai && !prompt) continue
      prose(at)
      blocks.push({type:ai ? 'ai' : 'prompt',at,body:ai ? body.replace(/^\*\*AI\*\*\n *\n/,'') : body})
      start = at + quote.length
    }
  } catch {
    return [{type:'note',at:0,body:text}]
  }
  prose(text.length)
  return blocks
}

export function setupPreview(editor,closeFind,getTopics) {
  const button = document.getElementById('togglePreview')
  const preview = document.getElementById('notePreview')
  let active = false, headings = new Map(), answers = []
  let filter = 'all'
  const label = (tag,text) => {
    const node = document.createElement(tag)
    node.textContent = text
    return node
  }
  function refresh() {
    if (!active) return
    const top = preview.scrollTop
    const opened = new Set(answers.filter(item=>item.open).map(item=>item.textContent))
    headings.clear()
    answers = []
    const blocks = noteBlocks(editor.value,getTopics())
    const nodes = []
    for (const block of blocks) {
      const content = renderAnswer(block.body)
      if (block.type === 'note') {
        headings.set(block.at,content)
        nodes.push(content)
      } else if (block.type === 'prompt') {
        const prompt = document.createElement('div')
        prompt.className = 'previewPrompt'
        prompt.append(label('strong','自分の発言'),content)
        nodes.push(prompt)
      } else {
        const answer = document.createElement('details')
        answer.append(label('summary','AIの回答（'+block.body.length+'字）'),content)
        answer.open = opened.has(answer.textContent)
        answers.push(answer)
        nodes.push(answer)
      }
    }
    if (blocks.some(b=>b.type !== 'note')) {
      const controls = document.createElement('div')
      controls.className = 'previewControls'
      const select = document.createElement('select')
      select.setAttribute('aria-label','考察の表示範囲')
      for (const [value,title] of [['all','すべて'],['mine','AIの引用を除く'],['notes','考察本文のみ']]) {
        const option = label('option',title)
        option.value = value
        select.append(option)
      }
      select.value = filter
      const toggle = label('button','')
      const sync = () => {
        toggle.textContent = answers.some(a=>a.open) ? 'AIの回答をすべて閉じる' : 'AIの回答をすべて開く'
      }
      toggle.onclick = () => {
        const open = !answers.some(a=>a.open)
        for (const a of answers) a.open = open
        sync()
      }
      for (const a of answers) a.ontoggle = sync
      sync()
      select.onchange = () => {
        filter = select.value
        toggle.hidden = !answers.length || filter !== 'all'
        blocks.forEach((block,i) => {
          nodes[i+1].hidden = block.type === 'ai' ? filter !== 'all' : block.type === 'prompt' && filter === 'notes'
        })
      }
      controls.append(select,toggle)
      nodes.unshift(controls)
      select.onchange()
    }
    preview.replaceChildren(...(nodes.length ? nodes : [label('p','まだ考察がありません。')]))
    preview.scrollTop = top
  }
  function reset(memo) {
    active = false
    filter = 'all'
    preview.hidden = true
    editor.style.display = ''
    button.hidden = memo
    button.textContent = 'プレビュー'
    button.setAttribute('aria-pressed','false')
    headings.clear()
    answers = []
    preview.replaceChildren()
  }
  function follow(at) {
    if (!active) return false
    const node = headings.get(at)
    if (node) preview.scrollTop += node.getBoundingClientRect().top-preview.getBoundingClientRect().top-48
    return true
  }
  button.onclick = () => {
    if (active) {
      reset(false)
      editor.focus()
      return
    }
    closeFind()
    active = true
    button.textContent = '編集に戻る'
    button.setAttribute('aria-pressed','true')
    // Keep editor.hidden reserved for the existing reading-memo tab.
    editor.style.display = 'none'
    preview.hidden = false
    refresh()
    preview.scrollTop = 0
  }
  return {reset,refresh,follow}
}
