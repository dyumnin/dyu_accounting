-- csv_to_invoice.lua
-- Pandoc Lua filter: reads one or more typed CSV files and injects computed
-- values into invoice metadata so invoice.latex can render them.
--
-- Metadata inputs (pass via --metadata or make variables):
--   time        | csv   timesheet CSV  task,hours
--   materials          materials CSV   item,qty,unit_price,amount
--   deductions         deductions CSV  item,amount  (use negative for credits)
--   number             invoice number  → invoice.number
--   invoicedate        YYYY-MM-DD      → invoice.date
--   duedate            YYYY-MM-DD      → invoice.due_date  (formatted)
--   description        override        → items[1].description

-- ── Helpers ───────────────────────────────────────────────────────────────

local function trim(s) return (s:gsub("^%s*(.-)%s*$", "%1")) end

local function parse_row(line)
  local fields, i = {}, 1
  while i <= #line do
    if line:sub(i, i) == '"' then
      local j = line:find('"', i + 1, true)
      table.insert(fields, line:sub(i + 1, j - 1))
      i = j + 2
    else
      local j = line:find(",", i, true)
      if j then table.insert(fields, line:sub(i, j - 1)); i = j + 1
      else       table.insert(fields, line:sub(i)); break end
    end
  end
  return fields
end

local function mstr(v)
  if v == nil then return "" end
  return pandoc.utils.stringify(v)
end

-- Use MetaString so numeric-looking values are quoted in YAML and survive
-- the intermediate .md roundtrip without losing trailing zeros.
local function ms(s) return pandoc.MetaString(s) end

local function is_placeholder(s)
  return s == "" or s:match("^%u") ~= nil
end

local function format_date_long(datestr)
  local y, m, d = datestr:match("(%d%d%d%d)-(%d%d)-(%d%d)")
  if not y then return datestr end
  local months = { "January","February","March","April","May","June",
                   "July","August","September","October","November","December" }
  local dn = tonumber(d)
  local sfx
  if     dn%100>=11 and dn%100<=13 then sfx="th"
  elseif dn%10==1 then sfx="st"
  elseif dn%10==2 then sfx="nd"
  elseif dn%10==3 then sfx="rd"
  else sfx="th" end
  return months[tonumber(m)] .. " " .. dn .. sfx .. ", " .. y
end

-- ── Invoice number state file ─────────────────────────────────────────────

local STATE_FILE = "invoice.number"

local function read_last_number()
  local f = io.open(STATE_FILE, "r")
  if not f then return nil end
  local n = f:read("*l"); f:close()
  return n and trim(n) or nil
end

local function write_number(num)
  local f = io.open(STATE_FILE, "w")
  if f then f:write(num .. "\n"); f:close() end
end

local function next_number(last)
  local cy = os.date("%Y")
  if last then
    local y, n = last:match("(%d%d%d%d)/(%d+)")
    if y == cy then return cy .. "/" .. string.format("%02d", tonumber(n)+1) end
  end
  return cy .. "/01"
end

-- ── defaults.yaml loader ──────────────────────────────────────────────────

local function load_defaults(path)
  local f = io.open(path, "r")
  if not f then return nil end
  local content = f:read("*a"); f:close()
  local ok, doc = pcall(pandoc.read, "---\n" .. content .. "\n---\n", "markdown")
  return ok and doc.meta or nil
end

local function apply_default(meta, key, defaults)
  if defaults and defaults[key] and mstr(meta[key] or ""):match("^%s*$") then
    meta[key] = defaults[key]
  end
end

-- ── Formatting helpers ────────────────────────────────────────────────────

local function decimal_to_hm(h)
  local wh = math.floor(h)
  local m  = math.floor((h - wh)*60 + 0.5)
  if m==60 then wh=wh+1; m=0 end
  return string.format("%dh %02dm", wh, m)
end

local MONTHS = { "January","February","March","April","May","June",
                 "July","August","September","October","November","December" }

local function fmt_money(currency, amount)
  local neg = amount < 0
  local abs_val = math.abs(amount)
  local int_part = math.floor(abs_val)
  local dec_part = math.floor((abs_val - int_part) * 100 + 0.5)
  -- insert thousand separators
  local s = tostring(int_part):reverse():gsub("(%d%d%d)", "%1,"):reverse():gsub("^,", "")
  return string.format("%s%s%s.%02d", neg and "-" or "", currency, s, dec_part)
end

-- ── CSV parsers ───────────────────────────────────────────────────────────

local TASK_NAMES  = { task=1, taskname=1, task_name=1, ["task name"]=1 }
local HOURS_NAMES = { hours=1, hoursdecimal=1, hours_decimal=1,
                      ["hours (decimal)"]=1, duration=1 }

local function parse_time_csv(path)
  local f = assert(io.open(path, "r"), "cannot open: " .. path)
  local hdrs = parse_row(f:read("*l") or "")
  local ti, hi = 1, 2
  for i, h in ipairs(hdrs) do
    local lh = h:lower():gsub("[%s_]","")
    if TASK_NAMES[lh]  then ti = i end
    if HOURS_NAMES[lh] then hi = i end
  end
  local rows, total = {}, 0.0
  for line in f:lines() do
    if line:match("%S") then
      local flds = parse_row(line)
      local task = trim(flds[ti] or "")
      local hrs  = tonumber(trim(flds[hi] or ""))
      if task ~= "" and not task:lower():match("^total") and hrs then
        total = total + hrs
        table.insert(rows, pandoc.MetaMap {
          task  = ms(task),
          hours = ms(string.format("%.2f", hrs)),
        })
      end
    end
  end
  f:close()
  return rows, total
end

-- Generic parser for materials / deductions.
-- Expected columns: item/description, qty, unit_price/price/rate, amount/total
-- qty and unit_price are optional.
local function parse_items_csv(path, currency)
  local f = assert(io.open(path, "r"), "cannot open: " .. path)
  local hdrs = parse_row(f:read("*l") or "")
  local item_c, qty_c, up_c, amt_c = 1, nil, nil, nil
  for i, h in ipairs(hdrs) do
    local lh = h:lower():gsub("[%s_]","")
    if lh=="item" or lh=="description"              then item_c = i end
    if lh=="qty"  or lh=="quantity"                 then qty_c  = i end
    if lh=="unitprice" or lh=="price" or lh=="rate" then up_c   = i end
    if lh=="amount" or lh=="total"                  then amt_c  = i end
  end
  if not amt_c then amt_c = #hdrs end

  local rows, total = {}, 0.0
  for line in f:lines() do
    if line:match("%S") then
      local flds = parse_row(line)
      local item = trim(flds[item_c] or "")
      local amt  = tonumber(trim(flds[amt_c] or "")) or 0.0
      if item ~= "" then
        total = total + amt
        -- Format unit_price with currency if the column exists and value is numeric
        local up_str = ""
        if up_c then
          local up_raw = trim(flds[up_c] or "")
          local up_num = tonumber(up_raw)
          up_str = (currency and up_num) and fmt_money(currency, up_num) or up_raw
        end
        table.insert(rows, pandoc.MetaMap {
          item       = ms(item),
          qty        = ms(qty_c and trim(flds[qty_c] or "") or ""),
          unit_price = ms(up_str),
          amount     = ms(currency and fmt_money(currency, amt) or string.format("%.2f", amt)),
        })
      end
    end
  end
  f:close()
  return rows, total
end

-- ── Filter entry point ────────────────────────────────────────────────────

function Meta(meta)

  -- Accept both time= and csv= (backward compat)
  local time_path = mstr(meta.time or meta.csv or "")
  if time_path == "" then
    io.stderr:write("csv_to_invoice: no 'time' (or 'csv') metadata — skipping\n")
    return meta
  end

  local rate     = tonumber(mstr((meta.billing or {}).rate)) or 60
  local currency = mstr((meta.billing or {}).currency)
  if currency == "" then currency = "$" end

  -- ── Time CSV ─────────────────────────────────────────────────────────────
  local time_rows, total_hours = parse_time_csv(time_path)
  if #time_rows == 0 then error("no valid rows in time CSV: " .. time_path) end

  local time_amount = math.floor(total_hours * rate + 0.5)

  meta.timesheet = pandoc.MetaList(time_rows)
  meta.billing["total_hours"]         = ms(decimal_to_hm(total_hours))
  meta.billing["total_hours_decimal"] = ms(string.format("%.2f", total_hours))
  meta.billing["amount_due"]          = ms(fmt_money(currency, time_amount))
  meta.time = nil; meta.csv = nil

  -- ── Materials CSV (optional) ──────────────────────────────────────────────
  local mat_total, mat_rows = 0.0, {}
  local mat_path = mstr(meta.materials or "")
  if mat_path ~= "" then
    mat_rows, mat_total = parse_items_csv(mat_path, currency)
    if #mat_rows > 0 then
      meta.materials_rows  = pandoc.MetaList(mat_rows)
      meta.materials_total = ms(fmt_money(currency, mat_total))
    end
    meta.materials = nil
  end

  -- ── Deductions CSV (optional) ─────────────────────────────────────────────
  local ded_total, ded_rows = 0.0, {}
  local ded_path = mstr(meta.deductions or "")
  if ded_path ~= "" then
    ded_rows, ded_total = parse_items_csv(ded_path, currency)
    if #ded_rows > 0 then
      meta.deductions_rows  = pandoc.MetaList(ded_rows)
      meta.deductions_total = ms(fmt_money(currency, ded_total))
    end
    meta.deductions = nil
  end

  -- ── Grand total ───────────────────────────────────────────────────────────
  local grand = time_amount + mat_total + ded_total
  meta.billing["grand_total"] = ms(fmt_money(currency, grand))

  -- ── Build items table (one row per section) ───────────────────────────────
  if meta.items and meta.items[1] then
    meta.items[1]["amount"] = ms(fmt_money(currency, time_amount))
    meta.items[1]["rate"]   = ms(currency .. tostring(rate) .. "/hr")
    meta.items[1]["qty"]    = ms(string.format("%.2f hrs", total_hours))
  end
  if #mat_rows > 0 then
    table.insert(meta.items, pandoc.MetaMap {
      description = ms("Materials"),
      qty         = ms(tostring(#mat_rows) .. " item" .. (#mat_rows>1 and "s" or "")),
      rate        = ms("—"),
      amount      = ms(fmt_money(currency, mat_total)),
    })
  end
  if #ded_rows > 0 then
    table.insert(meta.items, pandoc.MetaMap {
      description = ms("Deductions"),
      qty         = ms(""),
      rate        = ms("—"),
      amount      = ms(fmt_money(currency, ded_total)),
    })
  end

  -- ── Hoist --metadata convenience keys ────────────────────────────────────
  -- Note: --metadata serviceperiod=... is deliberately NOT hoisted here the
  -- same way number/invoicedate/duedate are - is_placeholder()'s "starts
  -- with an uppercase letter" heuristic would treat any real, human-readable
  -- period string ("May - November 2026") as itself still a placeholder and
  -- silently overwrite it with the auto-derived single-month value below.
  -- Handled explicitly, bypassing that check, in "Derive service period".
  local explicit_service_period = mstr(meta.serviceperiod or "")
  meta.serviceperiod = nil

  if meta.invoice then
    if meta.number      then meta.invoice["number"]   = meta.number;      meta.number      = nil end
    if meta.invoicedate then meta.invoice["date"]     = meta.invoicedate; meta.invoicedate = nil end
    if meta.duedate     then meta.invoice["due_date"] = meta.duedate;     meta.duedate     = nil end
  end
  if meta.description and meta.items and meta.items[1] then
    meta.items[1]["description"] = meta.description; meta.description = nil
  end

  -- ── Resolve invoice number ────────────────────────────────────────────────
  local inv_number = mstr(meta.invoice and meta.invoice["number"] or "")
  if is_placeholder(inv_number) then
    inv_number = next_number(read_last_number())
    if meta.invoice then meta.invoice["number"] = ms(inv_number) end
    io.stderr:write("csv_to_invoice: invoice number → " .. inv_number .. "\n")
  end
  write_number(inv_number)

  -- ── Resolve and format invoice date ──────────────────────────────────────
  local inv_date = mstr(meta.invoice and meta.invoice["date"] or "")
  if is_placeholder(inv_date) then
    inv_date = os.date("%Y-%m-%d")
  end
  if inv_date:match("^%d%d%d%d%-") then
    if meta.invoice then meta.invoice["date"] = ms(format_date_long(inv_date)) end
  end

  -- ── Derive service period ─────────────────────────────────────────────────
  local inv_y, inv_m = inv_date:match("(%d%d%d%d)-(%d%d)-")
  local month_name   = (inv_m and MONTHS[tonumber(inv_m)]) or "?"
  local svc_period   = month_name .. " " .. (inv_y or "")

  if explicit_service_period ~= "" then
    -- --metadata serviceperiod=... always wins outright, bypassing
    -- is_placeholder() entirely (see note above).
    svc_period = explicit_service_period
    if meta.invoice then meta.invoice["service_period"] = ms(svc_period) end
  else
    local stored_period = mstr(meta.invoice and meta.invoice["service_period"] or "")
    if is_placeholder(stored_period) then
      if meta.invoice then meta.invoice["service_period"] = ms(svc_period) end
    else
      svc_period = stored_period
    end
  end

  -- ── Format / suppress due date ────────────────────────────────────────────
  local due = mstr(meta.invoice and meta.invoice["due_date"] or "")
  if is_placeholder(due) then
    if meta.invoice then meta.invoice["due_date"] = nil end
  elseif due:match("^%d%d%d%d%-") then
    if meta.invoice then meta.invoice["due_date"] = ms(format_date_long(due)) end
  end

  -- ── Fill MMM YYYY placeholders in items[1] ────────────────────────────────
  if meta.items and meta.items[1] then
    local function fill(s) return s:gsub("MMM YYYY", svc_period) end
    local desc = mstr(meta.items[1]["description"] or "")
    if desc:find("MMM") then meta.items[1]["description"] = ms(fill(desc)) end
    if is_placeholder(mstr(meta.items[1]["period"] or "")) then
      meta.items[1]["period"] = ms(svc_period)
    end
  end

  -- ── Apply defaults.yaml fallbacks ────────────────────────────────────────
  local defaults = load_defaults("defaults.yaml")
  apply_default(meta, "payment_info", defaults)
  apply_default(meta, "notes",        defaults)

  return meta
end
