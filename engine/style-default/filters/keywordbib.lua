--[[
keywordbib.lua --- split ONE bibliography into several sections by keyword
(e.g. "Primary sources" / "Secondary sources"), per chapter.

Replaces `citeproc` in the filters list (style/defaults/*.yaml). With no
suffixed refs div anywhere in the document it simply behaves like citeproc.

In the .bib, tag entries via the `keywords` field (Zotero tags are exported
there by Better BibTeX), e.g.  keywords = {primary}

In a chapter's Markdown:

    ## Bibliography

    ### Primary Sources

    ::: {#refs_primary}
    :::

    ### Secondary Sources

    ::: {#refs_secondary .rest}
    :::

Rules:
  * A div with id refs_<name> (or refs-<name>) lists the cited entries whose
    keywords include <name> (case-insensitive). Override the keyword with an
    attribute: ::: {#refs_ancient keyword="primary"}
  * A div with class .rest lists every cited entry not already placed in a
    keyword section of the same chapter.
  * `nocite` in the YAML is respected (e.g. nocite: '@*').

Adapted for the volume pipeline from sep-encyclopedia-template/filters/
keywordbib.lua:
  * PER BIBLIOGRAPHY: each group of refs_* divs lists only what is cited
    since the previous group (so in an assembled volume, with one
    bibliography per chapter, each lists only its own chapter's citations).
    Heading levels don't matter.
  * A section with nothing in it is dropped together with the heading
    directly above it (e.g. no primary sources cited -> no empty
    "Primary Sources" heading).

Requires pandoc >= 3.0 (uses pandoc.utils.citeproc / pandoc.utils.references).
]]

local utils = pandoc.utils
local stringify = utils.stringify

-- keywords of a CSL reference, lower-cased, split on , or ;
local function keywords_of(ref)
  local kws = {}
  if ref.keyword == nil then return kws end
  for w in stringify(ref.keyword):lower():gmatch('[^,;]+') do
    local t = w:match('^%s*(.-)%s*$')
    if t ~= '' then kws[t] = true end
  end
  return kws
end

-- meta fields citeproc cares about (bibliography replaced by references)
local CITEPROC_FIELDS = {
  'csl', 'citation-style', 'link-citations', 'link-bibliography',
  'citation-abbreviations', 'lang', 'notes-after-punctuation', 'nocite',
}

local function section_divs(blocks)
  local found = {}
  pandoc.walk_block(pandoc.Div(blocks), {
    Div = function (d)
      local name = d.identifier:match('^refs[-_]([%w_-]+)$')
      if name then
        found[#found + 1] = {
          id = d.identifier,
          keyword = (d.attributes.keyword or name):lower(),
          rest = d.classes:includes('rest'),
        }
      end
    end,
  })
  return found
end

-- Segment the document into "bibliography scopes". A scope ends at the last
-- block of each run of top-level blocks that hold refs_* divs (headings
-- and HTML comments between the divs don't break a run), and starts right after the previous
-- scope. So each scope = the text since the previous bibliography, however
-- many level-1 headings it contains: works for a single chapter, and for a
-- volume with one bibliography per chapter.
local function between(b)   -- what may stand between two refs divs of one bibliography
  return b.t == 'Header' or (b.t == 'RawBlock' and b.format:match('^html') and b.text:match('^%s*<!%-%-') ~= nil)
end

local function chapter_ranges(blocks)
  local has = {}
  for i, b in ipairs(blocks) do
    has[i] = #section_divs({ b }) > 0
  end
  local ranges, start, last_div = {}, 1, nil
  for i = 1, #blocks do
    if has[i] then last_div = i end
    local closes = false
    if last_div then
      -- the run is closed once we hit another block without a refs div
      if i == #blocks then closes = true
      elseif not has[i + 1] and not between(blocks[i + 1]) then closes = true
      elseif not has[i + 1] then
        -- heading or comment: look ahead; run continues only if a refs div follows
        local j = i + 1
        while j <= #blocks and between(blocks[j]) and not has[j] do j = j + 1 end
        if not (j <= #blocks and has[j]) then closes = true end
      end
    end
    if closes then
      ranges[#ranges + 1] = { start, i }
      start, last_div = i + 1, nil
    end
  end
  if start <= #blocks then ranges[#ranges + 1] = { start, #blocks } end
  return ranges
end

local function slice(blocks, from, to)
  local out = pandoc.List()
  for i = from, to do out:insert(blocks[i]) end
  return out
end

-- A .bib `shorthand` is printed as "(cited as ...)" after its entry. pandoc does not pass
-- `shorthand` through to citeproc, so read it from the .bib file(s) here and hand it to the CSL
-- as `call-number`. "[*In DA*]" -> italic In DA: outer brackets dropped, a wholly *starred* or
-- \mkbibemph{} value italicised (asterisks elsewhere, as in "CPF I.1***", stay literal).
local function read_shorthands(bibliography)
  local found, paths = {}, {}
  if bibliography == nil then return found end
  if pandoc.utils.type(bibliography) == 'List' then
    for _, p in ipairs(bibliography) do paths[#paths + 1] = stringify(p) end
  else
    paths[1] = stringify(bibliography)
  end
  for _, path in ipairs(paths) do
    local f = io.open(path, 'r')
    if f then
      for entry in f:read('a'):gmatch('@%a+%s*(%b{})') do
        local key = entry:match('^{%s*([^,%s]+)%s*,')
        local val = entry:match('[\n,]%s*shorthand%s*=%s*(%b{})')
        if key and val then found[key] = val:sub(2, -2) end
      end
      f:close()
    else
      io.stderr:write('keywordbib: cannot read ' .. path .. ' for shorthands\n')
    end
  end
  return found
end

local function expose_shorthands(doc)
  local shorthands = read_shorthands(doc.meta.bibliography)
  local refs = utils.references(doc)
  for _, r in ipairs(refs) do
    r['call-number'] = nil
    local label = shorthands[r.id]
    if label then
      label = label:match('^%[(.*)%]$') or label
      local inner = label:match('^%*([^*]+)%*$') or label:match('^\\mkbibemph(%b{})$')
      if inner then inner = inner:gsub('^{(.*)}$', '%1') end
      r['call-number'] = inner and pandoc.Inlines { pandoc.Emph { pandoc.Str(inner) } }
        or pandoc.Inlines { pandoc.Str(label) }
    end
  end
  doc.meta.references = refs
  doc.meta.bibliography = nil
  return doc
end

function Pandoc(doc)
  doc = expose_shorthands(doc)
  if #section_divs(doc.blocks) == 0 then
    -- nothing to split anywhere: behave like plain citeproc
    return utils.citeproc(doc)
  end

  -- every reference available from bibliography:/references:
  local all_refs = utils.references(doc)

  -- 1. Resolve the in-text citations on the full document, no bibliography.
  local full = doc:clone()
  full.meta['suppress-bibliography'] = true
  full = utils.citeproc(full)

  local function render(subset, cites)
    local meta = pandoc.Meta {}
    for _, f in ipairs(CITEPROC_FIELDS) do meta[f] = doc.meta[f] end
    meta.references = subset
    -- only the citations that belong to this subset (avoids spurious
    -- "citation not found" warnings)
    local ids = {}
    for _, r in ipairs(subset) do ids[r.id] = true end
    local own = pandoc.List()
    for _, c in ipairs(cites) do
      for _, ct in ipairs(c.citations) do
        if ids[ct.id] then own:insert(pandoc.Cite({}, { ct })) end
      end
    end
    local scratch = pandoc.Pandoc(
      { pandoc.Para(own), pandoc.Div({}, pandoc.Attr('refs')) }, meta)
    local out = utils.citeproc(scratch)
    for _, b in ipairs(out.blocks) do
      if b.t == 'Div' and b.identifier == 'refs' then return b end
    end
    return pandoc.Div({})
  end

  -- 2. Chapter by chapter: render each keyword section from that chapter's
  --    own citations, then drop the lists into the matching divs.
  local same_shape = (#full.blocks == #doc.blocks)
  local ranges = same_shape and chapter_ranges(doc.blocks) or { { 1, #doc.blocks } }
  local source = same_shape and full.blocks or doc.blocks  -- blocks to rewrite
  local result_blocks = pandoc.List()

  for _, rg in ipairs(ranges) do
    local orig = slice(doc.blocks, rg[1], rg[2])
    local seg = same_shape and slice(full.blocks, rg[1], rg[2]) or orig
    local sections = section_divs(orig)

    if #sections == 0 then
      result_blocks:extend(seg)
    else
      local cites = pandoc.List()
      pandoc.walk_block(pandoc.Div(orig), { Cite = function (c) cites:insert(c) end })

      local placed, results = {}, {}
      -- keyword sections first, so .rest knows what's already been placed
      for _, s in ipairs(sections) do
        if not s.rest then
          local subset = pandoc.List()
          for _, r in ipairs(all_refs) do
            if keywords_of(r)[s.keyword] then
              subset:insert(r); placed[r.id] = true
            end
          end
          results[s.id] = render(subset, cites)
        end
      end
      for _, s in ipairs(sections) do
        if s.rest then
          local subset = pandoc.List()
          for _, r in ipairs(all_refs) do
            if not placed[r.id] then subset:insert(r) end
          end
          results[s.id] = render(subset, cites)
        end
      end

      -- fill the divs; remember the empty ones (top level) for removal
      local function fill(d)
        local r = results[d.identifier]
        if not r then return nil end
        d.content = r.content
        for _, c in ipairs(r.classes) do
          if not d.classes:includes(c) then d.classes:insert(c) end
        end
        for k, v in pairs(r.attributes) do d.attributes[k] = v end
        if FORMAT == 'docx' or FORMAT == 'odt' then
          d.attributes['custom-style'] = d.attributes['custom-style'] or 'Bibliography'
        end
        return d
      end
      local filled = pandoc.List()
      for _, b in ipairs(seg) do
        -- walk_block only visits descendants, so handle a top-level div itself
        if b.t == 'Div' and results[b.identifier] then
          filled:insert(fill(b))
        else
          filled:insert(pandoc.walk_block(b, { Div = fill }))
        end
      end
      for _, b in ipairs(filled) do
        local empty = b.t == 'Div' and results[b.identifier] and #b.content == 0
        if empty then
          -- drop the empty section and the heading directly above it
          if #result_blocks > 0 and result_blocks[#result_blocks].t == 'Header'
             and #result_blocks > rg[1] - 1 then
            result_blocks:remove(#result_blocks)
          end
        else
          result_blocks:insert(b)
        end
      end
    end
  end

  full.blocks = result_blocks
  -- citeproc's own settings shouldn't leak into the output
  full.meta['suppress-bibliography'] = doc.meta['suppress-bibliography']
  return full
end
