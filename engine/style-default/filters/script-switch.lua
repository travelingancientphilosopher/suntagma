--[[
script-switch.lua

XeLaTeX + polyglossia don't auto-detect script mid-paragraph: raw Greek,
Arabic, Hebrew or Syriac Unicode text sitting in an otherwise-English
paragraph renders in the English body font (which lacks those glyphs)
unless it's explicitly wrapped in \textgreek{}, \textarabic{},
\texthebrew{} or \textsyriac{}. This filter does that wrapping
automatically by scanning each Str element's codepoints and inserting
the right polyglossia command around each non-Latin run.

Only runs when FORMAT == "latex" (i.e. building the PDF); docx and other
outputs are untouched, since Word substitutes fonts per-script on its
own without any equivalent markup needed.

Known limitation: this switches the FONT for each script run, which is
what fixes "missing character" PDF build failures. It does not attempt
full bidi visual reordering beyond what polyglossia's bidi package
already provides for text inside these commands -- for a chapter with
substantial connected Arabic/Hebrew/Syriac prose (not just an inline
citation or a few words), read the compiled PDF and confirm word order
looks right, and flag it if not; this has only been tested on short
runs.
]]

local SCRIPT_RANGES = {
  { lo = 0x0370, hi = 0x03FF, script = "greek" },
  { lo = 0x1F00, hi = 0x1FFF, script = "greek" }, -- polytonic extensions
  { lo = 0x0590, hi = 0x05FF, script = "hebrew" },
  { lo = 0x0600, hi = 0x06FF, script = "arabic" },
  { lo = 0x0750, hi = 0x077F, script = "arabic" }, -- Arabic Supplement
  { lo = 0xFB50, hi = 0xFDFF, script = "arabic" }, -- Arabic Presentation Forms-A
  { lo = 0xFE70, hi = 0xFEFF, script = "arabic" }, -- Arabic Presentation Forms-B
  { lo = 0x0700, hi = 0x074F, script = "syriac" },
}

local WRAP_CMD = {
  greek = "textgreek",
  hebrew = "texthebrew",
  arabic = "textarabic",
  syriac = "textsyriac",
}

local function script_of(codepoint)
  for _, r in ipairs(SCRIPT_RANGES) do
    if codepoint >= r.lo and codepoint <= r.hi then
      return r.script
    end
  end
  return "latin"
end

local function split_runs(s)
  -- Returns a list of {script=, text=} runs. Whitespace/punctuation
  -- stays attached to the run it's adjacent to on the "latin" side by
  -- default, which is a minor simplification but reads fine in
  -- practice for short inline phrases (citations, single terms).
  local runs = {}
  local current_script, buf = nil, {}
  for _, cp in utf8.codes(s) do
    local sc = script_of(cp)
    if sc ~= current_script then
      if current_script ~= nil then
        table.insert(runs, { script = current_script, text = table.concat(buf) })
      end
      current_script, buf = sc, {}
    end
    table.insert(buf, utf8.char(cp))
  end
  if current_script ~= nil then
    table.insert(runs, { script = current_script, text = table.concat(buf) })
  end
  return runs
end

-- Word: the same runs get a language (w:lang), so Word leaves Greek, Arabic, Hebrew and Syriac words out of
-- English spell-checking. Words marked by hand ([...]{lang=grc}) already carry one; pandoc writes that itself.
local DOCX_LANG = { greek = "grc", hebrew = "he", arabic = "ar", syriac = "syr" }
local IS_DOCX = FORMAT:match("docx") ~= nil

function Str(el)
  if FORMAT ~= "latex" and not IS_DOCX then
    return nil
  end
  local text = el.text
  -- Fast path: pure ASCII, by far the common case, skip the UTF-8 walk.
  if text:match("^[\32-\126]*$") then
    return nil
  end

  local runs = split_runs(text)
  if #runs <= 1 and runs[1] and runs[1].script == "latin" then
    return nil
  end

  local result = {}
  if IS_DOCX then
    for _, run in ipairs(runs) do
      if run.script == "latin" then table.insert(result, pandoc.Str(run.text))
      else table.insert(result, pandoc.Span({ pandoc.Str(run.text) }, pandoc.Attr("", {}, { { "lang", DOCX_LANG[run.script] } }))) end
    end
    return result
  end
  for _, run in ipairs(runs) do
    if run.script == "latin" then
      table.insert(result, pandoc.Str(run.text))
    else
      local cmd = WRAP_CMD[run.script]
      table.insert(result, pandoc.RawInline("latex", "\\" .. cmd .. "{"))
      table.insert(result, pandoc.Str(run.text))
      table.insert(result, pandoc.RawInline("latex", "}"))
    end
  end
  return result
end

-- Words marked by hand as Greek ([...]{lang=grc} or lang=el): in the PDF, Str() above has already put their Greek
-- letters in \textgreek{...}; pandoc's own \foreignlanguage{ancientgreek} around that names a language the preamble
-- does not load, so the mark is dropped there and only the words stay. Word keeps it (w:lang).
local function greek_span(el)
  local l = el.attributes["lang"]
  if l and (l == "grc" or l:match("^el")) then
    local keep = {}
    for k, v in pairs(el.attributes) do if k ~= "lang" then keep[#keep + 1] = { k, v } end end
    if #el.classes == 0 and el.identifier == "" and #keep == 0 then return el.content end
    return pandoc.Span(el.content, pandoc.Attr(el.identifier, el.classes, keep))
  end
  return nil
end

-- Underlined text: pandoc 3 writes LaTeX `\ul{x}` (soul), and soul chokes on the \textgreek{...} wrappers Str() puts
-- around Greek inside it ("Argument of \textgreek has an extra }" -- e.g. an underlined word in a Greek quotation).
-- Plain \underline{} copes with them. PDF only; the Word output keeps its underline. Pandoc 3 reads
-- [x]{.underline} as an Underline element (function Underline), older pandoc leaves it a Span with that class.
local function underlined(content)
  local out = { pandoc.RawInline("latex", "\\underline{") }
  for _, x in ipairs(content) do table.insert(out, x) end
  table.insert(out, pandoc.RawInline("latex", "}"))
  return out
end

function Underline(el)
  if FORMAT ~= "latex" then
    return nil
  end
  return underlined(el.content)
end

function Span(el)
  if FORMAT ~= "latex" then
    return nil
  end
  local g = greek_span(el)
  if g then return g end
  for _, c in ipairs(el.classes) do
    if c == "underline" then
      return underlined(el.content)
    end
  end
  return nil
end
