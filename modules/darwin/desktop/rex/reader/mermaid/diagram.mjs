import { readFileSync } from 'node:fs'
import { renderMermaidASCII } from 'beautiful-mermaid'

// Render in memory. Never open a browser, evaluate actions or resolve URLs.
const input = readFileSync(0, 'utf8').trim()
const body = input.replace(/^\s*%%[^\n]*\n/gm, '').trim()
if (!/^(?:graph|flowchart|stateDiagram(?:-v2)?|sequenceDiagram|classDiagram|erDiagram|xychart(?:-beta)?)\b/i.test(body)) {
  process.exit(1)
}
// The flowchart parser can consume trailing hyphens as part of a bare node ID.
const normalized = /^(graph|flowchart)\b/i.test(body)
  ? body.replace(/(\w)(-->|-\.->|---|==>)/g, '$1 $2')
  : body
const output = renderMermaidASCII(normalized, { colorMode: 'none', paddingX: 3, paddingY: 2, boxBorderPadding: 1 })
if (!output.trim() || output.length > 120000) process.exit(1)
process.stdout.write(output)
