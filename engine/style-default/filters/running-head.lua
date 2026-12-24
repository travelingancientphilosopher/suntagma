--[[
The running head as project.yaml `page: running-head:` asks for it. page_setup.py puts this filter into the build TWICE:
before chapter-header.lua, where the title and the authors are still in the metadata and the text is worked out, and as
the last one, where it is handed to the format. It is read from the engine, so projects with an older chapter-header.lua
of their own have it too.

    ve-running-head: author-title (as chapter-header.lua has it) | title | author | own | none
    ve-running-head-text: the words, for `own`
    ve-running-head-place: left | center | right          (Word only: the PDFs have it from page_setup.py)

The names and the shortened title follow running_head() in chapter-header.lua: change them in both.
]]
local str = pandoc.utils.stringify
local SENTINEL, PLACE = "§RUNHEAD§", "§RHPLACE§"
local CHARS = 75                       -- the whole head stays on one line
local STOP = {}
for w in ("a an the of in on at to for from and or with by as between"):gmatch("%S+") do STOP[w] = true end

local function text_of(v) return v ~= nil and str(v) or "" end
local function length(s) return utf8.len(s) or #s end

local function last_name(full)
  local words = {}
  for w in full:gmatch("%S+") do words[#words + 1] = w end
  if #words == 0 then return "" end
  local i = #words
  while i > 1 and words[i - 1]:match("^%l") and not words[i - 1]:match("%.$") do i = i - 1 end   -- van der, von, de ...
  return table.concat(words, " ", i)
end

local function authors(meta)
  if text_of(meta["running-author"]) ~= "" then return str(meta["running-author"]) end
  local raw, names = meta.author, {}
  if raw == nil then return "" end
  if pandoc.utils.type(raw) ~= "List" then raw = { raw } end
  for _, a in ipairs(raw) do
    local name = pandoc.utils.type(a) == "table" and a.name or a
    names[#names + 1] = last_name(str(name))
  end
  if #names > 2 then return names[1] .. " et al." end
  return table.concat(names, " and ")
end

local function short_title(meta, room)
  for _, k in ipairs({ "short-title", "running-title" }) do
    if text_of(meta[k]) ~= "" then return str(meta[k]) end
  end
  local out, used, cut = {}, 0, false
  for w in text_of(meta.title):gmatch("%S+") do
    if w ~= "//" then                   -- a line break in the printed title
      local add = length(w) + (#out > 0 and 1 or 0)
      if #out > 0 and used + add > room then cut = true; break end
      used = used + add
      out[#out + 1] = (w:gsub(":$", ""))
      if w:match("[:?!]$") then break end
    end
  end
  while #out > 1 and STOP[(out[#out]:lower():gsub("%p", ""))] do out[#out] = nil; cut = true end
  return (table.concat(out, " "):gsub("[,;]+$", "")) .. (cut and "…" or "")
end

local function work_out(meta)
  local how = text_of(meta["ve-running-head"])
  if how == "none" then return "" end
  if how == "own" and text_of(meta["ve-running-head-text"]) ~= "" then return str(meta["ve-running-head-text"]) end
  if meta.title == nil then return nil end                       -- nothing to say: as the text has it
  local who = how ~= "title" and authors(meta) or ""
  if how == "author" and who ~= "" then return who end
  local what = short_title(meta, CHARS - (who ~= "" and length(who) + 2 or 0))
  local t = who ~= "" and what ~= "" and who .. ": " .. what or who .. what
  return (t:gsub("\u{00A0}", " "):gsub("\u{202F}", " "):gsub("\u{2009}", " "))
end

function Pandoc(doc)
  local meta = doc.meta
  if meta["ve-runhead-ready"] == nil then                        -- the first time
    local t = work_out(meta)
    meta["ve-runhead"] = t and pandoc.MetaInlines({ pandoc.Str(t) }) or nil
    meta["ve-runhead-ready"] = true
    return doc
  end
  local t, place = meta["ve-runhead"] and str(meta["ve-runhead"]), text_of(meta["ve-running-head-place"])
  for _, k in ipairs({ "ve-running-head", "ve-running-head-text", "ve-running-head-place", "ve-runhead-ready" }) do meta[k] = nil end
  if FORMAT == "typst" then                                      -- house.typst prints ve-runhead
    if t == "" then meta["ve-runhead"] = nil end
    return doc
  end
  meta["ve-runhead"] = nil
  if t == nil then return doc end
  if FORMAT == "docx" then                                       -- running_head.py makes the header from it
    meta.subject = t ~= "" and pandoc.MetaString(SENTINEL .. t) or nil
    if t ~= "" and (place == "left" or place == "right") then
      meta.description = pandoc.MetaString(PLACE .. place .. "§" .. text_of(meta.description))
    end
  elseif FORMAT == "latex" then                                  -- the first one is the paper's own (chapter-header.lua)
    local tex = pandoc.write(pandoc.Pandoc({ pandoc.Plain({ pandoc.Str(t) }) }), "latex"):gsub("%s+$", "")
    for _, b in ipairs(doc.blocks) do
      if b.t == "RawBlock" and b.text:find("\\renewcommand{\\chaprunhead}", 1, true) then
        b.text = b.text:gsub("\\renewcommand{\\chaprunhead}%b{}", function() return "\\renewcommand{\\chaprunhead}{" .. tex .. "}" end, 1)
        break
      end
    end
  end
  return doc
end
