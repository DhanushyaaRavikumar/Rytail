import { describe, expect, it } from "vitest"

import { filterQuery } from "./api"
import { envColor, groupOther, MAX_SERIES, seriesColor, seriesKey, toCsv } from "./series"

describe("series colors", () => {
  it("uses the palette in order and gray for neutral labels", () => {
    expect(seriesColor("EC2", 0)).toBe("var(--chart-1)")
    expect(seriesColor("S3", 7)).toBe("var(--chart-8)")
    expect(seriesColor("x", 8)).toBe("var(--chart-1)")
    for (const n of ["(untagged)", "(no resource ID)", "(uncategorized)", "Other"]) {
      expect(seriesColor(n, 0)).toBe("var(--neutral-series)")
    }
  })
  it("keeps Production / Non-Production colors fixed", () => {
    expect(envColor("Production")).toBe("var(--env-prod)")
    expect(envColor("Non-Production")).toBe("var(--env-nonprod)")
  })
  it("makes safe chart keys", () => {
    expect(seriesKey("Amazon S3 (Glacier)", 2)).toBe("s2_AmazonS3Glacier")
  })
})

describe("groupOther", () => {
  it("keeps at most 8 series, grouping the rest as Other", () => {
    const items = Array.from({ length: 12 }, (_, i) => ({ name: `svc${i}`, cost: 100 - i }))
    const g = groupOther(items, "name")
    expect(g).toHaveLength(MAX_SERIES)
    expect(g.at(-1)).toEqual({ name: "Other", cost: [93, 92, 91, 90, 89].reduce((a, b) => a + b, 0) })
    expect(groupOther(items.slice(0, 3), "name")).toHaveLength(3)
  })
})

describe("toCsv", () => {
  it("quotes, escapes and neutralises formula injection", () => {
    const csv = toCsv(
      [
        { a: "plain", b: 1.5 },
        { a: 'has "quote", comma', b: -2 },
        { a: "=HYPERLINK(1)", b: null },
      ],
      [
        { key: "a", label: "Name" },
        { key: "b", label: "Cost" },
      ],
    )
    expect(csv.split("\r\n")).toEqual(["Name,Cost", "plain,1.5", '"has ""quote"", comma",-2', "'=HYPERLINK(1),", ""])
  })
})

describe("filterQuery", () => {
  it("serialises filters for the API", () => {
    expect(filterQuery({})).toBe("")
    expect(filterQuery({ from: "2026-12-01", to: "2026-12-14", account: ["1", "2"], environment: "Production" })).toBe(
      "?from=2026-12-01&to=2026-12-14&account=1%2C2&environment=Production",
    )
  })
})
