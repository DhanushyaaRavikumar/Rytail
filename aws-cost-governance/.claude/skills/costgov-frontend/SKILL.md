---
name: costgov-frontend
description: Design rules for the AWS Cost Governance web dashboard (web/, Vite + React + TypeScript + Tailwind + shadcn/ui). Use whenever creating or changing any page, component, chart, color, or layout in web/.
---

# AWS Cost Governance – frontend design rules

Apply these rules to every change under `web/`. Add shadcn components only via the CLI
(`npx shadcn@latest add <component>`). Colors only through the CSS variables in `web/src/index.css`.

## DESIGN RULES

- Reference look: the calm, neutral, data-dense style of modern developer-infrastructure dashboards
  (Vercel and Stripe-dashboard style): monochrome UI, one accent color, thin borders, airy dense
  tables, large KPI numbers with small delta badges, inline sparklines. Use shadcn "new-york" style,
  radius 10px, 8px grid. Take inspiration only; do not copy logos, wordmarks or assets.
- Typography: Inter; page title 24/600, card title 14/500 muted, KPI value 28/600; tabular numerals,
  right-aligned money columns.
- Colors only as CSS variables (light and dark), no hard-coded hex in components.
  Light: background #F8FAFC, card #FFFFFF, border #E2E8F0, foreground #0F172A, muted #64748B,
  primary #2563EB. Dark: background #0B1220, card #111A2E, border #1F2A44, foreground #E5E7EB,
  muted #94A3B8, primary #60A5FA. Status (always with icon and text): ok #16A34A, warning #D97706,
  critical #DC2626. Chart palette --chart-1..8, same order everywhere: #3B82F6, #14B8A6, #F59E0B,
  #8B5CF6, #EC4899, #64748B, #84CC16, #06B6D4. Production and Non-Production keep the same two colors
  on every page. "(untagged)" and "(no resource ID)" are always neutral gray.
- Charts: minimal gridlines, no 3D or gradients, area for time, bars for ranking, donut only for 2 to 4
  slices, at most 8 series (rest grouped as "Other"), currency in tooltips.
- Components: shadcn Card, Tabs, Table, Badge, Button, Select, Popover+Calendar, Command, Skeleton,
  Tooltip, Sheet, Progress, Alert, Sonner. 12-column grid, KPI row first, sticky top bar, max width 1440px.

## Project conventions (derived from the rules above)

- Production = `var(--env-prod)` (chart-1 blue), Non-Production = `var(--env-nonprod)` (chart-2 teal), everywhere.
- "(untagged)", "(uncategorized)", "(no resource ID)" and "Other" = `var(--neutral-series)` gray.
- Money: `formatMoney()` from `src/lib/format.ts` (Intl.NumberFormat with the currency from `/api/meta`).
- Every chart has an `aria-label` and a visually hidden data-table fallback (`<ChartTable>`).
- Tables above 100 rows paginate. Status badges always pair an icon with text.
- Today's UTC day is labelled "partial" wherever it appears.
- Tag / region / resource / Cost Category views carry the "slices of the same total – do not add them together" note.
