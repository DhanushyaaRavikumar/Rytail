import type { ColumnDef } from "@tanstack/react-table"
import { TriangleAlert } from "lucide-react"

import { RankingBars } from "@/components/charts"
import { DataTable } from "@/components/data-table"
import { Note, PageHeader, Panel, SLICES } from "@/components/page"
import { useMoney } from "@/hooks/use-money"
import { EmptyState, ErrorState, PageSkeleton } from "@/components/states"
import { StatusBadge } from "@/components/status"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Progress } from "@/components/ui/progress"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useFilters } from "@/hooks/use-filters"
import { api, useApi } from "@/lib/api"
import { formatPct } from "@/lib/format"
import type { BudgetRow, CoverageRow, GovTags, Level } from "@/lib/types"
import { cn } from "@/lib/utils"
import { EnvLabel } from "@/pages/accounts"

function coverageLevel(pct: number | null, min: number): Level {
  if (pct == null) return "warning"
  if (pct >= min) return "ok"
  return pct < min / 2 ? "critical" : "warning"
}

const BAR: Record<Level, string> = {
  ok: "[&>[data-slot=progress-indicator]]:bg-status-ok",
  warning: "[&>[data-slot=progress-indicator]]:bg-status-warning",
  critical: "[&>[data-slot=progress-indicator]]:bg-status-critical",
}

function TagsTab({ t }: { t: GovTags }) {
  const { money } = useMoney()
  if (!t.coverage.length) return <EmptyState title="No tag data yet" hint={t.empty_hint} />
  const byAcct: Array<ColumnDef<CoverageRow, unknown>> = [
    { accessorKey: "tag_key", header: "Tag key" },
    { accessorKey: "account", header: "Account" },
    { accessorKey: "total", header: "Total", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    { accessorKey: "untagged", header: "Untagged", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    {
      accessorKey: "coverage_pct",
      header: "Coverage",
      meta: { align: "right" },
      cell: ({ getValue }) => {
        const v = getValue() as number | null
        return <StatusBadge level={coverageLevel(v, t.min_coverage_pct)} label={formatPct(v, 0, false)} />
      },
    },
  ]
  return (
    <div className="space-y-4">
      <Panel title="Tag coverage per key" description={`Tagged cost ÷ total cost. Target ≥ ${t.min_coverage_pct}% (governance.tag_coverage_min_pct)`}>
        <ul className="space-y-4">
          {t.coverage.map((c) => {
            const lvl = coverageLevel(c.coverage_pct, t.min_coverage_pct)
            return (
              <li key={c.tag_key} className="grid gap-1.5">
                <div className="flex items-center justify-between gap-2 text-sm">
                  <span className="font-medium">{c.tag_key}</span>
                  <span className="flex items-center gap-2">
                    <span className="text-muted-foreground tabular text-xs">
                      {money(c.untagged)} untagged of {money(c.total)}
                    </span>
                    <StatusBadge level={lvl} label={formatPct(c.coverage_pct, 0, false)} />
                  </span>
                </div>
                <Progress value={c.coverage_pct ?? 0} aria-label={`Coverage of tag ${c.tag_key}`} className={cn("h-2", BAR[lvl])} />
              </li>
            )
          })}
        </ul>
      </Panel>
      <Panel title="Coverage per account">
        <DataTable label="Tag coverage per account" columns={byAcct} data={t.coverage_by_account} initialSort={[{ id: "coverage_pct", desc: false }]} csvName="tag-coverage-by-account" dense />
      </Panel>
      <Panel title="Tag keys known to Cost Explorer" description="Keys must be Active in Billing → Cost allocation tags to appear in cost data">
        <DataTable
          label="Tag keys"
          searchPlaceholder={false}
          dense
          data={t.tag_keys}
          emptyText="Tag keys have not been discovered yet (runs at most once a day during a live fetch)."
          columns={[
            { accessorKey: "tag_key", header: "Key" },
            { accessorKey: "status", header: "Status" },
            { accessorKey: "type", header: "Type" },
            { accessorKey: "last_used", header: "Last used" },
          ]}
        />
      </Panel>
    </div>
  )
}

export function GovernancePage() {
  const { filters, ready } = useFilters()
  const tags = useApi("gov-tags", api.tags, filters, ready)
  const cats = useApi("gov-cats", api.categories, filters, ready)
  const budgets = useApi("gov-budgets", api.budgets, filters, ready)
  const { money } = useMoney()
  if (tags.isPending) return <PageSkeleton />
  if (tags.isError) return <ErrorState error={tags.error} onRetry={() => tags.refetch()} />

  type Untagged = GovTags["untagged"][number]
  const untaggedCols: Array<ColumnDef<Untagged, unknown>> = [
    { accessorKey: "tag_key", header: "Tag key" },
    { accessorKey: "account", header: "Account" },
    { accessorKey: "environment", header: "Environment", cell: ({ getValue }) => <EnvLabel env={String(getValue())} /> },
    {
      accessorKey: "untagged_cost",
      header: "Untagged cost",
      meta: { align: "right" },
      cell: ({ getValue }) => (
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden className="bg-neutral-series size-2 rounded-full" />
          {money(getValue() as number)}
        </span>
      ),
    },
  ]
  const budgetCols: Array<ColumnDef<BudgetRow, unknown>> = [
    { accessorKey: "name", header: "Budget", cell: ({ getValue }) => <span className="font-medium">{String(getValue())}</span> },
    { accessorKey: "scope", header: "Scope" },
    { accessorKey: "source", header: "Source" },
    { accessorKey: "time_unit", header: "Period" },
    { accessorKey: "budget", header: "Limit", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    { accessorKey: "mtd", header: "Actual", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    { accessorKey: "forecast", header: "Forecast", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number | null) },
    {
      accessorKey: "utilization_pct",
      header: "Used",
      meta: { align: "right" },
      cell: ({ row }) => (
        <div className="ml-auto flex w-32 items-center gap-2">
          <Progress
            value={Math.min(100, row.original.utilization_pct)}
            aria-label={`${row.original.name} used`}
            className={cn("h-1.5", BAR[row.original.level ?? "ok"])}
          />
          <span className="tabular w-10 text-right text-xs">{formatPct(row.original.utilization_pct, 0, false)}</span>
        </div>
      ),
    },
    {
      accessorKey: "status",
      header: "Status",
      cell: ({ row }) => <StatusBadge level={row.original.level ?? "ok"} label={row.original.status} />,
    },
  ]

  return (
    <div className="space-y-4">
      <PageHeader title="Governance" description="Tag coverage, untagged spend, Cost Categories and AWS Budgets" />
      <Note>{SLICES}</Note>
      <Tabs defaultValue="tags">
        <TabsList className="flex-wrap">
          <TabsTrigger value="tags">Tag coverage</TabsTrigger>
          <TabsTrigger value="untagged">Untagged spend</TabsTrigger>
          <TabsTrigger value="categories">Cost Categories</TabsTrigger>
          <TabsTrigger value="budgets">Budgets</TabsTrigger>
        </TabsList>
        <TabsContent value="tags">
          <TagsTab t={tags.data} />
        </TabsContent>
        <TabsContent value="untagged">
          <Panel title="Top untagged spend" description="Per tag key and account; untagged cost is always shown in neutral gray">
            {tags.data.untagged.length ? (
              <DataTable label="Untagged spend" columns={untaggedCols} data={tags.data.untagged} initialSort={[{ id: "untagged_cost", desc: true }]} csvName="untagged-spend" />
            ) : (
              <EmptyState title={tags.data.coverage.length ? "No untagged spend in this period" : "No tag data yet"} hint={tags.data.coverage.length ? undefined : tags.data.empty_hint} />
            )}
          </Panel>
        </TabsContent>
        <TabsContent value="categories" className="space-y-4">
          {cats.isPending ? null : cats.isError ? (
            <ErrorState error={cats.error} onRetry={() => cats.refetch()} />
          ) : cats.data.split.length ? (
            cats.data.categories.map((name) => {
              const items = cats.data.split.filter((s) => s.category === name).map((s) => ({ name: s.value, cost: s.cost }))
              return (
                <Panel key={name} title={name} description="“(uncategorized)” = cost that matches no rule of this Cost Category">
                  <RankingBars label={`Cost by ${name}`} items={items} />
                </Panel>
              )
            })
          ) : (
            <EmptyState title="No Cost Categories" hint={cats.data.empty_hint} />
          )}
        </TabsContent>
        <TabsContent value="budgets" className="space-y-4">
          {budgets.isPending ? null : budgets.isError ? (
            <ErrorState error={budgets.error} onRetry={() => budgets.refetch()} />
          ) : (
            <>
              {budgets.data.warnings.map((w) => (
                <Alert key={w} className="border-status-warning/50">
                  <TriangleAlert aria-hidden className="text-status-warning" />
                  <AlertDescription>{w}</AlertDescription>
                </Alert>
              ))}
              <Panel
                title="Budget vs actual vs forecast"
                description={`Warning at ${budgets.data.warn_pct}%, critical at ${budgets.data.critical_pct}%. ${budgets.data.note}${budgets.data.snapshot_date ? ` AWS snapshot ${budgets.data.snapshot_date}.` : ""}`}
              >
                {budgets.data.rows.length ? (
                  <DataTable label="Budgets" columns={budgetCols} data={budgets.data.rows} searchPlaceholder={false} csvName="budgets" />
                ) : (
                  <EmptyState title="No AWS cost budgets" hint={budgets.data.empty_hint} />
                )}
              </Panel>
            </>
          )}
        </TabsContent>
      </Tabs>
    </div>
  )
}
