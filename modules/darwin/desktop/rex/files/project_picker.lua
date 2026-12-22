-- Use the local CLI for cross-session discovery and focus. Rex reserves
-- session.attach for standalone scripts.
local home = os.getenv("HOME")
local helper = home .. "/.config/rex/projects.py"
-- Rex.app starts outside the login shell. Keep these paths local to the picker.
local bin = "/etc/profiles/per-user/" .. home:match("[^/]+$") .. "/bin"
local path = bin .. ":/opt/homebrew/bin:/run/current-system/sw/bin:/usr/bin:/bin"

local function run(argv, input)
  table.insert(argv, 1, "/usr/bin/env")
  local r, err = rex.exec(argv, { stdin = input, timeout = 15, env = { PATH = path } })
  if not r then error(err, 0) end
  if r.timed_out then error("Project lookup timed out. Check open tabs before retrying.", 0) end
  if not r.ok then error(r.stderr, 0) end
  return r.stdout
end

local function lookup(ctx, request)
  if not ctx.session_id or ctx.server then
    error("Open the picker from a local Rex session.", 0)
  end
  request = request or {}
  request.session = ctx.session_id
  return rex.json.decode(run({ "python3", "-I", "-B", helper }, rex.json.encode(request)))
end

local function select_session(ctx, target)
  rex.client.queue("session.select", target)
  rex.client.queue("session.expand", { session_id = target.session_id })
  -- Snapshot disables this action when every other session is already collapsed.
  if target.session_id ~= ctx.session_id then
    rex.client.queue("session.collapse_others", { session_id = target.session_id })
  end
end

local function pick(title, placeholder, items)
  local id, reason, detail = rex.ui.pick {
    title = title, placeholder = placeholder, items = items,
  }
  if not id and reason ~= "cancelled" and reason ~= "timeout" then
    error(detail or reason or "Could not open the project picker.", 0)
  end
  return id
end

local function choices(project, tools)
  local items = {}
  for _, pane in ipairs(project.panes) do
    table.insert(items, {
      id = pane.block, title = "Focus " .. pane.program, subtitle = pane.label,
      detail = pane.focused and "Last focused" or "", icon = "terminal",
    })
  end
  if not tools then return items end
  table.insert(items, { id = "shell", title = "New shell tab", icon = "plus" })
  table.insert(items, { id = "nvim", title = "Open Neovim in a new tab", icon = "code" })
  if project.branch then
    table.insert(items, { id = "lazygit", title = "Open LazyGit in a new tab", icon = "branch" })
  end
  table.insert(items, { id = "compare", title = "Compare with another checkout…",
    subtitle = "Two read-only editors and a shell in the first checkout", icon = "folder" })
  if project.url then
    table.insert(items, {
      id = "web", title = "Open origin in browser", subtitle = project.url, icon = "globe",
    })
  end
  return items
end

local function picker(ctx, tools)
  local items = lookup(ctx)
  if #items == 0 then error("No projects found in ~/projects/work or ~/projects/personal.", 0) end
  local path = pick(tools and "Project Actions" or "Projects and Worktrees",
    "Filter by project, branch or path", items)
  if not path then return end

  -- A normal editor/shell pair is a single destination. Resume its last pane.
  local project = lookup(ctx, { path = path, details = tools })
  local first = project.panes[1]
  local multi = false
  for _, pane in ipairs(project.panes) do
    if pane.window ~= first.window then multi = true end
  end
  local action
  if tools or multi then
    local title = project.label
    if project.status then title = title .. "  ·  " .. project.status end
    action = pick(title, tools and "Choose an action" or "Choose an open pane",
      choices(project, tools))
    if not action then return end
  elseif first then
    action = first.block
  else
    action = "default"
  end

  for _, pane in ipairs(project.panes) do
    if pane.block == action then
      run({ "rex", "--autostart=false", "focus", "-s", pane.session, pane.block })
      select_session(ctx, { session_id = pane.session, window_id = pane.window })
      return
    end
  end
  if action == "web" then
    rex.client.queue("client.url.open", { url = project.url })
    return
  end
  local request = { path = path, action = action }
  if action == "compare" then
    local others = {}
    for _, item in ipairs(items) do
      if item.id ~= path then table.insert(others, item) end
    end
    request.second = pick("Compare with " .. project.label, "Choose a second checkout", others)
    if not request.second then return end
  end
  select_session(ctx, lookup(ctx, request))
end

local function review(ctx, view)
  if ctx.server or not ctx.session_id then error("Use a local Rex session.",0) end
  local req={session=ctx.session_id, window=ctx.window_id, block=ctx.block_id, view=view}
  local result=rex.json.decode(run({"python3","-I","-B",home.."/.config/rex/kubebao.py"}, rex.json.encode(req)))
  if result.session_id then select_session(ctx, result) end
end

rex.action {
  name = "workspace_picker",
  title = "Open Workspace…",
  description = "Resume a session and open missing repository tabs.",
  run = function(ctx)
    local items = lookup(ctx, { list_workspaces = true })
    if rex.plugin then
      table.insert(items, 1, {id="kubebao_overview", title="KubeBao · Overview",
        subtitle="Pull requests, work, security, architecture and releases", detail="Read only", icon="folder"})
    end
    local name = pick("Workspaces", "Filter by workspace or customer", items)
    if name == "kubebao_overview" then return review(ctx, "overview") end
    if name then select_session(ctx, lookup(ctx, { workspace = name })) end
  end,
}
rex.action {
  name = "project_picker",
  title = "Projects and Worktrees…",
  description = "Resume a checkout or open its preferred layout in its workspace.",
  run = function(ctx) picker(ctx, false) end,
}
rex.action {
  name = "project_actions",
  title = "Project Actions…",
  description = "Choose a pane, compare checkouts, or open a shell, Neovim, LazyGit or origin.",
  run = function(ctx) picker(ctx, true) end,
}
rex.bind("cmd+opt+s", "workspace_picker")
rex.bind("cmd+opt+p", "project_picker")
rex.bind("ctrl+cmd+p", "project_actions")

-- Block plugins require Rex Server 1.1. Older servers keep all terminal actions.
if rex.plugin then
  rex.plugin {name="org.roel.markdown", module="markdown_block"}
  rex.action {
    name="markdown_reader", title="Read Markdown…",
    description="Browse local documents, follow links and compare rendered changes.",
    run=function(ctx)
      if ctx.server or not ctx.session_id then error("Use a local Rex terminal.",0) end
      local req={action="launch",session=ctx.session_id,window=ctx.window_id,block=ctx.block_id}
      local result=rex.json.decode(run({home.."/.config/rex/markdown-reader"},rex.json.encode(req)))
      if result.error then error(result.error,0) end
    end,
  }
  rex.bind("cmd+opt+b","markdown_reader")
  rex.plugin {name="org.kubebao.review", module="review_block"}
  rex.action {
    name="kubebao_overview", title="KubeBao Overview",
    description="Open the read-only dashboard in its own session.",
    run=function(ctx) review(ctx,"overview") end,
  }
  rex.action {
    name="kubebao_context", title="KubeBao Repository Context",
    description="Show a read-only panel for the current checkout or worktree.",
    run=function(ctx) review(ctx,"context") end,
  }
  rex.action {
    name="kubebao_impact", title="KubeBao Client Impact",
    description="Compare Operator Client with local consumer pins and inspect references.",
    run=function(ctx) review(ctx,"impact") end,
  }
  rex.action {
    name="kubebao_architecture", title="KubeBao Architecture Explorer",
    description="Follow package imports, decisions, local sources, tests and history.",
    run=function(ctx) review(ctx,"explore") end,
  }
  rex.bind("cmd+opt+o","kubebao_overview")
  rex.bind("cmd+opt+r","kubebao_context")
  rex.bind("cmd+opt+i","kubebao_impact")
  rex.bind("cmd+opt+a","kubebao_architecture")
end
