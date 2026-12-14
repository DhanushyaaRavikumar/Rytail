import { describe, expect, it } from "vitest"

import { changeTone, formatDay, formatMoney, formatPct } from "./format"

describe("formatMoney", () => {
  it("uses the stored currency via Intl.NumberFormat", () => {
    expect(formatMoney(1234.5, "USD")).toBe("$1,235")
    expect(formatMoney(12.345, "USD")).toBe("$12.35")
    expect(formatMoney(12.3, "EUR")).toBe("€12.30")
    expect(formatMoney(1500, "GBP", { digits: 2 })).toBe("£1,500.00")
  })
  it("supports compact and negative amounts", () => {
    expect(formatMoney(1_250_000, "USD", { compact: true })).toBe("$1.3M")
    expect(formatMoney(-3, "USD")).toBe("-$3.00")
  })
  it("renders missing values as an en dash", () => {
    expect(formatMoney(null)).toBe("–")
    expect(formatMoney(undefined)).toBe("–")
    expect(formatMoney(Number.NaN)).toBe("–")
  })
  it("falls back gracefully for an unknown currency code", () => {
    expect(formatMoney(5, "XX1")).toBe("5.00 XX1")
  })
})

describe("formatPct / changeTone", () => {
  it("signs increases and handles missing values", () => {
    expect(formatPct(12.34)).toBe("+12.3%")
    expect(formatPct(-4)).toBe("-4.0%")
    expect(formatPct(80, 0, false)).toBe("80%")
    expect(formatPct(null)).toBe("–")
    expect(formatPct(Number.POSITIVE_INFINITY)).toBe("–")
  })
  it("classifies cost changes", () => {
    expect(changeTone(5)).toBe("up")
    expect(changeTone(-5)).toBe("down")
    expect(changeTone(0.2)).toBe("flat")
    expect(changeTone(null)).toBe("flat")
  })
})

describe("formatDay", () => {
  it("formats UTC days without timezone shifts", () => {
    expect(formatDay("2026-12-01")).toBe("Dec 1")
    expect(formatDay("2026-12-31", true)).toBe("Dec 31, 2026")
    expect(formatDay(null)).toBe("–")
  })
})
