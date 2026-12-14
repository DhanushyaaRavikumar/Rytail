// Number / date formatting. Money always uses the currency stored with the data (from /api/meta).

const LOCALE = "en-US"
const moneyCache = new Map<string, Intl.NumberFormat>()

function moneyFormatter(currency: string, digits: number, compact: boolean): Intl.NumberFormat {
  const key = `${currency}|${digits}|${compact}`
  let f = moneyCache.get(key)
  if (!f) {
    try {
      f = new Intl.NumberFormat(LOCALE, {
        style: "currency",
        currency,
        minimumFractionDigits: compact ? 0 : digits,
        maximumFractionDigits: compact ? 1 : digits,
        notation: compact ? "compact" : "standard",
      })
    } catch {
      // unknown ISO code: fall back to a plain number with the code as suffix
      f = new Intl.NumberFormat(LOCALE, { minimumFractionDigits: digits, maximumFractionDigits: digits })
    }
    moneyCache.set(key, f)
  }
  return f
}

export interface MoneyOptions {
  digits?: number
  compact?: boolean
}

/** Format an amount in the given ISO currency. null / NaN render as an en dash. */
export function formatMoney(value: number | null | undefined, currency = "USD", opts: MoneyOptions = {}): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–"
  const digits = opts.digits ?? (Math.abs(value) >= 1000 ? 0 : 2)
  const f = moneyFormatter(currency, digits, !!opts.compact)
  const out = f.format(value)
  return f.resolvedOptions().style === "currency" ? out : `${out} ${currency}`
}

/** "+12.3%", "-4.0%", "–". */
export function formatPct(value: number | null | undefined, digits = 1, signed = true): string {
  if (value === null || value === undefined || Number.isNaN(value) || !Number.isFinite(value)) return "–"
  const s = value.toFixed(digits)
  return signed && value > 0 ? `+${s}%` : `${s}%`
}

export function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–"
  return new Intl.NumberFormat(LOCALE).format(value)
}

/** "2026-12-14" -> "Dec 14" (or "Dec 14, 2026" with year). Dates are UTC days, never shifted. */
export function formatDay(iso: string | null | undefined, withYear = false): string {
  if (!iso) return "–"
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number)
  const dt = new Date(Date.UTC(y, m - 1, d))
  return dt.toLocaleDateString(LOCALE, {
    month: "short",
    day: "numeric",
    ...(withYear ? { year: "numeric" } : {}),
    timeZone: "UTC",
  })
}

/** ISO timestamp (UTC) -> local "Dec 14, 2026, 10:05". */
export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "never"
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return iso
  return dt.toLocaleString(LOCALE, { month: "short", day: "numeric", year: "numeric", hour: "2-digit", minute: "2-digit" })
}

/** Direction of a cost change: for cost, an increase is "bad". */
export function changeTone(pct: number | null | undefined, threshold = 0.5): "up" | "down" | "flat" {
  if (pct === null || pct === undefined || !Number.isFinite(pct) || Math.abs(pct) < threshold) return "flat"
  return pct > 0 ? "up" : "down"
}
