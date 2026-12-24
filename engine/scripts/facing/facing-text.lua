--[[
facing-text.lua --- for facing_text.py: a facing translation as running text (a Word manuscript, .odt, EPUB, web page, Markdown).

An apparatus entry, [word]{.lem}[^1], is an ordinary footnote here, so the note opens with its lemma: "word] ...".
]]
function Inlines(inls)
  for i = 1, #inls - 1 do
    local el, nxt = inls[i], inls[i + 1]
    if el.t == "Span" and el.classes:includes("lem") and nxt.t == "Note" then
      local first = nxt.content[1]
      if first and (first.t == "Para" or first.t == "Plain") then
        local c = pandoc.Inlines({})
        c:extend(el.content)
        c:insert(pandoc.Str("]"))
        c:insert(pandoc.Space())
        c:extend(first.content)
        first.content = c
        nxt.content[1] = first
        inls[i + 1] = nxt
      end
    end
  end
  return inls
end
