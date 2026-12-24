--[[
==Highlighted== and ~~struck-out~~ text in the LaTeX PDF. Pandoc writes them with the soul package (\hl, \st), which
takes the text apart letter by letter: it stops the build at Greek, Arabic or Hebrew, a citation, a link, a note, a
subscript or an invisible character inside them ("Reconstruction failed", "Argument of \textgreek has an extra }"), and
silently leaves out letters beyond Western European ones (ā, ṣ, ʿ), dashes and closing quotation marks.

So soul only gets plain text. Any other highlight is set in dark gold, any other strike-out is drawn word by word.
Runs after script-switch.lua, whose \textgreek{...} wrappers it has to see. The LaTeX PDF only: Typst and Word need none
of this. scripts/export/page_setup.py adds this file to the builds of projects whose own defaults do not list it.
]]
if FORMAT ~= "latex" then return {} end

local PLAIN = { Str = true, Space = true, SoftBreak = true, Emph = true, Strong = true, SmallCaps = true }

-- zero-width spaces, joiners and byte order marks, often pasted in unseen
local INVISIBLE = { [0x200B] = true, [0x200C] = true, [0x200D] = true, [0x2060] = true, [0xFEFF] = true, [0xAD] = true }

local function visible(s)
  local out = {}
  for _, cp in utf8.codes(s.text) do if not INVISIBLE[cp] then out[#out + 1] = utf8.char(cp) end end
  return pandoc.Str(table.concat(out))
end

local function plain(inlines)
  for _, x in ipairs(inlines) do
    if not PLAIN[x.t] then return false end
    if x.t == "Str" then
      for _, cp in utf8.codes(x.text) do if cp > 0xFF then return false end end
    elseif x.content and not plain(x.content) then
      return false
    end
  end
  return true
end

local function raw(s) return pandoc.RawInline("latex", s) end

local function gold(inlines)
  local out = pandoc.Inlines({ raw("{\\color[HTML]{9A5B00}") })
  out:extend(inlines)
  out:insert(raw("}"))
  return out
end

local function is_mark(el) return el.t == "Span" and el.classes:includes("mark") end

-- a line through each word; the words stay separate, so lines still break between them
local STRIKE = "{\\setbox0=\\hbox{"
local STRUCK = "}\\leavevmode\\rlap{\\rule[0.5ex]{\\wd0}{0.4pt}}\\box0}"
local CONTAINER = { Emph = true, Strong = true, SmallCaps = true, Cite = true, Link = true, Span = true, Quoted = true,
                    Underline = true, Strikeout = true, Superscript = true, Subscript = true }
local function strike(inlines)
  local out, word = pandoc.Inlines({}), pandoc.Inlines({})
  local function flush()
    if #word > 0 then
      out:insert(raw(STRIKE)); out:extend(word); out:insert(raw(STRUCK))
      word = pandoc.Inlines({})
    end
  end
  for _, x in ipairs(inlines) do
    if CONTAINER[x.t] then
      flush()
      local inner = strike(x.content)
      if is_mark(x) then out:extend(gold(inner))
      elseif x.t == "Strikeout" then out:extend(inner)
      else x.content = inner; out:insert(x) end
    elseif x.t == "Space" or x.t == "SoftBreak" or x.t == "LineBreak" or x.t == "Note" then
      flush(); out:insert(x)
    else
      word:insert(x)
    end
  end
  flush()
  return out
end

-- from the outside in: an inner highlight or strike-out is dealt with by the one around it
return { {
  traverse = "topdown",
  Span = function(el)
    if not is_mark(el) then return nil end
    el = el:walk({ Str = visible })
    if plain(el.content) then return el, false end
    return gold(el.content)
  end,
  Strikeout = function(el)
    el = el:walk({ Str = visible })
    if plain(el.content) then return el, false end
    return strike(el.content), false
  end,
} }
