local atoms = require("mdwrap.atoms")
local blocks = require("mdwrap.blocks")
local chardata = require("mdwrap.chardata")
local conceal = require("mdwrap.conceal")
local layout = require("mdwrap.layout")

local CONCEAL_AWARE_WRAP = vim.fn.has("nvim-0.13") == 1
local OVERSCAN = 8
local BASE_MANAGED = { wrap = true, linebreak = false, breakindent = false, showbreak = "NONE", list = false }
local VALID_SCROLL_KEYS = { j = true, k = true, gj = true, gk = true }

local M = {}
local buffers, windows, parsed = {}, {}, {}
---@type mdwrap.DisplayOpts
local display_options = {}
local configured, pending, changing, warned = false, false, false, false

local function notify(message)
  vim.notify("[mdwrap display] " .. message, vim.log.levels.WARN)
end

local function supported()
  return vim.fn.has("nvim-0.11") == 1 and type(vim.api.nvim__ns_set) == "function"
end

local function display_mode()
  local mode = vim.api.nvim_get_mode().mode
  if mode == "v" or mode == "V" or mode == "\22" then return "v" end
  if mode == "n" or mode == "niI" or mode:sub(1, 2) == "no" then return "n" end
  if mode == "c" or mode == "cr" then return "c" end
  return mode:sub(1, 1) == "i" and "i" or nil
end

local function smooth_policy()
  if not CONCEAL_AWARE_WRAP then return false, false, nil end
  local opt = display_options.smooth_scroll
  if opt == false then return false, false, nil end
  if type(opt) == "table" then
    if opt.keys == false then return true, false, nil end
    if type(opt.keys) == "table" then return true, #opt.keys > 0, opt.keys end
  end
  return true, true, nil
end

local function target_managed_options()
  local result = vim.tbl_extend("force", {}, BASE_MANAGED)
  local smooth_on, keys_on = smooth_policy()
  if smooth_on then result.smoothscroll = true end
  if keys_on then result.scrolloff = 0 end
  return result, keys_on
end

local function effective_scrolloff(window, state)
  if state.managed and state.managed.scrolloff ~= nil then
    local saved = state.saved and state.saved.scrolloff
    if saved == nil or saved < 0 then
      return vim.api.nvim_get_option_value("scrolloff", { scope = "global" })
    end
    return saved
  end
  return vim.wo[window].scrolloff
end

local function max_scroll_steps(window, dir, view, desired)
  if desired <= 0 then return 0 end
  local top = math.max(0, (view.topline or 1) - 1)
  local skip = view.skipcol or 0
  if dir > 0 then
    local ok, h = pcall(vim.api.nvim_win_text_height, window, {
      start_row = top,
      start_vcol = skip,
      max_height = desired + 1,
    })
    if not ok or not h then return 0 end
    return math.max(0, math.min(desired, (h.all or 0) - 1))
  end
  local avail = 0
  if skip > 0 then
    local ok, h = pcall(vim.api.nvim_win_text_height, window, {
      start_row = top,
      end_row = top,
      end_vcol = skip,
      max_height = desired,
    })
    if ok and h then avail = avail + (h.all or 0) end
  end
  if avail < desired and top > 0 then
    local ok, h = pcall(vim.api.nvim_win_text_height, window, {
      start_row = 0,
      end_row = top - 1,
      max_height = desired - avail,
    })
    if ok and h then avail = avail + (h.all or 0) end
  end
  return math.max(0, math.min(desired, avail))
end

local function compute_smooth_motion(window, state, motion)
  local dir = motion == "gj" and 1 or -1
  local info = vim.fn.getwininfo(window)[1]
  if not info or info.height < 1 then return motion end
  local win_h = info.height
  local so = math.min(math.max(0, effective_scrolloff(window, state)), math.floor((win_h - 1) / 2))
  local cur = vim.api.nvim_win_get_cursor(window)
  local sp = vim.fn.screenpos(window, cur[1], cur[2] + 1)
  if not sp or sp.row == 0 then return motion end
  local rel_row = window == vim.api.nvim_get_current_win()
    and vim.fn.winline() or vim.api.nvim_win_call(window, vim.fn.winline)
  if rel_row < 1 then return motion end
  local raw_count = vim.v.count
  local count = vim.v.count1
  local desired = 0
  local view
  if dir > 0 then
    desired = math.max(0, (rel_row + count) - (win_h - so))
    if desired > 0 then view = vim.api.nvim_win_call(window, vim.fn.winsaveview) end
  else
    view = vim.api.nvim_win_call(window, vim.fn.winsaveview)
    if (view.topline or 1) > 1 or (view.skipcol or 0) > 0 then
      desired = math.max(0, (1 + so) - (rel_row - count))
    end
  end
  local scroll = desired > 0 and max_scroll_steps(window, dir, view, desired) or 0
  if scroll == 0 then return motion end
  local scroll_key = dir > 0 and "\005" or "\025"
  if raw_count == 0 then
    return string.rep(scroll_key, scroll) .. motion
  elseif scroll == raw_count then
    return scroll_key .. raw_count .. motion
  end
  return motion .. string.rep(scroll_key, scroll)
end

---@param motion "gj"|"gk"
---@return string
function M.motion(motion)
  assert(motion == "gj" or motion == "gk", '[mdwrap display] motion must be "gj" or "gk"')
  local smooth_on = smooth_policy()
  if not smooth_on then return motion end
  local window = vim.api.nvim_get_current_win()
  local state = windows[window]
  if not state or not vim.wo[window].smoothscroll or not vim.wo[window].wrap then
    return motion
  end
  return compute_smooth_motion(window, state, motion)
end

local function is_plain_vcount_expr(rhs, target_motion, physical_key)
  local compact = rhs:gsub("%s+", ""):gsub('"', "'")
  local g = "'" .. target_motion .. "'"
  local p = "'" .. physical_key .. "'"
  return compact == g
    or compact == "v:count==0?" .. g .. ":" .. p
    or compact == "v:count!=0?" .. p .. ":" .. g
    or compact == "v:count>0?" .. p .. ":" .. g
    or compact == "v:count?" .. p .. ":" .. g
    or compact == "!v:count?" .. g .. ":" .. p
    or compact == "v:count1==1?" .. g .. ":" .. p
end

local function evaluate_original_map(lhs, orig)
  if not orig then return lhs end
  if orig.expr == 1 then
    local ok, value
    if type(orig.callback) == "function" then
      ok, value = pcall(orig.callback)
    elseif type(orig.rhs) == "string" then
      ok, value = pcall(vim.fn.eval, orig.rhs)
    end
    if not ok or value == nil then return "" end
    local text = tostring(value)
    if orig.replace_keycodes == 1 then
      return vim.api.nvim_replace_termcodes(text, true, true, true)
    end
    return text
  end
  if type(orig.rhs) == "string" then
    return vim.api.nvim_replace_termcodes(orig.rhs, true, true, true)
  end
  return lhs
end

local function classify_keymap(lhs, target_motion, current, explicit)
  local has_map = type(current) == "table" and next(current) ~= nil
  if explicit then
    if has_map and current.expr == 1 then return "expr", current end
    return "explicit", has_map and current or nil
  end
  if not has_map then
    if lhs == "gj" or lhs == "gk" then return "plain", nil end
    return nil, nil
  end
  if current.noremap ~= 1 or current.callback ~= nil or type(current.rhs) ~= "string" then
    return nil, nil
  end
  if current.expr == 1 then
    local physical = target_motion == "gj" and "j" or "k"
    if is_plain_vcount_expr(current.rhs, target_motion, physical) then
      return "expr", current
    end
    return nil, nil
  end
  if current.rhs == target_motion then
    return "plain", current
  end
  return nil, nil
end

local function smooth_move_expr(buffer, lhs, target_motion, kind, orig)
  local window = vim.api.nvim_get_current_win()
  local state = windows[window]
  local active = state and state.buf == buffer and state.keys_enabled
    and vim.wo[window].smoothscroll and vim.wo[window].wrap
  if not active then
    return evaluate_original_map(lhs, orig)
  end
  if kind == "expr" then
    local resolved = evaluate_original_map(lhs, orig)
    if resolved == "gj" or resolved == "gk" then
      return compute_smooth_motion(window, state, resolved)
    end
    return resolved
  end
  return compute_smooth_motion(window, state, target_motion)
end

local function is_our_keymap(buffer, entry)
  if not vim.api.nvim_buf_is_valid(buffer) then return false end
  local cur = vim.api.nvim_buf_call(buffer, function()
    return vim.fn.maparg(entry.lhs, entry.mode, false, true)
  end)
  return type(cur) == "table" and cur.buffer == 1 and cur.callback == entry.callback
end

local function detach_buffer_keymaps(buffer)
  local buf_state = buffers[buffer]
  if not buf_state or not buf_state.keymaps then return end
  local keymaps = buf_state.keymaps
  buf_state.keymaps = nil
  if not vim.api.nvim_buf_is_valid(buffer) then return end
  for _, entry in ipairs(keymaps.installed) do
    if is_our_keymap(buffer, entry) then
      pcall(vim.keymap.del, entry.mode, entry.lhs, { buffer = buffer })
      if entry.saved then
        vim.api.nvim_buf_call(buffer, function()
          pcall(vim.fn.mapset, entry.mode, false, entry.saved)
        end)
      end
    end
  end
end

local function sync_buffer_keymaps(buffer)
  local buf_state = buffers[buffer]
  if not buf_state or not vim.api.nvim_buf_is_valid(buffer) then return end
  local _, keys_on, explicit_keys = smooth_policy()
  local has_active_window = false
  if keys_on then
    for _, state in pairs(windows) do
      if state.buf == buffer and state.keys_enabled then
        has_active_window = true
        break
      end
    end
  end
  if not has_active_window then
    detach_buffer_keymaps(buffer)
    return
  end
  local signature = vim.json.encode({ explicit_keys or "auto" })
  if buf_state.keymaps and buf_state.keymaps.signature == signature then
    local kept = {}
    for _, entry in ipairs(buf_state.keymaps.installed) do
      if is_our_keymap(buffer, entry) then kept[#kept + 1] = entry end
    end
    buf_state.keymaps.installed = kept
    return
  end
  detach_buffer_keymaps(buffer)
  local installed = {}
  local is_explicit = explicit_keys ~= nil
  local candidates = explicit_keys or { "gj", "gk", "j", "k" }
  local seen = {}
  for _, lhs in ipairs(candidates) do
    if not seen[lhs] then
      seen[lhs] = true
      local target_motion = (lhs == "j" or lhs == "gj") and "gj" or "gk"
      for _, mode in ipairs({ "n", "x" }) do
        local current = vim.api.nvim_buf_call(buffer, function()
          return vim.fn.maparg(lhs, mode, false, true)
        end)
        local has_map = type(current) == "table" and next(current) ~= nil
        local saved_buf_map = (has_map and current.buffer == 1) and current or nil
        local kind, orig = classify_keymap(lhs, target_motion, current, is_explicit)
        if kind then
          local wrapper = function()
            return smooth_move_expr(buffer, lhs, target_motion, kind, orig)
          end
          vim.keymap.set(mode, lhs, wrapper, {
            buffer = buffer, expr = true, replace_keycodes = false, silent = true, noremap = true,
          })
          installed[#installed + 1] = { mode = mode, lhs = lhs, callback = wrapper, saved = saved_buf_map }
        end
      end
    end
  end
  buf_state.keymaps = { signature = signature, installed = installed }
end

local function release(window)
  local state = windows[window]
  if not state then return end
  windows[window] = nil
  if vim.api.nvim_buf_is_valid(state.buf) then
    vim.api.nvim_buf_clear_namespace(state.buf, state.ns, 0, -1)
  end
  if vim.api.nvim_win_is_valid(window) then
    changing = true
    for name, value in pairs(state.managed or BASE_MANAGED) do
      if vim.api.nvim_get_option_value(name, { win = window, scope = "local" }) == value then
        vim.api.nvim_set_option_value(name, state.saved[name], { win = window, scope = "local" })
      end
    end
    changing = false
  end
  sync_buffer_keymaps(state.buf)
end

local function release_buffer(buffer)
  local targets = {}
  for window, state in pairs(windows) do
    if state.buf == buffer then targets[#targets + 1] = window end
  end
  for _, window in ipairs(targets) do release(window) end
  detach_buffer_keymaps(buffer)
end

local function fail(buffer, message)
  local state = buffers[buffer]
  local already_failed = state and state.failed
  if state then state.failed = true end
  release_buffer(buffer)
  if not already_failed then
    notify("disabled for buffer " .. buffer .. ": " .. tostring(message))
  end
end

local function acquire(window, buffer)
  local state = windows[window]
  if state and state.buf ~= buffer then release(window); state = nil end
  if not state then
    local namespace = vim.api.nvim_create_namespace("mdwrap.display." .. window)
    conceal.ignore_namespace(namespace)
    vim.api.nvim__ns_set(namespace, { wins = { window } })
    state = {
      buf = buffer, ns = namespace, saved = {}, managed = {},
      cache = {}, plans = {}, row_marks = {},
    }
    windows[window] = state
  end
  local next_managed, keys_on = target_managed_options()
  changing = true
  for name, old_value in pairs(state.managed) do
    if next_managed[name] == nil then
      if vim.api.nvim_get_option_value(name, { win = window, scope = "local" }) == old_value then
        vim.api.nvim_set_option_value(name, state.saved[name], { win = window, scope = "local" })
      end
      state.saved[name] = nil
    end
  end
  for name, value in pairs(next_managed) do
    local current = vim.api.nvim_get_option_value(name, { win = window, scope = "local" })
    if state.saved[name] == nil or current ~= value then state.saved[name] = current end
    if current ~= value then vim.api.nvim_set_option_value(name, value, { win = window, scope = "local" }) end
  end
  changing = false
  state.managed = next_managed
  state.keys_enabled = keys_on
  sync_buffer_keymaps(buffer)
  return state
end

local function shifted_marks(marks, first, last)
  local result = {}
  for _, mark in ipairs(marks) do
    if mark.cs < last and mark.ce >= first then
      local start = math.max(mark.cs, first)
      local ending = math.min(mark.ce, last)
      result[#result + 1] = {
        sc = start - first, ce = math.max(start, ending) - first,
        add = mark.cs >= first and mark.cs < last and mark.add or 0,
      }
    end
  end
  return result
end

local function sum_width(items)
  local width = 0
  for _, item in ipairs(items) do width = width + item.width end
  return width
end

local function native_text_width(text)
  -- 0.13 的逻辑子串从第 0 列独立度量，不能让窗口 wrap 改变自然宽。
  if CONCEAL_AWARE_WRAP then return vim.api.nvim_strwidth(text) end
  return vim.fn.strdisplaywidth(text)
end

local function native_width(source, first, last, cached, hidden_first)
  local width = native_text_width(source:sub(first + 1, last))
  if CONCEAL_AWARE_WRAP then
    for index = hidden_first or 1, #cached.wrap_hidden do
      local range = cached.wrap_hidden[index]
      if range.sc >= last then break end
      local start, ending = math.max(first, range.sc), math.min(last, range.ec)
      if start < ending then
        width = width - native_text_width(source:sub(start + 1, ending))
      end
    end
  end
  for _, mark in ipairs(cached.marks) do
    if mark.cs >= first and mark.cs < last then width = width + (mark.inline or 0) end
  end
  return width
end

local function blank_gap(source, first, last, cached)
  local cursor = first
  for _, range in ipairs(cached.hidden) do
    local start, ending = cached.offset + range.sc, cached.offset + range.ec
    if start >= last then break end
    if ending > cursor then
      if not source:sub(cursor + 1, math.min(start, last)):match("^ *$") then return false end
      cursor = math.min(ending, last)
    end
  end
  return source:sub(cursor + 1, last):match("^ *$") ~= nil
end

local function plan_breaks(source, cached, plan)
  local endings = {}
  for index, current in ipairs(plan) do
    local following = plan[index + 1]
    local ending = following and cached.offset + cached.atoms[following.first].sc or #source
    local column = cached.offset + cached.atoms[current.last].ec
    if not blank_gap(source, column, ending, cached) then return nil end
    endings[#endings + 1] = ending
  end
  return endings
end

local function padding_marks(source, row, rest_width, endings, width, cached)
  local result = {}
  local start, indentation = 0, 0
  local hidden_first = 1
  for index, ending in ipairs(endings) do
    if CONCEAL_AWARE_WRAP then
      while hidden_first <= #cached.wrap_hidden and cached.wrap_hidden[hidden_first].ec <= start do
        hidden_first = hidden_first + 1
      end
    end
    local occupied = native_width(source, start, ending, cached, hidden_first) + indentation
    if occupied > width then return nil end
    local padding = width - occupied + rest_width
    if index < #endings and padding > 0 then
      result[#result + 1] = { row, ending, {
        virt_text = { { string.rep(" ", padding) } }, virt_text_pos = "inline", priority = 0,
        right_gravity = false,
      } }
    end
    start, indentation = ending, rest_width
  end
  return result
end

local function forbidden_prefix(item)
  if item.class == "punct_no_break_before" then return item.text end
  local length = 0
  while length < #item.text and chardata.half_break_before[item.text:sub(length + 1, length + 1)] do
    length = length + 1
  end
  return item.text:sub(1, length)
end

local function link_punctuation_marks(source, row, cached, link, following, width)
  local punctuation, start, ending = "", nil, 0
  for index = following, #cached.atoms do
    local item = cached.atoms[index]
    local prefix = forbidden_prefix(item)
    if prefix == "" then break end
    -- A concealed closing bracket (notably a wiki link's outer bracket) is
    -- part of the source run, but must not reappear in the overlay.
    if item.width > 0 then punctuation = punctuation .. prefix end
    start = start or cached.offset + item.sc
    ending = cached.offset + item.sc + #prefix
    if #prefix < #item.text then break end
  end
  if not start or punctuation == "" then return nil end
  local overlay_column = cached.offset + (link.label_end or link.ec - 1)
  -- A layout break does not guarantee a native screen-row break. Keep the
  -- source punctuation when its following text could occupy the overlay.
  if native_width(source, 0, start, cached) < width then return nil end
  -- Only the first native row has a provably free destination. On later rows,
  -- reserve cells with inline text so punctuation cannot overwrite visible text.
  local position = native_width(source, 0, overlay_column, cached)
    + vim.fn.strdisplaywidth(punctuation) <= width and "overlay" or "inline"
  local spaces = source:sub(ending + 1):match("^ *") or ""
  return {
    { row, start, { end_col = ending + #spaces, conceal = "" } },
    { row, overlay_column, { virt_text = { { punctuation } }, virt_text_pos = position, priority = 0 } },
  }
end

local function row_plan(window, state, row, prefix, rest_prefix, width, plan_width, mode, cursor_range)
  local previous = state.plans[row]
  state.plans[row] = nil
  if (vim.wo[window].number or vim.wo[window].relativenumber)
      and vim.o.cpoptions:find("n", 1, true) then return {} end
  local source = vim.api.nvim_buf_get_lines(state.buf, row, row + 1, false)[1]
  if not source or source:find("\t", 1, true) or source:find("\226\128\139", 1, true) then return {} end
  local level = vim.wo[window].conceallevel
  if level ~= 0 and level ~= 3 then return {} end
  local concealed = level == 3 and (not cursor_range or row < cursor_range[1] or row > cursor_range[2]
    or vim.wo[window].concealcursor:find(mode, 1, true) ~= nil)
  local marks, unsafe = conceal.gather(state.buf, row, row, nil, {
    conceal = concealed, conceallevel = level, overlap = true, win = window,
  })
  if unsafe then return {} end
  local query = concealed and vim.treesitter.highlighter.active[state.buf] ~= nil
  local key = vim.json.encode({ source, prefix, rest_prefix, concealed, query, marks, vim.o.ambiwidth })
  local cached = state.cache[row]
  if not cached or cached.key ~= key then
    local offset = #prefix
    local body = source:sub(offset + 1)
    if body == "" then return {} end
    local prefix_atoms, prefix_hidden = {}, nil
    if prefix ~= "" then
      prefix_atoms, prefix_hidden = atoms.atomize_mapped(prefix, {
        query_conceal = false, extmark_conceal = shifted_marks(marks, 0, offset),
      })
    end
    local body_atoms, hidden = atoms.atomize_mapped(body, {
      conceal = concealed, query_conceal = query,
      extmark_conceal = shifted_marks(marks, offset, #source),
    })
    local wrap_hidden
    if CONCEAL_AWARE_WRAP then
      if offset == 0 then
        wrap_hidden = hidden
      else
        wrap_hidden = prefix_hidden or {}
        for _, range in ipairs(hidden) do
          wrap_hidden[#wrap_hidden + 1] = { sc = offset + range.sc, ec = offset + range.ec }
        end
      end
    end
    cached = {
      key = key, offset = offset, prefix_width = sum_width(prefix_atoms),
      atoms = body_atoms, hidden = hidden, wrap_hidden = wrap_hidden, marks = marks,
    }
    cached.rest_width = math.max(0,
      vim.fn.strdisplaywidth(rest_prefix) - vim.fn.strdisplaywidth(prefix) + cached.prefix_width)
    local leading_width, leading_end = 0, 0
    for _, item in ipairs(cached.atoms) do
      if item.class ~= "space" then break end
      leading_width, leading_end = leading_width + item.width, item.ec
    end
    cached.first_width = cached.prefix_width + leading_width
    if not CONCEAL_AWARE_WRAP then
      cached.native_prefix_width = native_width(source, 0, offset + leading_end, cached)
    end
    state.cache[row] = cached
  end
  if cached.first_width >= plan_width or cached.rest_width >= plan_width then return {} end
  local options = require("mdwrap").options
  local wrap_sentence = display_options.wrap_sentence
  if wrap_sentence == nil then wrap_sentence = options.wrap_sentence end
  local settings = {
    width = plan_width, prefix_first_width = cached.first_width, prefix_rest_width = cached.rest_width,
    wrap_sentence = wrap_sentence, cjk_break_at_punct_only = options.cjk_break_at_punct_only,
    bracket_as_unit = options.bracket_as_unit,
  }
  local plan_key = vim.json.encode({
    source, prefix, rest_prefix, width, plan_width, level, vim.o.ambiwidth,
    wrap_sentence, options.cjk_break_at_punct_only, options.bracket_as_unit,
  })
  local preserve = mode == "c" or mode == "v" or (mode == "i" and display_options.insert_mode == "wrap")
  local exact_key = key .. "\0" .. plan_key .. (preserve and "\1" or "\0")
  if previous and previous.exact_key == exact_key and previous.marks then
    state.plans[row] = previous
    return previous.marks
  end
  if preserve and previous and previous.key == plan_key and previous.endings then
    local result = padding_marks(source, row, cached.rest_width, previous.endings, width, cached)
    if result then
      state.plans[row] = { key = plan_key, endings = previous.endings, exact_key = exact_key, marks = result }
      return result
    end
  end
  local plan = layout.plan(cached.atoms, settings)
  if not plan then return {} end
  local endings = plan_breaks(source, cached, plan)
  local result = endings and padding_marks(source, row, cached.rest_width, endings, width, cached)
  if not result and not CONCEAL_AWARE_WRAP then
    local visual_plan = plan
    if not cached.native_atoms then
      cached.native_atoms = vim.deepcopy(cached.atoms)
      for _, item in ipairs(cached.native_atoms) do
        item.width = native_width(source, cached.offset + item.sc, cached.offset + item.ec, cached)
      end
    end
    settings.prefix_first_width = cached.native_prefix_width
    plan = layout.plan(cached.native_atoms, settings)
    -- Do not split an attached link from its preceding text merely because the
    -- hidden destination occupies native columns. Keep following punctuation
    -- at the link's visible end instead of at the native continuation's start.
    local visual_index = 1
    local punctuation_marks = {}
    for _, current in ipairs(plan or {}) do
      local first = current.first
      local visual = visual_plan[visual_index]
      while visual and visual.first < first do
        visual_index = visual_index + 1
        visual = visual_plan[visual_index]
      end
      local item, previous_atom = cached.atoms[first], cached.atoms[first - 1]
      if (not visual or visual.first ~= first) and item.atomic_kind == "link"
          and previous_atom and previous_atom.class ~= "space"
          and cached.native_atoms[first].width > item.width then
        local marks_for_link = link_punctuation_marks(source, row, cached, item, first + 1, width)
        if not marks_for_link then return {} end
        vim.list_extend(punctuation_marks, marks_for_link)
      end
    end
    if #punctuation_marks > 0 then
      state.plans[row] = { key = plan_key, endings = nil, exact_key = exact_key, marks = punctuation_marks }
      return punctuation_marks
    end
    endings = plan and plan_breaks(source, cached, plan)
    result = endings and padding_marks(source, row, cached.rest_width, endings, width, cached)
  end
  local final_marks = result or {}
  if result then
    state.plans[row] = { key = plan_key, endings = endings, exact_key = exact_key, marks = final_marks }
  end
  return final_marks
end

local function step_visible(window, row, limit, delta)
  if not vim.wo[window].foldenable then
    return math.min(limit, math.max(0, row + delta * OVERSCAN))
  end
  local count = 0
  return vim.api.nvim_win_call(window, function()
    local cur = row
    while count < OVERSCAN do
      local next_row = cur + delta
      if next_row < 0 or next_row > limit then break end
      local folded = delta < 0 and vim.fn.foldclosed(next_row + 1) or vim.fn.foldclosedend(next_row + 1)
      cur = (folded ~= -1) and (folded - 1) or next_row
      count = count + 1
    end
    return cur
  end)
end

local function target_range(window, buffer, toprow, botrow, text_height)
  local last = math.max(0, vim.api.nvim_buf_line_count(buffer) - 1)
  local top, bot = toprow, botrow
  if not top or not bot then
    local view = vim.api.nvim_win_call(window, vim.fn.winsaveview)
    top = math.min(math.max(0, (view.topline or 1) - 1), last)
    local ok, h = pcall(vim.api.nvim_win_text_height, window, {
      start_row = top,
      start_vcol = view.skipcol or 0,
      max_height = math.max(1, text_height or vim.api.nvim_win_get_height(window)),
    })
    bot = (ok and h and h.end_row) and math.min(h.end_row, last) or top
  else
    top = math.min(math.max(0, top), last)
    bot = math.min(math.max(top, bot), last)
  end
  return step_visible(window, top, last, -1), step_visible(window, bot, last, 1), top, bot
end

local function active_cursor_range(window, buffer, mode, active_window)
  local cursor_row = window == active_window and vim.api.nvim_win_get_cursor(window)[1] - 1 or nil
  local cursor_range = cursor_row and { cursor_row, cursor_row } or nil
  if mode == "v" and window == active_window and buffer == vim.api.nvim_win_get_buf(active_window) then
    local active_row = vim.api.nvim_win_get_cursor(active_window)[1] - 1
    local anchor = vim.fn.getpos("v")[2] - 1
    cursor_range = { math.min(anchor, active_row), math.max(anchor, active_row) }
  end
  return cursor_row, cursor_range
end

local function invalidate_window_marks(buffer, state)
  if vim.api.nvim_buf_is_valid(buffer) then
    vim.api.nvim_buf_clear_namespace(buffer, state.ns, 0, -1)
  end
  state.cache, state.plans, state.row_marks = {}, {}, {}
  state.tick, state.lo, state.hi, state.toprow, state.botrow = nil, nil, nil, nil, nil
end

local function sync_window_marks(window, state, buffer, mode, active_window, toprow, botrow)
  local cursor_row, cursor_range = active_cursor_range(window, buffer, mode, active_window)
  local info = vim.fn.getwininfo(window)[1]
  local width = vim.api.nvim_win_get_width(window) - info.textoff
  state.width, state.textoff = width, info.textoff
  local margin = display_options.right_margin
  if margin == nil or margin == "auto" then margin = info.textoff end
  local plan_width = math.min(width - margin, display_options.max_width or width)
  if plan_width < 1 then
    invalidate_window_marks(buffer, state)
    return
  end
  local tick = vim.api.nvim_buf_get_changedtick(buffer)
  if state.tick ~= nil and state.tick ~= tick then
    invalidate_window_marks(buffer, state)
  end
  if not parsed[buffer] or parsed[buffer].tick ~= tick then
    parsed[buffer] = { tick = tick, blocks = blocks.split(buffer) }
  end
  local lo, hi, resolved_top, resolved_bot = target_range(window, buffer, toprow, botrow, info.height)
  local desired = {}
  for _, block in ipairs(parsed[buffer].blocks) do
    if block.action == "wrap" and block.erow >= lo and block.srow <= hi then
      for row = math.max(block.srow, lo), math.min(block.erow, hi) do
        if mode == "i" and display_options.insert_mode ~= "wrap" and row == cursor_row then
          state.plans[row] = nil
          desired[row] = {}
        else
          local prefix = block.content_prefix[row - block.srow + 1] or ""
          desired[row] = row_plan(window, state, row, prefix, block.prefix_rest, width, plan_width, mode, cursor_range)
        end
      end
    end
  end
  if tick ~= vim.api.nvim_buf_get_changedtick(buffer) then M.request_refresh(); return end
  local line_count = vim.api.nvim_buf_line_count(buffer)
  for old_row in pairs(state.row_marks) do
    if desired[old_row] == nil then
      if old_row < line_count then
        vim.api.nvim_buf_clear_namespace(buffer, state.ns, old_row, old_row + 1)
      else
        vim.api.nvim_buf_clear_namespace(buffer, state.ns, math.min(old_row, line_count), -1)
      end
      state.row_marks[old_row] = nil
    end
  end
  for row, marks in pairs(desired) do
    local existing = state.row_marks[row]
    if not rawequal(existing, marks) and not vim.deep_equal(existing, marks) then
      vim.api.nvim_buf_clear_namespace(buffer, state.ns, row, row + 1)
      for _, mark in ipairs(marks) do
        vim.api.nvim_buf_set_extmark(buffer, state.ns, mark[1], mark[2], mark[3])
      end
    end
    state.row_marks[row] = #marks > 0 and marks or nil
  end
  state.tick, state.lo, state.hi = tick, lo, hi
  state.toprow, state.botrow, state.last_mode = resolved_top, resolved_bot, mode
  state.cursor_lo = cursor_range and cursor_range[1] or -1
  state.cursor_hi = cursor_range and cursor_range[2] or -1
end

local function refresh_window(window, buffer, mode, active_window)
  local state = acquire(window, buffer)
  sync_window_marks(window, state, buffer, mode, active_window)
end

function M.refresh()
  pending = false
  local mode = display_mode()
  local active_window = vim.api.nvim_get_current_win()
  local visible = {}
  for _, window in ipairs(vim.api.nvim_list_wins()) do
    visible[window] = true
    local buffer = vim.api.nvim_win_get_buf(window)
    local state = buffers[buffer]
    if state and state.enabled and state.rendered and not state.failed
        and mode and not vim.wo[window].diff then
      local ok, message = pcall(refresh_window, window, buffer, mode, active_window)
      changing = false
      if not ok then fail(buffer, message) end
    else
      release(window)
    end
  end
  local closed = {}
  for window in pairs(windows) do if not visible[window] then closed[#closed + 1] = window end end
  for _, window in ipairs(closed) do release(window) end
end

function M.request_refresh()
  if pending then return end
  pending = true
  vim.schedule(M.refresh)
end

local function validate_smooth_scroll(smooth_scroll)
  if smooth_scroll == nil or type(smooth_scroll) == "boolean" then return end
  assert(type(smooth_scroll) == "table",
    "[mdwrap display] smooth_scroll must be a boolean or an options table")
  local keys = smooth_scroll.keys
  if keys == nil or keys == false then return end
  assert(type(keys) == "table", '[mdwrap display] smooth_scroll.keys must be false or a list of keys')
  for _, key in ipairs(keys) do
    assert(type(key) == "string" and VALID_SCROLL_KEYS[key],
      '[mdwrap display] smooth_scroll.keys entries must be "j", "k", "gj" or "gk"')
  end
end

---@param opts mdwrap.DisplayOpts?
function M.configure(opts)
  if not supported() then
    if not warned then notify("requires Neovim >= 0.11 with nvim__ns_set; integration is disabled"); warned = true end
    return false
  end
  local max_width = opts and opts.max_width
  if max_width ~= nil then
    assert(type(max_width) == "number" and max_width >= 1 and max_width % 1 == 0,
      "[mdwrap display] max_width must be a positive integer")
  end
  local right_margin = opts and opts.right_margin
  assert(right_margin == nil or right_margin == "auto"
    or (type(right_margin) == "number" and right_margin >= 0 and right_margin % 1 == 0),
    '[mdwrap display] right_margin must be "auto" or a non-negative integer')
  local insert_mode = opts and opts.insert_mode
  assert(insert_mode == nil or insert_mode == "native" or insert_mode == "wrap",
    '[mdwrap display] insert_mode must be "native" or "wrap"')
  validate_smooth_scroll(opts and opts.smooth_scroll)
  display_options = vim.deepcopy(opts or {})
  if configured then
    M.request_refresh()
    return true
  end
  configured = true
  vim.api.nvim_set_decoration_provider(vim.api.nvim_create_namespace("mdwrap.display.geometry"), {
    on_win = function(_, window, buffer, toprow, botrow)
      local state = windows[window]
      if not state or state.buf ~= buffer then return false end
      local buf_state = buffers[buffer]
      if not buf_state or not buf_state.enabled or not buf_state.rendered
          or buf_state.failed or vim.wo[window].diff then
        return false
      end
      local mode = display_mode()
      if not mode then
        M.request_refresh()
        return false
      end
      local info = vim.fn.getwininfo(window)[1]
      if not info then return false end
      local width = vim.api.nvim_win_get_width(window) - info.textoff
      local tick = vim.api.nvim_buf_get_changedtick(buffer)
      local active_window = vim.api.nvim_get_current_win()
      local _, cursor_range = active_cursor_range(window, buffer, mode, active_window)
      local c_lo = cursor_range and cursor_range[1] or -1
      local c_hi = cursor_range and cursor_range[2] or -1
      local needs_sync = state.width ~= width
        or state.textoff ~= info.textoff
        or state.tick ~= tick
        or state.last_mode ~= mode
        or state.cursor_lo ~= c_lo
        or state.cursor_hi ~= c_hi
        or not state.lo
        or toprow < state.lo
        or botrow > state.hi
        or state.toprow ~= toprow
        or state.botrow ~= botrow
      if needs_sync then
        local ok, message = pcall(sync_window_marks, window, state, buffer, mode, active_window, toprow, botrow)
        if not ok then
          vim.api.nvim_buf_clear_namespace(buffer, state.ns, 0, -1)
          vim.schedule(function() fail(buffer, message) end)
        end
      end
      return false
    end,
  })
  local group = vim.api.nvim_create_augroup("MdwrapDisplay", { clear = true })
  local known_windows = {}
  local last_window = vim.api.nvim_get_current_win()
  for _, window in ipairs(vim.api.nvim_list_wins()) do known_windows[window] = true end
  vim.api.nvim_create_autocmd("WinLeave", {
    group = group,
    callback = function() last_window = vim.api.nvim_get_current_win() end,
  })
  vim.api.nvim_create_autocmd("WinNew", {
    group = group,
    callback = function()
      local parent = windows[vim.api.nvim_get_current_win()]
        or windows[vim.fn.win_getid(vim.fn.winnr("#"))]
        or (last_window and windows[last_window])
      for _, window in ipairs(vim.api.nvim_list_wins()) do
        if not known_windows[window] then
          known_windows[window] = true
          if parent then
            local is_normal = vim.api.nvim_win_get_config(window).relative == ""
            changing = true
            for name, value in pairs(parent.managed or BASE_MANAGED) do
              if (is_normal or name == "scrolloff" or name == "smoothscroll")
                  and vim.api.nvim_get_option_value(name, { win = window, scope = "local" }) == value then
                vim.api.nvim_set_option_value(name, parent.saved[name], { win = window, scope = "local" })
              end
            end
            changing = false
          end
        end
      end
      M.request_refresh()
    end,
  })
  vim.api.nvim_create_autocmd({
    "BufReadPost", "BufWinEnter", "WinEnter", "WinResized", "VimResized", "WinScrolled",
    "TextChanged", "TextChangedI", "TextChangedP", "CursorMoved", "CursorMovedI", "ModeChanged", "OptionSet",
  }, {
    group = group,
    callback = function(event)
      if changing then return end
      if event.event == "BufReadPost" then
        parsed[event.buf] = nil
        for _, win_state in pairs(windows) do
          if win_state.buf == event.buf then invalidate_window_marks(event.buf, win_state) end
        end
      elseif event.event == "OptionSet" then
        local window = vim.api.nvim_get_current_win()
        local window_state = windows[window]
        local active_managed = window_state and window_state.managed or nil
        if window_state and active_managed and active_managed[event.match] ~= nil
            and vim.v.option_command ~= "setglobal" then
          window_state.saved[event.match] = vim.api.nvim_get_option_value(event.match, { win = window, scope = "local" })
        end
        for _, state in pairs(windows) do state.cache, state.plans = {}, {} end
      end
      local mode = display_mode()
      if not mode then
        local targets = vim.tbl_keys(windows)
        for _, window in ipairs(targets) do release(window) end
        return
      end
      if event.event == "WinScrolled" or event.event == "CursorMoved" or event.event == "CursorMovedI" then
        local active_window = vim.api.nvim_get_current_win()
        local needs_full_refresh = false
        for _, window in ipairs(vim.api.nvim_list_wins()) do
          local buffer = vim.api.nvim_win_get_buf(window)
          local buf_state = buffers[buffer]
          local win_state = windows[window]
          local should_active = buf_state and buf_state.enabled and buf_state.rendered
            and not buf_state.failed and not vim.wo[window].diff
          if should_active then
            if win_state and win_state.buf == buffer then
              local ok, message = pcall(sync_window_marks, window, win_state, buffer, mode, active_window)
              if not ok then fail(buffer, message) end
            else
              needs_full_refresh = true
            end
          elseif win_state then
            needs_full_refresh = true
          end
        end
        if not needs_full_refresh then return end
      end
      M.request_refresh()
    end,
  })
  vim.api.nvim_create_autocmd("BufWipeout", {
    group = group,
    callback = function(event)
      release_buffer(event.buf)
      buffers[event.buf], parsed[event.buf] = nil, nil
    end,
  })
  vim.api.nvim_create_autocmd("WinClosed", {
    group = group,
    callback = function(event)
      local window = tonumber(event.match)
      if window then
        known_windows[window] = nil
        release(window)
      end
    end,
  })
  return true
end

function M.render(context)
  if not configured then return end
  local state = buffers[context.buf] or { enabled = true }
  state.rendered = true
  buffers[context.buf] = state
  M.request_refresh()
end

function M.clear(context)
  local state = buffers[context.buf]
  if not state then return end
  state.rendered = false
  M.request_refresh()
end

function M.command(action)
  action = action ~= "" and action or "toggle"
  if action ~= "enable" and action ~= "disable" and action ~= "toggle" then
    notify("expected enable, disable or toggle")
    return
  end
  local buffer = vim.api.nvim_get_current_buf()
  if not configured then
    notify("pass mdwrap.integrations.render_markdown.extend(render_opts) to render-markdown.setup() first")
    return
  end
  local state = buffers[buffer] or { enabled = true }
  buffers[buffer] = state
  state.enabled = action == "enable" or (action == "toggle" and not state.enabled)
  if action == "enable" then state.failed = nil end
  if not state.enabled then release_buffer(buffer) end
  M.request_refresh()
end

return M
