--[[
footnote-citation-brackets.lua

The volume's citation style is Harvard/author-date (style/harvard-cite-
them-right.csl), an "in-text" class CSL style -- it has no separate
rendering for a citation that happens to sit inside a footnote, so
citeproc wraps EVERY citation in parentheses the same way it would in
running prose: "(Diels 1879, 61)". CUP's own house convention (like
Chicago's notes-bibliography style) instead shows a BARE citation inside
a footnote -- "Diels 1879, 61." -- since the footnote itself already
does the work a parenthetical would do in running text; only citations
in the main running body should keep the wrapping parens.

Rather than replacing the whole citation style (which would mean
restructuring how footnotes are authored throughout the volume, since a
genuine note-class CSL expects citeproc itself to generate the footnote
from a bare in-text `[@key]`, not to receive a citation someone already
placed inside a manually-authored footnote), this filter takes the
narrower, low-risk approach: leave the Harvard CSL and the existing
manually-authored-footnote structure exactly as they are, and simply
strip the leading "(" and trailing ")" citeproc adds, but ONLY for a
citation that lands inside footnote content. A citation in the main
body is untouched.

IMPORTANT: this only works if citeproc has already run by the time this
filter sees the document -- a Cite element's .content only holds the
rendered "(Author Year, page)" text after citeproc processes it, while
citeproc itself is the one that runs the citation lookup. So "citeproc"
must appear explicitly in the `filters:` list BEFORE this file's path
(see style/defaults/*.yaml) rather than relying on the implicit
`citeproc: true` placement, which runs after every listed filter -- with
citeproc: true instead, this filter would run first and see nothing to
strip yet, silently doing nothing. citeproc keeps the Cite wrapper
around its own rendered output (it doesn't collapse it away), so a
Cite-typed handler here can still find it.
]]

local function strip_wrapping_parens(inlines)
  if #inlines == 0 then
    return inlines
  end
  local first, last = inlines[1], inlines[#inlines]
  if not (first.t == "Str" and last.t == "Str") then
    return inlines
  end
  if not (first.text:sub(1, 1) == "(" and last.text:sub(-1) == ")") then
    return inlines
  end

  local new = {}
  local first_rest = first.text:sub(2)
  if #inlines == 1 then
    -- A single Str held the whole "(...)" -- strip both ends of the same token.
    local whole = first.text:sub(2, -2)
    if whole ~= "" then
      table.insert(new, pandoc.Str(whole))
    end
    return new
  end
  if first_rest ~= "" then
    table.insert(new, pandoc.Str(first_rest))
  end
  for i = 2, #inlines - 1 do
    table.insert(new, inlines[i])
  end
  local last_rest = last.text:sub(1, -2)
  if last_rest ~= "" then
    table.insert(new, pandoc.Str(last_rest))
  end
  return new
end

local function note_filter(note)
  note.content = pandoc.walk_block(pandoc.Div(note.content), {
    Cite = function(cite)
      cite.content = strip_wrapping_parens(cite.content)
      return cite
    end,
  }).content
  return note
end

function Pandoc(doc)
  doc.blocks = pandoc.walk_block(pandoc.Div(doc.blocks), { Note = note_filter }).content
  return doc
end
