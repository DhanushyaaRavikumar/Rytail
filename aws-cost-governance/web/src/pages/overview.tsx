import { Link } from "react-router"

import { EnvDonut, RankingBars, TrendChart } from "@/components/charts"
import { KpiCard } from "@/components/kpi-card"
import { PageHeader, Panel } from "@/components/page"
import { useMoney } from "@/hooks/use-money"
import { EmptyState, ErrorState, PageSkeleton } from "@/components/states"
import { DeltaBadge, StatusBadge } from "@/components/status"
import { useFilters } from "@/hooks/use-filters"
import { api, useApi, useMeta } from "@/lib/api"
import { formatDay, formatPct, formatTimestamp } from "@/lib/format"

export function OverviewPage() {
  const { filters, ready } = useFilters()
  const meta = useMeta()
  const q = useApi("overview", api.overview, filters, ready)
  const { money } = useMoney()
  if (q.isPending) return <PageSkeleton />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  const k = d.kpis
  const envOf = new Map((meta.data?.accounts ?? []).map((a) => [a.name, a.environment]))
  const latestPartial = d.trend.at(-1)?.partial
  return (
    <div className="space-y-4">
      <PageHeader
        title="Overview"
        description={`${formatDay(d.window.from, true)} – ${formatDay(d.window.to, true)} (UTC)${latestPartial ? " · today is partial" : ""} · last fetch ${formatTimestamp(meta.data?.last_fetch)}`}
      />
      <section aria-label="Key figures" className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
        <KpiCard
          label="Month to date"
          value={money(k.mtd, { digits: 0 })}
          badge={<DeltaBadge pct={k.mom_pct} suffix="vs same days last month" />}
          footnote={k.last_day ? `Latest complete day ${formatDay(k.last_day)}: ${money(k.last_day_cost)}` : "No complete day yet"}
        />
        <KpiCard label="Month-end forecast" value={money(k.forecast, { digits: 0 })} footnote="Run-rate of complete days this month" />
        <KpiCard
          label="vs last month"
          value={formatPct(k.mom_pct)}
          footnote="Month to date vs the same days of last month"
          badge={<DeltaBadge pct={k.mom_pct} />}
        />
        <KpiCard
          label="Budget used"
          value={k.budget_used_pct == null ? "–" : formatPct(k.budget_used_pct, 0, false)}
          badge={k.budget_status ? <StatusBadge level={k.budget_status} /> : undefined}
          footnote={k.budget_source ? `Organisation budget · ${k.budget_source}` : "No organisation budget in AWS Budgets"}
        />
        <KpiCard
          label="Open alerts"
          value={k.open_alerts}
          footnote={<Link to="/alerts" className="underline-offset-2 hover:underline">Last 7 days · view alerts</Link>}
        />
      </section>

      <div className="grid gap-4 lg:grid-cols-12">
        <Panel
          className="lg:col-span-8"
          title="Daily cost"
          description={
            <span className="flex flex-wrap items-center gap-2">
              Total {money(d.kpis.range_total)} <DeltaBadge pct={d.kpis.range_change_pct} suffix="vs previous period" /> · dots mark
              organisation-level anomalies
            </span>
          }
        >
          <TrendChart data={d.trend} label="Daily cost trend for the selected period" />
        </Panel>
        <Panel className="lg:col-span-4" title="Production vs Non-Production">
          {d.by_environment.length ? (
            <EnvDonut
              label="Cost split between Production and Non-Production"
              items={d.by_environment.map((e) => ({ name: String(e.environment), cost: e.cost }))}
            />
          ) : (
            <EmptyState title="No cost in this period" />
          )}
        </Panel>
      </div>

      <div className="grid gap-4 lg:grid-cols-12">
        <Panel className="lg:col-span-6" title="Top 10 services">
          {d.top_services.length ? (
            <RankingBars label="Top 10 services by cost" items={d.top_services.map((s) => ({ name: String(s.service), cost: s.cost }))} colorBy="single" />
          ) : (
            <EmptyState title="No cost in this period" />
          )}
        </Panel>
        <Panel className="lg:col-span-6" title="Cost by account" description="Bar color = environment">
          {d.by_account.length ? (
            <RankingBars
              label="Cost by account"
              colorBy="env"
              items={d.by_account.map((a) => ({ name: String(a.account), cost: a.cost, env: envOf.get(String(a.account)) }))}
            />
          ) : (
            <EmptyState title="No cost in this period" />
          )}
        </Panel>
      </div>

      <Panel title="Recent alerts" action={<Link to="/alerts" className="text-primary text-sm hover:underline">All alerts</Link>}>
        {d.recent_alerts.length ? (
          <ul className="divide-y">
            {d.recent_alerts.map((a) => (
              <li key={a.id} className="flex items-start gap-3 py-2.5 text-sm">
                <StatusBadge level={a.severity === "critical" ? "critical" : "warning"} />
                <span className="flex-1">{a.message}</span>
                <span className="text-muted-foreground tabular shrink-0 text-xs">{formatTimestamp(a.created_at)}</span>
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState title="No alerts recorded yet" hint="Alerts are recorded by the 6-hourly job (run_monitor.py alerts)." />
        )}
      </Panel>
    </div>
  )
}
