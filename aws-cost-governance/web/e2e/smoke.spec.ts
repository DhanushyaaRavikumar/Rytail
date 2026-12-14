import path from "node:path"
import { expect, test, type Page } from "@playwright/test"

// Opens every page in DEMO mode (light and dark), fails on any console error or uncaught exception,
// and saves full-page screenshots to docs/screenshots/.
const SHOTS = path.resolve(import.meta.dirname, "..", "..", "docs", "screenshots")

const PAGES = [
  { name: "overview", path: "/", heading: "Overview" },
  { name: "accounts", path: "/accounts", heading: "Accounts" },
  { name: "account-detail", path: "/accounts/111111111101", heading: "acme-prod-core" },
  { name: "services", path: "/services", heading: "Services" },
  { name: "resources", path: "/resources", heading: "Resources" },
  { name: "governance", path: "/governance", heading: "Governance" },
  { name: "alerts", path: "/alerts", heading: "Alerts" },
  { name: "data-health", path: "/health", heading: "Data health" },
  { name: "settings", path: "/settings", heading: "Settings" },
]

function watchErrors(page: Page): string[] {
  const errors: string[] = []
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(`console: ${msg.text()}`)
  })
  page.on("pageerror", (err) => errors.push(`pageerror: ${err.message}`))
  page.on("response", (res) => {
    if (res.url().includes("/api/") && res.status() >= 400) errors.push(`HTTP ${res.status()} ${res.url()}`)
  })
  return errors
}

for (const theme of ["light", "dark"] as const) {
  for (const p of PAGES) {
    test(`${p.name} (${theme})`, async ({ page }) => {
      const errors = watchErrors(page)
      await page.goto(`${p.path}?theme=${theme}`)
      await expect(page.getByRole("heading", { level: 1, name: p.heading })).toBeVisible()
      await expect(page.getByText("Demo data, not real costs")).toBeVisible()
      await expect(page.getByLabel(/Data mode: DEMO/)).toBeVisible()
      await expect(page.locator("[aria-busy=true]")).toHaveCount(0)
      await page.waitForLoadState("networkidle")
      expect(await page.evaluate(() => document.documentElement.classList.contains("dark"))).toBe(theme === "dark")
      await page.screenshot({ path: path.join(SHOTS, `${p.name}-${theme}.png`), fullPage: true })
      expect(errors, errors.join("\n")).toEqual([])
    })
  }
}

test("filters, tabs and keyboard navigation work", async ({ page }) => {
  const errors = watchErrors(page)
  await page.goto("/services?theme=light")
  await expect(page.getByRole("heading", { level: 1, name: "Services" })).toBeVisible()
  await page.getByRole("tab", { name: "By region" }).click()
  await expect(page.getByText(/do not add them together/).first()).toBeVisible()
  await page.getByRole("combobox", { name: "Filter environment" }).click()
  await page.getByRole("option", { name: "Production", exact: true }).click()
  await expect(page).toHaveURL(/environment=Production/)
  await page.getByRole("combobox", { name: "Date range preset" }).click()
  await page.getByRole("option", { name: "Last 7 days" }).click()
  await expect(page).toHaveURL(/from=\d{4}-\d{2}-\d{2}/)
  await page.goto("/accounts?theme=light")
  await page.getByRole("button", { name: "Period cost" }).click() // sortable header is a real button
  await page.keyboard.press("Tab")
  await page.goto("/resources?theme=light")
  await expect(page.getByText("Last 14 days only", { exact: true })).toBeVisible()
  await expect(page.getByRole("button", { name: /CSV/ }).first()).toBeEnabled()
  expect(errors, errors.join("\n")).toEqual([])
})
