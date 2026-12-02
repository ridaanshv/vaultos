# VaultOS Design Direction (Option 3: Architectural Light + Dark Toggle)

Reading this as: Personal Server OS Control Deck for a Windows 11 Tailnet owner, in an Architectural Editorial Light + Dark style, dial ENERGY 2 / RHYTHM 2 / MOTION 1.

Dial: ENERGY 2 / RHYTHM 2 / MOTION 1

## Identity & Character
- **Product:** VaultOS (`TailCore`), a personal server OS running on a Windows 11 home server over Tailscale.
- **Visual Voice:** Calm, tactile architectural instrument. Warm stone paper in light mode paired with a calibrated charcoal twin in dark mode, grounded by a single deep terracotta accent.
- **Brand Mark:** Minimal `'VO'` architectural monogram inside a 4px framed square (`frontend/public/favicon.svg`), paired with `Newsreader` serif wordmark.

## Verified WCAG AA Color Tokens
All pairs verified via `antislop-human/contrast-check.py`:

### Light Mode
- Canvas: `#F4F2EC`
- Surface (Elevated Panel): `#FFFFFF`
- Surface Raised: `#ECE9E0`
- Border Hairline: `#D5D0C5`
- Border Strong: `#9C9689`
- Primary Ink: `#18191B` (15.71:1 on `#F4F2EC`)
- Muted Ink: `#52555A` (7.48:1 on `#FFFFFF`)
- Terracotta Accent: `#A83B18` (5.68:1 on `#F4F2EC`, 6.36:1 with `#FFFFFF` button ink)
- Status OK: `#1F6E43` (6.1:1 on `#FFFFFF`)
- Status Warn: `#9A4D00` (5.8:1 on `#FFFFFF`)

### Dark Mode
- Canvas: `#121315`
- Surface (Elevated Panel): `#1C1E21`
- Surface Raised: `#25282D`
- Border Hairline: `#2E3238`
- Border Strong: `#525862`
- Primary Ink: `#EFECE6` (15.77:1 on `#121315`)
- Muted Ink: `#A3A7AE` (6.92:1 on `#1C1E21`)
- Terracotta Accent: `#E0724A` (5.91:1 on `#121315`, 5.91:1 with `#121315` button ink)
- Status OK: `#59C48A` (8.5:1 on `#1C1E21`)
- Status Warn: `#E5A93C` (9.0:1 on `#1C1E21`)

## Typography & R-31 Reasons
- **Display Headings (`Newsreader`):** Editorial serif distinguishes VaultOS from generic dark-tech dashboards and pairs naturally with the Obsidian Markdown knowledge layer.
- **Body & UI Controls (`Work Sans`):** Geometric humanist sans-serif chosen for high legibility at small control sizes and balanced weight across light and dark modes.
- **System Telemetry & Paths (`DM Mono`):** Crisp fixed-width readability for Tailscale IPs, file paths, SQLite WAL states, and slash commands.

## Structural & Component Decisions (R-31)
- **Layout:** Persistent left Spine navigation rail on desktop (`>= 900px`) collapsing into a labeled `Menu` button + native `<dialog>` drawer on tablet/mobile (`< 900px`). Avoids default bento-grid mosaic and keeps every Phase 1 control directly reachable.
- **Geometry:** Strict `4px` radius on panels, buttons, and inputs; `3px` on compact metadata tags. Zero pill-shaped buttons (`rounded-full` forbidden).
- **Icons:** Custom 1.5px-stroke geometric SVGs in `VaultIcons.tsx` instead of generic Lucide defaults, sized to match Work Sans stroke weight.
- **Motion (`MOTION 1`):** Crisp hover, active, and focus-visible transitions only. Zero endless pulsing dots, zero decorative bounce or scroll-jacking.
- **Theme Mechanics:** `<meta name="color-scheme" content="light dark">` + synchronous inline FOUC-prevention script + CSS `light-dark()` tokens + cross-tab `storage` sync.
- **Honesty:** Every count, device row, event, and host metric comes from live SQLite / `psutil` / filesystem state. Upcoming Phase 2 to 4 modules are clearly labeled as upcoming rather than stubbed with fake numbers.
