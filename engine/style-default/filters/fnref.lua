-- fnref.lua: refer to a footnote by its markdown name; get its number at build time.
--
--   Some claim.[^boysstones] Later claim.[^later]
--
--   [^fairleybrooks]: Fairley-Brooks 2017, 12--14.
--   [^later]: See earlier n. [6](#fn-boysstones).
--
-- `[N](#fn-KEY)` becomes the number of footnote `[^KEY]` in the output (docx,
-- PDF, HTML alike). N is only a placeholder so the markdown stays readable and
-- matches what a reviewer sees in Word; it is replaced at build time.
-- The bracketed-span spelling `[N]{#fn-KEY}` (an id instead of a link target)
-- is accepted too, so either way of writing it works.
--
-- Pandoc drops footnote names when it parses, so the names are read from the
-- source file(s) themselves (PANDOC_STATE.input_files, pandoc >= 2.17) and the
-- numbers are checked against the footnotes pandoc actually produced.
-- Pandoc numbers footnotes in order of reference, which is the order used here.
-- Inline notes (^[like this]) have no name; using them makes the check below
-- warn, since they would shift the numbering.
local numbers = {}

local function warn(msg) io.stderr:write("fnref.lua: " .. msg .. "\n") end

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
  text = text:gsub("<!%-%-.-%-%->", "")           -- HTML comments (REVIEW blocks etc.)
  text = text:gsub("\n```.-\n```", "\n")          -- fenced code
  local keys, seen, pos = {}, {}, 1
  while true do
    local s, e, key = text:find("%[%^([^%]%s]+)%]", pos)
    if not s then break end
    local is_definition = (s == 1 or text:sub(s - 1, s - 1) == "\n") and text:sub(e + 1, e + 1) == ":"
    if not is_definition and not seen[key] then
      seen[key] = true
      keys[#keys + 1] = key
    end
    pos = e + 1
  end
  return keys
end

function Pandoc(doc)
  local n_notes = 0
  pandoc.walk_block(pandoc.Div(doc.blocks), { Note = function() n_notes = n_notes + 1 end })

  local uses_fnref = false
  pandoc.walk_block(pandoc.Div(doc.blocks), {
    Link = function(l) if l.target:match("^#fn%-") then uses_fnref = true end end,
    Span = function(sp) if sp.identifier:match("^fn%-") then uses_fnref = true end end
  })
  if not uses_fnref then return nil end

  local keys = order_of_references(read_sources())
  if #keys ~= n_notes then
    warn(string.format("found %d named footnote reference(s) in the source but pandoc produced %d " ..
      "footnote(s) (inline ^[notes] or reading from stdin?); numbers may be wrong", #keys, n_notes))
  end
  for i, key in ipairs(keys) do numbers[key] = i end

  local function resolve(key, what)
    if numbers[key] then return pandoc.Str(tostring(numbers[key])) end
    warn("no footnote named [^" .. key .. "] for " .. what)
    return pandoc.Str("??")
  end
  doc.blocks = pandoc.walk_block(pandoc.Div(doc.blocks), {
    Link = function(l)
      local key = l.target:match("^#fn%-(.+)$")
      if key then return resolve(key, "link " .. l.target) end
    end,
    Span = function(sp)
      local key = sp.identifier:match("^fn%-(.+)$")
      if key then return resolve(key, "span #" .. sp.identifier) end
    end
  }).content
  return doc
end
