--[[
Centered paragraphs. In the markdown, wrap the paragraph in a fenced div:

    ::: center
    Scientists
    :::

(`::: {.center}` and the older `::: {custom-style="Centered"}` mean the same.)

  - docx: the paragraph gets the "Centered" paragraph style
    (style/build_reference_docx.py)
  - PDF/LaTeX: wrapped in a center environment
  - anything else: plain text-align style on the div

`make ingest` / `make import` add and remove the wrapper from centered Word
paragraphs (see README, "Centered paragraphs"). Place this filter before
first-paragraph.lua.
]]

local function is_center(div)
  for _, c in ipairs(div.classes) do
    if c == "center" then return true end
  end
  return div.attributes["custom-style"] == "Centered"
end

-- header pieces that chapter-header.lua builds for the PDF; each is a LaTeX environment of the
-- same name (style/preamble.tex)
local ENVS = { "affilline", "affillinemid", "chaptermeta", "abstractbox", "provisionalbox", "tocpart", "tocshort", "tocshortu", "tocformal", "tocformalu", "chaptersubtitle", "chapterbyline" }

local function env_of(div)
  for _, c in ipairs(div.classes) do
    for _, e in ipairs(ENVS) do
      if c == e then return e end
    end
  end
  return nil
end

function Div(div)
  local env = env_of(div)
  if env and FORMAT:match("latex") then
    local out = { pandoc.RawBlock("latex", "\\begin{" .. env .. "}") }
    for _, b in ipairs(div.content) do table.insert(out, b) end
    table.insert(out, pandoc.RawBlock("latex", "\\end{" .. env .. "}"))
    return out
  end
  if not is_center(div) then return nil end
  if FORMAT:match("docx") then
    local classes = {}
    for _, c in ipairs(div.classes) do
      if c ~= "center" then table.insert(classes, c) end
    end
    div.classes = classes
    div.attributes["custom-style"] = "Centered"
    return div
  elseif FORMAT:match("latex") then
    local out = { pandoc.RawBlock("latex", "\\begin{centeredpar}") }
    for _, b in ipairs(div.content) do table.insert(out, b) end
    table.insert(out, pandoc.RawBlock("latex", "\\end{centeredpar}"))
    return out
  elseif FORMAT:match("html") then
    div.attributes["style"] = "text-align: center;"
    return div
  end
  return nil
end
