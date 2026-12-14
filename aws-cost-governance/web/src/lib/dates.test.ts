import { describe, expect, it } from "vitest"

import { addDays, daysBetween, detectPreset, presetRange } from "./dates"

const TODAY = "2026-12-14"

describe("presetRange", () => {
  it("resolves rolling windows ending today (UTC)", () => {
    expect(presetRange("7d", TODAY)).toEqual({ from: "2026-12-08", to: "2026-12-14" })
    expect(presetRange("14d", TODAY)).toEqual({ from: "2026-12-01", to: "2026-12-14" })
    expect(presetRange("90d", TODAY)).toEqual({ from: "2026-09-16", to: "2026-12-14" })
  })
  it("handles month to date and last month across year boundaries", () => {
    expect(presetRange("mtd", TODAY)).toEqual({ from: "2026-12-01", to: "2026-12-14" })
    expect(presetRange("last_month", TODAY)).toEqual({ from: "2026-11-01", to: "2026-11-30" })
    expect(presetRange("last_month", "2027-01-05")).toEqual({ from: "2026-12-01", to: "2026-12-31" })
    expect(presetRange("last_month", "2028-03-10")).toEqual({ from: "2028-02-01", to: "2028-02-29" })
  })
  it("ends at the latest stored day when data is older than today", () => {
    expect(presetRange("7d", TODAY, "2026-12-10")).toEqual({ from: "2026-12-04", to: "2026-12-10" })
  })
})

describe("detectPreset / helpers", () => {
  it("recognises presets and custom ranges", () => {
    expect(detectPreset("2026-12-08", "2026-12-14", TODAY)).toBe("7d")
    expect(detectPreset("2026-12-01", "2026-12-14", TODAY)).toBe("14d") // 14d and MTD coincide on the 14th: first wins
    expect(detectPreset("2026-12-03", "2026-12-09", TODAY)).toBe("custom")
    expect(detectPreset(undefined, undefined, TODAY)).toBe("14d")
  })
  it("adds days and counts inclusive ranges", () => {
    expect(addDays("2026-02-28", 1)).toBe("2026-03-01")
    expect(addDays("2026-03-01", -1)).toBe("2026-02-28")
    expect(daysBetween("2026-12-01", "2026-12-14")).toBe(14)
    expect(daysBetween("2026-12-14", "2026-12-14")).toBe(1)
  })
})
