import type * as React from "react"

import { Card, CardAction, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card"
import { Sparkline } from "@/components/charts"
import { cn } from "@/lib/utils"

/** KPI card (adapted from the shadcn dashboard-01 SectionCards): label, 28/600 value, small badge, footnote. */
export function KpiCard({
  label,
  value,
  badge,
  footnote,
  spark,
  className,
}: {
  label: string
  value: React.ReactNode
  badge?: React.ReactNode
  footnote?: React.ReactNode
  spark?: number[]
  className?: string
}) {
  return (
    <Card className={cn("@container/card gap-2 py-4 shadow-none", className)}>
      <CardHeader className="px-4">
        <CardDescription className="text-muted-foreground text-sm font-medium">{label}</CardDescription>
        <CardTitle className="tabular text-[28px] leading-9 font-semibold tracking-tight">{value}</CardTitle>
        {badge && <CardAction>{badge}</CardAction>}
      </CardHeader>
      {(footnote || spark) && (
        <CardFooter className="text-muted-foreground flex items-end justify-between gap-2 px-4 text-xs">
          <span className="line-clamp-2">{footnote}</span>
          {spark && spark.length > 1 && <Sparkline values={spark} className="h-6 w-20 shrink-0" />}
        </CardFooter>
      )}
    </Card>
  )
}
