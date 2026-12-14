import { ArrowDownRight, ArrowRight, ArrowUpRight, CircleAlert, CircleCheck, OctagonAlert } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { changeTone, formatPct } from "@/lib/format"
import type { Level } from "@/lib/types"
import { cn } from "@/lib/utils"

const LEVEL: Record<Level, { icon: typeof CircleCheck; text: string; cls: string }> = {
  ok: { icon: CircleCheck, text: "OK", cls: "text-status-ok-fg border-status-ok/40 [&>svg]:text-status-ok" },
  warning: {
    icon: CircleAlert,
    text: "Warning",
    cls: "text-status-warning-fg border-status-warning/40 [&>svg]:text-status-warning",
  },
  critical: {
    icon: OctagonAlert,
    text: "Critical",
    cls: "text-status-critical-fg border-status-critical/40 [&>svg]:text-status-critical",
  },
}

/** Status is always icon + text (never color alone). */
export function StatusBadge({ level, label, className }: { level: Level; label?: string; className?: string }) {
  const l = LEVEL[level] ?? LEVEL.ok
  const Icon = l.icon
  return (
    <Badge variant="outline" className={cn("gap-1 bg-transparent font-medium", l.cls, className)}>
      <Icon aria-hidden className="size-3.5" />
      {label ?? l.text}
    </Badge>
  )
}

/** Cost delta: an increase is shown as "up" (warning tone), a decrease as "down" (ok tone). */
export function DeltaBadge({ pct, suffix, className }: { pct: number | null | undefined; suffix?: string; className?: string }) {
  const tone = changeTone(pct)
  const Icon = tone === "up" ? ArrowUpRight : tone === "down" ? ArrowDownRight : ArrowRight
  const cls =
    tone === "up"
      ? "text-status-warning-fg border-status-warning/40"
      : tone === "down"
        ? "text-status-ok-fg border-status-ok/40"
        : "text-muted-foreground"
  const words = tone === "up" ? "increase" : tone === "down" ? "decrease" : "no change"
  return (
    <Badge
      variant="outline"
      className={cn("tabular gap-0.5 bg-transparent px-1.5 font-medium", cls, className)}
      aria-label={pct == null ? "no comparison available" : `${formatPct(pct)} ${words}${suffix ? ` ${suffix}` : ""}`}
    >
      <Icon aria-hidden className="size-3" />
      {formatPct(pct)}
    </Badge>
  )
}

export function PartialBadge() {
  return (
    <Badge variant="outline" className="text-muted-foreground font-normal" title="Today's UTC day is still being billed">
      partial
    </Badge>
  )
}
