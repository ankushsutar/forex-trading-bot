# Design System: Quantitative Signal Engine Command Center

## 1. Visual Theme & Atmosphere
A **Cockpit Dense (8/10)** institutional trading desk interface. Restrained, utilitarian, and surgical — built for high-frequency signal monitoring, dynamic risk sizing, and live bot lifecycle control. Every pixel serves decision-making: zero decorative gradients, zero neon glows, and strict spatial separation between market surveillance, execution history, and configuration controls.

## 2. Color Palette & Roles
- **Obsidian Slate** (`#0B0E14`) — Primary canvas background (avoids pure `#000000`)
- **Carbon Desk** (`#121722`) — Primary workspace panels and data containers
- **Elevated Graphite** (`#181F2E`) — Top command bar, table headers, and input surfaces
- **Hairline Steel** (`#242D3F`) — 1px structural borders and horizontal dividers
- **Alabaster Ink** (`#ECEFF4`) — Primary text and numeric readouts
- **Muted Pewter** (`#8892A6`) — Secondary labels, timestamps, and metadata
- **Precision Amber** (`#D99B26`) — Single primary accent for focus rings, active tabs, and primary configuration CTAs (saturation < 80%)
- **Execution Jade** (`#19A974`) — Semantic `BUY` / `RUNNING` / positive PnL
- **Execution Crimson** (`#DF4A5A`) — Semantic `SELL` / `STOPPED` / stop-loss & drawdown

## 3. Typography Rules
- **UI Sans:** `Geist`, `Plus Jakarta Sans`, system sans-serif (`Inter` strictly banned)
- **Monospace:** `JetBrains Mono`, `Geist Mono`, `ui-monospace` — enforced on all prices, quantities, risk values, R:R ratios, timestamps, and telemetry logs with `tabular-nums`
- **Case & Hierarchy:** Sentence-case labels over tracked-out all-caps eyebrows; hierarchy driven by weight (`500`–`700`) and contrast (`#ECEFF4` vs `#8892A6`)

## 4. Component Stylings
- **Buttons:** Crisp `6px` radius, flat surface, tactile `translateY(1px)` on `:active`, zero outer glow shadows. Active voice labels (`Start bot`, `Stop bot`, `Scan markets`, `Save & apply`).
- **Desk Summary Strip:** Replaced generic equal-card KPI boxes with a continuous hairline-bordered strip separated by `1px` vertical rules.
- **Inputs & Forms:** Label above input, `1px` `#242D3F` border, `#D99B26` focus border, `44px` minimum tap targets on mobile.
- **Anti-Patterns Enforced:** No emojis anywhere in UI, no `Inter` font, no `#000000`, no purple/blue neon glows, no fabricated placeholder metrics.
