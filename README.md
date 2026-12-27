# RoadCraft Mod Manager

> **Disclaimer:** Built for personal use and provided **"as is"** with no guarantees. Open-source under the **MIT License** — feel free to fork and improve it.

A lightweight desktop mod manager (Python / Tkinter, zero external dependencies) for **RoadCraft**.  
UI defaults to **English** with an instant **EN / RU** toggle in the header.

## Features

- **Safe vanilla backup & game update detection:** Backs up clean `.pak` files before patching and never overwrites a newer Steam update with an older backup. One-click restore to vanilla.
- **Multi-`.pak` & loose `root/...` file support:**
  - `default_other.pak` overrides (including shortened Nexus vehicle paths and DEFLATE-compressed entries)
  - `default_ssl.pak` & `resources.pak` overrides (e.g. `ADD_TO_default_ssl.pak/...`, `.sslbin`, `.resource`)
  - Loose game files under `root/...` (e.g. `root/rollon_minimap/*.png`) — synced on apply and cleanly removed on disable/restore
  - Declarative dynamic `ssl_patch` mods like [Route Autopilot](https://github.com/FujiwaraNooMokou/roadcraft-route-autopilot)
- **Load order & conflict inspector:** Shows file overlaps across all `.pak` archives and `root/` before applying.
- **Automatic `.pak.cache` regeneration** and running-game safety guard.
- **Save Backup Manager:** Auto-detects Steam saves, creates labeled `.zip` snapshots with the active mod list, and safely restores them (with an automatic pre-restore safety backup).
- **Quick Launch** button for Steam.

## Requirements

- **Windows**
- **Python 3.10+** (standard installer from [python.org](https://www.python.org/downloads/) — no `pip` packages needed)

## Quick Start

1. Download `roadcraft-mod-manager-v1.2.0.zip` from [Releases](https://github.com/FujiwaraNooMokou/roadcraft-mod-manager/releases) and extract it anywhere outside the game folder.
2. Run `RoadCraftModManager.bat`.
3. Click **+ ZIP** or **+ Folder** to import mods (for example, [Route Autopilot](https://github.com/FujiwaraNooMokou/roadcraft-route-autopilot/releases)).
4. Enable desired mods and click **Apply to game** (or **Restore vanilla** to revert all changes).
