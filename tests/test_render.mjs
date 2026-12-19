// Run with Node 22+. Verify the generated elements without a browser or network.
import assert from 'node:assert/strict'
import { renderAnswer } from '../app/static/render.js'

class TestNode {
  constructor(tag) {
    this.tag = tag
    this.children = []
    this.style = {}
    this.attributes = {}
  }
  setAttribute(key, value) { this.attributes[key] = value }
  setAttributeNS(_, key, value) { this.setAttribute(key, value) }
  append(...args) { this.children.push(...args) }
  appendChild(...args) { this.append(...args) }
  tags() {
    return [this.tag, ...this.children.flatMap(x => x instanceof TestNode ? x.tags() : [])]
  }
}

global.document = {
  createElement: t => new TestNode(t),
  createElementNS: (_, t) => new TestNode(t),
  createDocumentFragment: () => new TestNode('fragment'),
  createTextNode: s => s
}

const answer = String.raw`## 数式
これは**太字**。 $E=mc^2$ と \(x_1\)
$$\frac{1}{2}$$

\[
 \sqrt{x}
\]

- 一
- 二
[出典](https://example.org/)

|a|b|
|-|-|
|c|d|

` + '```js\nconsole.log("a")\n```'

const tags = renderAnswer(answer).tags()
assert.equal(tags.filter(x => x === 'math').length, 4)
for (const tag of ['pre', 'code', 'strong', 'h2', 'a', 'mfrac', 'msup', 'msub', 'msqrt', 'ul', 'table']) {
  assert(tags.includes(tag), tag)
}

for (const source of [
  '<script>alert(document.cookie)</script>',
  '<img src=x onerror=alert(1)>',
  '[x](javascript:alert(3))',
  '![x](https://example.org/x)',
  '$\\href{javascript:alert(0)}{x}$',
  '$\\includegraphics{https://example.org/x}$',
  '[x](file:///foo)',
  '[x](data:text/html,bad)',
  '[x](https://name:pass@example.org/)'
]) {
  const actual = renderAnswer(source).tags()
  assert(!actual.some(tag => ['script', 'iframe', 'a', 'img', 'image', 'mglyph'].includes(tag)), source)
}
console.log('Markdown, code, MathML and unsafe URL checks passed.')
