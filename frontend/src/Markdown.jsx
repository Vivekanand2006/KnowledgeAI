// A tiny, dependency-free Markdown renderer. It builds React elements (never raw HTML),
// so model output can never inject markup or scripts into the page.

const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\[\]]+?,\s*Page\s*\d+\])/g

function inline(text, keyBase) {
  return text.split(INLINE).filter(part => part !== "").map((part, index) => {
    const key = `${keyBase}-${index}`
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) return <strong key={key}>{part.slice(2, -2)}</strong>
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) return <code key={key}>{part.slice(1, -1)}</code>
    if (/^\[.+,\s*Page\s*\d+\]$/i.test(part)) return <span className="ka-cite" key={key}>{part.slice(1, -1)}</span>
    return part
  })
}

const isBullet = line => /^\s*[-*•]\s+/.test(line)
const isNumbered = line => /^\s*\d+[.)]\s+/.test(line)
const isHeading = line => /^#{1,6}\s+/.test(line) || /^\*\*[^*]+\*\*:?$/.test(line.trim()) || /^[A-Z][A-Z0-9 &/,'-]{2,}:$/.test(line.trim())
const isTableRow = line => /^\s*\|.*\|\s*$/.test(line)

export default function Markdown({ text }) {
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n")
  const blocks = []
  let index = 0

  while (index < lines.length) {
    const line = lines[index]
    const key = `b${index}`

    if (!line.trim()) { index += 1; continue }

    if (line.trim().startsWith("```")) {
      const code = []
      index += 1
      while (index < lines.length && !lines[index].trim().startsWith("```")) code.push(lines[index++])
      index += 1
      blocks.push(<pre key={key}><code>{code.join("\n")}</code></pre>)
    } else if (isHeading(line)) {
      const label = line.trim().replace(/^#{1,6}\s+/, "").replace(/^\*\*|\*\*:?$/g, "").replace(/:$/, "")
      blocks.push(<h4 key={key}>{inline(label, key)}</h4>)
      index += 1
    } else if (isBullet(line) || isNumbered(line)) {
      const ordered = isNumbered(line)
      const test = ordered ? isNumbered : isBullet
      const strip = ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*•]\s+/
      const items = []
      while (index < lines.length && test(lines[index])) items.push(lines[index++].replace(strip, ""))
      const children = items.map((item, i) => <li key={`${key}-${i}`}>{inline(item, `${key}-${i}`)}</li>)
      blocks.push(ordered ? <ol key={key}>{children}</ol> : <ul key={key}>{children}</ul>)
    } else if (isTableRow(line)) {
      const rows = []
      while (index < lines.length && isTableRow(lines[index])) {
        const cells = lines[index++].trim().replace(/^\||\|$/g, "").split("|").map(cell => cell.trim())
        if (!cells.every(cell => /^:?-{2,}:?$/.test(cell))) rows.push(cells)   // skip the |---|---| row
      }
      const [head, ...body] = rows
      blocks.push(
        <div className="ka-table-wrap" key={key}><table>
          <thead><tr>{head.map((cell, i) => <th key={i}>{inline(cell, `${key}h${i}`)}</th>)}</tr></thead>
          <tbody>{body.map((row, r) => <tr key={r}>{row.map((cell, i) => <td key={i}>{inline(cell, `${key}r${r}c${i}`)}</td>)}</tr>)}</tbody>
        </table></div>
      )
    } else {
      const paragraph = []
      while (index < lines.length && lines[index].trim() && !isHeading(lines[index]) && !isBullet(lines[index])
        && !isNumbered(lines[index]) && !isTableRow(lines[index]) && !lines[index].trim().startsWith("```")) {
        paragraph.push(lines[index++])
      }
      blocks.push(<p key={key}>{paragraph.map((l, i) => <span key={i}>{i > 0 && <br />}{inline(l, `${key}-${i}`)}</span>)}</p>)
    }
  }
  return <div className="ka-md">{blocks}</div>
}
