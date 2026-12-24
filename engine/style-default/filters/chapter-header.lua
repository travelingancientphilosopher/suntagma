--[[
chapter-header.lua

Builds a uniform header block for every chapter (docx and PDF alike):

    Title                (rendered by pandoc itself, from doc.meta)
    Author                (rendered by pandoc itself, from doc.meta)
    Chapter <N> · Part <title>
    Abstract
    <abstract text>
    ────────────────────────────────────────
    <chapter body>

Title/Author come from pandoc's own writer, which renders them from
doc.meta before any body blocks -- filters can't reorder that part.
Abstract is normally *also* rendered that way (pandoc auto-emits it from
the `abstract:` metadata field using the reference doc's Abstract/
Abstract Title styles), which put it ABOVE this filter's inserted
"Chapter N · Part" line rather than below it. So this filter builds the
abstract block itself instead, in the order above, and clears
doc.meta.abstract so pandoc's own automatic rendering doesn't also emit
a second copy.

docx: both the chapter-meta line and the abstract use the reference
doc's paragraph styles ("Chapter Meta", added in
style/build_reference_docx.py, and the pre-existing "Abstract Title" /
"Abstract") via a Div's custom-style attribute. Other formats (the PDF
build): centered italic text for the chapter-meta line, an unnumbered
"Abstract" heading, and a plain paragraph for the abstract text, since
there's no custom-style mechanism outside docx.

Chapter number and part are NOT written in the chapter file: they are derived
from the chapter's place in chapters/_toc.yaml (chapters are numbered 1, 2, 3 ...
in the order listed, grouped by part). A `chapter-number:` / `part:` in the
chapter's own frontmatter still wins, if one is set by hand.

No chapter-meta line for the introduction and afterword (outside any part in
_toc.yaml, so no number and no part -- "Chapter null" would be wrong). No
abstract block if the chapter has no abstract field.

Authors: `author:` is a list of maps {name, affiliation, email, orcid}; see
below. Emails are shown on a "Correspondence" line under the affiliation(s).
]]

local function is_docx()
  return FORMAT == "docx"
end

-- Show the "Correspondence: <email>" line under the affiliation? Off for now (it was taken out of the
-- Word and PDF title block); set to true to bring it back. The authors' `email:` fields stay in the frontmatter.
local SHOW_CORRESPONDENCE = false

-- Affiliations. `author:` entries may be plain names or maps:
--
--     author:
--       - name: Mara Ellison
--         affiliation: Eastbrook College
--         email: mara@example.org            # optional; shown as "Correspondence"
--       - name: Tomas Ferreira-Lund
--         affiliation: Northfield University
--     affiliation: Eastbrook College / Northfield University      # optional chapter-wide default (older files)
--
-- Pandoc's writers can't render a map as an author, so normalise `author`
-- to a plain list of names (keeping Title/Author rendering exactly as
-- before) and return the affiliation lines for the header.
local function name_inlines(name)
  local out = pandoc.List()
  for word in name:gmatch("%S+") do
    if #out > 0 then out:insert(pandoc.Space()) end
    out:insert(pandoc.Str(word))
  end
  return out
end

local function field(t, key)
  local ok, v = pcall(function() return t[key] end)
  if ok then return v end
  return nil
end

-- Chapter number and part, from the chapter's position in _toc.yaml.
local function read_file(path)
  local f = io.open(path, "r")
  if not f then return nil end
  local text = f:read("*a")
  f:close()
  return text
end

local function toc_position()
  local inputs = PANDOC_STATE and PANDOC_STATE.input_files
  local input = inputs and inputs[1]
  if not input then return nil end
  local id = input:match("([^/\\]+)%.md$")
  if not id then return nil end
  local dir = input:match("^(.*)[/\\][^/\\]+$") or "."
  local text
  for _, p in ipairs({ "chapters/_toc.yaml", dir .. "/_toc.yaml", dir .. "/../chapters/_toc.yaml" }) do
    text = read_file(p)
    if text then break end
  end
  if not text then return nil end
  local ok, doc = pcall(pandoc.read, "---\n" .. text .. "\n---\n", "markdown")
  if not ok or not doc or not doc.meta.contents then return nil end
  local n = 0
  for _, item in ipairs(doc.meta.contents) do
    local chapters = field(item, "chapters")
    if chapters ~= nil then
      local part = field(item, "part") and pandoc.utils.stringify(field(item, "part")) or nil
      for _, ch in ipairs(chapters) do
        n = n + 1
        local cid_meta = field(ch, "id")
        local cid = pandoc.utils.stringify(cid_meta ~= nil and cid_meta or ch)
        if cid == id then return n, part end
      end
    end
  end
  return nil
end

-- Running head ("Hale: Philosophical Strangers"), on every page but a chapter's first.
-- Author part: last name of the author (two authors: "A and B"; three or more: "A et al.");
-- title part: the first words of the main title (as many as fit in ~75 characters in all, stopping at a colon or question mark, not ending
-- on "of"/"the"/..., with "…" when cut). Override either in the chapter's frontmatter:
--     short-title: Philosophical Strangers          running-author: Hale
-- (`short-title` replaces the title words as they are, no cutting; `running-title` is the same thing.)
local STOP = { ["a"]=1, ["an"]=1, ["the"]=1, ["of"]=1, ["in"]=1, ["on"]=1, ["at"]=1, ["to"]=1, ["for"]=1, ["from"]=1, ["and"]=1, ["or"]=1, ["with"]=1, ["by"]=1, ["as"]=1, ["between"]=1 }

-- the whole head ("Author: Title") stays on one line: at most this many characters
local RUNHEAD_CHARS = 75

local function last_name(full)
  local words = {}
  for w in full:gmatch("%S+") do words[#words + 1] = w end
  if #words == 0 then return "" end
  local i = #words
  while i > 1 and words[i - 1]:match("^%l") and not words[i - 1]:match("%.$") do i = i - 1 end   -- van der, von, de ...
  return table.concat(words, " ", i)
end

local function running_head(meta)
  local function str(v) return v ~= nil and pandoc.utils.stringify(v) or nil end
  local author = str(meta["running-author"])
  if not author or author == "" then
    local names = {}
    local raw = meta.author
    if raw ~= nil then
      local entries = (field(raw, "name") ~= nil) and { raw } or raw
      if pandoc.utils.type(raw) == "Inlines" or type(raw) == "string" then entries = { raw } end
      for _, a in ipairs(entries) do
        local nm_meta = field(a, "name")
        names[#names + 1] = last_name(pandoc.utils.stringify(nm_meta ~= nil and nm_meta or a))
      end
    end
    if #names == 1 then author = names[1]
    elseif #names == 2 then author = names[1] .. " and " .. names[2]
    elseif #names > 2 then author = names[1] .. " et al."
    else author = "" end
  end
  local title = str(meta["short-title"]) or str(meta["running-title"])
  if not title or title == "" then
    local full = str(meta.title) or ""
    local out, cut = {}, false
    local all = {}
    for w in full:gmatch("%S+") do all[#all + 1] = w end
    local budget = RUNHEAD_CHARS - (utf8.len(author) or #author) - 2
    local used = 0
    for _, w in ipairs(all) do
      local add = (utf8.len(w) or #w) + (#out > 0 and 1 or 0)
      if #out > 0 and used + add > budget then cut = true; break end
      used = used + add
      local ends = w:match("[:?!]$") ~= nil
      out[#out + 1] = (w:gsub(":$", ""))
      if ends then break end
    end
    while #out > 1 and STOP[(out[#out]:lower():gsub("%p", ""))] do out[#out] = nil; cut = true end
    title = table.concat(out, " "):gsub("[,;]+$", "")
    if cut then title = title .. "…" end
  end
  title = title:gsub("\u{00A0}", " "):gsub("\u{202F}", " "):gsub("\u{2009}", " ")
  if author == "" then return title end
  if title == "" then return author end
  return author .. ": " .. title
end

local function normalise_authors(meta)
  local raw = meta.author
  if raw == nil then
    return {}
  end
  local default_aff = meta.affiliation and pandoc.utils.stringify(meta.affiliation) or nil
  local entries = (field(raw, "name") ~= nil) and { raw } or raw
  local has_map = false
  for _, a in ipairs(entries) do
    if field(a, "name") ~= nil then has_map = true end
  end
  if not has_map then
    -- plain names only: everyone shares the chapter-wide affiliation (if any)
    return { { name = "", aff = default_aff } }
  end
  local names, people = pandoc.MetaList({}), {}
  for _, a in ipairs(entries) do
    local nm_meta = field(a, "name")
    if nm_meta ~= nil then
      local nm = pandoc.utils.stringify(nm_meta)
      local aff_meta = field(a, "affiliation")
      names:insert(pandoc.MetaInlines(name_inlines(nm)))
      local email_meta = field(a, "email")
      table.insert(people, {
        name = nm,
        aff = aff_meta and pandoc.utils.stringify(aff_meta) or default_aff,
        email = email_meta and pandoc.utils.stringify(email_meta) or nil,
      })
    else
      names:insert(a)
      table.insert(people, { name = pandoc.utils.stringify(a), aff = default_aff })
    end
  end
  meta.author = names       -- pandoc's own Title/Author rendering sees plain names
  return people
end

-- One line when everyone shares an affiliation (or only the chapter-wide
-- one is given); otherwise one "Name, Affiliation" line per author.
local function affiliation_lines(people)
  local distinct, order = {}, {}
  for _, p in ipairs(people) do
    if p.aff and p.aff ~= "" and not distinct[p.aff] then
      distinct[p.aff] = true
      table.insert(order, p.aff)
    end
  end
  if #order == 0 then return {} end
  local all_have = true
  for _, p in ipairs(people) do
    if not p.aff or p.aff == "" then all_have = false end
  end
  if #order == 1 and all_have then return { order[1] }, false end
  local lines = {}
  for _, p in ipairs(people) do
    if p.aff and p.aff ~= "" then
      table.insert(lines, p.name .. ", " .. p.aff)
    end
  end
  -- second value: the lines name their authors, so a separate names line above would repeat them
  return lines, (#lines == #people)
end

-- "Correspondence: ..." from the authors' `email:` fields (nil when none is given).
local function correspondence_line(people)
  local with = {}
  for _, p in ipairs(people) do
    if p.email and p.email ~= "" then table.insert(with, p) end
  end
  if #with == 0 then return nil end
  if #with == 1 and #people == 1 then return "Correspondence: " .. with[1].email end
  local parts = {}
  for _, p in ipairs(with) do
    table.insert(parts, p.name .. " (" .. p.email .. ")")
  end
  return "Correspondence: " .. table.concat(parts, "; ")
end

-- Acknowledgments: frontmatter `acknowledgments:` (or `acknowledgements:`).
--
-- docx: an UNNUMBERED footnote on the title (the usual edited-volume
-- convention: a starred note at the foot of the chapter's first page).
-- pandoc can only write numbered footnotes, so the note carries a sentinel
-- ("§ACK§"); scripts/export/ack_footnote.py, which every docx build runs
-- afterwards, turns that note into a custom-mark ("*") footnote that Word
-- does not count in its numbering. Without that post-processing step the
-- note would simply show up as a numbered footnote starting with "§ACK§".
--
-- PDF (LaTeX): the same: a "*" after the title and an unnumbered "*" footnote on the chapter's first page
-- (\ackfootnote in style/preamble.tex). In the volume build, assemble_volume.py writes the note as a
-- `::: ackfn` div, which the Div function at the end of this file turns into that footnote.
-- Other formats: an "Acknowledgments." paragraph at the end of the chapter body.
local ACK_SENTINEL = "§ACK§"

local function ack_blocks_of(v)
  local first = v[1]
  local tag = first and (first.tag or first.t)
  if tag == "Para" or tag == "Plain" or tag == "Div" or tag == "BlockQuote" then
    return pandoc.List(v)
  end
  local inl = pandoc.List()
  for _, x in ipairs(v) do inl:insert(x) end   -- fresh list: drop the Meta wrapper
  return pandoc.List({ pandoc.Para(inl) })
end

local function acknowledgment_blocks(meta)
  local v = meta.acknowledgments or meta.acknowledgements
  if v == nil then return nil end
  local blocks = ack_blocks_of(v)
  meta.acknowledgments, meta.acknowledgements = nil, nil
  local head = blocks[1]
  local head_tag = head and (head.tag or head.t)
  local head_is_text = head_tag == "Para" or head_tag == "Plain"

  if is_docx() and meta.title ~= nil and head_is_text then
    head.content:insert(1, pandoc.Space())
    head.content:insert(1, pandoc.Str(ACK_SENTINEL))
    local title = pandoc.List()
    for _, x in ipairs(meta.title) do title:insert(x) end
    title:insert(pandoc.Note(blocks))
    meta.title = pandoc.MetaInlines(title)
    return nil
  end

  if head_is_text then
    head.content:insert(1, pandoc.Space())
    head.content:insert(1, pandoc.Emph({ pandoc.Str("Acknowledgments.") }))
  end
  if is_docx() then
    return { pandoc.Div(blocks, pandoc.Attr("", {}, { ["custom-style"] = "Acknowledgments" })) }
  end
  return blocks
end

-- A manual line break in the title or subtitle: write " // " where the line should break, e.g.
--     title: Ancient Readers and the Shape of Philosophy // in the Imperial Age
-- (the break is only for the printed title; the running head and the file properties read it as a space).
local function with_breaks(m)
  if m == nil then return m end
  local is_inl = (pandoc.utils.type(m) == "Inlines") or (type(m) == "table" and m.t == "MetaInlines")
  if not is_inl then return m end
  local out, i, n, found = pandoc.Inlines({}), 1, #m, false
  while i <= n do
    local x = m[i]
    if x.t == "Str" and x.text == "//" then
      found = true
      if #out > 0 and out[#out].t == "Space" then out[#out] = nil end
      out:insert(pandoc.LineBreak())
      if m[i + 1] and m[i + 1].t == "Space" then i = i + 1 end
    else
      out:insert(x)
    end
    i = i + 1
  end
  if not found then return m end
  return pandoc.MetaInlines(out)
end

-- 7420 -> "7,420"
local function fmt_int(n)
  local s = tostring(math.floor(n))
  while true do
    local r, k = s:gsub("^(-?%d+)(%d%d%d)", "%1,%2")
    s = r
    if k == 0 then break end
  end
  return s
end

function Pandoc(doc)
  local meta = doc.meta
  -- `numbered-headings: false` in a chapter's front matter: its headings unnumbered, whatever the project does
  if meta["numbered-headings"] ~= nil then
    local v = pandoc.utils.stringify(meta["numbered-headings"]):lower()
    if v == "false" or v == "no" or v == "off" then
      doc.blocks = doc.blocks:walk({ Header = function(h)
        if not h.classes:includes("unnumbered") then h.classes:insert("unnumbered") end
        return h
      end })
    end
  end
  meta.title = with_breaks(meta.title)
  meta.subtitle = with_breaks(meta.subtitle)
  local chapnum = meta["chapter-number"]
  local part = meta.part
  if chapnum == nil and part == nil then
    local n, p = toc_position()
    if n then chapnum = pandoc.MetaInlines({ pandoc.Str(tostring(n)) }) end
    if p then part = pandoc.MetaInlines({ pandoc.Str(p) }) end
  end
  local abstract = meta.abstract
  -- `-M noabstract=true` (make ... NOABSTRACT=1, review_export.py --no-abstract): leave the abstract out of this export
  if meta.noabstract ~= nil then
    local na = pandoc.utils.stringify(meta.noabstract):lower()
    if na ~= "" and na ~= "false" and na ~= "0" then abstract = nil; meta.abstract = nil end
    meta.noabstract = nil
  end

  -- `-M wordcount=N` (scripts/export/review_export.py, docx only): the chapter's length, printed on the "Chapter N" line
  local wordline = nil
  if meta.wordcount ~= nil and is_docx() then
    local n = tonumber(pandoc.utils.stringify(meta.wordcount))
    if n and n > 0 then
      wordline = fmt_int(n) .. " words (including notes; bibliography excluded)"
    end
    meta.wordcount = nil
  end

  local header_blocks = {}
  local titled = meta.title ~= nil

  local people = normalise_authors(meta)
  local aff_lines, names_in_lines = affiliation_lines(people)
  local runhead = (meta.title ~= nil) and running_head(meta) or ""
  if runhead ~= "" and is_docx() then
    -- picked up by scripts/export/running_head.py (run after every docx build), which writes the real header
    meta.subject = pandoc.MetaString("§RUNHEAD§" .. runhead)
  end

  -- PDF: set the title block ourselves (sans bold title, bold subtitle, italic authors, as in the
  -- Word export) rather than through pandoc's \maketitle, whose look differs between pandoc
  -- versions. PDF metadata keeps the plain title/author (title-meta/author-meta).
  if not is_docx() and FORMAT:match("latex") and meta.title ~= nil then
    local function tex(inl)
      return pandoc.write(pandoc.Pandoc({ pandoc.Plain(inl) }), "latex"):gsub("%s+$", "")
    end
    local function inl_of(m)
      if type(m) == "table" and m.t == "MetaInlines" then return m end
      return pandoc.Inlines({ pandoc.Str(pandoc.utils.stringify(m)) })
    end
    local parts = {}
    if runhead ~= "" then
      local head = pandoc.write(pandoc.Pandoc({ pandoc.Plain({ pandoc.Str(runhead) }) }), "latex"):gsub("%s+$", "")
      parts[#parts + 1] = "\\renewcommand{\\chaprunhead}{" .. head .. "}\\thispagestyle{plain}"
    end
    local ack_tex = nil
    local av = meta.acknowledgments or meta.acknowledgements
    if av ~= nil then
      ack_tex = (pandoc.write(pandoc.Pandoc(ack_blocks_of(av)), "latex"):gsub("%s+$", ""))
      meta.acknowledgments, meta.acknowledgements = nil, nil
    end
    parts[#parts + 1] = "\\begin{titleblock}"
    parts[#parts + 1] = "{\\sffamily\\bfseries\\fontsize{18}{22}\\selectfont " .. tex(inl_of(meta.title))
      .. (ack_tex and "\\textsuperscript{*}" or "") .. "\\par}"
    if meta.subtitle == nil then
      parts[#parts + 1] = "\\vspace{6pt}"        -- title only: 8pt below it in all (as in the Word export)
    end
    if meta.subtitle ~= nil then
      parts[#parts + 1] = "\\vspace{2pt}{\\itshape\\fontsize{14}{17}\\selectfont " .. tex(inl_of(meta.subtitle)) .. "\\par}"
    end
    local names = {}
    if meta.author ~= nil then
      if pandoc.utils.type(meta.author) == "List" then       -- one name, not in a list, is its words
        for _, a in ipairs(meta.author) do names[#names + 1] = tex(inl_of(a)) end
      else
        names[1] = tex(inl_of(meta.author))
      end
    end
    if #names > 0 and not names_in_lines then
      parts[#parts + 1] = "\\vspace{8pt}{\\itshape\\fontsize{13}{15.6}\\selectfont " .. table.concat(names, ", ") .. "\\par}"
    end
    if #names > 0 and names_in_lines then parts[#parts + 1] = "\\vspace{8pt}" end      -- as far from the title as one name is
    if meta.stamp ~= nil then       -- `stamp:` (assemble_volume.py --stamp): when this copy was generated, small and italic
      parts[#parts + 1] = "\\vspace{7pt}{\\itshape\\fontsize{10}{12}\\selectfont " .. tex(inl_of(meta.stamp)) .. "\\par}"
      meta.stamp = nil
    end
    parts[#parts + 1] = "\\end{titleblock}"
    if ack_tex then parts[#parts + 1] = "\\ackfootnote{" .. ack_tex .. "}" end
    meta["title-meta"] = pandoc.MetaString((pandoc.utils.stringify(meta.title):gsub("%s+", " ")))
    if meta.author ~= nil then meta["author-meta"] = pandoc.MetaString(pandoc.utils.stringify(meta.author)) end
    meta.title, meta.subtitle, meta.author, meta.date = nil, nil, nil, nil
    table.insert(header_blocks, pandoc.RawBlock("latex", table.concat(parts, "\n")))
  end
  if names_in_lines and is_docx() then
    meta.author = nil     -- the "Name, Affiliation" lines below carry the names; don't print them twice
  end
  for i, line in ipairs(aff_lines) do
    local last = (i == #aff_lines)       -- the last one carries the 6pt gap above the "Chapter N" line
    if is_docx() then
      table.insert(header_blocks, pandoc.Div(
        { pandoc.Para({ pandoc.Str(line) }) },
        pandoc.Attr("", {}, { ["custom-style"] = last and "Affiliation" or "Author" })
      ))
    else
      table.insert(header_blocks, pandoc.Div(
        { pandoc.Para({ pandoc.Emph({ pandoc.Str(line) }) }) },
        pandoc.Attr("", { last and "affilline" or "affillinemid", "center" }, {})
      ))
    end
  end

  local corr = SHOW_CORRESPONDENCE and correspondence_line(people) or nil
  if corr then
    if is_docx() then
      table.insert(header_blocks, pandoc.Div(
        { pandoc.Para({ pandoc.Str(corr) }) },
        pandoc.Attr("", {}, { ["custom-style"] = "Author" })
      ))
    else
      table.insert(header_blocks, pandoc.Div(
        { pandoc.Para({ pandoc.Emph({ pandoc.Str(corr) }) }) },
        pandoc.Attr("", { "affilline", "center" }, {})
      ))
    end
  end

  if chapnum or part or wordline then
    local inlines = {}
    if chapnum then
      table.insert(inlines, pandoc.Str("Chapter " .. pandoc.utils.stringify(chapnum)))
    end
    if part then
      if #inlines > 0 then
        table.insert(inlines, pandoc.Str(" \194\183 ")) -- " · "
      end
      table.insert(inlines, pandoc.Str(pandoc.utils.stringify(part)))
    end
    if wordline then
      if #inlines > 0 then table.insert(inlines, pandoc.LineBreak()) end
      table.insert(inlines, pandoc.Str(wordline))
    end

    if is_docx() then
      table.insert(header_blocks, pandoc.Div(
        { pandoc.Para(inlines) },
        pandoc.Attr("", {}, { ["custom-style"] = "Chapter Meta" })
      ))
    else
      table.insert(header_blocks, pandoc.Div(
        { pandoc.Para({ pandoc.Emph(inlines) }) },
        pandoc.Attr("", { "chaptermeta", "center" }, {})
      ))
    end
  end

  -- No "Chapter N . Part" line (introduction, afterword) and no abstract: nothing separates the author
  -- names from the first body paragraph, so add a small gap (docx only): a 1pt-high empty paragraph with
  -- 6pt after = 7pt (about 9px). Direct formatting, so reference.docx needs no new style.
  if is_docx() and not (chapnum or part or wordline) and not abstract then
    table.insert(header_blocks, pandoc.RawBlock("openxml",
      '<w:p><w:pPr><w:spacing w:before="0" w:after="120" w:line="20" w:lineRule="exact"/>'
      .. '<w:rPr><w:sz w:val="2"/><w:szCs w:val="2"/></w:rPr></w:pPr></w:p>'))
  end

  local bare = FORMAT:match("latex") and titled and not (chapnum or part) and not abstract and meta["provisional-note"] == nil

  -- `keywords:` (a list, or one line "a; b"): "Keywords: a; b" under the abstract, in the abstract's own style.
  -- doc.meta.keywords stays, so pandoc also puts them in the PDF's and the Word file's document properties.
  local kwords = {}
  if meta.keywords ~= nil then
    local kw = meta.keywords
    if pandoc.utils.type(kw) == "List" then
      for _, x in ipairs(kw) do local t = pandoc.utils.stringify(x); if t ~= "" then table.insert(kwords, t) end end
    else
      for t in (pandoc.utils.stringify(kw) .. ";"):gmatch("%s*([^;]-)%s*;") do if t ~= "" then table.insert(kwords, t) end end
    end
  end
  local kw_para = nil
  if #kwords > 0 then
    kw_para = pandoc.Para({ pandoc.Strong({ pandoc.Str("Keywords:") }), pandoc.Space(), pandoc.Str(table.concat(kwords, "; ")) })
  end

  if abstract then
    local abstract_str = pandoc.utils.stringify(abstract)
    if is_docx() then
      table.insert(header_blocks, pandoc.Div(
        { pandoc.Para({ pandoc.Str("Abstract:") }) },
        pandoc.Attr("", {}, { ["custom-style"] = "Abstract Title" })
      ))
      table.insert(header_blocks, pandoc.Div(
        { pandoc.Para({ pandoc.Str(abstract_str) }) },
        pandoc.Attr("", {}, { ["custom-style"] = "Abstract" })
      ))
      if kw_para then
        table.insert(header_blocks, pandoc.Div({ kw_para }, pandoc.Attr("", {}, { ["custom-style"] = "Abstract" })))
        kw_para = nil
      end
    else
      -- same layout as the Word export: a plain "Abstract" label, then the text in a
      -- 1cm-indented italic block (the abstractbox environment in style/preamble.tex)
      table.insert(header_blocks, pandoc.RawBlock("latex", "\\begin{abstractlabel}Abstract:\\end{abstractlabel}"))
      local inner = { pandoc.Para({ pandoc.Str(abstract_str) }) }
      if kw_para then
        table.insert(inner, pandoc.RawBlock("latex", "\\par\\vspace{6pt}"))
        table.insert(inner, kw_para)
        kw_para = nil
      end
      table.insert(header_blocks, pandoc.Div(inner, pandoc.Attr("", { "abstractbox" }, {})))
    end
    -- Built our own copy above in the right position; stop pandoc's
    -- writer from also auto-emitting one before the body blocks.
    doc.meta.abstract = nil
  end
  if bare and not kw_para then                      -- nothing between the names and the text: some air
    table.insert(header_blocks, pandoc.RawBlock("latex", "\\vspace{12pt}"))
  end
  if kw_para then                                   -- keywords without an abstract: the same block, on its own
    if is_docx() then
      table.insert(header_blocks, pandoc.Div({ kw_para }, pandoc.Attr("", {}, { ["custom-style"] = "Abstract" })))
    else
      table.insert(header_blocks, pandoc.RawBlock("latex", "\\vspace{14pt}"))
      table.insert(header_blocks, pandoc.Div({ kw_para }, pandoc.Attr("", { "abstractbox" }, {})))
    end
  end

  -- `provisional-note:` (e.g. "submitted in provisional form, to be finalised"): a short bracketed italic note between the
  -- title block and the text. docx: one shaded paragraph (direct formatting, so reference.docx needs no new
  -- style); PDF: the provisionalbox environment of style/preamble.tex. Not part of the word count.
  local pnote = meta["provisional-note"]
  if pnote ~= nil then
    local note_str = pandoc.utils.stringify(pnote)
    if note_str ~= "" then
      if is_docx() then
        local esc = note_str:gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;")
        table.insert(header_blocks, pandoc.RawBlock("openxml",
          '<!--provisionalnote--><w:p><w:pPr>'
          .. '<w:shd w:val="clear" w:color="auto" w:fill="F8F3E4"/>'
          .. '<w:spacing w:before="240" w:after="480"/><w:ind w:left="0" w:firstLine="0"/><w:jc w:val="center"/></w:pPr>'
          .. '<w:r><w:rPr><w:i/><w:iCs/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr><w:t xml:space="preserve">[' .. esc .. ']</w:t></w:r></w:p>'))
      else
        local inl = pandoc.Inlines((pandoc.utils.type(pnote) == "Inlines") and pnote or { pandoc.Str(note_str) })
        inl:insert(1, pandoc.Str("["))
        inl:insert(pandoc.Str("]"))
        table.insert(header_blocks, pandoc.Div({ pandoc.Para(inl) }, pandoc.Attr("", { "provisionalbox" }, {})))
      end
    end
    doc.meta["provisional-note"] = nil
  end

  local acks = acknowledgment_blocks(meta)
  if acks then
    for _, b in ipairs(acks) do table.insert(doc.blocks, b) end
  end

  if #header_blocks == 0 then
    return doc
  end

  for i = #header_blocks, 1, -1 do
    table.insert(doc.blocks, 1, header_blocks[i])
  end
  return doc
end

-- `::: ackfn` (written by assemble_volume.py for the PDF volume): the chapter's acknowledgments as an unnumbered
-- "*" footnote on the page it stands on (the "*" itself follows the chapter title).
function Div(el)
  if FORMAT and FORMAT:match("latex") then
    for _, c in ipairs(el.classes) do
      if c == "ackfn" then
        local t = (pandoc.write(pandoc.Pandoc(el.content), "latex"):gsub("%s+$", ""))
        return pandoc.RawBlock("latex", "\\ackfootnote{" .. t .. "}")
      end
    end
  end
  return nil
end
