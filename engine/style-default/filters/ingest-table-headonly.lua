-- Header-only tables (Word tables whose single row pandoc's docx reader
-- treated as the header, leaving an empty body) can't be written to Markdown
-- and read back: pandoc's writer emits a one-column "simple table" that
-- parses as ONE merged cell. Move the header rows into the body instead, so
-- the writer emits a normal headerless table.
function Table(tbl)
  local nbody = 0
  for _, b in ipairs(tbl.bodies) do nbody = nbody + #b.body end
  if nbody == 0 and #tbl.head.rows > 0 then
    local rows = tbl.head.rows
    tbl.head.rows = {}
    tbl.bodies[1].body = rows
    return tbl
  end
end
