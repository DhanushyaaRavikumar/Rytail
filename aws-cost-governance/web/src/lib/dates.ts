// Date-range presets. All dates are UTC calendar days ("YYYY-MM-DD"), matching Cost Explorer.

export type Preset = "7d" | "14d" | "mtd" | "last_month" | "90d" | "custom"

export const PRESETS: Array<{ id: Exclude<Preset, "custom">; label: string }> = [
  { id: "7d", label: "Last 7 days" },
  { id: "14d", label: "Last 14 days" },
  { id: "mtd", label: "Month to date" },
  { id: "last_month", label: "Last month" },
  { id: "90d", label: "Last 90 days" },
]

export function parseDay(iso: string): Date {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number)
  return new Date(Date.UTC(y, m - 1, d))
}

export function toDay(d: Date): string {
  return d.toISOString().slice(0, 10)
}

export function addDays(iso: string, n: number): string {
  const d = parseDay(iso)
  d.setUTCDate(d.getUTCDate() + n)
  return toDay(d)
}

/** Inclusive number of days between two ISO days. */
export function daysBetween(from: string, to: string): number {
  return Math.round((parseDay(to).getTime() - parseDay(from).getTime()) / 86_400_000) + 1
}

/**
 * Resolve a preset to {from, to}. `today` is today's UTC day; the range ends at `maxDate` (latest stored
 * day) when it is earlier, so "last 7 days" always shows data that exists.
 */
export function presetRange(preset: Exclude<Preset, "custom">, today: string, maxDate?: string | null): { from: string; to: string } {
  const end = maxDate && maxDate < today ? maxDate : today
  switch (preset) {
    case "7d":
      return { from: addDays(end, -6), to: end }
    case "14d":
      return { from: addDays(end, -13), to: end }
    case "90d":
      return { from: addDays(end, -89), to: end }
    case "mtd":
      return { from: `${today.slice(0, 7)}-01`, to: end }
    case "last_month": {
      const firstThis = parseDay(`${today.slice(0, 7)}-01`)
      const lastPrev = new Date(firstThis.getTime() - 86_400_000)
      return { from: `${toDay(lastPrev).slice(0, 7)}-01`, to: toDay(lastPrev) }
    }
  }
}

/** Which preset (if any) a range corresponds to. */
export function detectPreset(from: string | undefined, to: string | undefined, today: string, maxDate?: string | null): Preset {
  if (!from || !to) return "14d"
  for (const p of PRESETS) {
    const r = presetRange(p.id, today, maxDate)
    if (r.from === from && r.to === to) return p.id
  }
  return "custom"
}
