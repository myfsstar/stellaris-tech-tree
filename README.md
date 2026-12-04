# Stellaris Tech Tree — Multi-Language Interactive Tech Tree & Ascension Perks Viewer

A zero-hardcoded-rules, zero-frontend-build-dependency Python pipeline that incrementally extracts native **Stellaris** game scripts, all official localizations, and WebP icons from a local Steam installation, generating a static interactive tech tree site ready for GitHub Pages or offline viewing.

**Live Site**: https://myfsstar.github.io/stellaris-tech-tree/

## Features (`docs/`)

* **Multi-Language Support (10 Official Languages, On-Demand Loading)**: Automatically discovers all synced Stellaris localization folders (`en`, `zh`, `ja`, `ko`, `ru`, `de`, `fr`, `es`, `pl`, `pt-BR`) and emits independent language packs under `docs/langs/lang_<code>.js` (loaded via dynamic `<script>` for both GitHub Pages and offline `file://` viewing). Automatically selects language via `URL (?lang=xx)` → `saved preference` → `browser language` → `en`, with a top-right language dropdown.
* **Strict `T0`–`T5` Tier Columns & Sub-Discipline Bands**: Physics, Society, and Engineering trees are clustered by sub-discipline into subtle horizontal bands with left-aligned headers. Every tech card is placed in its true `T0`–`T5` tier zone (intra-tier prerequisite chains expand into sub-columns within the tier), and standalone techs below align strictly with the main tier boundaries.
* **Cross-Discipline Bridges & Quick Jump**: Symmetric persistent "Cross-Discipline Prerequisites / Unlocks" columns; selecting a node generates Y-sorted jump pills and direct cross-discipline navigation buttons, paired with a cross-discipline `↩ Back` history stack.
* **Instant Discipline Switching**: Persistent DOM/SVG layer caching with idle pre-rendering for zero-rebuild switching between Physics, Society, and Engineering.
* **Expandable Unlocks & Draw Weight Calculator**: Click unlocked ship components, buildings, starbase buildings/modules, districts, megastructures, edicts, or resolutions in the detail drawer to expand stats, costs, upkeep, and modifiers in place. Includes a live draw-weight calculator supporting opposing ethic axes, Gestalt mutual exclusion, and Sedentary/Nomadic & Mechanical/Bio-ship filters.

## Repository Structure

```text
stellaris-tech-tree/
├── README.md                 # Repository documentation
├── sync_paradox_data.py      # Cross-platform Steam scanner & incremental data/icon sync script (outputs to ./data/)
├── build_stellaris.py        # Clausewitz script parser & multi-language static site builder
├── sync_and_build.bat        # Windows one-click script: sync Stellaris data -> build tech tree (with icons)
└── docs/                     # Static site output for GitHub Pages
    ├── index.html            # Skeleton HTML/JS app + language-agnostic graph structure
    ├── graph.json            # Full structured tech/ascension/unlock graph data
    ├── langs/                # On-demand language packs (lang_en.js, lang_zh.js, lang_ja.js, ...)
    └── icons/                # Referenced WebP icons
```

> Note: The locally synced `data/` directory (raw vanilla game scripts, localization, and full icon cache) is excluded via `.gitignore` and never committed.

## Quick Start

### Requirements

* **Python 3.10+** (standard library only, no `pip install` needed)
* **Optional icon conversion**: Install `ffmpeg` (recommended) or `Pillow` to incrementally convert `.dds` icons to `.webp`. The builder defaults to `--icon-mode copy`, copying only referenced icons into `docs/icons/`.

### Option 1: Windows One-Click

Double-click [`sync_and_build.bat`](./sync_and_build.bat) in the repository root to incrementally sync Steam Stellaris data and rebuild the multi-language tech tree.

### Option 2: Command Line (Windows / macOS / Linux)

```bash
# 1. Auto-detect local Steam libraries and incrementally sync Stellaris scripts, all localizations, and WebP icons to ./data/
python sync_paradox_data.py --game stellaris

# 2. Rebuild the multi-language interactive Stellaris tech tree & ascension perks viewer to ./docs/
python build_stellaris.py --icon-mode copy
```

Useful sync flags:

```bash
# Detect local game paths only (no files written)
python sync_paradox_data.py --detect-only

# Sync Stellaris scripts & localizations only (skip icon conversion)
python sync_paradox_data.py --game stellaris --no-icons

# Specify a custom non-Steam Stellaris installation directory
python sync_paradox_data.py --game stellaris --stellaris-dir "/path/to/Stellaris"
```

## Copyright Notice

This repository is a non-commercial community reference tool. *Stellaris* game data, names, icons, and related intellectual property belong to Paradox Interactive AB.
