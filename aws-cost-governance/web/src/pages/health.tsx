import { useQuery } from "@tanstack/react-query"
import type { ColumnDef } from "@tanstack/react-table"
import { Clock, Scale } from "lucide-react"

import { DataTable } from "@/components/data-table"
import { KpiCard } from "@/components/kpi-card"
import { Note, PageHeader, Panel } from "@/components/page"
import { useMoney } from "@/hooks/use-money"
import { EmptyState, ErrorState, PageSkeleton } from "@/components/states"
import { PartialBadge, StatusBadge } from "@/components/status"
import { Badge } from "@/components/ui/badge"
import { api } from "@/lib/api"
import { formatDay, formatPct, formatTimestamp } from "@/lib/format"
import type { ReconDay, RunRow } from "@/lib/types"

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 py-1.5 text-sm">
      <dt className="text-muted-foreground">{k}</dt>
      <dd className="tabular text-right font-medium">{v}</dd>
    </div>
  )
}

export function HealthPage() {
  const q = useQuery({ queryKey: ["health"], queryFn: api.health })
  const { money } = useMoney()
  if (q.isPending) return <PageSkeleton />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const h = q.data
  const rec = h.reconciliation
  const s = rec.summary
  const reconCols: Array<ColumnDef<ReconDay, unknown>> = [
    {
      accessorKey: "usage_date",
      header: "Day (UTC)",
      cell: ({ row }) => (
        <span className="flex items-center gap-2 whitespace-nowrap">
          {formatDay(row.original.usage_date, true)}
          {row.original.partial ? <PartialBadge /> : null}
        </span>
      ),
    },
    { accessorKey: "app_total", header: "App total", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number, { digits: 2 }) },
    { accessorKey: "aws_total", header: "AWS direct total", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number, { digits: 2 }) },
    { accessorKey: "diff", header: "Difference", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number, { digits: 4 }) },
    { accessorKey: "diff_pct", header: "Diff %", meta: { align: "right" }, cell: ({ getValue }) => formatPct(getValue() as number | null, 3, false) },
    {
      accessorKey: "status",
      header: "Status",
      cell: ({ row }) => <StatusBadge level={row.original.status === "match" ? "ok" : "warning"} label={row.original.status} />,
    },
  ]
  const runCols: Array<ColumnDef<RunRow, unknown>> = [
    { accessorKey: "started_at", header: "Started", cell: ({ getValue }) => <span className="tabular whitespace-nowrap">{formatTimestamp(String(getValue()))}</span> },
    { accessorKey: "kind", header: "Kind" },
    {
      accessorKey: "status",
      header: "Status",
      cell: ({ getValue }) => {
        const v = String(getValue())
        return <StatusBadge level={v === "ok" ? "ok" : v.startsWith("ok") ? "warning" : v === "running" ? "warning" : "critical"} label={v} />
      },
    },
    { accessorKey: "api_calls", header: "API calls", meta: { align: "right" } },
    { accessorKey: "rows_service", header: "Service rows", meta: { align: "right" } },
    { accessorKey: "data_changed", header: "Data changed", cell: ({ getValue }) => (getValue() == null ? "–" : getValue() ? "yes" : "no") },
    { accessorKey: "message", header: "Message", cell: ({ getValue }) => <span className="line-clamp-2 text-xs">{String(getValue() ?? "")}</span> },
  ]
  return (
    <div className="space-y-4">
      <PageHeader title="Data health" description="Where the numbers come from, how fresh they are, and whether they match AWS" />
      <Note>
        <span className="inline-flex items-center gap-1">
          <Clock aria-hidden className="size-3.5" /> {h.refresh_note}
        </span>
      </Note>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <KpiCard label="Cost metric" value={<span className="text-xl">{h.metric}</span>} footnote={`Currency ${h.currency}${h.currencies.length > 1 ? ` (also ${h.currencies.slice(1).join(", ")})` : ""}`} />
        <KpiCard label="Last fetch" value={<span className="text-xl">{formatTimestamp(h.last_fetch)}</span>} footnote={`Data last changed ${formatTimestamp(h.last_data_change)}`} />
        <KpiCard
          label="Latest data day (UTC)"
          value={<span className="text-xl">{formatDay(h.latest_usage_date, true)}</span>}
          badge={h.latest_usage_date === h.today_utc ? <PartialBadge /> : undefined}
          footnote={`Today (UTC) is ${formatDay(h.today_utc, true)} – always partial`}
        />
        <KpiCard
          label="Reconciliation"
          value={s ? <StatusBadge level={s.status === "match" ? "ok" : "warning"} label={s.status === "match" ? "Matches AWS" : "Mismatch"} className="text-sm" /> : "–"}
          footnote={s ? `Checked ${formatTimestamp(s.checked_at)}` : rec.note}
        />
      </div>

      <Panel
        title="Reconciliation with AWS"
        description="After each collect, one extra GetCostAndUsage call per window with no GroupBy (same metric, same Credit/Refund filter) is compared with the sum of stored service rows."
        action={<Scale aria-hidden className="text-muted-foreground size-4" />}
      >
        <div className="grid gap-6 lg:grid-cols-12">
          <dl className="divide-y lg:col-span-5">
            <Row k="App total (sum of service rows)" v={s ? money(s.app_total, { digits: 2 }) : "–"} />
            <Row k="AWS direct total" v={s ? money(s.aws_total, { digits: 2 }) : "–"} />
            <Row k="Difference" v={s ? money(s.diff, { digits: 4 }) : "–"} />
            <Row k="Largest daily difference" v={s ? money(s.max_abs_diff, { digits: 4 }) : "–"} />
            <Row k="Window" v={s ? `${formatDay(s.window[0], true)} – ${formatDay(s.window[1], true)} (${s.days} days)` : "–"} />
            <Row k="Metric" v={rec.filters.metric} />
            <Row k="Charge type filter" v={rec.filters.record_type} />
            <Row k="Granularity / GroupBy" v={`${rec.filters.granularity} / ${rec.filters.group_by}`} />
            <Row k="Tolerance" v={`> ${money(rec.tolerance.abs, { digits: 2 })} or > ${rec.tolerance.pct}% is a mismatch`} />
            {s && s.mismatched_days.length > 0 && <Row k="Mismatched days" v={s.mismatched_days.join(", ")} />}
          </dl>
          <div className="lg:col-span-7">
            <p className="mb-2 text-sm font-medium">Compare with the AWS console yourself</p>
            <ol className="text-muted-foreground list-decimal space-y-1.5 pl-5 text-sm">
              {rec.console_steps.map((st) => (
                <li key={st}>{st}</li>
              ))}
            </ol>
          </div>
        </div>
        <div className="mt-4">
          {rec.days.length ? (
            <DataTable label="Daily reconciliation" columns={reconCols} data={rec.days} searchPlaceholder={false} dense />
          ) : (
            <EmptyState title="No reconciliation yet" hint={rec.note ?? undefined} />
          )}
        </div>
      </Panel>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Services with no resource-level data">
          {h.no_resource_data.length ? (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-1.5">
                {h.no_resource_data.map((sv) => (
                  <Badge key={sv} variant="secondary">
                    {sv}
                  </Badge>
                ))}
              </div>
              <p className="text-muted-foreground text-xs">
                Enable them in Billing and Cost Management → Cost Management preferences → Resource-level data at daily granularity. Recorded{" "}
                {formatTimestamp(h.no_resource_data_at)}.
              </p>
            </div>
          ) : (
            <p className="text-muted-foreground text-sm">None – every queried service returned resource-level data.</p>
          )}
        </Panel>
        <Panel title="Stored resource history">
          <dl className="divide-y">
            <Row k="Oldest stored resource day" v={formatDay(h.resource_history.oldest, true)} />
            <Row k="Newest stored resource day" v={formatDay(h.resource_history.newest, true)} />
            <Row k="Days stored" v={h.resource_history.days_stored} />
            <Row
              k="Gap days"
              v={h.resource_history.gaps.length ? h.resource_history.gaps.map((g) => formatDay(g)).join(", ") : "none"}
            />
          </dl>
          <p className="text-muted-foreground mt-2 text-xs">
            AWS keeps 14 days of resource data; a gap means the app was not running in time. Older history needs CUR 2.0 (Data Exports to S3 + Athena), not implemented.
          </p>
        </Panel>
      </div>

      <Panel title="Run history" description="Last 50 runs (fetches, alert and report jobs)">
        <DataTable label="Run history" columns={runCols} data={h.runs} searchPlaceholder={false} dense emptyText="No runs recorded yet." />
      </Panel>
    </div>
  )
}
