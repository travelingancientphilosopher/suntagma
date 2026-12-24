--[[
typedbib.lua --- set a TYPED bibliography (plain paragraphs under a "Bibliography" /
"References" heading, as authors send them) in the same single-spaced, hanging-indent
look as a generated one.

Generated bibliographies (citeproc's #refs div) already get the "Bibliography" style
in docx; typed ones are ordinary body paragraphs (1.5 spaced, indented), which looks
wrong. This filter wraps every plain paragraph between such a heading and the next
heading of the same or a higher level:
  docx  -> Div custom-style="Bibliography"   (style/reference.docx: single, hanging 0.63cm, no space between entries)
  latex -> \begin{typedbib} ... \end{typedbib} (style/preamble.tex)
Lists, tables and divs (e.g. the #refs div) are left alone.

Headings counted as bibliography headings (case-insensitive, trailing colon ignored):
bibliography, references, works cited, sources, primary sources, secondary sources,
select bibliography, abbreviations and editions (add more in HEADINGS below).
Must run BEFORE first-paragraph.lua.
]]

local HEADINGS = {
  ["bibliography"] = true, ["references"] = true, ["works cited"] = true,
  ["sources"] = true, ["primary sources"] = true, ["secondary sources"] = true,
  ["select bibliography"] = true, ["literature"] = true,
}

local function is_bib_heading(h)
  local s = pandoc.utils.stringify(h):lower():gsub("[:%s]+$", ""):gsub("^%s+", "")
  return HEADINGS[s] == true
end

local function process(blocks)
  local fmt_docx = FORMAT:match("docx")
  local fmt_latex = FORMAT:match("latex")
  if not (fmt_docx or fmt_latex) then return nil end
  local out, level, run = {}, nil, nil

  local function flush()
    if run and #run > 0 then
      if fmt_docx then
        for _, p in ipairs(run) do
          table.insert(out, pandoc.Div(p, pandoc.Attr("", {}, {{"custom-style", "Bibliography"}})))
        end
      else
        table.insert(out, pandoc.RawBlock("latex", "\\begin{typedbib}"))
        for _, p in ipairs(run) do table.insert(out, p) end
        table.insert(out, pandoc.RawBlock("latex", "\\end{typedbib}"))
      end
    end
    run = nil
  end

  for _, b in ipairs(blocks) do
    if b.t == "Header" then
      flush()
      if is_bib_heading(b) then
        level = b.level
      elseif level and b.level <= level then
        level = nil
      end
      table.insert(out, b)
      if level then run = {} end
    elseif level and (b.t == "Para" or b.t == "Plain") then
      run = run or {}
      table.insert(run, b)
    elseif level and b.t == "RawBlock" then
      -- review comments etc.: keep in place without breaking the run
      flush(); table.insert(out, b); run = {}
    else
      flush()
      table.insert(out, b)
      if level then run = {} end
    end
  end
  flush()
  return out
end

function Pandoc(doc)
  local blocks = process(doc.blocks)
  if blocks then doc.blocks = blocks; return doc end
end
