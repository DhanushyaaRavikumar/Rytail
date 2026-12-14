// Charts: minimal gridlines, no 3D / gradients, area for time, bars for ranking, donut for 2–4 slices,
// ≤ 8 series, currency in tooltips, aria-label + a visually hidden data table for screen readers.
import * as React from "react"
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Pie, PieChart, ReferenceDot, ReferenceLine, XAxis, YAxis } from "recharts"

import { ChartContainer, ChartLegend, ChartLegendContent, ChartTooltip, ChartTooltipContent, type ChartConfig } from "@/components/ui/chart"
import { useMoney } from "@/hooks/use-money"
import { formatDay } from "@/lib/format"
import { envColor, seriesColor, seriesKey } from "@/lib/series"
import type { DailyPoint, Stacked } from "@/lib/types"
import { cn } from "@/lib/utils"

/** Screen-reader fallback for every chart. */
export function ChartTable({ caption, columns, rows }: { caption: string; columns: string[]; rows: Array<Array<string | number>> }) {
  return (
    <table className="sr-only">
      <caption>{caption}</caption>
      <thead>
        <tr>
          {columns.map((c) => (
            <th key={c} scope="col">
              {c}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>
            {r.map((v, j) => (
              <td key={j}>{v}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

const axisProps = { tickLine: false, axisLine: false, tickMargin: 8, fontSize: 12 } as const

const REDUCED = "(prefers-reduced-motion: reduce)"
function subscribeMotion(cb: () => void) {
  const m = window.matchMedia(REDUCED)
  m.addEventListener("change", cb)
  return () => m.removeEventListener("change", cb)
}
/** Animations are off when the user (or the screenshot test) prefers reduced motion. */
function useAnimate(): boolean {
  return !React.useSyncExternalStore(subscribeMotion, () => window.matchMedia(REDUCED).matches, () => true)
}

/** Single-line category tick, truncated with the full name as a tooltip (no word wrapping). */
function CategoryTick({ x, y, payload }: { x?: number | string; y?: number | string; payload?: { value: string } }) {
  const v = String(payload?.value ?? "")
  const short = v.length > 24 ? `${v.slice(0, 23)}…` : v
  return (
    <text x={Number(x)} y={Number(y)} dy={4} textAnchor="end" fontSize={12} fill="var(--muted-foreground)">
      <title>{v}</title>
      {short}
    </text>
  )
}

export function TrendChart({ data, label, height = 260 }: { data: DailyPoint[]; label: string; height?: number }) {
  const { money } = useMoney()
  const animate = useAnimate()
  const config: ChartConfig = { cost: { label: "Cost", color: "var(--chart-1)" } }
  const partial = data.find((d) => d.partial)
  const anomalies = data.filter((d) => d.anomaly)
  return (
    <figure aria-label={label}>
      <ChartContainer config={config} className="aspect-auto w-full" style={{ height }}>
        <AreaChart data={data} margin={{ left: 4, right: 12, top: 8 }} accessibilityLayer>
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis dataKey="date" {...axisProps} minTickGap={24} tickFormatter={(v: string) => formatDay(v)} />
          <YAxis {...axisProps} width={64} tickFormatter={(v: number) => money(v, { compact: true })} />
          <ChartTooltip
            content={
              <ChartTooltipContent
                indicator="line"
                valueFormatter={(v) => money(v, { digits: 2 })}
                labelFormatter={(_, p) => {
                  const pt = p?.[0]?.payload as DailyPoint | undefined
                  if (!pt) return ""
                  return `${formatDay(pt.date, true)}${pt.partial ? " (partial)" : ""}${pt.anomaly ? ` · ${pt.anomaly} anomaly` : ""}`
                }}
              />
            }
          />
          <Area dataKey="cost" type="monotone" stroke="var(--color-cost)" fill="var(--color-cost)" fillOpacity={0.12} strokeWidth={2} isAnimationActive={animate} />
          {partial && (
            <ReferenceLine
              x={partial.date}
              stroke="var(--muted-foreground)"
              strokeDasharray="3 3"
              label={{ value: "partial", position: "insideTopRight", fontSize: 11, fill: "var(--muted-foreground)" }}
            />
          )}
          {anomalies.map((a) => (
            <ReferenceDot
              key={a.date}
              x={a.date}
              y={a.cost}
              r={5}
              fill={a.anomaly === "critical" ? "var(--status-critical)" : "var(--status-warning)"}
              stroke="var(--card)"
              strokeWidth={2}
            />
          ))}
        </AreaChart>
      </ChartContainer>
      <ChartTable
        caption={label}
        columns={["Date", "Cost", "Note"]}
        rows={data.map((d) => [d.date, money(d.cost, { digits: 2 }), [d.partial ? "partial" : "", d.anomaly ? `${d.anomaly} anomaly` : ""].filter(Boolean).join(", ")])}
      />
    </figure>
  )
}

export function StackedAreaChart({ stacked, label, height = 300 }: { stacked: Stacked; label: string; height?: number }) {
  const { money } = useMoney()
  const animate = useAnimate()
  const keys = stacked.keys
  const config = React.useMemo<ChartConfig>(
    () => Object.fromEntries(keys.map((k, i) => [seriesKey(k, i), { label: k, color: seriesColor(k, i) }])),
    [keys],
  )
  const data = React.useMemo(
    () =>
      stacked.rows.map((r) => {
        const o: Record<string, string | number | boolean> = { date: r.date, partial: r.partial }
        keys.forEach((k, i) => (o[seriesKey(k, i)] = Number(r[k] ?? 0)))
        return o
      }),
    [stacked, keys],
  )
  return (
    <figure aria-label={label}>
      <ChartContainer config={config} className="aspect-auto w-full" style={{ height }}>
        <AreaChart data={data} margin={{ left: 4, right: 12, top: 8 }} accessibilityLayer>
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis dataKey="date" {...axisProps} minTickGap={24} tickFormatter={(v: string) => formatDay(v)} />
          <YAxis {...axisProps} width={64} tickFormatter={(v: number) => money(v, { compact: true })} />
          <ChartTooltip
            content={
              <ChartTooltipContent
                indicator="dot"
                valueFormatter={(v) => money(v, { digits: 2 })}
                labelFormatter={(_, p) => {
                  const pt = p?.[0]?.payload as { date: string; partial: boolean } | undefined
                  return pt ? `${formatDay(pt.date, true)}${pt.partial ? " (partial)" : ""}` : ""
                }}
              />
            }
          />
          {keys.map((k, i) => (
            <Area
              key={k}
              dataKey={seriesKey(k, i)}
              name={seriesKey(k, i)}
              type="monotone"
              stackId="1"
              stroke={`var(--color-${seriesKey(k, i)})`}
              fill={`var(--color-${seriesKey(k, i)})`}
              fillOpacity={0.55}
              strokeWidth={1}
              isAnimationActive={animate}
            />
          ))}
          <ChartLegend content={<ChartLegendContent className="flex-wrap" />} />
        </AreaChart>
      </ChartContainer>
      <ChartTable
        caption={label}
        columns={["Date", ...keys]}
        rows={stacked.rows.map((r) => [r.date, ...keys.map((k) => money(Number(r[k] ?? 0), { digits: 2 }))])}
      />
    </figure>
  )
}

export function RankingBars({
  items,
  label,
  colorBy = "palette",
  height,
}: {
  items: Array<{ name: string; cost: number; env?: string }>
  label: string
  colorBy?: "palette" | "env" | "single"
  height?: number
}) {
  const { money } = useMoney()
  const animate = useAnimate()
  const config: ChartConfig = { cost: { label: "Cost", color: "var(--chart-1)" } }
  const h = height ?? Math.max(120, items.length * 30 + 16)
  return (
    <figure aria-label={label}>
      <ChartContainer config={config} className="aspect-auto w-full" style={{ height: h }}>
        <BarChart data={items} layout="vertical" margin={{ left: 0, right: 16 }} accessibilityLayer>
          <CartesianGrid horizontal={false} stroke="var(--grid)" />
          <XAxis type="number" {...axisProps} tickFormatter={(v: number) => money(v, { compact: true })} />
          <YAxis
            type="category"
            dataKey="name"
            {...axisProps}
            width={176}
            interval={0}
            tick={<CategoryTick />}
          />
          <ChartTooltip cursor={false} content={<ChartTooltipContent hideIndicator valueFormatter={(v) => money(v, { digits: 2 })} />} />
          <Bar dataKey="cost" radius={4} maxBarSize={18} isAnimationActive={animate}>
            {items.map((it, i) => (
              <Cell
                key={it.name}
                fill={colorBy === "env" ? envColor(it.env ?? "") : colorBy === "single" ? "var(--chart-1)" : seriesColor(it.name, i)}
              />
            ))}
          </Bar>
        </BarChart>
      </ChartContainer>
      <ChartTable caption={label} columns={["Name", "Cost"]} rows={items.map((i) => [i.name, money(i.cost, { digits: 2 })])} />
    </figure>
  )
}

export function EnvDonut({ items, label }: { items: Array<{ name: string; cost: number }>; label: string }) {
  const { money } = useMoney()
  const animate = useAnimate()
  const total = items.reduce((s, i) => s + i.cost, 0)
  const config: ChartConfig = Object.fromEntries(items.map((i) => [i.name, { label: i.name, color: envColor(i.name) }]))
  return (
    <figure aria-label={label} className="flex flex-col items-center gap-3">
      <ChartContainer config={config} className="aspect-square h-[200px]">
        <PieChart accessibilityLayer>
          <ChartTooltip content={<ChartTooltipContent hideLabel nameKey="name" valueFormatter={(v) => money(v, { digits: 2 })} />} />
          <Pie data={items} dataKey="cost" nameKey="name" innerRadius={58} outerRadius={86} strokeWidth={2} stroke="var(--card)" isAnimationActive={animate}>
            {items.map((i) => (
              <Cell key={i.name} fill={envColor(i.name)} />
            ))}
          </Pie>
        </PieChart>
      </ChartContainer>
      <ul className="grid w-full gap-1.5 text-sm">
        {items.map((i) => (
          <li key={i.name} className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-2">
              <span aria-hidden className="size-2.5 rounded-[2px]" style={{ background: envColor(i.name) }} />
              {i.name}
            </span>
            <span className="tabular text-muted-foreground">
              {money(i.cost)} · {total ? ((i.cost / total) * 100).toFixed(0) : 0}%
            </span>
          </li>
        ))}
      </ul>
      <ChartTable caption={label} columns={["Environment", "Cost"]} rows={items.map((i) => [i.name, money(i.cost, { digits: 2 })])} />
    </figure>
  )
}

/** Inline sparkline (plain SVG, decorative: the row already shows the value). */
export function Sparkline({ values, className }: { values: number[]; className?: string }) {
  if (values.length < 2) return null
  const max = Math.max(...values)
  const min = Math.min(...values)
  const span = max - min || 1
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * 100},${28 - ((v - min) / span) * 26}`).join(" ")
  return (
    <svg viewBox="0 0 100 30" preserveAspectRatio="none" aria-hidden className={cn("h-6 w-24", className)}>
      <polyline points={pts} fill="none" stroke="var(--chart-1)" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
    </svg>
  )
}
