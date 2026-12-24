--[[
contents.lua: a table of contents where the text asks for one.

    ::: {#contents}
    - Academic Tools
    - Other Internet Resources
    :::

The block is filled with the headings of the text, in order, each a link and with the number it is printed with. What
the block itself holds is added: a list's items at the end (one that has the words of a heading already listed is not
repeated), anything else above the list. An empty block works too.

  depth="3"        how many levels of headings (the default is 2: sections and subsections)
  .unlisted        on a heading keeps it out

No page numbers: the entries are links. Word gets paragraphs in its own styles TOC 1, TOC 2 ..., which the importer
leaves alone when the file comes back; the other formats a list without bullets.

It also takes the number off a heading under an unnumbered one ("Primary Sources" under "Bibliography {.unnumbered}"), in
every text, with or without a contents block: pandoc would go on counting from the last numbered section (8.1).

It runs after keywordbib.lua, which takes out the heading of an empty reference list. assemble_volume.py marks a
chapter's block with scope="chapter" (only that chapter's headings) and numbers="no" where the volume numbers otherwise.
The app's Text view, whose pandoc call does not number, says -M contents-numbers=true.
]]

local stringify = pandoc.utils.stringify
local IS_DOCX = FORMAT:match("docx") ~= nil
local GONE = { ["comment-start"] = true, ["comment-end"] = true, ["tracked-del"] = true, deletion = true, del = true }

-- a heading's words as they read now: no notes, comments, deleted words, links or anchors
local function clean(inlines)
  return pandoc.Inlines(inlines):walk({
    Note = function() return {} end,
    Link = function(l) return l.content end,
    LineBreak = function() return pandoc.Space() end,
    RawInline = function(r)
      if r.format ~= "openxml" then return {} end
      local t = {}                                   -- a suggestion in Word: the added words, not the deleted ones
      for x in r.text:gmatch("<w:t[ >].-</w:t>") do t[#t + 1] = x:gsub("<[^>]*>", "") end
      if #t == 0 then return {} end
      local s = table.concat(t):gsub("&lt;", "<"):gsub("&gt;", ">"):gsub("&quot;", '"'):gsub("&amp;", "&")
      return pandoc.Str(s)
    end,
    Span = function(s)
      for _, c in ipairs(s.classes) do if GONE[c] then return {} end end
      s.identifier = ""
      if #s.classes == 0 and not next(s.attributes) then return s.content end
      return s
    end,
  })
end

local function same(s) return (pandoc.text.lower(s):gsub("[%s%p]+", " "):gsub("^ ", ""):gsub(" $", "")) end

local function yes(v) return v ~= nil and ({ ["true"] = true, yes = true, ["1"] = true })[stringify(v):lower()] or false end

local function numbered(meta)
  if meta["contents-numbers"] ~= nil then return yes(meta["contents-numbers"]) end
  if PANDOC_WRITER_OPTIONS.number_sections then return true end
  if FORMAT == "typst" then return PANDOC_WRITER_OPTIONS.variables["section-numbering"] ~= nil end
  return FORMAT == "latex" and yes(meta.numbersections)
end

-- what stands under an unnumbered heading has no number either. In an assembled volume the level 1 headings are the
-- chapters' titles, unnumbered in the PDF while their sections are numbered, so they do not count.
local function unnumber(doc)
  local top, under = doc.meta["assembled-volume"] and 2 or 1, nil
  return doc.blocks:walk({ traverse = "topdown", Header = function(h)
    if under and h.level <= under then under = nil end
    if h.classes:includes("unnumbered") then
      if h.level >= top and not under then under = h.level end
    elseif under then
      h.classes:insert("unnumbered")
      return h
    end
  end })
end

-- every heading (also inside divs) and every contents block, in order
local function survey(blocks, out)
  for _, b in ipairs(blocks) do
    if b.t == "Header" then out[#out + 1] = b
    elseif b.t == "Div" then
      if b.identifier == "contents" then out[#out + 1] = b else survey(b.content, out) end
    end
  end
  return out
end

local function entries(all, at, div, nums)
  local from, to, top = 1, #all, 1
  if div.attributes.scope == "chapter" then           -- in a volume a chapter's title is the level 1 heading
    top = 2
    for i = at, 1, -1 do if all[i].t == "Header" and all[i].level == 1 then from = i + 1; break end end
    for i = at, #all do if all[i].t == "Header" and all[i].level == 1 then to = i - 1; break end end
  end
  local depth = tonumber(div.attributes.depth) or 2
  if div.attributes.numbers == "no" then nums = false end
  local count, heads = {}, {}
  for i = from, to do
    local h = all[i]
    if h.t == "Header" then
      local l, n = h.level - top + 1, nil
      if nums and l >= 1 and not h.classes:includes("unnumbered") then
        count[l] = (count[l] or 0) + 1
        for k = l + 1, 6 do count[k] = nil end
        local p = {}
        for k = 1, l do p[k] = tostring(count[k] or 0) end
        n = table.concat(p, ".")
      end
      local words = clean(h.content)
      local own = i == at - 1 and same(stringify(words)):match("contents$")     -- "# Contents" right above the block
      if l >= 1 and not own and stringify(words) ~= "" then
        heads[#heads + 1] = { level = l, id = h.identifier, words = words, num = n,
                              listed = l <= depth and not h.classes:includes("unlisted") }
      end
    end
  end
  return heads
end

local function line(h)
  local t = pandoc.Inlines({})
  if h.num then
    local dot = h.num:find("%.") and "" or "."
    -- Typst reads "1. " at the start of a line as a list of its own
    t:extend({ dot ~= "" and FORMAT == "typst" and pandoc.RawInline("typst", h.num .. "\\.") or pandoc.Str(h.num .. dot), pandoc.Space() })
  end
  t:extend(h.words)
  return h.id ~= "" and pandoc.Inlines({ pandoc.Link(t, "#" .. h.id) }) or t
end

-- the PDF's list, as the Word styles TOC 1, TOC 2 ... have it: from the margin, 0.8cm further in for each level, single-spaced,
-- the same small space between all the lines
local LATEX_LIST = [[\begingroup\makeatletter\def\baselinestretch{1}\selectfont
\def\@listi{\leftmargin=0pt\topsep=8pt\partopsep=0pt\parsep=0pt\itemsep=3pt}\let\@listI\@listi
\def\@listii{\leftmargin=0.8cm\topsep=3pt\partopsep=0pt\parsep=0pt\itemsep=3pt}\let\@listiii\@listii\let\@listiv\@listii
\def\tightlist{\itemsep=3pt\parskip=0pt}\makeatother
\renewcommand{\labelitemi}{}\renewcommand{\labelitemii}{}\renewcommand{\labelitemiii}{}\renewcommand{\labelitemiv}{}]]
local TYPST_LIST = [=[#pad(y: 8pt)[#set par(leading: 0.22em + 3pt, spacing: 0.22em + 3pt, justify: false)
#set list(marker: none, body-indent: 0pt, indent: 0pt)
#show list: it => { set list(indent: 0.8cm); it }]=]

-- Word: the space above and below the list, as a paragraph 1pt high (as under the authors' names, chapter-header.lua), so
-- that the styles TOC 1, TOC 2 ... can have the same small space between all the lines
local function docx_gap(after)
  return pandoc.RawBlock("openxml", '<w:p><w:pPr><w:spacing w:before="0" w:after="' .. after .. '" w:line="20" w:lineRule="exact"/>'
    .. '<w:rPr><w:sz w:val="2"/><w:szCs w:val="2"/></w:rPr></w:pPr></w:p>')
end

-- entries { level, inlines } as nested lists
local function nest(rows, i, level)
  local items = {}
  while i <= #rows and rows[i].level >= level do
    if rows[i].level > level and #items > 0 then
      local sub
      sub, i = nest(rows, i, rows[i].level)
      items[#items]:insert(sub)
    else
      items[#items + 1] = pandoc.Blocks({ pandoc.Plain(rows[i].text) })
      i = i + 1
    end
  end
  return pandoc.BulletList(items), i
end

local function fill(div, heads)
  local rows, seen = {}, {}
  for _, h in ipairs(heads) do
    if h.listed then rows[#rows + 1] = { level = h.level, text = line(h) }; seen[same(stringify(h.words))] = true end
  end
  local above = pandoc.Blocks({})
  local function add(items, level)
    for _, item in ipairs(items) do
      for _, b in ipairs(item) do
        if b.t == "Plain" or b.t == "Para" then
          local key = same(stringify(b))
          if key ~= "" and not seen[key] then
            local text = b.content
            for _, h in ipairs(heads) do                -- a heading below the depth, or .unlisted, asked for by name
              if same(stringify(h.words)) == key then text = line(h); break end
            end
            rows[#rows + 1] = { level = level, text = text }
            seen[key] = true
          end
        elseif b.t == "BulletList" or b.t == "OrderedList" then add(b.content, level + 1) end
      end
    end
  end
  for _, b in ipairs(div.content) do
    if b.t == "BulletList" or b.t == "OrderedList" then add(b.content, 1) else above:insert(b) end
  end
  div.attributes.depth, div.attributes.scope, div.attributes.numbers = nil, nil, nil
  div.content = above
  if #rows == 0 then return div end
  if IS_DOCX then
    div.content:insert(docx_gap(140))
    for _, r in ipairs(rows) do
      div.content:insert(pandoc.Div({ pandoc.Para(r.text) }, pandoc.Attr("", {}, { { "custom-style", "TOC " .. r.level } })))
    end
    div.content:insert(docx_gap(80))
    return div
  end
  local list = nest(rows, 1, 1)
  if FORMAT == "latex" then
    div.content:insert(pandoc.RawBlock("latex", LATEX_LIST))
    div.content:insert(list)
    div.content:insert(pandoc.RawBlock("latex", "\\endgroup"))
  elseif FORMAT == "typst" then
    div.content:insert(pandoc.RawBlock("typst", TYPST_LIST))
    div.content:insert(list)
    div.content:insert(pandoc.RawBlock("typst", "]"))
  else
    div.content:insert(list)
  end
  return div
end

function Pandoc(doc)
  doc.blocks = unnumber(doc)
  local all, any = survey(doc.blocks, {}), false
  local nums, lists = numbered(doc.meta), {}
  for i, b in ipairs(all) do
    if b.t == "Div" then lists[#lists + 1] = entries(all, i, b, nums); any = true end
  end
  if not any then return doc end
  local k = 0
  local function put(blocks)
    for i, b in ipairs(blocks) do
      if b.t == "Div" then
        if b.identifier == "contents" then k = k + 1; blocks[i] = fill(b, lists[k])
        else b.content = put(b.content); blocks[i] = b end
      end
    end
    return blocks
  end
  doc.blocks = put(doc.blocks)
  return doc
end
