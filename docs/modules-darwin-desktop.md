# Darwin Desktop Environment

Turn macOS into a productive, keyboard-driven workspace – without sacrificing the native look-and-feel. This module bundles a handful of open-source tools that work together to provide tiling window management, a scriptable status bar, powerful keyboard shortcuts and a few niceties around the edges.

---

## What you get

| Component        | What it does                                                     |
| ---------------- | ---------------------------------------------------------------- |
| **Rex**          | Terminal sessions for projects, worktrees, and customer workspaces |
| **Yabai**        | Tiling window manager – snaps windows into a grid, Vim-like keys |
| **skhd**         | Global hot-key daemon that drives Yabai & launches apps          |
| **SketchyBar**   | Replaces the menu bar with a fully scriptable status bar         |
| **JankyBorders** | Draws subtle borders around focused windows                      |
| **GPG setup**    | Pre-configured GPG agent, pinentry integration on macOS          |

The Darwin Homebrew module installs Rex and its CLI from the `rex-app` cask.
It installs Ardia from `ardia-browser/tap/ardia`. Home Manager links the Rex
configuration from `modules/darwin/desktop/rex/files` into `~/.config/rex`.

---

## How it works under the hood

1. **`modules/darwin/desktop/default.nix`** pulls in the individual sub-modules listed below.
2. Each sub-module ships sane defaults and only exposes the options you might actually want to tune. 3.`sketchybar` and `borders` are installed via Homebrew and started automatically by launchd.

```
desktop/
├── default.nix         # glue module – imports everything below
├── rex/                # Terminal shortcuts, project picker, and workspace layouts
├── yabai.nix           # Yabai configuration & service definition
├── skhd.nix            # Hot-keys that control Yabai or launch apps
├── sketchybar/         # Status bar config, items & plugins
├── jankyborders/       # Border colours & service wrapper
├── gpg/                # GPG agent & pinentry settings
└── files/              # Static assets (plists, icons, …)
```

---

## Highlights

### Rex

On a new Mac, open the Rex command palette and select **Import Catppuccin
Macchiato from Ghostty** once. Home Manager supplies the theme file. To
restore the saved colors and font later, select **Apply Catppuccin Macchiato**.

| Shortcut | Action |
| --- | --- |
| ⌘⌥S | Open a workspace or restore its missing tabs. |
| ⌘⌥P | Find a repository or linked Git worktree. |
| ⌃⌘P | Choose a pane, open a tool, or compare two checkouts. |
| ⌃⌘[ and ⌃⌘] | Switch sessions and collapse the other sessions in the sidebar. |
| ⌘⇧[ and ⌘⇧] | Switch tabs in the current session. |

Edit `modules/darwin/desktop/rex/files/workspaces.json` to change the shared
layouts. Paths are relative to `~/projects`. A repository tab opens Neovim
above a shell. The Integration and Recovery Lab tabs open local shells.

Use `sops edit secrets/rex-workspaces.bin` to change the private JSON catalog.
SOPS encrypts the whole document, including the workspace names. Each
`directory` entry adds one tab per Git repository directly under that directory.
During activation, sops-nix makes the catalog available to the user at
`~/.config/rex/workspaces.local.json` with mode `0600`. Shared workspaces
remain available if the private catalog is absent.

After a Darwin switch, run `rex config reload` if Rex is already running.
The picker reads both catalogs each time it opens.

#### KubeBao Review

The native block requires a Rex server with Lua block plugins. The tested
Mac Snapshot build 2496 bundles Rex Server 1.1.0-preview.2. The Homebrew cask
installs Rex. Select the Snapshot channel in Rex on each Mac and restart the
server after saving any work in running terminals. A server without
`rex.plugin` keeps the standard picker and skips the review shortcuts.

Press **⌘⌥O** for **KubeBao · Overview** or select it with **⌘⌥S**.
Press **⌘⌥R** in a KubeBao terminal to open a floating panel for that checkout.
The panel identifies linked worktrees by the common Git directory.
Use **Esc** to leave details, clear a filter, or close the floating panel.

Use **1–6** or the arrow keys to navigate, **Enter** to inspect a row, **/**
to filter, and **r** to refresh. **g** opens GitHub and **d** opens Review
Desk when the selected row has a link. The block loads a snapshot when it
opens. The time in the header records that read. Use **r** after returning
to an existing session.

The block uses the signed-in GitHub CLI to query the repositories listed in
`modules/darwin/desktop/rex/files/kubebao.py`. Each repository shows up to 12
recently updated open pull requests and one recent merge. The unresolved
conversation count covers the first 50 threads. A plus sign marks a lower
bound. Runtime and Recovery use local Git only.

Only Lifecycle Operator reads Review Desk at `http://127.0.0.1:7341`. The
panel shows unfinished work, open and changed scan findings, and architecture
decisions. Decisions citing tracked files changed in the checkout or on its
branch appear first. Verify stale evidence before relying on it. Review
Desk data stays local. The block does not start reviews or change GitHub or
Review Desk records.

### Yabai – Tiling window manager

- Instant tiling: new windows are placed automatically.
- Move / resize windows with **hjkl** – feels just like Vim.
- Works with Mission Control desktops & full-screen apps.
- Per-display layouts so your external monitor can float while the laptop screen tiles.

### skhd – Hot-key daemon

- Consistent **cmd + alt + …** keybindings to focus, swap or resize windows.
- Quickly launch your favourite apps (e.g. **cmd + alt + C** opens Calendar).
- All hot-keys live in `skhd.nix` – tweak them to fit your muscle memory.

### SketchyBar – Scriptable status bar

- Shows Wi-Fi, battery, volume, time and more at a glance.
- Pulls workspace (space) information directly from Yabai.
- Widgets are plain shell scripts – add your own in `sketchybar/items`.
- Themeable via a central colours file that follows the Catppuccin palette.

### JankyBorders

- Thin borders around the focused window make it obvious where your cursor is.
- Border colour matches the current Catppuccin flavour.

### GPG integration

- Uses the GUI pinentry program on macOS so passphrases are requested once and cached.
- The agent is started automatically; no `gpgconf --kill gpg-agent` ever again.

---

## Customising your setup

Feel free to override any of the defaults in your host-specific config. Common tweaks:

- Change Yabai layouts or gaps in `yabai.nix`.
- Swap hot-keys in `skhd.nix` if they clash with another app.
- Add or remove status-bar items by editing the shell scripts in `sketchybar/items`.
- Adjust colours in `sketchybar/colors.sh` or border thickness in `jankyborders/bordersrc`.

Because everything is declarative you can experiment freely – just run `darwin-rebuild switch` to apply changes and go back at any time.

---

## Service management

| Service label | Manages            | How to control        |
| ------------- | ------------------ | --------------------- | ---- | -------------------- |
| `sketchybar`  | Status bar widgets | `brew services {start | stop | restart} sketchybar` |
| `borders`     | Window borders     | `brew services {start | stop | restart} borders`    |

Both services start automatically at boot once the module is enabled.

---

## Getting started

Add the module to your host's flake inputs and switch your system:

```nix
# On your macOS host flake
{
  imports = [
    ../modules/darwin/desktop
  ];
}
```

Then rebuild the system:

```bash
$ darwin-rebuild switch --flake .
```

Log out and back in (or `brew services restart --all`) to let the window manager take over – enjoy your brand-new tiling workflow!
