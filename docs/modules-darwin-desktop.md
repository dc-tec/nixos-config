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

#### KubeBao Client Impact

Press **⌘⌥I** from a KubeBao terminal, the Overview or a repository panel.
The floating block compares the local Operator Client with each of the six
other KubeBao repositories. From a linked worktree, it uses that checkout
for the selected repository and the configured checkouts for the others.
The Overview uses all configured checkouts.

1. Select a consumer on **1 Consumers**. Press **Space** for the pin and
   comparison details, or **Enter** to inspect its packages.
2. Select a package on **2 Packages** and press **Enter**. Use **3 Symbols**
   to inspect changed client exports and calls to changed helpers. Use
   **4 Code** and **5 Tests** to find consumer references. **6 Docs** lists
   Markdown mentions for the consumer.
3. Press **/** to filter. On a reference with multiple locations, use
   **n** and **p** to select a location. Press **v** to open the indicated
   line in a read-only Neovim panel. Press **q** to return.
4. Press **Esc** to leave details, clear the filter, remove the package or
   consumer selection, or close the panel. Press **r** to read the files again.

The comparison uses local Git objects and the requirements in each root
`go.mod`. It includes saved edits and nonignored untracked Go files.
**Same tree** means two commit IDs have identical Git trees. **Same Go**
means only the production Go sources in scope match. **No pin** means
the module has no declared client requirement. Missing revisions, parse
errors and replacements leave the comparison unverified.

The index uses Go syntax. **Direct** counts references to changed exports.
**Via call** follows named functions in the same package. **Package** flags
a changed import without a matched declaration for that reference. The
index skips nested modules, vendored code and test fixtures. It does not
resolve receiver calls, interfaces, build constraints, workspace overrides
or the module graph selected at build time. Test references indicate where
to investigate. The block does not run tests, fetch code, update pins or
establish release compatibility.

#### KubeBao Architecture Explorer

Press **⌘⌥A** in a KubeBao terminal or repository panel to explore that
checkout. If the terminal's working directory contains a Go package, the
explorer selects it first. In **KubeBao · Overview**, press **a** on a row
to explore its repository. **⌘⌥A** from the Overview opens Lifecycle Operator.

1. On **1 Packages**, press **/** to filter. Press **Space** to read the
   package description or **Enter** to open **2 Links**.
2. Follow an import or a package that imports the selection with **Enter**.
   **Test uses** and **Used by test** mark links found only in test files.
   Press **v** to inspect the import in read-only Neovim. Press **q** to return.
3. Use **3 Decisions** to inspect recorded decisions and invariants. Use
   **n** and **p** to select a cited function or test. Press **v** to open it.
   The explorer checks for a unique symbol in the cited file again before
   opening it. Unresolved citations remain visible in the details.
4. Browse declarations on **4 Code**, tests on **5 Tests**, and reviewed
   pull requests and up to 12 local commits on **6 History**. **7 Findings**
   lists saved open or changed findings for the package. Where available,
   **d** opens Review Desk and **g** opens GitHub.
5. Press **Esc** to leave details, clear a filter, retrace links, or close
   the panel. Press **r** to refresh after saving edits or changing branches.

The graph includes imports within the root Go module. It groups files by
directory, includes nonignored untracked files, and skips nested modules,
vendored code and test fixtures. It includes all build constraints. The
explorer does not compile code or run tests. **Changed** covers saved edits
and changes since the merge base with the local `origin/main` when available.
**Partial** marks packages with Go syntax errors. History follows current
Go file paths and can omit renamed or deleted files.

Only Lifecycle Operator has a local Review Desk connection. The explorer
uses the recorded map revision for area names and responsibilities. **Map
stale** means the recorded map needs review. Package links always come
from local source. The explorer reads Review Desk on open and refresh.
Local navigation works when Review Desk is offline.

#### Markdown reader

Press **⌘⌥B** in a local Rex terminal. Type part of a path, use the arrow
keys to select a document, and press **Enter**. In a Git worktree, the
picker starts at the checkout root. Outside Git it starts in the terminal's
working directory. Customer workspaces need no additional configuration.

The picker includes tracked and nonignored untracked Markdown files. Press
**Tab** to switch to local drafts. This view lists Git-ignored Markdown,
including local workstream notes, and skips common build and dependency
directories. The reader accepts UTF-8 `.md`, `.markdown`, and `.mdx` files
up to 1 MiB. It treats MDX as Markdown. It skips symbolic links.

| Key | Action |
| --- | --- |
| **f** | Choose another document in this checkout. |
| **o** | Jump to a heading. |
| **/**, **Enter**, **n**, **p** | Search, then move between matches. |
| **j**, **k**, **Space**, **PageUp** | Scroll by line or page. |
| **l** | Choose a relative document link or heading anchor. Press **Esc** to return. |
| **s** | Switch between the rendered passage and its source. |
| **e** | Edit the current file at the corresponding source line in Neovim. Save and quit to return. |
| **v** | List the paths in `verifiedBy`. Press **Enter** for a read-only source preview or **a** for the Go package in KubeBao Architecture Explorer. |
| **r** | Reload the saved file. The reader also checks for saved changes every 2.5 seconds while reading. |
| **?**, **q** | Show the key guide or close the document. |

Press **d** to compare the saved file with `HEAD`. The diff includes staged
and unstaged edits as they appear on disk. A new file appears as additions.
Press **b** to cycle between the merge base with the local default remote
branch (`origin/main` if unset), the parent of `HEAD`, and `HEAD`. Press
**[** or **]** to move between changes. Comparisons use the same path in
both revisions and do not fetch or follow renames.

The diff aligns rendered rows, including tables, code, diagrams, and
formulas. Press **s** to check changes to front matter, markup, and link
targets. The reader switches to the source diff when the rendered rows
are identical but the source differs.

Use fenced `mermaid` blocks for diagrams. Pan wide diagrams and source lines
with **←** and **→**. Use `$…$` or `\(…\)` for inline math and `$$…$$`,
`\[…\]`, or fenced `math` blocks for display math. The reader converts
supported notation to Unicode. It shows the source when it cannot render
a diagram or formula. The terminal layout can differ from a browser.

Rendering uses local Nix packages. The reader formats Hugo commands,
callouts, and checklists. It does not execute examples, evaluate HTML or
JSX, fetch remote images, or follow links outside the checkout.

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
