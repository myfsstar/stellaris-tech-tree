# Stellaris Tech Tree — Bilingual Interactive Tech Tree & Ascension Perks Viewer

A zero-hardcoded-rules, zero-frontend-build-dependency Python pipeline that incrementally extracts native **Stellaris** game scripts, bilingual localization (English / Simplified Chinese), and WebP icons from a local Steam installation, generating a static interactive tech tree site ready for GitHub Pages or offline viewing.

**Live Site**: https://myfsstar.github.io/stellaris-tech-tree/

## Features (`docs/`)

* **Landing Page (`docs/index.html`)**: Entry page for the Stellaris Tech Tree, ready to serve via GitHub Pages (`main` branch, `/docs` folder).
* **Stellaris Tech Tree & Ascension Perks (`docs/stellaris/`)**:
  * **Automatic Bilingual Support (EN / ZH)**: Parses both `english` and `simp_chinese` vanilla localization into a lightweight language pack `lang_en.js` (compatible with local `file://` viewing and GitHub Pages caching). Automatically selects language via `URL (?lang=en|zh)` → `saved preference` → `browser language`, with instant top-right toggle and mixed EN/ZH/ID search.
  * **Strict `T0`–`T5` Tier Columns & Sub-Discipline Bands**: Physics, Society, and Engineering trees are clustered by sub-discipline into subtle horizontal bands with left-aligned headers. Every tech card is placed in its true `T0`–`T5` tier zone (intra-tier prerequisite chains expand into sub-columns within the tier), and standalone techs below align strictly with the main tier boundaries.
  * **Cross-Discipline Bridges & Quick Jump**: Symmetric persistent "Cross-Discipline Prerequisites / Unlocks" columns; selecting a node generates Y-sorted jump pills and direct cross-discipline navigation buttons, paired with a cross-discipline `↩ Back` history stack.
  * **Instant Discipline Switching**: Persistent DOM/SVG layer caching with idle pre-rendering for zero-rebuild switching between Physics, Society, and Engineering.
  * **Expandable Unlocks & Draw Weight Calculator**: Click unlocked ship components, buildings, starbase buildings/modules, districts, megastructures, edicts, or resolutions in the detail drawer to expand stats, costs, upkeep, and modifiers in place. Includes a live draw-weight calculator supporting opposing ethic axes, Gestalt mutual exclusion, and Sedentary/Nomadic & Mechanical/Bio-ship filters.

## Repository Structure

```text
stellaris-tech-tree/
├── README.md                 # Repository documentation
├── .gitignore                # Ignores local raw game data, personal mods, notes, and archives
├── sync_paradox_data.py      # Cross-platform Steam scanner & incremental data/icon sync script (outputs to ./data/)
├── build_stellaris.py        # Clausewitz script parser & bilingual static site builder
├── sync_and_build.bat        # Windows one-click script: sync data -> build Stellaris tech tree (with icons)
└── docs/                     # Static site output for GitHub Pages
    ├── index.html            # Landing page
    └── stellaris/            # index.html + graph.json + lang_en.js + icons/ (referenced WebP icons)
```

> Note: The locally synced `data/` directory (raw vanilla game scripts, localization, and full icon cache) is excluded via `.gitignore` and never committed.

## Quick Start

### Requirements

* **Python 3.10+** (standard library only, no `pip install` needed)
* **Optional icon conversion**: Install `ffmpeg` (recommended) or `Pillow` to incrementally convert `.dds` icons to `.webp`. The builder defaults to `--icon-mode copy`, copying only referenced icons into `docs/stellaris/icons/`.

### Option 1: Windows One-Click

Double-click [`sync_and_build.bat`](./sync_and_build.bat) in the repository root to incrementally sync Steam game data and rebuild the bilingual tech tree.

### Option 2: Command Line (Windows / macOS / Linux)

```bash
# 1. Auto-detect local Steam libraries and incrementally sync scripts, localization, and WebP icons to ./data/
python sync_paradox_data.py

# 2. Rebuild the bilingual interactive Stellaris tech tree & ascension perks viewer to ./docs/
python build_stellaris.py --icon-mode copy
```

Useful sync flags:

```bash
# Detect local game paths only (no files written)
python sync_paradox_data.py --detect-only

# Sync Stellaris only, or skip icon conversion
python sync_paradox_data.py --game stellaris --no-icons

# Specify a custom non-Steam Stellaris installation directory
python sync_paradox_data.py --stellaris-dir "/path/to/Stellaris"
```

## Copyright Notice

This repository is a non-commercial community reference tool. *Stellaris* game data, names, icons, and related intellectual property belong to Paradox Interactive AB.
