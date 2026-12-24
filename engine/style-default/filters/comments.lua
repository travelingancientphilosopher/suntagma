--[[
comments.lua

Implements the two-tier editorial-comment convention used across every
chapter's markdown source:

  Internal-only note (the editors only, never reaches the author):

    Diels's rationale for the split [is asserted rather than
    argued]{.editorial author="JG" date="2026-09-19" note="Needs a
    supporting citation -- check Hollis/Brandsma p. 45."}

  Note that should also go out to the author copy:

    the *Doxographi Graeci* section [compresses three separate
    moves into one paragraph]{.to-author author="AI" date="2026-09-10"
    note="Could you split this into two paragraphs, one per move?"}

Both are inline Spans with class "editorial" or "to-author", an
"author" attribute (initials), a "date", and the comment text itself in
a "note" attribute. The highlighted span content is the passage the
comment is anchored to.

Behaviour depends on two pandoc metadata variables set via -M on the
pandoc command line (see the Makefile):

  commentmode = internal | author | clean
    internal -> keep every comment (.editorial and .to-author alike)
    author   -> keep only .to-author comments; .editorial ones are
                stripped down to their plain highlighted text
    clean    -> strip ALL comment spans down to plain text (default if
                unset -- safe default for anything that isn't a
                docx-for-a-human build, e.g. the reviewer PDF)

  Only docx output actually turns a kept comment into a real Word
  comment (via pandoc's own .comment-start/.comment-end span
  convention). Any other output format that reaches this filter with
  commentmode=internal or author still only gets the plain highlighted
  text -- a PDF has no native comment mechanism worth the complexity
  here.

Word cannot display or interact with a comment anchored INSIDE a
footnote's own text (confirmed directly: pandoc's docx writer generates
perfectly valid commentRangeStart/commentRangeEnd/commentReference XML
inside footnotes.xml, but Word's UI silently refuses to show it -- a
long-documented Word limitation, not a pandoc bug). What editors
commonly do instead -- and what this filter does -- is anchor the
comment to the footnote's REFERENCE MARKER in the main body text (the
small superscript number), which Word handles perfectly normally, since
that's just an ordinary inline position in the main document, not inside
the footnote itself. So: a kept .editorial/.to-author span found inside
a footnote is stripped back to plain text right there (so the footnote
stays readable on its own), and the comment it carried is instead
wrapped around that footnote's reference marker in the main body. A
footnote with more than one flagged span (rare) has its comments
combined into one, rather than silently dropping all but one.
]]

local commentmode = "clean"
local counter = 0

local function is_docx()
  return FORMAT == "docx"
end

-- Extracts (author, date, note) from a kept .editorial/.to-author span,
-- for building either kind of comment below. Returns nil if this span
-- isn't a comment span, or isn't being kept under the current
-- commentmode (in which case the caller should just use el.content
-- as-is to strip the annotation down to plain text).
local function comment_info(el)
  local is_editorial = el.classes:includes("editorial")
  local is_to_author = el.classes:includes("to-author")
  if not (is_editorial or is_to_author) then
    return nil
  end

  local keep
  if commentmode == "internal" then
    keep = true
  elseif commentmode == "author" then
    keep = is_to_author
  else
    keep = false
  end

  if not keep or not is_docx() then
    return nil
  end

  return {
    author = el.attributes["author"] or "Editor",
    date = el.attributes["date"] or "",
    note = el.attributes["note"] or "",
  }
end

-- Main-body spans (outside any footnote): a kept comment wraps the
-- highlighted text itself in a real Word comment, in place.
local function span_filter(el)
  local info = comment_info(el)
  if info == nil then
    if el.classes:includes("editorial") or el.classes:includes("to-author") then
      return el.content -- not kept under this commentmode -- plain text
    end
    return nil -- not a comment span at all
  end

  counter = counter + 1
  local id = tostring(counter)
  local start_span = pandoc.Span(
    { pandoc.Str(info.note) },
    pandoc.Attr("", { "comment-start" }, { id = id, author = info.author, date = info.date })
  )
  local end_span = pandoc.Span({}, pandoc.Attr("", { "comment-end" }, { id = id }))
  local result = { start_span }
  for _, inline in ipairs(el.content) do
    table.insert(result, inline)
  end
  table.insert(result, end_span)
  return result
end

-- Footnote content: strip every editorial/to-author span down to plain
-- text (the footnote reads normally either way), collecting the info
-- from any that were actually kept so the caller can build ONE combined
-- real comment anchored at the footnote's reference marker instead.
local function strip_note_spans_collecting_comments(note)
  local found = {}
  local function strip_filter(el)
    local info = comment_info(el)
    if info ~= nil then
      table.insert(found, info)
    end
    if el.classes:includes("editorial") or el.classes:includes("to-author") then
      return el.content
    end
    return nil
  end
  note.content = pandoc.walk_block(pandoc.Div(note.content), { Span = strip_filter }).content
  return note, found
end

local function note_filter(note)
  local cleaned_note, found = strip_note_spans_collecting_comments(note)
  if #found == 0 then
    return cleaned_note
  end

  local authors, notes = {}, {}
  for _, info in ipairs(found) do
    table.insert(authors, info.author)
    table.insert(notes, info.note)
  end
  -- Dedup identical authors (the common case: every flag in one footnote
  -- from the same pass, e.g. "pipeline") rather than repeating them.
  local seen, uniq_authors = {}, {}
  for _, a in ipairs(authors) do
    if not seen[a] then
      seen[a] = true
      table.insert(uniq_authors, a)
    end
  end
  -- Dedup identical notes too, defensively -- link_citations.py is now
  -- idempotent and shouldn't nest the same flag twice, but this keeps a
  -- stray duplicate (e.g. from a chapter that already had nested flags
  -- from before that fix) from showing up as the same sentence repeated
  -- several times in one Word comment.
  local seen_notes, uniq_notes = {}, {}
  for _, n in ipairs(notes) do
    if not seen_notes[n] then
      seen_notes[n] = true
      table.insert(uniq_notes, n)
    end
  end
  notes = uniq_notes

  counter = counter + 1
  local id = tostring(counter)
  local start_span = pandoc.Span(
    { pandoc.Str(table.concat(notes, " | ")) },
    pandoc.Attr("", { "comment-start" }, { id = id, author = table.concat(uniq_authors, "/"), date = found[1].date })
  )
  local end_span = pandoc.Span({}, pandoc.Attr("", { "comment-end" }, { id = id }))
  return { start_span, cleaned_note, end_span }
end

-- Driven explicitly via a top-level Pandoc() function rather than a bare
-- Meta()+Span() pair, because pandoc's per-element filter dispatch does
-- not guarantee Meta runs before Span within a single filter pass --
-- reading commentmode here first, then walking blocks, makes the order
-- explicit instead of relying on incidental traversal order.
function Pandoc(doc)
  if doc.meta.commentmode then
    commentmode = pandoc.utils.stringify(doc.meta.commentmode)
  end

  -- Pass 1: footnotes. Must run before pass 2 -- a single filter table
  -- with both Note and Span handlers would apply the Span handler to a
  -- footnote's contents (bottom-up traversal) before any Note handler
  -- ran, which is the wrong order for what note_filter needs to do.
  doc.blocks = pandoc.walk_block(pandoc.Div(doc.blocks), { Note = note_filter }).content

  -- Pass 2: everything else. Footnote spans were already resolved above
  -- and no longer carry the editorial/to-author classes, so this pass
  -- only touches main-body spans.
  doc.blocks = pandoc.walk_block(pandoc.Div(doc.blocks), { Span = span_filter }).content
  return doc
end
