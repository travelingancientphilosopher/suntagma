--[[
review-comments.lua

Turns the `<!-- REVIEW ... -->` blocks that `make import` leaves in a chapter
into real Word comments in the docx builds. Two audiences, one syntax:

  <!-- REVIEW ... -->          editorial only (you and your co-editor): shown in the
                               internal docx (`-M commentmode=internal`)
  <!-- REVIEW-AUTHOR ... -->   addressed to the chapter's author: shown in
                               the internal AND the author-facing docx
                               (`-M commentmode=author`)

Everything after the keyword is identical for both (anchors, messages, replies,
resolved flags -- see below). Only FORMAT == docx is affected; in the clean
copy and the PDF every block stays invisible, as before.

What it reads (the format extract_comments.py writes):

  <!-- REVIEW anchored to: "some words from the paragraph"
  - **Tomas Ferreira-Lund** (2026-09-18T22:42:00Z): comment text ...
    - **Mara Ellison** (2026-09-19T14:16:00Z): reply ...
  -->

  <!-- REVIEW on [^footnote-key]
  - **Author** (date): comment on that footnote ...
  -->

  <!-- REVIEW at top
  - **Nora Halvorsen** (2026-11-03T10:00:00Z): a general comment on the whole chapter
  -->

Each message becomes its own Word comment with its real author and date; a
reply is prefixed "Reply:" and sits on the same anchor. (Pandoc cannot write
Word's threaded-reply links, so a thread shows as adjacent comments.)

Anchoring:
  * `at top` (also written `anchored to: top`, or a bare `<!-- REVIEW` with no
    anchor at all): a general comment on the chapter as a whole. It is anchored
    to the Title paragraph at the very top of the docx (pandoc writes that from
    the frontmatter `title:`); a chapter with no title gets the first paragraph
    of the body instead. Several such blocks can sit anywhere in the .md -- the
    position of the block does not matter.
  * body comment: the quoted phrase in the paragraph the block follows. If the
    phrase can't be found (or the block is marked "approximate position") the
    whole paragraph is the anchor.
  * `on [^key]`: the footnote's reference marker in the body text (Word cannot
    show a comment inside a footnote -- same rule as comments.lua). The key is
    mapped to a footnote number by reading the source file(s), the way
    fnref.lua does (PANDOC_STATE.input_files, pandoc >= 2.17). A block that sits
    inside a footnote's own text needs no key.

Comment ids start at 9000 so they never collide with comments.lua's.
Place this filter after comments.lua and before citeproc.
]]

-- In a UTF-8 locale macOS counts the byte A0 as a space, so Lua's %s would cut Greek letters such as Π in half
os.setlocale("C")

local commentmode = "clean"
local counter = 0

local function warn(msg) io.stderr:write("review-comments.lua: " .. msg .. "\n") end

-------------------------------------------------------------------- parsing

local function audience_ok(audience)
  if commentmode == "internal" then return true end          -- everything
  if commentmode == "author" then return audience == "author" end
  return false
end

local function parse_review(b)
  if b.t ~= "RawBlock" or b.format ~= "html" then return nil end
  local body = b.text:match("^%s*<!%-%-%s*(REVIEW.-)%s*%-%->%s*$")
  if not body then return nil end
  local audience = "internal"
  if body:match("^REVIEW%-AUTHOR%f[%A]") then
    audience = "author"
    body = body:gsub("^REVIEW%-AUTHOR", "REVIEW", 1)
  end
  if not audience_ok(audience) then return nil end
  local lines = {}
  for line in (body .. "\n"):gmatch("(.-)\n") do lines[#lines + 1] = line end
  local header = lines[1]
  local thread = { messages = {}, approximate = header:find("approximate position", 1, true) ~= nil }
  thread.note_key = header:match("^REVIEW%s+on%s+%[%^([^%]%s]+)%]")
  thread.top = header:match("^REVIEW%s+at%s+top%s*$") ~= nil
    or header:match("^REVIEW%s+anchored%s+to:%s*top%s*$") ~= nil
    or header:match("^REVIEW%s*$") ~= nil
  local phrase, occ = header:match('anchored to:%s*"(.*)"%s*%((%d+)%)%s*$')
  if not phrase then phrase = header:match('anchored to:%s*"(.*)"%s*$') end
  thread.occ = tonumber(occ) or 1   -- "(2)": the second time the words occur in the paragraph
  if phrase then
    phrase = phrase:gsub("%.%.%.$", ""):gsub("…$", ""):gsub("%s+", " ")
    thread.phrase = phrase
  end
  local current
  for i = 2, #lines do
    local line = lines[i]
    -- `- **Name** (date) [RESOLVED]: text` -- the flag extract_comments.py writes
    -- for a comment Word marked resolved; strip it, remember it.
    local line2, nres = line:gsub("%)%s*%[[Rr][Ee][Ss][Oo][Ll][Vv][Ee][Dd]%]%s*:", "):", 1)
    local indent, who, when, text = line2:match("^(%s*)%- %*%*(.-)%*%*%s*%(([^)]*)%)%s*:%s*(.*)$")
    if who then
      current = { author = who, date = when, text = text, reply = #indent > 0, resolved = nres > 0 }
      thread.messages[#thread.messages + 1] = current
    elseif current then
      current.text = current.text .. "\n" .. line:gsub("^%s%s", "")
    end
  end
  if #thread.messages == 0 then return nil end
  -- a resolved first message resolves the whole thread, as in Word
  if thread.messages[1].resolved then
    for _, m in ipairs(thread.messages) do m.resolved = true end
  end
  if thread.approximate then
    thread.messages[1].text = "[approximate position: its paragraph is no longer in the text] " .. thread.messages[1].text
  end
  return thread
end

-- Lists in a comment. Pandoc writes a comment as ONE paragraph of inlines, so a list can't be a real list there:
-- each item becomes a line starting with a marker (U+E000, nesting level, glyph, U+E001). thread_comments.py
-- (run on every docx build) turns each marked line into its own paragraph with a hanging indent, glyph, tab.
local MARK_OPEN, MARK_CLOSE = "\u{E000}", "\u{E001}"
local GLYPHS = { "\u{2022}", "\u{2013}", "\u{25E6}" }       -- bullet, en dash, white bullet

local function list_lines(list, level, out)
  local ordered = list.t == "OrderedList"
  local n = ordered and (list.start or 1) or 0
  for _, item in ipairs(list.content) do
    local glyph = ordered and (tostring(n) .. ".") or GLYPHS[math.min(level + 1, #GLYPHS)]
    n = n + 1
    if #out > 0 then out[#out + 1] = pandoc.LineBreak() end
    out[#out + 1] = pandoc.Str(MARK_OPEN .. tostring(level) .. glyph .. MARK_CLOSE)
    local first = true
    for _, b in ipairs(item) do
      if b.t == "BulletList" or b.t == "OrderedList" then
        list_lines(b, level + 1, out)
      elseif b.t == "Para" or b.t == "Plain" then
        if not first then out[#out + 1] = pandoc.LineBreak() end
        for _, il in ipairs(b.content) do out[#out + 1] = il end
        first = false
      else
        if not first then out[#out + 1] = pandoc.LineBreak() end
        out[#out + 1] = pandoc.Str(pandoc.utils.stringify(b))
        first = false
      end
    end
  end
end

local function comment_inlines(text)
  local out = {}
  local blocks = pandoc.read(text, "markdown+smart").blocks
  for i, blk in ipairs(blocks) do
    local is_list = blk.t == "BulletList" or blk.t == "OrderedList"
    -- a list's first item brings its own line break, so one is enough before it (= one blank line)
    if i > 1 then
      out[#out + 1] = pandoc.LineBreak()
      if not is_list then out[#out + 1] = pandoc.LineBreak() end
    end
    if blk.t == "Para" or blk.t == "Plain" then
      for _, il in ipairs(blk.content) do out[#out + 1] = il end
    elseif is_list then
      list_lines(blk, 0, out)
    else
      out[#out + 1] = pandoc.Str(pandoc.utils.stringify(blk))
    end
  end
  -- single newlines inside a comment become visible line breaks
  local final = {}
  for _, il in ipairs(out) do
    final[#final + 1] = (il.t == "SoftBreak") and pandoc.LineBreak() or il
  end
  return final
end

-- Returns {start_spans, end_spans} for a thread (one comment per message).
-- End markers are in the SAME order as the starts (not nested): that is how Word
-- writes a thread, and Word relies on it to group the replies under their parent.
local function make_spans(thread)
  local starts, ends = {}, {}
  for _, m in ipairs(thread.messages) do
    counter = counter + 1
    local id = tostring(9000 + counter)
    local text = m.reply and ("Reply: " .. m.text) or m.text
    -- marker read (and removed) by thread_comments.py, which sets Word's "resolved" flag
    if m.resolved then text = "{{resolved}} " .. text end
    starts[#starts + 1] = pandoc.Span(comment_inlines(text), pandoc.Attr("", { "comment-start" },
      { id = id, author = m.author, date = m.date }))
    ends[#ends + 1] = pandoc.Span({}, pandoc.Attr("", { "comment-end" }, { id = id }))
  end
  return starts, ends
end

-------------------------------------------------------------- phrase anchoring

local FOLD = { ["’"] = "'", ["‘"] = "'", ["“"] = '"', ["”"] = '"', ["–"] = "-", ["—"] = "-",
               ["\u{a0}"] = " " }
local function fold(s)
  s = s:gsub("[\xC2-\xF4][\x80-\xBF]*", function(ch) return FOLD[ch] end)
  -- ASCII letters only: string.lower works byte by byte and, in some locales, changes bytes inside Greek letters
  return (s:gsub("[A-Z]", function(c) return string.char(c:byte() + 32) end))
end

local function inline_text(el)
  local t = el.t
  if t == "Str" then return el.text end
  if t == "Space" or t == "SoftBreak" or t == "LineBreak" then return " " end
  if t == "Note" then return "" end
  -- comment markers already inserted for an earlier thread take no space
  if t == "Span" and (el.classes:includes("comment-start") or el.classes:includes("comment-end")) then
    return ""
  end
  return pandoc.utils.stringify(el)
end

local function char_len(s) return utf8.len(s) or #s end

local function split_at(inlines, k)
  local out, pos = {}, 0
  for _, el in ipairs(inlines) do
    local len = char_len(fold(inline_text(el)))
    if el.t == "Str" and pos < k and k < pos + len then
      local cut = utf8.offset(el.text, k - pos + 1)
      if cut then
        out[#out + 1] = pandoc.Str(el.text:sub(1, cut - 1))
        out[#out + 1] = pandoc.Str(el.text:sub(cut))
      else
        out[#out + 1] = el
      end
    else
      out[#out + 1] = el
    end
    pos = pos + len
  end
  return out
end

local function find_range(inlines, phrase, occ)
  local parts = {}
  for _, el in ipairs(inlines) do parts[#parts + 1] = fold(inline_text(el)) end
  local full = table.concat(parts)
  local needle = fold(phrase)
  if needle == "" then return nil end
  local bs = full:find(needle, 1, true)
  if not bs then return nil end
  for _ = 2, (occ or 1) do
    local nb = full:find(needle, bs + 1, true)
    if not nb then break end
    bs = nb
  end
  local cs = (utf8.len(full, 1, bs - 1) or (bs - 1))
  return cs, cs + char_len(needle)
end

local function anchor_inlines(inlines, thread)
  local starts, ends = make_spans(thread)
  local list = {}
  for _, el in ipairs(inlines) do list[#list + 1] = el end
  local s_idx, e_idx = 1, #list
  local placed = false
  if thread.phrase and not thread.approximate then
    local cs, ce = find_range(list, thread.phrase, thread.occ)
    if cs then
      list = split_at(split_at(list, ce), cs)
      local pos, si, ei = 0, nil, nil
      for i, el in ipairs(list) do
        local len = char_len(fold(inline_text(el)))
        if not si and pos <= cs and cs < pos + len then si = i end
        if not ei and pos < ce and ce <= pos + len then ei = i end
        pos = pos + len
      end
      if si and ei and si <= ei then s_idx, e_idx = si, ei; placed = true end
    end
  end
  -- Fallback (same rule as the app's anchors.py): the phrase is gone, so anchor on the
  -- paragraph's LAST WORD rather than the whole paragraph.
  if not placed then
    for i = #list, 1, -1 do
      local el = list[i]
      if el.t == "Str" and el.text:find("[%w\128-\255]") then s_idx, e_idx = i, i; break end
    end
    if thread.phrase and not thread.approximate then
      warn('phrase not found, comment by ' .. thread.messages[1].author .. ' put on the last word: "' .. thread.phrase .. '"')
    end
  end
  local out = {}
  for i, el in ipairs(list) do
    if i == s_idx then for _, s in ipairs(starts) do out[#out + 1] = s end end
    out[#out + 1] = el
    if i == e_idx then for _, e in ipairs(ends) do out[#out + 1] = e end end
  end
  return out
end

-- Attach a thread to the last text-bearing block inside `b`. Returns ok.
local function attach(b, thread)
  local t = b.t
  if t == "Para" or t == "Plain" or t == "Header" then
    if #b.content == 0 then return false end
    b.content = anchor_inlines(b.content, thread)
    return true
  elseif t == "BlockQuote" or t == "Div" then
    local c = b.content
    return #c > 0 and attach(c[#c], thread)
  elseif t == "BulletList" or t == "OrderedList" then
    local items = b.content
    local last = items[#items]
    return last ~= nil and #last > 0 and attach(last[#last], thread)
  end
  return false
end

-- First text-bearing block, depth first (for general comments when there is no title).
local function attach_first(blocks, thread)
  for _, b in ipairs(blocks) do
    local t = b.t
    if t == "Para" or t == "Plain" or t == "Header" then
      if #b.content > 0 then
        b.content = anchor_inlines(b.content, thread)
        return true
      end
    elseif t == "BlockQuote" or t == "Div" then
      if attach_first(b.content, thread) then return true end
    elseif t == "BulletList" or t == "OrderedList" then
      for _, item in ipairs(b.content) do
        if attach_first(item, thread) then return true end
      end
    end
  end
  return false
end

local function title_inlines(t)
  if t == nil then return nil end
  if type(t) == "string" then return { pandoc.Str(t) } end
  if type(t) == "table" then
    if t.t == "MetaInlines" then t = t.c or t end
    local out = {}
    for _, x in ipairs(t) do out[#out + 1] = x end
    if #out > 0 then return out end
  end
  return nil
end

------------------------------------------------------------------- footnotes

local function read_sources()
  local parts = {}
  local files = PANDOC_STATE and PANDOC_STATE.input_files or {}
  for _, path in ipairs(files) do
    local f = io.open(path, "r")
    if f then parts[#parts + 1] = f:read("a"); f:close() end
  end
  return table.concat(parts, "\n")
end

local function order_of_references(text)
  text = text:gsub("<!%-%-.-%-%->", "")
  text = text:gsub("\n```.-\n```", "\n")
  local keys, seen, pos = {}, {}, 1
  while true do
    local s, e, key = text:find("%[%^([^%]%s]+)%]", pos)
    if not s then break end
    local is_def = (s == 1 or text:sub(s - 1, s - 1) == "\n") and text:sub(e + 1, e + 1) == ":"
    if not is_def and not seen[key] then seen[key] = true; keys[#keys + 1] = key end
    pos = e + 1
  end
  return keys
end

------------------------------------------------------------------------ main

local pending_by_key = {}
local top_threads = {}

local function process(blocks)
  local out = {}
  for _, b in ipairs(blocks) do
    local thread = parse_review(b)
    if thread then
      if thread.top then
        top_threads[#top_threads + 1] = thread
      elseif thread.note_key then
        local list = pending_by_key[thread.note_key] or {}
        list[#list + 1] = thread
        pending_by_key[thread.note_key] = list
      else
        local prev = out[#out]
        -- the words may be in an earlier block of the same section (a heading above the paragraph the comment follows)
        if prev and thread.phrase and not thread.approximate then
          local function holds(x)
            if not (x.t == "Para" or x.t == "Plain" or x.t == "Header") then return false end
            local l = {}
            for _, el in ipairs(x.content) do l[#l + 1] = el end
            return find_range(l, thread.phrase, thread.occ) ~= nil
          end
          if not holds(prev) then
            for j = #out - 1, 1, -1 do
              if holds(out[j]) then prev = out[j]; break end
            end
          end
        end
        local ok = false
        if prev then ok = attach(prev, thread) end
        if not ok then warn("no paragraph to anchor a REVIEW comment by " .. thread.messages[1].author) end
      end
    else
      local t = b.t
      if t == "Div" or t == "BlockQuote" then
        b.content = process(b.content)
      elseif t == "BulletList" or t == "OrderedList" then
        local items = {}
        for _, item in ipairs(b.content) do items[#items + 1] = process(item) end
        b.content = items
      end
      out[#out + 1] = b
    end
  end
  return out
end

local function wrap_note(note, threads)
  local all_starts, all_ends = {}, {}
  for _, th in ipairs(threads) do
    local s, e = make_spans(th)
    for _, x in ipairs(s) do all_starts[#all_starts + 1] = x end
    for _, x in ipairs(e) do all_ends[#all_ends + 1] = x end
  end
  local result = {}
  for _, x in ipairs(all_starts) do result[#result + 1] = x end
  result[#result + 1] = note
  for _, x in ipairs(all_ends) do result[#result + 1] = x end
  return result
end

function Pandoc(doc)
  if doc.meta.commentmode then commentmode = pandoc.utils.stringify(doc.meta.commentmode) end
  if FORMAT ~= "docx" or (commentmode ~= "internal" and commentmode ~= "author") then return nil end

  -- 1. REVIEW blocks that sit inside a footnote's own text: anchor on that note.
  doc.blocks = pandoc.walk_block(pandoc.Div(doc.blocks), {
    Note = function(note)
      local kept, threads = {}, {}
      for _, b in ipairs(note.content) do
        local th = parse_review(b)
        if th then threads[#threads + 1] = th else kept[#kept + 1] = b end
      end
      if #threads == 0 then return nil end
      note.content = kept
      return wrap_note(note, threads)
    end
  }).content

  -- 2. Everything else: attach to the preceding paragraph, or queue by footnote key.
  doc.blocks = process(doc.blocks)

  -- 2b. General comments ("at top"): the Title paragraph, else the first body paragraph.
  if #top_threads > 0 then
    local inl = title_inlines(doc.meta.title)
    if inl then
      local out, tail = {}, {}
      for _, th in ipairs(top_threads) do
        local st, en = make_spans(th)
        for _, x in ipairs(st) do out[#out + 1] = x end
        for _, x in ipairs(en) do tail[#tail + 1] = x end
      end
      for _, x in ipairs(inl) do out[#out + 1] = x end
      for _, x in ipairs(tail) do out[#out + 1] = x end
      doc.meta.title = out
    else
      for _, th in ipairs(top_threads) do
        if not attach_first(doc.blocks, th) then
          warn("no text to anchor a general REVIEW comment by " .. th.messages[1].author)
        end
      end
    end
  end

  -- 3. Queued footnote comments: find the n-th note via the source's reference order.
  if next(pending_by_key) ~= nil then
    local keys = order_of_references(read_sources())
    local index = {}
    for i, k in ipairs(keys) do index[k] = i end
    local n = 0
    doc.blocks = pandoc.walk_block(pandoc.Div(doc.blocks), {
      Note = function(note)
        n = n + 1
        local key = keys[n]
        local threads = key and pending_by_key[key]
        if not threads then return nil end
        pending_by_key[key] = nil
        return wrap_note(note, threads)
      end
    }).content
    for key in pairs(pending_by_key) do
      warn("could not place the REVIEW comment on footnote [^" .. key .. "] " ..
           "(needs pandoc >= 2.17 reading the .md file directly, not stdin)")
    end
  end
  return doc
end
