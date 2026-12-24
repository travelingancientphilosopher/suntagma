--[[ drop-raw-tex.lua --- take raw LaTeX out of a Markdown export.

The house style's filters add small raw LaTeX pieces for the PDF (the abstract label, spacing). Word, the web page,
EPUB and JATS drop raw LaTeX by themselves; Markdown would keep it as ```{=latex} blocks, so the app adds this filter
to the Markdown export.
]]
local function tex(el) return el.format == "latex" or el.format == "tex" end

function RawBlock(el)
  if tex(el) then return {} end
end

function RawInline(el)
  if tex(el) then return {} end
end
