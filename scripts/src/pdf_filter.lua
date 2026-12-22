-- preview.py --pdf Lua filter. Reads -M sidecar=<path> (for_pandoc.meta.json).
local sidecar = {authors = {}, notes = {}, affs = {}, labels = {}, captions = {}, statements = {}, images = {}}
local sidecar_loaded = false

local function stringify(x)
  if type(x) == "string" then return x end
  if x == nil then return "" end
  return pandoc.utils.stringify(x)
end

local function load_sidecar_from(p)
  if sidecar_loaded or not p or p == "" then return end
  local f = io.open(p, "r")
  if not f then return end
  local raw = f:read("*a")
  f:close()
  local ok, data = pcall(pandoc.json.decode, raw)
  if ok and type(data) == "table" then
    sidecar = data
    sidecar_loaded = true
  end
end

load_sidecar_from(os.getenv("LATEX_JATS_SIDECAR") or "")

local function load_sidecar(meta)
  if sidecar_loaded then return end
  load_sidecar_from(meta and meta.sidecar and stringify(meta.sidecar) or "")
end

local function tex_escape(s)
  -- specials first, then backslash: escaping `\` first turns `\{` into
  -- `\textbackslash{}{` whose braces then get a second `\`.
  s = tostring(s or "")
  s = s:gsub("\1", "") -- drop any leftover placeholder
  s = s:gsub("\\", "\1")
  s = s:gsub("([%%$&#_{}])", "\\%1")
  s = s:gsub("~", "\\textasciitilde{}")
  s = s:gsub("%^", "\\textasciicircum{}")
  s = s:gsub("\1", "\\textbackslash{}")
  return s
end

local function stem_of(src)
  src = tostring(src or ""):gsub("\\", "/")
  local name = src:match("([^/]+)$") or src
  return (name:gsub("%.[^%.]+$", ""))
end

local function img_path(src)
  src = tostring(src or "")
  if src:match("^/") then return src end
  local rp = tostring(sidecar.resource_path or "")
  if rp ~= "" then
    return (rp:gsub("/$", "") .. "/" .. src)
  end
  return src
end

local function blocks_to_latex(blocks)
  if not blocks then return "" end
  local ok, s = pcall(function()
    return pandoc.write(pandoc.Pandoc(blocks), "latex")
  end)
  if ok and s then return (s:gsub("%s+$", "")) end
  return stringify(blocks)
end

local function as_str(v)
  if v == nil then return nil end
  if type(v) == "string" or type(v) == "number" then return tostring(v) end
  if type(v) == "boolean" then return v and "true" or "false" end
  local ok, s = pcall(stringify, v)
  if ok and s and s ~= "" then return s end
  return tostring(v)
end

local function image_spec(st)
  local imgs = sidecar.images or {}
  local spec = imgs[st]
  if spec == nil then
    for k, v in pairs(imgs) do
      if k == st then spec = v break end
    end
  end
  return spec or {}
end

local function width_to_pct(w)
  w = as_str(w)
  if not w then return nil end
  w = tostring(w)
  local p = w:match("^([%d%.]+)%%$")
  if p then return tonumber(p) end
  local n, u = w:match("^([%d%.]+)([a-z]+)$")
  n = tonumber(n)
  if not n or not u then return nil end
  local cm = n
  if u == "mm" then cm = n / 10
  elseif u == "in" then cm = n * 2.54
  elseif u == "pt" or u == "bp" then cm = n * 2.54 / 72
  elseif u ~= "cm" then return nil
  end
  return math.max(1, math.min(200, cm / 17.0 * 100))
end

local function has_class(el, name)
  local cs = el and el.classes
  if not cs then return false end
  for i = 1, #cs do
    if cs[i] == name then return true end
  end
  return false
end

local function inlines_to_latex(inlines)
  if not inlines then return "" end
  local ok, s = pcall(function()
    return pandoc.write(pandoc.Pandoc({pandoc.Plain(inlines)}), "latex")
  end)
  if ok and s then
    s = s:gsub("\\begin%{document%}", ""):gsub("\\end%{document%}", "")
    return (s:gsub("%s+", " "):gsub("^%s+", ""):gsub("%s+$", ""))
  end
  return stringify(inlines)
end

local function caption_to_latex(blocks)
  if not blocks then return "" end
  local inlines = {}
  for _, b in ipairs(blocks) do
    if (b.t == "Para" or b.t == "Plain") and b.content then
      if #inlines > 0 then inlines[#inlines + 1] = pandoc.Space() end
      for _, i in ipairs(b.content) do inlines[#inlines + 1] = i end
    end
  end
  if #inlines > 0 then return inlines_to_latex(inlines) end
  local s = blocks_to_latex(blocks)
  s = s:gsub("\\begin%{document%}", ""):gsub("\\end%{document%}", "")
  return (s:gsub("%s+", " "):gsub("^%s+", ""):gsub("%s+$", ""))
end

local function prefix_caption(long_blocks, lab)
  -- Prefix inside the first Para/Plain so label and caption stay on one line.
  if not lab or lab == "" or not long_blocks then return end
  local already = stringify(long_blocks)
  if already:find(lab, 1, true) then return end
  local first = long_blocks[1]
  if first and (first.t == "Para" or first.t == "Plain") and first.content then
    first.content:insert(1, pandoc.Space())
    first.content:insert(1, pandoc.Strong{pandoc.Str(lab .. ".")})
    return
  end
  local prefix = pandoc.Plain{pandoc.Strong{pandoc.Str(lab .. ".")}, pandoc.Space()}
  if type(long_blocks.insert) == "function" then
    long_blocks:insert(1, prefix)
  else
    table.insert(long_blocks, 1, prefix)
  end
end

local function dest_wrap_first_block(long_blocks, id)
  -- Empty named dest at the caption start. Wrapping the caption in
  -- \\hypertarget{id}{...} is a moving-argument error inside \\caption.
  if not id or id == "" or not long_blocks or #long_blocks == 0 then return end
  local first = long_blocks[1]
  if first and (first.t == "Para" or first.t == "Plain") and first.content then
    first.content:insert(1, pandoc.RawInline("latex", "\\protect\\ljdest{" .. id .. "}"))
  end
end

function Meta(meta)
  load_sidecar(meta)
  local authors = {}
  for _, a in ipairs(sidecar.authors or {}) do
    local marks = table.concat(a.marks or {}, ",")
    local tex = tex_escape(a.name or "")
    if marks ~= "" then
      tex = tex .. "\\textsuperscript{" .. tex_escape(marks) .. "}"
    end
    authors[#authors + 1] = pandoc.MetaInlines{pandoc.RawInline("latex", tex)}
  end
  local note_tex = {}
  for _, n in ipairs(sidecar.notes or {}) do
    note_tex[#note_tex + 1] = "\\textsuperscript{"
      .. tex_escape(n.label or "") .. "} " .. tex_escape(n.text or "")
  end
  for _, a in ipairs(sidecar.affs or {}) do
    local lab = ""
    if a.label and a.label ~= "" then
      lab = "\\textsuperscript{" .. tex_escape(a.label) .. "} "
    end
    note_tex[#note_tex + 1] = lab .. tex_escape(a.text or "")
  end
  if #authors > 0 then
    local blob = {}
    for _, a in ipairs(authors) do blob[#blob + 1] = stringify(a) end
    -- stringify of RawInline MetaInlines may drop latex; rebuild from sidecar
    blob = {}
    for _, a in ipairs(sidecar.authors or {}) do
      local marks = table.concat(a.marks or {}, ",")
      local tex = tex_escape(a.name or "")
      if marks ~= "" then
        tex = tex .. "\\textsuperscript{" .. tex_escape(marks) .. "}"
      end
      blob[#blob + 1] = tex
    end
    local tex = table.concat(blob, " \\and ")
    if #note_tex > 0 then
      tex = tex .. "\\\\[0.6em]\\normalfont\\footnotesize\\begin{minipage}{\\textwidth}\\centering "
        .. table.concat(note_tex, "\\\\[0.25em] ") .. "\\end{minipage}"
    end
    meta.author = pandoc.MetaList{pandoc.MetaInlines{pandoc.RawInline("latex", tex)}}
  end
  return meta
end

function Str(el)
  local id = el.text:match("^LJHT:(%S+)$")
  if id then
    return pandoc.RawInline("latex", "LJID:" .. id)
  end
  local id2, rest = el.text:match("^LJHT:(%S+)%s+(.*)$")
  if id2 then
    return {
      pandoc.RawInline("latex", "LJID:" .. id2),
      pandoc.Space(),
      pandoc.Str(rest)
    }
  end
end

function Link(el)
  local t = el.target or ""
  if t:match("^https?://") or t:match("^mailto:") or t:match("^ftp://") then
    return nil
  end
  local id = t:match("^#(.*)$")
  if not id or id == "" then return nil end
  local body = tex_escape(stringify(el.content))
  return pandoc.RawInline("latex", "\\hyperlink{" .. id .. "}{" .. body .. "}")
end

function Image(el)
  local st = stem_of(el.src)
  local spec = (sidecar.images or {})[st]
  if spec then
    if spec.width then el.attributes.width = tostring(spec.width) end
    if spec.height then el.attributes.height = tostring(spec.height) end
    if spec.scale and not spec.width then
      local sc = tonumber(spec.scale)
      if sc then el.attributes.width = string.format("%.0f%%", math.min(100, sc * 100)) end
    end
  end
  return el
end

function Para(el)
  if not el.content or #el.content < 1 then return nil end
  local x = el.content[1]
  local id = nil
  local start = 1
  if x.t == "RawInline" and x.text then
    id = x.text:match("^LJID:(%S+)$")
    if id then
      start = 2
      if el.content[2] and el.content[2].t == "Space" then start = 3 end
    end
  elseif x.t == "Str" then
    id = x.text:match("^LJHT:(%S+)$")
    if id then
      start = 2
      if el.content[2] and el.content[2].t == "Space" then start = 3 end
    end
  end
  if not id then return nil end
  local rest = {}
  for i = start, #el.content do rest[#rest + 1] = el.content[i] end
  if #rest == 0 then
    -- Disp-formula marker: named dest with no ink and no extra baselineskip.
    return pandoc.RawBlock("latex", "\\ljdest{" .. id .. "}")
  end
  local ok, s = pcall(function()
    return pandoc.write(pandoc.Pandoc({pandoc.Para(rest)}), "latex")
  end)
  local body = (ok and s or stringify(rest)):gsub("^%s+", ""):gsub("%s+$", "")
  local srest = stringify(rest)
  if srest:match("^Algorithm") or body:match("textbf%{Algorithm") then
    return pandoc.RawBlock("latex",
      "\\Needspace{12\\baselineskip}\\noindent\\hypertarget{" .. id .. "}{" .. body .. "}\\nopagebreak")
  end
  return pandoc.RawBlock("latex", "\\noindent\\hypertarget{" .. id .. "}{" .. body .. "}")
end

local function grab_images(blocks)
  local imgs = {}
  local function grab_inlines(inlines)
    for _, i in ipairs(inlines or {}) do
      if i.t == "Image" then imgs[#imgs + 1] = i end
    end
  end
  for _, b in ipairs(blocks or {}) do
    if b.t == "Image" then
      imgs[#imgs + 1] = b
    elseif b.t == "Para" or b.t == "Plain" then
      grab_inlines(b.content)
    elseif b.t == "Div" or b.t == "Figure" then
      for _, im in ipairs(grab_images(b.content)) do imgs[#imgs + 1] = im end
    end
  end
  return imgs
end

function Figure(fig)
  if not sidecar_loaded then
    load_sidecar_from(os.getenv("LATEX_JATS_SIDECAR") or "")
  end
  local id = fig.identifier or ""
  local lab = (sidecar.labels or {})[id] or ""
  local imgs = grab_images(fig.content)
  local cap = caption_to_latex(fig.caption and fig.caption.long)
  if lab ~= "" then
    local esc = lab:gsub("(%p)", "%%%1")
    cap = cap:gsub("^" .. esc .. "%.%s*", "")
    cap = cap:gsub("^" .. esc .. "%s*", "")
  end
  if #imgs == 0 then
    prefix_caption(fig.caption and fig.caption.long, lab)
    dest_wrap_first_block(fig.caption and fig.caption.long, id)
    fig.identifier = ""
    return fig
  end
  local n = #imgs
  local pcts, specs = {}, {}
  local sum = 0
  for i, im in ipairs(imgs) do
    local spec = image_spec(stem_of(im.src))
    specs[i] = spec
    local p = width_to_pct(spec.width) or (90 / n)
    pcts[i] = p
    sum = sum + p
  end
  local row_cap = (n >= 4) and 85 or 92
  if sum > row_cap then
    for i = 1, n do pcts[i] = pcts[i] * row_cap / sum end
  end
  -- not a float: a [h] float next to a longtable overflowed the page (2106.09685v2 Figure 8). The figure is
  -- boxed and placed by \ljfitbox (preview.py HEADER_INCLUDES): whole on this page if it fits, else whole on the next.
  local parts = {"\\par\\begingroup\\setbox\\ljfigbox\\vbox{\\hsize\\linewidth\\centering\\captionsetup{width=\\linewidth}"}
  local panels = ((sidecar.panels or {})[id]) or {}
  for i, im in ipairs(imgs) do
    local spec = specs[i]
    local src = img_path(im.src)
    local plab = panels[i] or ""
    if n > 1 then
      local w = string.format("%.3f", pcts[i] / 100)
      local img = "\\includegraphics[width=\\linewidth,height=0.7\\textheight,keepaspectratio]{\\detokenize{" .. src .. "}}"
      if plab ~= "" then
        parts[#parts + 1] = "\\begin{minipage}[t]{" .. w .. "\\linewidth}\\centering\n"
          .. img .. "\\\\\n{\\small " .. tex_escape(plab) .. "}\n\\end{minipage}"
      else
        parts[#parts + 1] = "\\begin{minipage}[t]{" .. w .. "\\linewidth}\\centering\n"
          .. img .. "\n\\end{minipage}"
      end
      if i < n then parts[#parts + 1] = "\\hfill" end
    else
      local p = width_to_pct(spec.width)
      local w
      if p then
        w = string.format("width=%.3f\\linewidth", math.min(p, 95) / 100)
      elseif as_str(spec.width) and not tostring(spec.width):find("%%") then
        w = "width=" .. as_str(spec.width)
      else
        w = "width=0.95\\linewidth"
      end
      parts[#parts + 1] = "\\includegraphics[" .. w .. ",height=0.7\\textheight,keepaspectratio]{\\detokenize{" .. src .. "}}"
      if plab ~= "" then
        parts[#parts + 1] = "{\\small " .. tex_escape(plab) .. "}"
      end
    end
  end
  local inner = cap
  if lab ~= "" then
    inner = "\\textbf{" .. tex_escape(lab) .. ".}"
    if cap ~= "" then inner = inner .. " " .. cap end
  end
  if id ~= "" then
    parts[#parts + 1] = "\\ljdest{" .. id .. "}"
  end
  if inner ~= "" then
    parts[#parts + 1] = "\\captionof*{figure}{" .. inner .. "}"
  end
  if id ~= "" then
    parts[#parts + 1] = "\\label{" .. id .. "}"
  end
  parts[#parts + 1] = "}\\ljfitbox\\endgroup"
  return pandoc.RawBlock("latex", table.concat(parts, "\n"))
end

function Table(tbl)
  local id = tbl.identifier or ""
  local lab = (sidecar.labels or {})[id]
  if id ~= "" then
    prefix_caption(tbl.caption and tbl.caption.long, lab)
    dest_wrap_first_block(tbl.caption and tbl.caption.long, id)
    tbl.identifier = ""
  end
  local ncols = 0
  if tbl.colspecs then ncols = #tbl.colspecs end
  if ncols > 1 then
    local weights = {}
    local floors = {}
    for i = 1, ncols do weights[i] = 1; floors[i] = 1 end
    -- Measure by the real grid column. A cell with a row span leaves a hole in the next
    -- rows (pandoc drops the covered cell) and a cell with a column span covers several
    -- columns, so the cell's index in its row is not its column. Spanning cells carry no
    -- weight of their own (they borrow from the columns they cover).
    local carry = {}
    local function measure(row)
      local cells = row.cells or row
      local col = 1
      for _, cell in ipairs(cells) do
        while (carry[col] or 0) > 0 do
          carry[col] = carry[col] - 1
          col = col + 1
        end
        local cs = cell.col_span or 1
        local rs = cell.row_span or 1
        if cs == 1 then
          local txt = stringify(cell)
          local n = utf8.len(txt) or #txt
          if n > (weights[col] or 1) then weights[col] = n end
          for word in txt:gmatch("%S+") do
            local wl = utf8.len(word) or #word
            if wl > (floors[col] or 1) then floors[col] = wl end
          end
        end
        if rs > 1 then
          for k = col, col + cs - 1 do carry[k] = (carry[k] or 0) + rs - 1 end
        end
        col = col + cs
      end
      -- trailing columns still covered by row spans from above
      while col <= ncols and (carry[col] or 0) > 0 do
        carry[col] = carry[col] - 1
        col = col + 1
      end
    end
    local function measure_rows(rows)
      for _, row in ipairs(rows or {}) do measure(row) end
    end
    if tbl.head then measure_rows(tbl.head.rows) end
    if tbl.bodies then
      for _, body in ipairs(tbl.bodies) do
        measure_rows(body.head)
        measure_rows(body.body)
      end
    end
    if tbl.foot then measure_rows(tbl.foot.rows) end
    -- Column shares. A column wants room for its longest cell (capped), but never less than
    -- its longest word (capped, so a long word may hyphenate): a 4-character number squeezed
    -- into a sliver column runs out of the margin. When everything fits, shares stay
    -- proportional to the longest cell. When it does not, every column keeps its floor and the
    -- remaining room is shared in proportion to what each column wants beyond its floor.
    local char_pt = (ncols >= 6) and 3.7 or 4.6       -- average glyph width of the table font
    local content_pt = 487 - 12 * (ncols - 1)         -- text width minus the column padding
    local budget = content_pt / char_pt
    local want, floor_, want_sum, floor_sum = {}, {}, 0, 0
    for i = 1, ncols do
      want[i] = math.min(weights[i] or 1, 40)
      floor_[i] = math.min(math.max(floors[i] or 1, 1), 10, want[i])
      want_sum = want_sum + want[i]
      floor_sum = floor_sum + floor_[i]
    end
    local sum = 0
    if want_sum <= budget then
      for i = 1, ncols do weights[i] = want[i] end
    elseif floor_sum >= budget then
      for i = 1, ncols do weights[i] = floor_[i] end
    else
      local extra, spare = budget - floor_sum, want_sum - floor_sum
      for i = 1, ncols do
        weights[i] = floor_[i] + extra * (want[i] - floor_[i]) / spare
      end
    end
    for i = 1, ncols do sum = sum + weights[i] end
    if sum > 0 then
      for i = 1, ncols do
        local w = weights[i] / sum
        local align = tbl.colspecs[i][1] or pandoc.AlignDefault
        tbl.colspecs[i] = {align, w}
      end
    end
  end
  local out = {tbl}
  if ncols >= 6 then
    table.insert(out, 1, pandoc.RawBlock("latex", "\\begingroup\\footnotesize"))
    out[#out + 1] = pandoc.RawBlock("latex", "\\endgroup")
  end
  return out
end

function Div(el)
  local id = el.identifier or ""
  local ctype = (el.attributes and el.attributes["content-type"]) or ""
  local has_table = false
  for _, b in ipairs(el.content or {}) do
    if b.t == "Table" then has_table = true break end
  end
  if has_table then
    -- table-wrap: caption lives in a sibling Div.caption; hoist it onto
    -- Table.caption.long, label once, dest wraps that caption.
    local lab = (sidecar.labels or {})[id] or ""
    -- A folded table group (pdf_prepare._flatten_table_groups) holds one Table per panel: the first one carries the
    -- caption and the label, the others follow it in the document's order (a panel marker paragraph in front of
    -- each). A table-wrap with one Table reads exactly as before: the other blocks, then the table.
    local cap_blocks, others, tables, ordered = {}, {}, {}, {}
    for _, b in ipairs(el.content) do
      if b.t == "Div" and has_class(b, "caption") then
        for _, c in ipairs(b.content or {}) do cap_blocks[#cap_blocks + 1] = c end
      elseif b.t == "Table" then
        tables[#tables + 1] = b
        ordered[#ordered + 1] = b
      else
        others[#others + 1] = b
        ordered[#ordered + 1] = b
      end
    end
    local tbl = tables[1]
    if tbl then
      if #cap_blocks > 0 then
        local long = tbl.caption and tbl.caption.long
        if long and type(long.insert) == "function" then
          for i = #cap_blocks, 1, -1 do long:insert(1, cap_blocks[i]) end
        else
          tbl.caption = pandoc.Caption(tbl.caption and tbl.caption.short or nil, cap_blocks)
        end
      end
      prefix_caption(tbl.caption and tbl.caption.long, lab)
      dest_wrap_first_block(tbl.caption and tbl.caption.long, id)
      tbl.identifier = ""
      el.identifier = ""
      local newc = {}
      if #tables == 1 then
        for _, b in ipairs(others) do newc[#newc + 1] = b end
        newc[#newc + 1] = tbl
      else
        for _, b in ipairs(ordered) do newc[#newc + 1] = b end
      end
      el.content = newc
      return el
    end
  end
  local st = (sidecar.statements or {})[id]
  if st or ctype == "algorithm" or ctype == "proof" or ctype == "theorem" or ctype == "proposition" then
    local rule = (st and st.type == "algorithm") or ctype == "algorithm"
    local blocks = {}
    blocks[#blocks + 1] = pandoc.RawBlock("latex", "\\Needspace{10\\baselineskip}")
    if id ~= "" then
      blocks[#blocks + 1] = pandoc.RawBlock("latex", "\\ljdest{" .. id .. "}")
    end
    if rule then
      blocks[#blocks + 1] = pandoc.RawBlock("latex", "\\begin{quote}\\noindent\\rule{\\linewidth}{0.4pt}\\vspace{2pt}\\nopagebreak")
    end
    for _, b in ipairs(el.content) do blocks[#blocks + 1] = b end
    if rule then
      blocks[#blocks + 1] = pandoc.RawBlock("latex", "\\vspace{2pt}\\noindent\\rule{\\linewidth}{0.4pt}\\end{quote}")
    end
    return blocks
  end
  if id ~= "" then
    table.insert(el.content, 1, pandoc.RawBlock("latex", "\\ljdest{" .. id .. "}"))
  end
  return el
end

function BulletList(el)
  -- prepare maps JATS simple -> bullet so pandoc does not emit OrderedList.
  -- real bullet lists (and those remapped simple lists) print as itemize.
  local parts = {"\\begin{itemize}"}
  for _, item in ipairs(el.content) do
    parts[#parts + 1] = "\\item " .. blocks_to_latex(item)
  end
  parts[#parts + 1] = "\\end{itemize}"
  return pandoc.RawBlock("latex", table.concat(parts, "\n"))
end

function Header(el)
  -- \\hyperlink inside \\section is a moving-argument error (\\@sect).
  local out = {}
  for _, x in ipairs(el.content) do
    if x.t == "Link" then
      for _, y in ipairs(x.content) do out[#out + 1] = y end
    elseif x.t == "RawInline" and x.text and (x.text:match("\\hyperlink") or x.text:match("\\hyperref")) then
      local vis = x.text:match("\\hyperlink{[^}]+}{(.*)}%s*$") or x.text:match("\\hyperref%[[^%]]+%]{(.*)}%s*$") or stringify(x)
      out[#out + 1] = pandoc.Str(vis)
    else
      out[#out + 1] = x
    end
  end
  if el.identifier and el.identifier ~= "" then
    -- Dest rides in the heading (same page as the title). A dest paragraph
    -- before \\section lands on the previous page when the heading is at the
    -- top of a leaf. texorpdfstring keeps bookmarks clean.
    table.insert(out, 1, pandoc.RawInline("latex",
      "\\texorpdfstring{\\protect\\ljdest{" .. el.identifier .. "}}{}"))
  end
  el.content = out
  return el
end

-- A display formula ends its paragraph, and TeX may break the page right after a display, so the
-- destination marker that follows the formula (a separate block) can land on the next page, away from the
-- equation number (2106.09685v2 disp0067 at a page foot). A display never separates from the line before it,
-- so the marker is moved into that paragraph, just before the formula: same page as the equation.
function Blocks(blocks)
  local out, i, n = {}, 1, #blocks
  while i <= n do
    local b, nxt = blocks[i], blocks[i + 1]
    local id = nxt and nxt.t == "RawBlock" and nxt.format == "latex" and nxt.text:match("^\\ljdest{([^}]+)}$")
    local last = b.t == "Para" and b.content[#b.content]
    if id and last and last.t == "Math" and last.mathtype == "DisplayMath" then
      local content = pandoc.List(b.content)
      content:insert(#content, pandoc.RawInline("latex", "\\ljdest{" .. id .. "}"))
      out[#out + 1] = pandoc.Para(content)
      i = i + 2
    else
      out[#out + 1] = b
      i = i + 1
    end
  end
  return out
end

function Pandoc(doc)
  return doc
end
