--[[ drop-review.lua --- take the REVIEW comments (<!-- REVIEW ... -->) and other HTML comments out of the text.

The PDF and Word builds turn REVIEW comments into Word comments or leave them out in their own filters; the other
export formats (.odt, EPUB, web page, LaTeX, JATS, Markdown) would otherwise carry them through as raw HTML, where
they sit in the file for anyone to read. The app adds this filter to those exports unless comments are kept.
]]
local function is_comment(el)
  return (el.format == "html" or el.format == "markdown") and el.text:match("^%s*<!%-%-") and el.text:match("%-%->%s*$")
end

function RawBlock(el)
  if is_comment(el) then return {} end
end

function RawInline(el)
  if is_comment(el) then return {} end
end
