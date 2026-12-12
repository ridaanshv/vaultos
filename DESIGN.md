# VaultOS Design Direction

## Identity & Purpose
VaultOS is a private Personal Server OS and shared household Tailnet portal running on a home Windows 11 server. It serves two real roles in one web application:
- **ADMIN (Owner):** Full control plane across live Home Vault mounts, live ClipDrop, DocForge, VaultGate, Watchdog, LAN Radar, Dead-Drop, DevBridge, NetLens, and VaultTunnel.
- **MEMBER (Household):** Focused shared workspace exposing only Shared Files, shared ClipDrop drops, and Network Shield status without dead or restricted controls.

## Liveliness Dials
`Dial: ENERGY 2 / RHYTHM 2 / MOTION 1`
- **ENERGY 2 (Balanced):** Crisp editorial authority with terracotta primary actions, never loud or neon.
- **RHYTHM 2 (Consistent with intentional breaks):** Asymmetric topbar + sticky left rail + varied content panels (KPI grids, inline forms, tables, and dialogs tailored to each module's task).
- **MOTION 1 (Hover and focus transitions only):** 120ms hover/border transitions and native dialog entry, zero parallax or looping pulses.

## Visual Decisions & One-Line Reasons (R-31)
- **Palette:** Warm alabaster (`#F4F2EC` / `#FFFFFF` / `#ECE9E0`) in Light mode and deep charcoal (`#121315` / `#1C1E21` / `#25282D`) in Dark mode keep long server-management sessions glare-free while preserving WCAG AA contrast (`6.1:1` to `15.8:1` verified via `contrast-check.py`).
- **Single Deliberate Accent:** Terracotta (`#A83B18` light / `#E0724A` dark) marks only the primary action, active navigation state, and critical status tags so attention lands on the deciding control.
- **Typography:** `Newsreader` serif for page headings distinguishes product titles from dense telemetry; `Work Sans` handles readable UI prose; `DM Mono` renders paths, IPs, checksums, and DNS records at fixed alignment.
- **Shape & Borders:** 4px squared control radius (`--radius-control`) and 1px hairline borders create an architectural workstation feel without pill-button or heavy-shadow slop.
- **Spacing & Responsive Reflow:** Three-state responsive layout (desktop sidebar + multi-column KPI grid, tablet collapsed drawer + 2-column grid, mobile single-column stack with `>= 44px` tap targets and zero horizontal overflow).
- **Icons:** Custom geometric inline SVG glyphs (`VaultIcons.tsx`) communicate each module's concrete function with zero emoji or stock illustrations.
