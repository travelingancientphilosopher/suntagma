--[[
facing-docx.lua --- a facing part as a Word table, for scripts/facing/facing_docx.py.

The script writes one Markdown file in which each row of the part is

    ::: {.facing-row #1.1a}
    ::: facing-left
    ...the original...
    :::
    ::: facing-right
    ...the translation...
    :::
    :::

and all the rows sit inside one `::: facing-table` div. This filter turns that div into a three-column table,
§ | <left name> | <right name> (-M facing-left-name=..., -M facing-right-name=...), one row per paragraph id, so
the part can go to a co-translator who works in Word. Word cannot do facing pages; the table is what comes back
(facing_import.py reads it row by row, by the number in the first column).
]]

local lname, rname = "Original", "Translation"

local function cell(blocks)
  return pandoc.Cell(blocks)
end

local function row(div)
  local l, r = {}, {}
  for _, b in ipairs(div.content) do
    if b.t == "Div" and b.classes:includes("facing-left") then l = b.content end
    if b.t == "Div" and b.classes:includes("facing-right") then r = b.content end
  end
  return pandoc.Row({ cell({ pandoc.Plain({ pandoc.Str(div.identifier) }) }), cell(l), cell(r) })
end

local function table_of(div)
  local rows = {}
  for _, b in ipairs(div.content) do
    if b.t == "Div" and b.classes:includes("facing-row") then table.insert(rows, row(b)) end
  end
  local head = pandoc.TableHead({ pandoc.Row({
    cell({ pandoc.Plain({ pandoc.Str("§") }) }),
    cell({ pandoc.Plain({ pandoc.Str(lname) }) }),
    cell({ pandoc.Plain({ pandoc.Str(rname) }) }) }) })
  local specs = { { pandoc.AlignLeft, 0.09 }, { pandoc.AlignLeft, 0.455 }, { pandoc.AlignLeft, 0.455 } }
  return pandoc.Table({ long = {}, short = {} }, specs, head, { { attr = pandoc.Attr(), body = rows, head = {},
    row_head_columns = 0 } }, pandoc.TableFoot())
end

function Pandoc(doc)
  if doc.meta["facing-left-name"] then lname = pandoc.utils.stringify(doc.meta["facing-left-name"]) end
  if doc.meta["facing-right-name"] then rname = pandoc.utils.stringify(doc.meta["facing-right-name"]) end
  local out = {}
  for _, b in ipairs(doc.blocks) do
    if b.t == "Div" and b.classes:includes("facing-table") then
      table.insert(out, table_of(b))
    else
      table.insert(out, b)
    end
  end
  return pandoc.Pandoc(out, doc.meta)
end
