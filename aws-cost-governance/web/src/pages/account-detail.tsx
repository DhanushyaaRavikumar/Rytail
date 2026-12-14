import type { ColumnDef } from "@tanstack/react-table"
import { ArrowLeft } from "lucide-react"
import { Link, useLocation, useParams } from "react-router"

import { RankingBars, StackedAreaChart } from "@/components/charts"
import { DataTable } from "@/components/data-table"
import { KpiCard } from "@/components/kpi-card"
import { PageHeader, Panel } from "@/components/page"
import { useMoney } from "@/hooks/use-money"
import { EmptyState, ErrorState, PageSkeleton } from "@/components/states"
import { DeltaBadge, StatusBadge } from "@/components/status"
import { Button } from "@/components/ui/button"
import { useFilters } from "@/hooks/use-filters"
import { api, useApi } from "@/lib/api"
import { formatDay, formatPct } from "@/lib/format"
import { groupOther } from "@/lib/series"
import type { AccountDetail } from "@/lib/types"
import { EnvLabel } from "@/pages/accounts"

type Res = AccountDetail["top_resources"][number]

export function AccountDetailPage() {
  const { accountId = "" } = useParams()
  const { search } = useLocation()
  const { filters, ready } = useFilters()
  const q = useApi(`account-${accountId}`, (f) => api.account(accountId, f), filters, ready)
  const { money } = useMoney()
  const back = (
    <Button variant="ghost" size="sm" asChild>
      <Link to={{ pathname: "/accounts", search }}>
        <ArrowLeft aria-hidden /> All accounts
      </Link>
    </Button>
  )
  if (q.isPending) return <PageSkeleton />
  if (q.isError)
    return (
      <div className="space-y-4">
        {back}
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      </div>
    )
  const d = q.data
  const resCols: Array<ColumnDef<Res, unknown>> = [
    { accessorKey: "service", header: "Service" },
    {
      accessorKey: "resource_id",
      header: "Resource",
      cell: ({ getValue }) => <span className="font-mono text-xs break-all">{String(getValue())}</span>,
    },
    { accessorKey: "cost", header: "Cost (last 14 days)", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
  ]
  return (
    <div className="space-y-4">
      {back}
      <PageHeader
        title={d.name}
        description={`Account ${d.account_id} · environment decided by rule "${d.rule}" · ${formatDay(d.window.from, true)} – ${formatDay(d.window.to, true)}`}
        actions={<EnvLabel env={d.environment} />}
      />
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <KpiCard label="Period cost" value={money(d.cost, { digits: 0 })} badge={<DeltaBadge pct={d.change_pct} suffix="vs previous period" />} />
        <KpiCard label="Services used" value={d.services.length} />
        {d.budgets.slice(0, 2).map((b) => (
          <KpiCard
            key={b.name}
            label={`Budget: ${b.name}`}
            value={formatPct(b.utilization_pct, 0, false)}
            badge={<StatusBadge level={b.level ?? "ok"} label={b.status} />}
            footnote={`${money(b.mtd)} of ${money(b.budget)} · ${b.source}`}
          />
        ))}
      </div>
      <Panel title="Cost by service over time">
        <StackedAreaChart stacked={d.stacked} label={`Daily cost by service for ${d.name}`} />
      </Panel>
      <div className="grid gap-4 lg:grid-cols-12">
        <Panel className="lg:col-span-5" title="Services">
          {d.services.length ? (
            <RankingBars label={`Services in ${d.name}`} items={groupOther(d.services, "service")} />
          ) : (
            <EmptyState title="No cost in this period" />
          )}
        </Panel>
        <Panel className="lg:col-span-7" title="Top resources" description="Resource-level data covers the last 14 days only">
          <DataTable label={`Top resources in ${d.name}`} columns={resCols} data={d.top_resources} searchPlaceholder={false} dense emptyText="No resource-level data for this account." />
        </Panel>
      </div>
    </div>
  )
}
