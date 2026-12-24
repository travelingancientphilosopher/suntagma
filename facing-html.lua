--[[
facing-html.lua --- one side of a facing part as HTML for the app's Text view (facing.py).

Each div or heading with an id comes out as  <section data-fid="ID" data-kind="p|h"> ... </section>, with its
footnotes numbered inside it (a superscript in the text and a short list at the end of the section), so the
page can show both sides row by row. `[x]{.lem}` (an apparatus lemma) keeps its class. `[W 24]{.ed}` (another edition's
page or line) is drawn by the page's CSS from data-m, so it is not among the words that comments and lemmata look for. Comments are left out here:
the app shows them from the Markdown.
]]

local n = 0

local function html(blocks)
  return pandoc.write(pandoc.Pandoc(blocks), "html")
end

local function section(id, kind, blocks)
  local notes = {}
  local body = pandoc.walk_block(pandoc.Div(blocks), {
    Note = function(el)
      n = n + 1
      table.insert(notes, { n, html(el.content) })
      return pandoc.RawInline("html", "<sup class=fn data-n='" .. n .. "'>" .. n .. "</sup>")
    end
  })
  local out = "<section data-fid=\"" .. id .. "\" data-kind=\"" .. kind .. "\">" .. html(body.content)
  if #notes > 0 then
    out = out .. "<ol class=fnl>"
    for _, x in ipairs(notes) do out = out .. "<li value='" .. x[1] .. "'>" .. x[2] .. "</li>" end
    out = out .. "</ol>"
  end
  return pandoc.RawBlock("html", out .. "</section>")
end

function Pandoc(doc)
  doc = doc:walk({
    Span = function(el)
      if el.classes:includes("ed") then
        local m = pandoc.utils.stringify(el):gsub("&", "&amp;"):gsub('"', "&quot;"):gsub("<", "&lt;")
        return pandoc.RawInline("html", '<span class="ed" data-m="' .. m .. '" title="Page or line of another edition"></span>')
      end
    end
  })
  local out = {}
  for _, b in ipairs(doc.blocks) do
    if b.t == "Div" and b.identifier ~= "" then
      table.insert(out, section(b.identifier, "p", b.content))
    elseif b.t == "Header" and b.identifier ~= "" then
      table.insert(out, section(b.identifier, "h", { pandoc.Plain(b.content) }))
    end
  end
  return pandoc.Pandoc(out, doc.meta)
end
