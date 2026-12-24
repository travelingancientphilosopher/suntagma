--[[
track-changes.lua

Converts the .tracked-ins / .tracked-del markup produced by
scripts/export/build_tracked_md.py into real Word tracked changes (w:ins /
w:del OOXML elements) when building to docx -- opens in Word with
genuine Accept/Reject-able tracked changes, not colored text.

Unlike comments.lua's .comment-start/.comment-end classes (which pandoc's
docx writer has built-in support for), there is no built-in pandoc
mechanism for authoring w:ins/w:del, so this filter builds the raw OOXML
itself and passes it through as a RawInline/RawBlock of format
"openxml", which pandoc's docx writer emits verbatim into the document
body -- the same passthrough mechanism used for things like forcing a
page break from a filter.

Handles both:
  - inline spans:  [changed words]{.tracked-ins}  /  {.tracked-del}
    (from word-level diffs within a single changed paragraph)
  - fenced divs:   ::: {.tracked-ins} ... :::  /  {.tracked-del}
    (from whole-paragraph/block-level insert or delete -- works for
    any block type: heading, table, list, plain paragraph)

For non-docx output (the PDF reviewer build): a tracked-ins span/div is
unwrapped to its plain content (it's part of the current text, so a
clean build should show it normally); a tracked-del span/div is dropped
entirely (it's been removed, so a clean build should never show it).
This mirrors how comments.lua already degrades gracefully outside docx.

Every change gets a fresh numeric w:id (required, must be unique in the
document) and today's date; author is fixed as "pipeline" since these
are generated diffs, not something a specific person typed -- Word will
still group/color them as one distinct "reviewer" in its UI.

Two things this filter must NOT do to a whole-block (Div) tracked
change, both learned from a real build that broke:

  - Wrap a Table block in raw-OOXML <w:p><w:ins>/<w:del> paragraph
    markup. A table is a <w:tbl>, not a run inside a <w:p> -- treating
    it as paragraph text is invalid OOXML, and in practice produced a
    document where the table didn't render and content after it went
    missing too. Table blocks (and, for the same reason, list blocks,
    which would otherwise lose their bullet/number structure when
    stringified to plain text) are left as ordinary blocks -- not
    natively tracked -- with a bold marker paragraph in front flagging
    the insertion/deletion for the human reviewer.
  - Stringify a block or span that contains an existing comments.lua
    comment-start/comment-end pair. pandoc.utils.stringify() discards
    all Span structure, which is exactly what comments.lua's native
    Word-comment mechanism depends on surviving to the docx writer --
    once content becomes a RawBlock/RawInline of our own hand-built
    OOXML, pandoc's writer never sees those Span nodes and the comment
    is silently lost.

    Only the comment-start/comment-end Span nodes THEMSELVES have to
    stay as literal pandoc AST for this -- pandoc's docx writer just
    walks a block's inline list in order, emitting whatever it finds
    (including our RawInline openxml runs) and wrapping the actual
    <w:commentRangeStart>/<w:commentRangeEnd> markers around wherever
    those two Span nodes land. So a paragraph/span containing a comment
    is split (tracked_inlines()) into runs around those two marker
    nodes: every other run -- including the comment's own highlighted
    anchor text -- still becomes a real w:ins/w:del; only the marker
    Spans pass through untouched. This is what makes a paragraph with
    an editorial comment on unrelated text still get fully native,
    granular tracked changes elsewhere in the same paragraph, instead
    of falling back to non-native Underline/Strikeout for the whole
    thing.
]]

local counter = 0
local AUTHOR = "pipeline"
local DATE = os.date("!%Y-%m-%dT%H:%M:%SZ")

local function next_id()
  counter = counter + 1
  return tostring(counter)
end

local function is_docx()
  return FORMAT == "docx"
end

local function xml_escape(s)
  return s:gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;")
end

-- Render a list of Inlines to plain text for embedding in a single
-- w:t / w:delText run. Word will lose inline formatting (bold/italic)
-- WITHIN a tracked change under this approach -- see module docstring's
-- "known limitations" note in build_tracked_md.py; the surrounding
-- unchanged text keeps its formatting normally.
local function inlines_to_text(inlines)
  return pandoc.utils.stringify(pandoc.Span(inlines))
end

-- True if a Block, or a plain list of Inlines, contains a
-- comment-start/comment-end Span (the real-Word-comment markup
-- comments.lua builds for a kept .editorial/.to-author span). Such
-- content must reach the docx writer as ordinary Span nodes -- see the
-- module docstring -- so it's never a candidate for the raw-OOXML
-- stringify path below.
local function has_comment_span(x)
  local found = false
  local block = x
  if x.t == nil then
    block = pandoc.Plain(x) -- x is a bare list of Inlines
  end
  pandoc.walk_block(block, {
    Span = function(s)
      if s.classes:includes("comment-start") or s.classes:includes("comment-end") then
        found = true
      end
      return nil
    end,
  })
  return found
end

-- Non-native fallback marking for content that can't safely become raw
-- OOXML ins/del (see has_comment_span above): underline for an
-- insertion, strikeout for a deletion, applied without disturbing any
-- nested Span (so a comment inside survives to the writer normally).
-- Word won't offer Accept/Reject on this -- it's a visual flag only.
-- Used only for block types tracked_inlines' Para/Plain/Header handling
-- doesn't cover (e.g. a whole-block BlockQuote carrying a comment).
local function visually_mark(block, is_ins)
  local wrap = is_ins and pandoc.Underline or pandoc.Strikeout
  if block.t == "Para" then
    return pandoc.Para({ wrap(block.content) })
  elseif block.t == "Plain" then
    return pandoc.Plain({ wrap(block.content) })
  elseif block.t == "Header" then
    return pandoc.Header(block.level, { wrap(block.content) }, block.attr)
  else
    return block
  end
end

-- True for a block whose internal structure (table cells; list
-- bullets/numbers) would be destroyed by pandoc.utils.stringify()
-- turning it into flat run text -- see module docstring. These get the
-- marker-paragraph treatment like has_comment_span content, never the
-- raw-OOXML path.
local function is_structured_block(block)
  return block.t == "Table"
    or block.t == "BulletList"
    or block.t == "OrderedList"
    or block.t == "DefinitionList"
end

local function ins_openxml(text)
  return string.format(
    '<w:ins w:id="%s" w:author="%s" w:date="%s"><w:r><w:t xml:space="preserve">%s</w:t></w:r></w:ins>',
    next_id(), AUTHOR, DATE, xml_escape(text)
  )
end

local function del_openxml(text)
  return string.format(
    '<w:del w:id="%s" w:author="%s" w:date="%s"><w:r><w:delText xml:space="preserve">%s</w:delText></w:r></w:del>',
    next_id(), AUTHOR, DATE, xml_escape(text)
  )
end

-- Block-level (paragraph) ins/del needs the w:ins/w:del to wrap a full
-- paragraph's runs, which for our purposes (a whole plain-ish paragraph
-- swapped in or out wholesale) is simplest as one paragraph containing
-- one wrapped run of its full text.
--
-- Critically, this ALSO has to mark the paragraph MARK itself as
-- inserted/deleted, via <w:pPr><w:rPr><w:ins/w:del/></w:rPr></w:pPr> --
-- not just wrap the run content. Without it, Word only tracks the text;
-- the paragraph itself (its pilcrow) is untouched, so accepting a
-- deletion leaves an empty paragraph behind instead of removing the
-- paragraph entirely -- confirmed against a real build: every
-- whole-paragraph delete showed up as a blank line once accepted (or
-- once "No Markup" resolved the view), which is what looked like "lots
-- of white space" in Word. Each ins/del needs its own w:id, so this
-- takes two ids per block (one for the paragraph mark, one for the
-- run) rather than reusing next_id()'s result twice.
local function ins_openxml_block(text)
  local mark_id, run_id = next_id(), next_id()
  return string.format(
    '<w:p><w:pPr><w:rPr><w:ins w:id="%s" w:author="%s" w:date="%s"/></w:rPr></w:pPr>'
      .. '<w:ins w:id="%s" w:author="%s" w:date="%s"><w:r><w:t xml:space="preserve">%s</w:t></w:r></w:ins></w:p>',
    mark_id, AUTHOR, DATE, run_id, AUTHOR, DATE, xml_escape(text)
  )
end

local function del_openxml_block(text)
  local mark_id, run_id = next_id(), next_id()
  return string.format(
    '<w:p><w:pPr><w:rPr><w:del w:id="%s" w:author="%s" w:date="%s"/></w:rPr></w:pPr>'
      .. '<w:del w:id="%s" w:author="%s" w:date="%s"><w:r><w:delText xml:space="preserve">%s</w:delText></w:r></w:del></w:p>',
    mark_id, AUTHOR, DATE, run_id, AUTHOR, DATE, xml_escape(text)
  )
end

local function is_comment_marker(inline)
  return inline.t == "Span"
    and (inline.classes:includes("comment-start") or inline.classes:includes("comment-end"))
end

-- Convert a list of Inlines to real w:ins/w:del OOXML, except for any
-- comment-start/comment-end marker Span, which is passed through
-- untouched (see module docstring) -- everything else, including text
-- between the two markers, is still wrapped as a genuine tracked
-- change. Runs of non-marker inlines are merged into as few w:ins/w:del
-- elements as possible rather than one per token.
local function tracked_inlines(inlines, is_ins)
  local out = {}
  local buffer = {}
  local function flush()
    if #buffer == 0 then
      return
    end
    local text = inlines_to_text(buffer)
    if text:match("%S") then
      local xml = is_ins and ins_openxml(text) or del_openxml(text)
      table.insert(out, pandoc.RawInline("openxml", xml))
    end
    buffer = {}
  end
  for _, inline in ipairs(inlines) do
    if is_comment_marker(inline) then
      flush()
      table.insert(out, inline)
    else
      table.insert(buffer, inline)
    end
  end
  flush()
  return out
end

local function span_filter(el)
  local is_ins = el.classes:includes("tracked-ins")
  local is_del = el.classes:includes("tracked-del")
  if not (is_ins or is_del) then
    return nil
  end

  if not is_docx() then
    if is_del then
      return {}
    end
    return el.content -- tracked-ins: keep plain content
  end

  if has_comment_span(el.content) then
    return tracked_inlines(el.content, is_ins)
  end

  local text = inlines_to_text(el.content)
  local xml = is_ins and ins_openxml(text) or del_openxml(text)
  return pandoc.RawInline("openxml", xml)
end

local function div_filter(el)
  local is_ins = el.classes:includes("tracked-ins")
  local is_del = el.classes:includes("tracked-del")
  if not (is_ins or is_del) then
    return nil
  end

  if not is_docx() then
    if is_del then
      return {}
    end
    return el.content -- tracked-ins: keep plain content blocks
  end

  -- Flatten the div's block content to plain text per block (paragraph),
  -- and wrap each as its own tracked paragraph -- adequate for the
  -- plain-prose / whole-paragraph case this filter is meant to handle.
  -- Structured blocks (tables/lists) and anything carrying an existing
  -- comment can't safely go through that stringify+raw-OOXML path --
  -- see module docstring and is_structured_block/has_comment_span above.
  local out = {}
  for _, block in ipairs(el.content) do
    if is_structured_block(block) then
      local label = is_ins
        and "[pipeline -- inserted below, shown as a normal (untracked) block]"
        or "[pipeline -- deleted below, shown for review as a normal (untracked) block]"
      table.insert(out, pandoc.Para({ pandoc.Strong({ pandoc.Str(label) }) }))
      table.insert(out, block)
    elseif has_comment_span(block) and (block.t == "Para" or block.t == "Plain" or block.t == "Header") then
      -- Split around just the comment marker Span(s) so the rest of the
      -- paragraph still gets real, native w:ins/w:del -- see
      -- tracked_inlines() and the module docstring.
      local new_inlines = tracked_inlines(block.content, is_ins)
      if block.t == "Para" then
        table.insert(out, pandoc.Para(new_inlines))
      elseif block.t == "Plain" then
        table.insert(out, pandoc.Plain(new_inlines))
      else
        table.insert(out, pandoc.Header(block.level, new_inlines, block.attr))
      end
    elseif has_comment_span(block) then
      -- A block type tracked_inlines doesn't directly rebuild (e.g. a
      -- whole BlockQuote) -- fall back to non-native visual marking so
      -- the comment at least survives.
      table.insert(out, visually_mark(block, is_ins))
    else
      local text = pandoc.utils.stringify(block)
      if text:match("%S") then
        local xml = is_ins and ins_openxml_block(text) or del_openxml_block(text)
        table.insert(out, pandoc.RawBlock("openxml", xml))
      end
      -- else: block stringifies to nothing (e.g. a horizontal rule, or a
      -- raw-HTML comment block) -- no visible text to mark, so emit
      -- nothing rather than an empty, confusing w:ins/w:del bubble.
    end
  end
  return out
end

function Pandoc(doc)
  doc.blocks = pandoc.walk_block(pandoc.Div(doc.blocks), { Span = span_filter, Div = div_filter }).content
  return doc
end
