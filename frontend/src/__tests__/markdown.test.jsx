import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it } from "vitest"
import Markdown from "../Markdown"

const html = text => renderToStaticMarkup(<Markdown text={text} />)

describe("Markdown", () => {
  it("renders bold, lists and headings", () => {
    const out = html("OVERVIEW:\n**Key** point\n\n- one\n- two\n\n1. first\n2. second")
    expect(out).toContain("<h4>OVERVIEW</h4>")
    expect(out).toContain("<strong>Key</strong>")
    expect(out).toContain("<ul><li>one</li><li>two</li></ul>")
    expect(out).toContain("<ol><li>first</li><li>second</li></ol>")
  })

  it("never injects raw HTML from model output", () => {
    const out = html('<img src=x onerror="alert(1)"> <script>alert(2)</script>')
    expect(out).not.toContain("<img")
    expect(out).not.toContain("<script")
    expect(out).toContain("&lt;img")
  })

  it("styles inline citations and renders tables", () => {
    expect(html("Notice is 30 days [handbook.txt, Page 1].")).toContain('class="ka-cite">handbook.txt, Page 1</span>')
    const table = html("| A | B |\n|---|---|\n| 1 | 2 |")
    expect(table).toContain("<th>A</th>")
    expect(table).toContain("<td>2</td>")
    expect(table).not.toContain("---")
  })
})
