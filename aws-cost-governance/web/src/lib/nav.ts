import { Activity, BellRing, Boxes, Building2, Cpu, LayoutDashboard, Settings, ShieldCheck } from "lucide-react"

export const NAV = [
  { title: "Overview", url: "/", icon: LayoutDashboard },
  { title: "Accounts", url: "/accounts", icon: Building2 },
  { title: "Services", url: "/services", icon: Boxes },
  { title: "Resources", url: "/resources", icon: Cpu },
  { title: "Governance", url: "/governance", icon: ShieldCheck },
  { title: "Alerts", url: "/alerts", icon: BellRing },
]

export const NAV_SECONDARY = [
  { title: "Data health", url: "/health", icon: Activity },
  { title: "Settings", url: "/settings", icon: Settings },
]

export function titleFor(pathname: string): string {
  const hit = [...NAV, ...NAV_SECONDARY].filter((n) => (n.url === "/" ? pathname === "/" : pathname.startsWith(n.url)))
  return hit.at(-1)?.title ?? "Overview"
}
