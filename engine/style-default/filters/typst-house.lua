--[[
For the Typst PDF only: the blocks the other filters mark with a Word style (custom-style="Abstract", "Author", the
references, ...) are handed to the house template's ve-style() function, so they look as they do in the LaTeX PDF.
Every other format is left alone.
]]
if FORMAT ~= "typst" then return {} end

local function wrap(name, blocks)
  local out = { pandoc.RawBlock("typst", '#ve-style("' .. name .. '")[') }
  for _, b in ipairs(blocks) do table.insert(out, b) end
  table.insert(out, pandoc.RawBlock("typst", "]"))
  return out
end

-- the title block's own classes (chapter-header.lua writes them for the PDF)
local CLASS = { affilline = "Affiliation", affillinemid = "Affiliation Line", chaptermeta = "Chapter Meta",
                abstractbox = "Abstract", provisionalbox = "Provisional", center = "Centered" }

local function house_div(d)
  local cs = d.attr.attributes["custom-style"]
  if cs then return wrap(cs, d.content) end
  for _, c in ipairs(d.classes) do
    if CLASS[c] then return wrap(CLASS[c], d.content) end
  end
  if d.identifier:match("^refs$") or d.identifier:match("^refs[-_]") then return wrap("Bibliography", d.content) end
end

-- the LaTeX pieces chapter-header.lua writes for every format but Word: the "Abstract:" label, and a bare space
local function house_raw(b)
  if b.format ~= "latex" then return nil end
  local label = b.text:match("^\\begin{abstractlabel}(.-)\\end{abstractlabel}$")
  if label then return wrap("Abstract Title", { pandoc.Plain({ pandoc.Str(label) }) }) end
  local pts = b.text:match("^\\vspace{(%d+)pt}$")
  if pts then return pandoc.RawBlock("typst", "#v(" .. pts .. "pt)") end
end

-- Authors with an affiliation each stand in "Name, Affiliation" lines: no line of names above them as well.
local function names_once(doc)
  local lines, people = {}, doc.meta.author
  doc.blocks:walk({ Div = function(d)
    if d.classes:includes("affilline") or d.classes:includes("affillinemid") then lines[#lines + 1] = pandoc.utils.stringify(d) end
  end })
  if pandoc.utils.type(people) ~= "List" or #people < 2 or #lines ~= #people then return nil end
  for i, a in ipairs(people) do
    local name = pandoc.utils.stringify(a) .. ", "
    if lines[i]:sub(1, #name) ~= name then return nil end
  end
  doc.meta.author = nil
  if doc.meta.title then table.insert(doc.blocks, 1, pandoc.RawBlock("typst", "#v(8pt)")) end      -- as far from the title as one name is
  return doc
end

-- where the opening (title, names, abstract) ends and the text begins
local OPENING = { affilline = true, affillinemid = true, chaptermeta = true, abstractbox = true }
local function text_begins(doc)
  local last = 0
  local bare = true                       -- the names (or the title) stand right above the text: some air, as in chapter-header.lua
  for i, b in ipairs(doc.blocks) do
    if b.t == "Div" then
      for _, c in ipairs(b.classes) do
        if OPENING[c] then last = i end
        if c == "chaptermeta" or c == "abstractbox" or c == "provisionalbox" then bare = false end
      end
    end
  end
  if last > 0 or doc.meta.title then
    table.insert(doc.blocks, last + 1, pandoc.RawBlock("typst", bare and "#ve-text(air: 12pt)" or "#ve-text()"))
  end
  return doc
end

-- Typst stops at a link to a place that is not in the text (a cited work the .bib lacks, a cross-reference to a heading
-- that is gone) and at one that is there twice; LaTeX prints on. Such a link prints as its words, the second place loses its name.
local function whole(doc)
  local ids = {}
  local function place(el)
    local id = el.identifier
    if not id or id == "" then return nil end
    if ids[id] then el.identifier = ""; return el end
    ids[id] = true
  end
  doc = doc:walk({ traverse = "topdown", Header = place, Div = place, Span = place, Code = place, CodeBlock = place,
                   Figure = place, Table = place, Image = place, Link = place })
  return doc:walk({ Link = function(l)
    if l.target:sub(1, 1) == "#" and not ids[l.target:sub(2)] then return pandoc.Span(l.content) end
  end })
end

return { { Pandoc = names_once }, { Pandoc = text_begins }, { Div = house_div, RawBlock = house_raw }, { Pandoc = whole } }
