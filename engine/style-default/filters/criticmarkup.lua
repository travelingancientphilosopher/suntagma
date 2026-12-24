--[[
criticmarkup.lua

Suggestions written in CriticMarkup -- {++added++}, {--deleted--}, {~~old~>new~~}, each optionally signed
right after with {>>@Name 2026-12-05<<} -- as the editor's Suggest mode saves them.

Pandoc's Markdown reader does not know CriticMarkup (and +smart turns "--" into a dash), so this filter reads the
input files again, turns every suggestion into a [text]{.critic-ins} / [text]{.critic-del} span and parses the result
once more (the document's metadata, from the command line too, is kept). Then:

  - Word (docx): each suggestion becomes a real Word tracked change (w:ins / w:del) with its author and date,
    for the author or co-editor to accept or reject in Word. Formatting inside a suggestion is not kept.
  - every other format (the PDF): an open suggestion is not yet part of the text, so the text is printed as it was
    (deleted words kept, added words left out).

An addition or deletion that runs over several paragraphs counts as one per paragraph (CriticMarkup cannot hold a
paragraph break). A plain comment {>>...<<} becomes a Word comment in Word and is left out of every other format.
Highlights {==...==} are not touched. List this filter FIRST in a defaults
file: it replaces the document, so filters before it would be undone.
]]

local FROM = "markdown+smart+footnotes+fenced_divs+bracketed_spans+mark"
local counter = 9000
local TODAY = os.date("!%Y-%m-%dT%H:%M:%SZ")

local function read_inputs()
  local files = PANDOC_STATE and PANDOC_STATE.input_files or {}
  local parts = {}
  for _, f in ipairs(files) do
    if f == "-" then return nil end
    local h = io.open(f, "r")
    if not h then return nil end
    table.insert(parts, h:read("a"))
    h:close()
  end
  if #parts == 0 then return nil end
  return table.concat(parts, "\n\n")
end

local function attrs(sig)
  if not sig or sig == "" then return "" end
  local who, date = sig:match("^@%s*(.-)%s*(%d%d%d%d%-%d%d%-%d%d)%s*$")
  if not who then who = sig:match("^@%s*(.-)%s*$") end
  local a = ""
  if who and who ~= "" then a = a .. ' author="' .. who:gsub('"', "'") .. '"' end
  if date then a = a .. ' date="' .. date .. '"' end
  return a
end

local function span(text, cls, a)
  local lead, core, trail = text:match("^(%s*)(.-)(%s*)$")
  if core == "" then
    -- only spaces: they count as added (kept in Word) or deleted (kept in the PDF) text all the same
    return cls == "critic-del" and text or ""
  end
  return lead .. "[" .. core .. "]{." .. cls .. a .. "}" .. trail
end

-- {++A\n\nB++}{>>@sig<<} -> {++A++}{>>@sig<<}\n\n{++B++}{>>@sig<<} (critic.py split_paragraphs does the same)
local function split_paragraphs(src)
  for _, mk in ipairs({ "++", "--" }) do
    local open_, close_ = "{" .. mk, mk .. "}"
    local out, pos = {}, 1
    while true do
      local a = src:find(open_, pos, true)
      if not a then break end
      local b = src:find(close_, a + 3, true)
      if not b then break end
      local body = src:sub(a + 3, b - 1)
      local after = b + 3
      local sig = src:match("^{>>@[^<]*<<}", after) or ""
      table.insert(out, src:sub(pos, a - 1))
      if body:find("\n[ \t]*\n") and not body:find("{++", 1, true) and not body:find("{--", 1, true) and not body:find("{~~", 1, true) then
        local parts, i = {}, 1
        while true do
          local s1, e1 = body:find("\n[ \t]*\n%s*", i)
          local piece = body:sub(i, (s1 or 0) - 1)
          if not s1 then piece = body:sub(i) end
          local pre, core = piece:match("^(#+[ \t]+)(.*)$")
          if not pre then pre, core = piece:match("^([%-%*%+][ \t]+)(.*)$") end
          if not pre or #parts == 0 then pre, core = "", piece end
          table.insert(parts, pre .. (core:find("%S") and (open_ .. core .. close_ .. sig) or core))
          if not s1 then break end
          table.insert(parts, body:sub(s1, e1))
          i = e1 + 1
        end
        table.insert(out, table.concat(parts))
      else
        table.insert(out, open_ .. body .. close_ .. sig)
      end
      pos = after + #sig
    end
    table.insert(out, src:sub(pos))
    src = table.concat(out)
  end
  return src
end

-- a plain comment {>>why<<}: one span, a Word comment in Word (resolve), gone elsewhere
local function comment(text)
  text = text:gsub("\n%s*\n", " "):gsub("^%s+", ""):gsub("%s+$", "")
  if text == "" then return "" end
  return "[" .. text:gsub("([%[%]\\])", "\\%1") .. "]{.critic-com}"
end

local function convert(src)
  src = split_paragraphs(src)
  -- a whole heading suggested away, {--## Words--}: a heading with its words deleted. Added, {++## Words++}: in Word a
  -- heading with its words added; elsewhere (not part of the text yet) no heading at all
  src = ("\n" .. src):gsub("\n{(%p%p)(#+[ \t]+)([^\n]-)(%p%p)}([^\n]*)", function(o, hs, words, c, rest)
    if o ~= c or (o ~= "--" and o ~= "++") or words:find("[{}]") then return nil end
    if o == "++" and FORMAT ~= "docx" then return "\n" end
    return "\n" .. hs .. "{" .. o .. words .. o .. "}" .. rest
  end):sub(2)
  src = src:gsub("{~~(#+[ \t]+)([^\n]-)~>(#+[ \t]+)([^\n]-)~~}", function(a, o, b, n)   -- a renamed heading
    if a == b then return a .. "{~~" .. o .. "~>" .. n .. "~~}" end
  end)
  local function sub(old, new, sig)
    local a = attrs(sig)
    return span(old, "critic-del", a) .. span(new, "critic-ins", a)
  end
  -- signed first, then unsigned
  -- signed first; [^{}] so that a match cannot start at an earlier, unsigned suggestion and run on to this one
  src = src:gsub("{~~([^{}]-)~>([^{}]-)~~}{>>(@[^<]-)<<}", function(o, n, s) return sub(o, n, s) end)
  src = src:gsub("{%+%+([^{}]-)%+%+}{>>(@[^<]-)<<}", function(n, s) return sub("", n, s) end)
  src = src:gsub("{%-%-([^{}]-)%-%-}{>>(@[^<]-)<<}", function(o, s) return sub(o, "", s) end)
  src = src:gsub("{~~(.-)~>(.-)~~}", function(o, n) return sub(o, n, "") end)
  src = src:gsub("{%+%+(.-)%+%+}", function(n) return sub("", n, "") end)
  src = src:gsub("{%-%-(.-)%-%-}", function(o) return sub(o, "", "") end)
  src = src:gsub("{>>([^@].-)<<}", comment)
  return src
end

local function esc(s)
  return (s:gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;"))
end

local function tracked(el, ins)
  counter = counter + 1
  local who = el.attributes["author"] or "Suggestion"
  local date = el.attributes["date"]
  date = date and (date .. "T00:00:00Z") or TODAY
  local text = esc(pandoc.utils.stringify(el.content))
  if ins then
    return pandoc.RawInline("openxml", string.format(
      '<w:ins w:id="%d" w:author="%s" w:date="%s"><w:r><w:t xml:space="preserve">%s</w:t></w:r></w:ins>',
      counter, esc(who), date, text))
  end
  return pandoc.RawInline("openxml", string.format(
    '<w:del w:id="%d" w:author="%s" w:date="%s"><w:r><w:delText xml:space="preserve">%s</w:delText></w:r></w:del>',
    counter, esc(who), date, text))
end

local function resolve(el)
  if el.classes:includes("critic-com") then
    if FORMAT ~= "docx" then return {} end
    counter = counter + 1
    local id = tostring(counter)
    return { pandoc.Span(el.content, pandoc.Attr("", { "comment-start" }, { id = id, author = "Comment", date = TODAY })),
             pandoc.Span({}, pandoc.Attr("", { "comment-end" }, { id = id })) }
  end
  local ins, del = el.classes:includes("critic-ins"), el.classes:includes("critic-del")
  if not (ins or del) then return nil end
  if FORMAT == "docx" then return tracked(el, ins) end
  if ins then return {} end
  return el.content
end

function Pandoc(doc)
  local src = read_inputs()
  if not src or not (src:find("{++", 1, true) or src:find("{--", 1, true) or src:find("{~~", 1, true) or src:find("{>>", 1, true)) then
    return nil
  end
  local new = pandoc.read(convert(src), FROM, PANDOC_READER_OPTIONS)
  new.meta = doc.meta
  return new:walk({ Span = resolve })
end
