--[[
Nested blockquotes (`>`, `> >`) are the portable, format-agnostic way to
encode a two-level indented list in markdown: HTML nests <blockquote> tags
(each level adds the browser's default margin) and LaTeX nests `quote`
environments (each level compounds \leftskip), so both already show real,
increasing indentation per level with no filter needed.

docx is the exception: pandoc's docx writer maps *every* BlockQuote, at
every nesting depth, onto the single paragraph style "Block Text" -- so a
`> >` sub-item ends up with exactly the same indent as its `>` parent, and
the nesting is visually lost. This filter runs only for the docx target
(see style/defaults/docx.yaml and docx-tracked.yaml) and rewrites each
BlockQuote's own paragraphs to carry a depth-specific custom-style instead
-- "List Level 1" for the first level of quoting, "List Level 2" for a
second level nested inside it, and so on capped at 2 (deeper nesting is rare
in this volume; add more styles to style/build_reference_docx.py and a case
here if a chapter needs a third level). Those styles are defined in
style/reference.docx (single-spaced, no first-line indent, escalating
left-indent) -- see build_reference_docx.py's "Nested outline/structure
lists" comment for the full rationale.

The markdown source itself should stay as plain nested blockquotes; this
filter is the only thing that needs to know docx can't do that nesting on
its own.
]]

local function style_for_depth(depth)
  if depth <= 1 then
    return "List Level 1"
  end
  return "List Level 2"
end

-- Only a BlockQuote that itself directly contains another BlockQuote is
-- "list-style" content -- a genuine single-level quotation (a letter, a
-- testimonium) should keep pandoc's native "Block Text"/"Quote" styling
-- untouched, not get relabeled onto the list-level styles.
local function has_nested_blockquote(blocks)
  for _, b in ipairs(blocks) do
    if b.t == "BlockQuote" then
      return true
    end
  end
  return false
end

-- Recursively walk a block list, tracking blockquote-nesting depth.
-- Paragraphs/Plain blocks found *inside* a BlockQuote (depth > 0) are
-- unwrapped from the BlockQuote and rewrapped in a Div carrying the
-- depth's custom-style; anything at depth 0 (never inside a blockquote)
-- passes through untouched.
local function unwrap(blocks, depth)
  local out = {}
  for _, block in ipairs(blocks) do
    if block.t == "BlockQuote" then
      local inner = unwrap(block.content, depth + 1)
      for _, b in ipairs(inner) do
        table.insert(out, b)
      end
    elseif depth > 0 and (block.t == "Para" or block.t == "Plain") then
      local attr = pandoc.Attr("", {}, {{"custom-style", style_for_depth(depth)}})
      table.insert(out, pandoc.Div(block, attr))
    else
      table.insert(out, block)
    end
  end
  return out
end

local function process(blocks)
  local out = {}
  for _, block in ipairs(blocks) do
    if block.t == "BlockQuote" and has_nested_blockquote(block.content) then
      local inner = unwrap(block.content, 1)
      for _, b in ipairs(inner) do
        table.insert(out, b)
      end
    else
      table.insert(out, block)
    end
  end
  return out
end

function Pandoc(doc)
  if not FORMAT:match("docx") then
    return nil
  end
  doc.blocks = process(doc.blocks)
  return doc
end
