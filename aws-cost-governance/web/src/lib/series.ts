// Chart-series helpers shared by every page (palette order, neutral labels, "Other" grouping, CSV).

export const NEUTRAL_LABELS = new Set(["(untagged)", "(uncategorized)", "(no resource ID)", "Other"])
export const MAX_SERIES = 8

/** CSS color for the n-th series (0-based), palette order --chart-1..8; neutral labels are gray. */
export function seriesColor(name: string, index: number): string {
  if (NEUTRAL_LABELS.has(name)) return "var(--neutral-series)"
  return `var(--chart-${(index % MAX_SERIES) + 1})`
}

export function envColor(env: string): string {
  return env === "Production" ? "var(--env-prod)" : env === "Non-Production" ? "var(--env-nonprod)" : "var(--neutral-series)"
}

/** Keep the largest `max - 1` items and sum the rest into "Other" (so at most `max` slices). */
export function groupOther<T extends { cost: number }>(items: T[], labelKey: keyof T, max = MAX_SERIES): Array<{ name: string; cost: number }> {
  const sorted = [...items].sort((a, b) => b.cost - a.cost)
  if (sorted.length <= max) return sorted.map((i) => ({ name: String(i[labelKey]), cost: i.cost }))
  const head = sorted.slice(0, max - 1).map((i) => ({ name: String(i[labelKey]), cost: i.cost }))
  const rest = sorted.slice(max - 1).reduce((s, i) => s + i.cost, 0)
  return [...head, { name: "Other", cost: rest }]
}

/** Safe CSS custom-property key for a series name (used by shadcn ChartConfig). */
export function seriesKey(name: string, index: number): string {
  return `s${index}_${name.replace(/[^a-zA-Z0-9]/g, "").slice(0, 24) || "x"}`
}

function csvCell(v: unknown): string {
  if (v === null || v === undefined) return ""
  const s = Array.isArray(v) ? v.join(" ") : String(v)
  // neutralise spreadsheet formula injection, then quote
  const safe = /^[=+\-@\t\r]/.test(s) && Number.isNaN(Number(s)) ? `'${s}` : s
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe
}

export function toCsv(rows: Array<Record<string, unknown>>, columns: Array<{ key: string; label: string }>): string {
  const head = columns.map((c) => csvCell(c.label)).join(",")
  const body = rows.map((r) => columns.map((c) => csvCell(r[c.key])).join(","))
  return [head, ...body].join("\r\n") + "\r\n"
}

export function downloadText(filename: string, text: string, mime = "text/csv;charset=utf-8") {
  const blob = new Blob(["﻿" + text], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}
