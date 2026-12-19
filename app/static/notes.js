// Offsets use textarea (UTF-16) coordinates. Never infer a link from a title alone.
export function relocate(links, before, after) {
  let start = 0, end = before.length, tail = after.length
  while (start < Math.min(end,tail) && before[start] === after[start]) start++
  while (end > start && tail > start && before[end-1] === after[tail-1]) { end--; tail-- }
  for (const link of Object.values(links)) {
    if (link.at < 0) continue
    const old = link.at
    if (old >= end) link.at += tail-end
    else if (old >= start && end > old) link.at = -1
    if (link.at < 0) continue
    const line = after.slice(link.at).split('\n',1)[0]
    if ((link.at && after[link.at-1] !== '\n') || !/^###\s+\S/.test(line)) link.at = -1
    else link.line = line
  }
}

export function locationOf(text, link) {
  if (!link || link.at < 0 || (link.at && text[link.at-1] !== '\n')) return -1
  return text.slice(link.at).split('\n',1)[0] === link.line ? link.at : -1
}

export function insertHeading(text,links,topic) {
  if (links[topic.id]) return null
  const gap = !text || text.endsWith('\n\n') ? '' : text.endsWith('\n') ? '\n' : '\n\n'
  const line = '### ' + topic.title.replace(/[\r\n]+/g,' ')
  links[topic.id] = {at:text.length+gap.length,line,ids:[]}
  return {at:text.length,block:gap+line+'\n\n'}
}

export function dialogueLog(topics,markdown=false) {
  const sections = topics.filter(t=>t.messages.length)
    .sort((a,b)=>Date.parse(a.messages[0].time) - Date.parse(b.messages[0].time))
  return sections.map(t=>{
    const lines = t.messages.flatMap(m=>[m,...(m.failedAttempts || [])]).map(m=>{
      const state = {running:'応答中',failed:'失敗',stopped:'中断'}[m.status]
      const author = m.role === 'user' ? 'あなた' : 'AI'
      const files = (m.files || []).map(f=>f.name).filter(Boolean)
      const label = '【'+author+'】'+(state ? '（'+state+'）' : '')
      return [markdown ? '**'+label+'**' : label,m.text,
        files.length ? '添付：'+files.join('、') : '',m.error].filter(Boolean).join(markdown ? '\n\n' : '\n')
    })
    return [(markdown ? '## ' : '### ')+t.title+(t.hidden ? '（非表示）' : ''),...lines].join('\n\n')
  }).join('\n\n')
}
