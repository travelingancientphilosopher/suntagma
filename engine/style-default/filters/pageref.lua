-- pageref.lua: refer to the PAGE a passage lands on; the page number is filled in by Word / LaTeX.
--
--   []{#pg-sect}The first paragraph of the section ...
--   ... the last paragraph of the section.[]{#pg-sect-end}
--
--   See p. [xxx](#pg-sect), and pp. [xxx](#pgs-sect) for the whole discussion.
--
-- Anchors   `[]{#pg-KEY}` is an empty span: a zero-width marker at that point of the text.
--           A heading needs no span: `[xxx](#pg-<heading-id>)` anchors itself to the heading.
-- Pages     `[x](#pg-KEY)`   -> the page where `[]{#pg-KEY}` sits.
-- Ranges    `[x](#pgs-KEY)`  -> "first--last": the page of `[]{#pg-KEY}` to the page of `[]{#pg-KEY-end}`.
--           Add `-M pageref-collapse=true` to print one page ("5", not "5--5") when both fall on
--           the same page (Word: nested IF field, EXPERIMENTAL; LaTeX: refcount package).
-- With label `[x](#pp-KEY)` -> "p. 5" when the range falls on one page, "pp. 5--7" when it spans
--           several: the prefix and the page(s) in one go, so write `see [pp. xxx](#pp-KEY)`.
--           The prefixes are `-M pageref-p="p."` and `-M pageref-pp="pp."`.
-- Output    docx   : Word bookmarks + PAGEREF fields. The text you wrote in [..] is the placeholder
--                    shown until Word updates fields: select all (Cmd/Ctrl+A) and press F9.
--                    `-M pageref-dirty=true` also flags the fields so Word offers to update on open.
--           latex  : \label / \pageref (xelatex re-runs by itself until they settle).
--           others : the placeholder text (HTML etc. have no pages).
-- The page numbers are those of the Word / PDF layout you are looking at, not of the published
-- book: the typesetter's proofs will need these references redone.
--
-- Keys must be unique in the document (and across an assembled volume); duplicates are warned about.

local function parse_target(t)
  local k = t:match("^#pgs%-(.+)$")
  if k then return "pgs", k end
  k = t:match("^#pg%-(.+)$")
  if k then return "pg", k end
  k = t:match("^#pp%-(.+)$")
  if k then return "pp", k end
  return nil
end

local function warn(msg) io.stderr:write("pageref.lua: " .. msg .. "\n") end

local is_docx  = FORMAT:match("docx") ~= nil
local is_latex = FORMAT:match("latex") ~= nil or FORMAT:match("beamer") ~= nil

local function truthy(v)
  if v == nil then return false end
  if type(v) == "boolean" then return v end
  local s = pandoc.utils.stringify(v):lower()
  return s == "true" or s == "yes" or s == "1"
end

-- ---------------------------------------------------------------- names

local function hash8(s)
  local h = 5381
  for i = 1, #s do h = (h * 33 + s:byte(i)) % 4294967296 end
  return string.format("%08x", h)
end

-- Word bookmark names: letters, digits and underscores, at most 40 characters, not starting with "_"
-- (those are Word's hidden bookmarks).
local function bm_name(key)
  local n = "pg_" .. key:gsub("[^%w]", "_")
  if #n > 40 then n = n:sub(1, 31) .. "_" .. hash8(key) end
  return n
end

local function label_name(key) return "pg:" .. key:gsub("[^%w:%-]", "-") end

-- ---------------------------------------------------------------- docx pieces

local function esc(s) return (s:gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;")) end

local bm_id = 100000
local function bookmark(key)
  bm_id = bm_id + 1
  return string.format('<w:bookmarkStart w:id="%d" w:name="%s"/><w:bookmarkEnd w:id="%d"/>', bm_id, bm_name(key), bm_id)
end

local dirty_attr = ""
local function fbegin() return '<w:r><w:fldChar w:fldCharType="begin"' .. dirty_attr .. '/></w:r>' end
local function fsep()   return '<w:r><w:fldChar w:fldCharType="separate"/></w:r>' end
local function fend()   return '<w:r><w:fldChar w:fldCharType="end"/></w:r>' end
local function instr(t) return '<w:r><w:instrText xml:space="preserve">' .. esc(t) .. '</w:instrText></w:r>' end
local function text(t)  return '<w:r><w:t xml:space="preserve">' .. esc(t) .. '</w:t></w:r>' end

local function pageref_field(key, shown)
  return fbegin() .. instr(" PAGEREF " .. bm_name(key) .. " \\h ") .. fsep() .. text(shown) .. fend()
end

local EN = "\u{2013}"

local function docx_page(key, shown)
  return pageref_field(key, shown)
end

local function docx_range(a, b, shown1, shown2, collapse)
  if not collapse then
    return pageref_field(a, shown1) .. text(EN) .. pageref_field(b, shown2)
  end
  -- { IF { PAGEREF a } = { PAGEREF b } "{ PAGEREF a }" "{ PAGEREF a }-{ PAGEREF b }" }
  return fbegin() .. instr(" IF ")
    .. pageref_field(a, shown1) .. instr(" = ") .. pageref_field(b, shown2)
    .. instr(' "') .. pageref_field(a, shown1) .. instr('" "')
    .. pageref_field(a, shown1) .. instr(EN) .. pageref_field(b, shown2) .. instr('" ')
    .. fsep() .. text(shown1 .. EN .. shown2) .. fend()
end

-- { IF { PAGEREF a } = { PAGEREF b } "p.~{ PAGEREF a }" "pp.~{ PAGEREF a }-{ PAGEREF b }" }
local NBSP = "\u{00A0}"
local function docx_pp(a, b, shown, p1, pp)
  return fbegin() .. instr(" IF ")
    .. pageref_field(a, "0") .. instr(" = ") .. pageref_field(b, "0")
    .. instr(' "' .. p1 .. NBSP) .. pageref_field(a, "0")
    .. instr('" "' .. pp .. NBSP) .. pageref_field(a, "0") .. instr(EN) .. pageref_field(b, "0") .. instr('" ')
    .. fsep() .. text(shown) .. fend()
end

-- ---------------------------------------------------------------- the filter

local function split_placeholder(s)
  local a, b = s:match("^%s*(.-)%s*[%-\u{2013}\u{2014}]+%s*(.-)%s*$")
  if a and a ~= "" and b and b ~= "" then return a, b end
  if s == "" then s = "0" end
  return s, s
end

function Pandoc(doc)
  -- pass 1: what is anchored, what is referred to, which headings exist
  local anchors, refs, headings, dup = {}, {}, {}, {}
  local any = false
  doc:walk({
    Span = function(sp)
      local key = sp.identifier:match("^pg%-(.+)$")
      if key and #sp.content == 0 then
        if anchors[key] then dup[key] = true end
        anchors[key] = true
        any = true
      end
    end,
    Link = function(l)
      local kind, key = parse_target(l.target)
      if kind then
        refs[#refs + 1] = { kind = kind, key = key }
        any = true
      end
    end,
    Header = function(h) headings[h.identifier] = true end,
  })
  if not any then return nil end

  for key in pairs(dup) do warn("anchor [#pg-" .. key .. "] appears more than once; only the first will be found") end

  local collapse = truthy(doc.meta["pageref-collapse"])
  local p_word  = doc.meta["pageref-p"]  and pandoc.utils.stringify(doc.meta["pageref-p"])  or "p."
  local pp_word = doc.meta["pageref-pp"] and pandoc.utils.stringify(doc.meta["pageref-pp"]) or "pp."
  local uses_refcount = collapse
  if truthy(doc.meta["pageref-dirty"]) then dirty_attr = ' w:dirty="true"' end

  -- headings that are referred to without an explicit span get an anchor of their own
  local heading_anchor = {}
  local function need(key)
    if not anchors[key] and headings[key] then heading_anchor[key] = true end
  end
  for _, r in ipairs(refs) do
    need(r.key)
    if r.kind ~= "pg" then need(r.key .. "-end") end
  end

  local function anchor_inline(key)
    if is_docx then return pandoc.RawInline("openxml", bookmark(key)) end
    if is_latex then return pandoc.RawInline("latex", "\\label{" .. label_name(key) .. "}") end
    return nil
  end

  local function known(key) return anchors[key] or heading_anchor[key] end

  local out = doc:walk({
    Span = function(sp)
      local key = sp.identifier:match("^pg%-(.+)$")
      if key and #sp.content == 0 then
        return anchor_inline(key) or sp      -- other formats keep the (invisible) id
      end
    end,
    Header = function(h)
      if heading_anchor[h.identifier] then
        local a = anchor_inline(h.identifier)
        if a then
          if is_latex then return { h, pandoc.Para({ a }) } end      -- \\label after a \\section, not inside its title
          table.insert(h.content, 1, a)
          return h
        end
      end
    end,
    Link = function(l)
      local kind, key = parse_target(l.target)
      if not kind then return nil end
      local shown = pandoc.utils.stringify(l.content)
      local s1, s2 = split_placeholder(shown)
      local a, b = key, key .. "-end"
      if kind ~= "pg" and not (known(a) and known(b)) then
        warn(string.format("range [%s] needs both []{#pg-%s} and []{#pg-%s}; showing %s", l.target, a, b,
          known(a) and "the first page only" or "??"))
        kind = "pg"
      end
      if not known(a) then
        warn("no anchor []{#pg-" .. a .. "} (or heading #" .. a .. ") for " .. l.target)
        return pandoc.Str("??")
      end
      if kind == "pp" then
        if is_docx then return pandoc.RawInline("openxml", docx_pp(a, b, shown ~= "" and shown or "p. 0", p_word, pp_word)) end
        if is_latex then
          uses_refcount = true
          local pr = function(k) return "\\pageref{" .. label_name(k) .. "}" end
          return pandoc.RawInline("latex", string.format(
            "\\ifnum\\getpagerefnumber{%s}=\\getpagerefnumber{%s}%s~%s\\else %s~%s--%s\\fi{}",
            label_name(a), label_name(b), p_word, pr(a), pp_word, pr(a), pr(b)))
        end
        return pandoc.Str(shown ~= "" and shown or "p. 0")
      end
      if is_docx then
        if kind == "pgs" then return pandoc.RawInline("openxml", docx_range(a, b, s1, s2, collapse)) end
        return pandoc.RawInline("openxml", docx_page(a, shown ~= "" and shown or "0"))
      elseif is_latex then
        local pr = function(k) return "\\pageref{" .. label_name(k) .. "}" end
        if kind == "pgs" then
          if collapse then
            return pandoc.RawInline("latex", string.format(
              "\\ifnum\\getpagerefnumber{%s}=\\getpagerefnumber{%s}%s\\else %s--%s\\fi{}",
              label_name(a), label_name(b), pr(a), pr(a), pr(b)))
          end
          return pandoc.RawInline("latex", pr(a) .. "--" .. pr(b))
        end
        return pandoc.RawInline("latex", pr(a))
      else
        return pandoc.Str(shown ~= "" and shown or "0")
      end
    end,
  })

  if is_latex and uses_refcount then
    local hi = out.meta["header-includes"]
    local add = pandoc.MetaBlocks({ pandoc.RawBlock("latex", "\\usepackage{refcount}") })
    if hi == nil then
      out.meta["header-includes"] = pandoc.MetaList({ add })
    elseif hi.t == "MetaList" then
      hi[#hi + 1] = add
    else
      out.meta["header-includes"] = pandoc.MetaList({ hi, add })
    end
  end
  return out
end
