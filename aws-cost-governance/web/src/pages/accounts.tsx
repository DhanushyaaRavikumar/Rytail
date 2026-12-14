import type { ColumnDef } from "@tanstack/react-table"
import { Link, useLocation } from "react-router"

import { Sparkline } from "@/components/charts"
import { DataTable } from "@/components/data-table"
import { PageHeader, Panel } from "@/components/page"
import { useMoney } from "@/hooks/use-money"
import { ErrorState, PageSkeleton } from "@/components/states"
import { DeltaBadge, StatusBadge } from "@/components/status"
import { useFilters } from "@/hooks/use-filters"
import { api, useApi } from "@/lib/api"
import { formatDay, formatPct } from "@/lib/format"
import { envColor } from "@/lib/series"
import type { AccountRow } from "@/lib/types"

export function EnvLabel({ env }: { env: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <span aria-hidden className="size-2 rounded-full" style={{ background: envColor(env) }} />
      {env}
    </span>
  )
}

export function AccountsPage() {
  const { filters, ready } = useFilters()
  const { search } = useLocation()
  const q = useApi("accounts", api.accounts, filters, ready)
  const { money } = useMoney()
  if (q.isPending) return <PageSkeleton />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const columns: Array<ColumnDef<AccountRow, unknown>> = [
    {
      accessorKey: "name",
      header: "Account",
      cell: ({ row }) => (
        <Link to={{ pathname: `/accounts/${row.original.account_id}`, search }} className="font-medium hover:underline">
          {row.original.name}
        </Link>
      ),
    },
    { accessorKey: "account_id", header: "Account ID", cell: ({ getValue }) => <span className="tabular text-muted-foreground">{String(getValue())}</span> },
    {
      accessorKey: "environment",
      header: "Environment",
      cell: ({ row }) => (
        <span title={`Decided by rule: ${row.original.rule}`}>
          <EnvLabel env={row.original.environment} />
        </span>
      ),
    },
    { accessorKey: "cost", header: "Period cost", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    { accessorKey: "mtd", header: "MTD", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    {
      accessorKey: "change_pct",
      header: "Change",
      meta: { align: "right" },
      sortUndefined: "last",
      cell: ({ getValue }) => <DeltaBadge pct={getValue() as number | null} suffix="vs previous period" />,
    },
    {
      id: "_spark",
      header: "Trend",
      enableSorting: false,
      cell: ({ row }) => <Sparkline values={row.original.sparkline} />,
    },
    {
      id: "budget",
      header: "Budget",
      accessorFn: (r) => r.budget?.used_pct ?? -1,
      meta: { csv: (r: AccountRow) => (r.budget ? `${r.budget.used_pct.toFixed(0)}% ${r.budget.status}` : "none") },
      cell: ({ row }) =>
        row.original.budget ? (
          <StatusBadge level={row.original.budget.level} label={`${formatPct(row.original.budget.used_pct, 0, false)} used`} />
        ) : (
          <span className="text-muted-foreground text-xs">No account budget</span>
        ),
    },
  ]
  return (
    <div className="space-y-4">
      <PageHeader
        title="Accounts"
        description={`Cost per AWS account, ${formatDay(q.data.window.from, true)} – ${formatDay(q.data.window.to, true)}. Change compares with the previous period of equal length.`}
      />
      <Panel title="All accounts" contentClassName="space-y-3">
        <DataTable
          label="Accounts"
          columns={columns}
          data={q.data.rows}
          initialSort={[{ id: "cost", desc: true }]}
          searchPlaceholder="Search accounts…"
          csvName="accounts"
        />
      </Panel>
    </div>
  )
}
