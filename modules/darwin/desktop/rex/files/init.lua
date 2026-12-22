-- Leave Ctrl+H/J/K/L to Neovim and Option+H/J/K/L to yabai.
rex.bind("cmd+opt+h", "pane.focus.left")
rex.bind("cmd+opt+j", "pane.focus.down")
rex.bind("cmd+opt+k", "pane.focus.up")
rex.bind("cmd+opt+l", "pane.focus.right")

-- skhd handles Cmd+Shift+D and Cmd+Shift+Return globally.
-- Rex already splits right with Cmd+D and down with Cmd+Shift+Down.
rex.bind("ctrl+cmd+enter", "pane.zoom")
rex.bind("ctrl+cmd+=", "pane.balance")

-- Cmd+Shift+[ and ] switch tabs within the current session.
local function cycle_session(key, direction, title)
  local name = "workspace_" .. direction
  rex.action {
    name = name,
    title = title,
    run = function()
      rex.client.queue("session." .. direction)
      rex.client.queue("session.expand")
      rex.client.queue("session.collapse_others")
    end,
  }
  rex.bind(key, name)
end
cycle_session("ctrl+cmd+[", "previous", "Previous Workspace")
cycle_session("ctrl+cmd+]", "next", "Next Workspace")

-- Import the Home Manager theme once per Mac. Reuse it for later changes.
local function macchiato(first_use)
  local function set(name, value)
    rex.client.queue("client.setting." .. name, { value = value })
  end

  set("interface.appearance.scheme", "dark")
  if first_use then
    local path = os.getenv("HOME") .. "/.config/ghostty/themes/catppuccin-macchiato"
    rex.client.queue("client.theme.import", { path = path })
  else
    rex.client.queue("client.theme.change", { name = "catppuccin-macchiato" })
  end
  set("interface.appearance.tint", true)
  set("terminal.typography.font", "0xProto")
  set("terminal.typography.size", 11)
  set("terminal.cursor.style", "block")
  set("terminal.cursor.blink", "off")
  set("interface.window.sidebar_text_size", 13)
  set("interface.pane_padding.horizontal", 5)
  set("interface.pane_padding.vertical", 5)
  set("interface.active_panes.active_border", false)
  set("interface.inactive_panes.content_opacity", 90)
end

rex.action {
  name = "import_macchiato",
  title = "Import Catppuccin Macchiato from Ghostty",
  description = "Run once on a new Mac to import the theme and apply Rex settings.",
  run = function() macchiato(true) end,
}
rex.action {
  name = "apply_macchiato",
  title = "Apply Catppuccin Macchiato",
  description = "Restore the imported dark theme, 0xProto, cursor and pane spacing.",
  run = function() macchiato(false) end,
}

require("project_picker")
