--[[
facing-tex.lua --- one side of a facing translation (text/<part>.<lang>.md), or a one-language chapter of the same
book, as LaTeX for scripts/facing/facing_pdf.py.

A side file (-M facing-side=left or right):
  Every div with an id, and every heading with an id, comes out as one chunk between marker lines
      %%FACING-BLOCK <id> <p|h>
      ...LaTeX...
      %%FACING-END
  which the script puts in a \pstart ... \pend of reledmac/reledpar, so each id is one chunk on both pages and the
  two pages stay in step. Several paragraphs in one div are kept in that one chunk (\newline), a block quote
  (verse) is indented line by line. Everything outside an id'd div or heading is left out.
  `[lemma]{.lem}[^n]` on the left side is an apparatus entry: \edtext{lemma}{\Afootnote{...}}. Any other footnote
  is a numbered note at the foot of that side's page: \facingnote{n}{...} (reledmac series B, which reledpar puts on
  the right page; LaTeX's own footnotes would all wait for the end of the part).

A chapter (-M facing-side=chapter, -M facing-ids=<json file of {id: n}>):
  A link to a paragraph id, [1.3a](#1.3a), becomes that id with its page and line in the text, (p.line), and an
  entry in the index locorum. A heading with class .lemma becomes a run-in bold lemma.
]]

-- In a UTF-8 locale macOS counts the byte A0 as a space, so Lua's %s would cut Greek letters such as Π in half
os.setlocale("C")

local side = "left"
local order = {}
local notecount = 0

local function latex(inlines)
  local doc = pandoc.Pandoc({ pandoc.Plain(inlines) })
  return (pandoc.write(doc, "latex"):gsub("%s+$", ""))
end

local function latex_blocks(blocks)
  return (pandoc.write(pandoc.Pandoc(blocks), "latex"):gsub("%s+$", ""))
end

-- footnotes first (inner to outer), so the writer never sees a Note
local function notes(inls)
  local out = pandoc.Inlines({})
  local i = 1
  while i <= #inls do
    local el = inls[i]
    local nxt = inls[i + 1]
    if side == "left" and el.t == "Span" and el.classes:includes("lem") and nxt and nxt.t == "Note" then
      local lem = latex(el.content)
      local body = latex_blocks(nxt.content):gsub("\n\n+", " ")
      out:insert(pandoc.RawInline("latex", "\\edtext{" .. lem .. "}{\\Afootnote{" .. body .. "}}"))
      i = i + 2
    elseif el.t == "Note" then
      local body = latex_blocks(el.content):gsub("\n\n+", " ")
      notecount = notecount + 1
      out:insert(pandoc.RawInline("latex", "\\facingnote{" .. notecount .. "}{" .. body .. "}"))
      i = i + 1
    else
      out:insert(el)
      i = i + 1
    end
  end
  return out
end

-- a section's title: its first paragraph when that is all bold (**On faith**)
local function is_title(b)
  if not (b.t == "Para" or b.t == "Plain") then return false end
  local strong = nil
  for _, x in ipairs(b.content) do
    if x.t == "Strong" and not strong then strong = x
    elseif not (x.t == "Space" or x.t == "SoftBreak") then return false end
  end
  return strong ~= nil
end

local function chunk(blocks)
  local parts = {}
  local prev = nil
  for _, b in ipairs(blocks) do
    local t = nil
    if prev == nil and is_title(b) then
      t = "{\\bfseries " .. latex(b.content) .. "}"
      prev = "Title"
    elseif b.t == "Header" then
      -- ## to #### inside a section: set like the bold title (a sectioning command cannot stand inside \pstart),
      -- #### in italics; on a line of its own
      local f = b.level >= 4 and "\\itshape " or "\\bfseries "
      t = "{" .. f .. latex(b.content) .. "}"
      if prev ~= nil then t = "\\newline " .. t end
      prev = "Title"
    elseif b.t == "Para" or b.t == "Plain" then
      t = latex(b.content)
      if prev == "Para" then t = "\\newline\\hspace*{1em}" .. t
      elseif prev == "Title" or prev == "BlockQuote" then t = "\\newline " .. t end
      prev = "Para"
    elseif b.t == "BlockQuote" or b.t == "LineBlock" then
      local lines = {}
      local src = b.t == "LineBlock" and { b } or b.content
      for _, q in ipairs(src) do
        if q.t == "LineBlock" then
          for _, ln in ipairs(q.content) do table.insert(lines, latex(ln)) end
        elseif q.t == "Para" or q.t == "Plain" then
          local cur = pandoc.Inlines({})
          for _, x in ipairs(q.content) do
            if x.t == "LineBreak" then table.insert(lines, latex(cur)); cur = pandoc.Inlines({})
            elseif not (x.t == "SoftBreak" and #cur == 0) then cur:insert(x) end
          end
          if #cur > 0 then table.insert(lines, latex(cur)) end
        end
      end
      local q = {}
      for _, ln in ipairs(lines) do table.insert(q, "\\newline\\hspace*{2em}" .. ln) end
      t = table.concat(q, "")
      if prev == nil then t = t:gsub("^\\newline", "\\noindent", 1) end
      prev = "BlockQuote"
    elseif b.t == "RawBlock" then
      t = nil                                   -- comments and other raw HTML: not in the PDF
    elseif b.t == "Div" then
      t = chunk(b.content)
      if t == "" then t = nil end
      prev = "Para"
    else
      t = latex_blocks({ b })
      prev = "Para"
    end
    if t then table.insert(parts, t) end
  end
  return table.concat(parts, " ")
end

local function side_doc(doc)
  local out = {}
  for _, b in ipairs(doc.blocks) do
    if b.t == "Div" and b.identifier ~= "" then
      local untr = b.classes:includes("untranslated") and " u" or ""
      table.insert(out, pandoc.RawBlock("latex", "%%FACING-BLOCK " .. b.identifier .. " p" .. untr .. "\n" ..
        chunk(b.content) .. "\n%%FACING-END"))
    elseif b.t == "Header" and b.identifier ~= "" then
      table.insert(out, pandoc.RawBlock("latex", "%%FACING-BLOCK " .. b.identifier .. " h\n" ..
        latex(b.content) .. "\n%%FACING-END"))
    end
  end
  return pandoc.Pandoc(out, doc.meta)
end

-- ------------------------------------------------------------------ chapters
local refs = 0

local function ref_for(id, text)
  refs = refs + 1
  local key = string.format("%06d", order[id] or 999999)
  local t = text ~= "" and text or id
  return pandoc.RawInline("latex", "\\facingref{" .. id .. "}{" .. t .. "}{" .. key .. "}")
end

local chapter_filter = {
  Link = function(el)
    local id = el.target:match("^#(.+)$")
    if id and order[id] then
      return ref_for(id, latex(el.content))
    end
  end,
  Header = function(el)
    if el.classes:includes("lemma") then
      local inl = pandoc.Inlines({ pandoc.RawInline("latex", "\\facinglemma{") })
      inl:extend(el.content)
      inl:insert(pandoc.RawInline("latex", "}"))
      return pandoc.Para(inl)
    end
  end,
}

function Pandoc(doc)
  local s = doc.meta["facing-side"]
  side = s and pandoc.utils.stringify(s) or "left"
  local f = doc.meta["facing-ids"]
  if f then
    local fh = io.open(pandoc.utils.stringify(f), "r")
    if fh then
      order = pandoc.json.decode(fh:read("a"))
      fh:close()
    end
  end
  if side == "chapter" then
    return doc:walk(chapter_filter)
  end
  doc = doc:walk({ Inlines = notes })
  return side_doc(doc)
end
