--[[
Standard typographic convention: the paragraph immediately following a
heading, or following a block quotation, is set flush, with no first-line
indent; every subsequent paragraph in that section keeps the normal indent.
An indent only signals "new paragraph, same train of thought", which isn't
needed right after a heading or a quote resuming the surrounding prose.

Pandoc's docx writer puts all ordinary running paragraphs on "Body Text"
uniformly (see style/build_reference_docx.py) and doesn't itself special-
case either position, even though it defines a "First Paragraph" style for
exactly the after-heading case. This filter closes that gap for docx output
only (FORMAT check): it walks the block list and re-styles the first
Para/Plain block that immediately follows

  - a Header -> "First Paragraph" (no indent; no extra space -- the
    heading's own space-after already separates it), or
  - a genuine BlockQuote, or the tail end of a list-style passage already
    unwrapped by blockquote-indent.lua (a Div with a "List Level *"
    custom-style -- that filter must run before this one) -> "After Quote"
    (no indent, plus a bit more breathing room above than the ordinary 1.5
    line spacing gives, so the quote doesn't read as run straight into the
    next paragraph)

  - a Table -> "After Table" (no indent, plus space above, so the text does
    not run up against the table's last row)

and says "Body Text" on every other running paragraph. That has to be said:
pandoc has a "First Paragraph" of its own, for the first paragraph after a
heading, quote, table or list that carries no style yet. Styling only the
first one here handed pandoc's to the second, which then lost its indent.
]]

local function is_quote_like(block)
  if block.t == "BlockQuote" then
    return true
  end
  if block.t == "Div" then
    local style = block.attr.attributes["custom-style"]
    if style and style:match("^List Level") then
      return true
    end
  end
  return false
end

-- The chapter's title block (made by chapter-header.lua) sits in front of the first body paragraph: it
-- must not use up the "right after a heading" window, so the opening paragraph of a chapter that starts
-- with text (no heading) is set flush too.
local HEAD_STYLES = { ["Author"] = true, ["Affiliation"] = true, ["Chapter Meta"] = true,
                      ["Abstract Title"] = true, ["Abstract"] = true }

local function body_text(block)
  return pandoc.Div(block, pandoc.Attr("", {}, {{"custom-style", "Body Text"}}))
end

-- the running paragraphs inside a div without a style of its own (a language, a tracked change)
local function plain_div(div)
  if div.attr.attributes["custom-style"] or div.identifier == "contents" or div.identifier:match("^refs") then return div end
  local out = pandoc.Blocks({})
  for _, b in ipairs(div.content) do
    out:insert(b.t == "Para" and body_text(b) or b.t == "Div" and plain_div(b) or b)
  end
  div.content = out
  return div
end

local function process(blocks)
  local out = {}
  local pending_style = "First Paragraph"
  for _, block in ipairs(blocks) do
    if block.t == "Div" and block.attr.attributes["custom-style"]
       and HEAD_STYLES[block.attr.attributes["custom-style"]] then
      table.insert(out, block)                       -- title block: leaves pending_style as it is
    elseif block.t == "Header" then
      table.insert(out, block)
      pending_style = "First Paragraph"
    elseif is_quote_like(block) then
      table.insert(out, block)
      pending_style = "After Quote"
    elseif block.t == "Table" then
      table.insert(out, block)
      pending_style = "After Table"
    elseif block.t == "RawBlock" then
      -- REVIEW-comment HTML blocks (and similar) land here between a
      -- heading/quote and the paragraph that logically follows it -- the
      -- docx writer drops raw HTML entirely, so they're invisible in the
      -- output, but they're still a block in this list. Pass through
      -- without touching pending_style so it survives to the next real
      -- paragraph.
      table.insert(out, block)
    elseif pending_style and (block.t == "Para" or block.t == "Plain") then
      local attr = pandoc.Attr("", {}, {{"custom-style", pending_style}})
      table.insert(out, pandoc.Div(block, attr))
      pending_style = nil
    else
      -- Any other block (list, div, ...) ends the "right after"
      -- window even if it's not itself a paragraph.
      if block.t == "Para" then block = body_text(block)
      elseif block.t == "Div" then block = plain_div(block) end
      table.insert(out, block)
      pending_style = nil
    end
  end
  return out
end

-- PDF: the same convention. A paragraph right after a block quotation or a table is set flush
-- left (\\noindent), and after a table it also gets a little space above it.
local function process_latex(blocks)
  local out = {}
  local pending = nil
  local lead = true          -- still in front of the chapter's first real block
  local depth = 0            -- inside a \\begin{...}...\\end{...} (affilline, abstractbox, ...: centered.lua / the Div writer flatten them)
  for _, block in ipairs(blocks) do
    if lead and block.t == "RawBlock" then
      local _, nb = block.text:gsub("\\begin%{", "")
      local _, ne = block.text:gsub("\\end%{", "")
      depth = depth + nb - ne
      table.insert(out, block)
    elseif lead and depth > 0 then
      table.insert(out, block)
    elseif lead and (block.t == "Para" or block.t == "Plain") then
      lead = false
      block.content:insert(1, pandoc.RawInline("latex", "\\noindent "))
      table.insert(out, block)
    elseif block.t == "Table" or block.t == "BlockQuote" then
      lead = false
      table.insert(out, block)
      pending = block.t
    elseif block.t == "RawBlock" then
      table.insert(out, block)
    elseif pending and (block.t == "Para" or block.t == "Plain") then
      lead = false
      if pending == "Table" then
        table.insert(out, pandoc.RawBlock("latex", "\\vspace{8pt}"))
      end
      block.content:insert(1, pandoc.RawInline("latex", "\\noindent "))
      table.insert(out, block)
      pending = nil
    else
      lead = false
      table.insert(out, block)
      pending = nil
    end
  end
  return out
end

function Pandoc(doc)
  if FORMAT:match("latex") then
    doc.blocks = process_latex(doc.blocks)
    return doc
  end
  if not FORMAT:match("docx") then
    return nil
  end
  doc.blocks = process(doc.blocks)
  return doc
end
