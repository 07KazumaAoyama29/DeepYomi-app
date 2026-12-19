import { Marked } from './marked.js'
import { render as renderMath } from './katex.js'

// Tokenize before emphasis and backslash escapes can consume TeX delimiters.
const markdown = new Marked({
  gfm: true,
  breaks: true,
  extensions: [{
    name: 'formula',
    level: 'inline',
    start(source) { return source.search(/\$|\\[([]/) },
    tokenizer(source) {
      const display = source.match(/^\$\$([\s\S]+?)\$\$/) || source.match(/^\\\[([\s\S]+?)\\\]/)
      const match = display || source.match(/^\\\(([\s\S]+?)\\\)/) ||
        source.match(/^\$(?![\s$])((?:\\[^\n]|[^$\\\n])+?)(?<!\s)\$(?!\d)/)
      if (match) return { type: 'formula', raw: match[0], text: match[1], display: !!display }
    }
  }]
})

function el(name, ...children) {
  const node = document.createElement(name)
  node.append(...children)
  return node
}

function formula(token) {
  const box = el('span')
  box.className = token.display ? 'rl-equation' : 'rl-inline'
  try {
    renderMath(token.text.trim(), box, {
      output: 'mathml', displayMode: token.display, trust: false,
      strict: 'ignore', throwOnError: true, maxExpand: 500, maxSize: 12
    })
    return box
  } catch {
    return el('code', token.raw)
  }
}

function link(token) {
  let url
  try { url = new URL(token.href) } catch { return token.raw }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return token.raw
  const a = el('a', ...token.tokens.map(renderToken))
  a.href = url.href
  a.title = url.href
  a.target = '_blank'
  a.rel = 'noopener noreferrer'
  return a
}

function table(token) {
  const row = (cells, tag) => el('tr', ...cells.map(cell => el(tag, ...cell.tokens.map(renderToken))))
  const wrapper = el('div', el('table',
    el('thead', row(token.header, 'th')),
    el('tbody', ...token.rows.map(cells => row(cells, 'td')))))
  wrapper.className = 'rl-table'
  return wrapper
}

// AI text never goes through innerHTML. Unknown syntax, HTML and image tags
// stay literal. Even a Markdown image must never trigger a network request.
function renderToken(token) {
  const nested = (tag) => el(tag, ...token.tokens.map(renderToken))
  switch (token.type) {
    case 'space': return ''
    case 'heading': return nested('h' + token.depth)
    case 'paragraph': return nested('p')
    case 'blockquote': case 'strong': case 'em': case 'del': return nested(token.type)
    case 'br': case 'hr': return el(token.type)
    case 'list': {
      const list = el(token.ordered ? 'ol' : 'ul', ...token.items.map(item => el('li', ...item.tokens.map(renderToken))))
      if (token.ordered) list.start = token.start
      return list
    }
    case 'checkbox': return token.checked ? '☑ ' : '☐ '
    case 'text': {
      if (!token.tokens) return token.text
      const fragment = document.createDocumentFragment()
      fragment.append(...token.tokens.map(renderToken))
      return fragment
    }
    case 'escape': return token.text
    case 'codespan': return el('code', token.text)
    case 'code': {
      if (/^(math|latex|tex)$/i.test(token.lang)) return formula({ ...token, display: true })
      return el('pre', el('code', token.text))
    }
    case 'table': return table(token)
    case 'formula': return formula(token)
    case 'link': return link(token)
    default: return token.raw
  }
}

export function renderAnswer(text) {
  const answer = el('div')
  answer.className = 'rl-answer'
  try {
    for (const token of markdown.lexer(text)) answer.append(renderToken(token))
  } catch {
    answer.textContent = text
    answer.style.whiteSpace = 'pre-wrap'
  }
  return answer
}
