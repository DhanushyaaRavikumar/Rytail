import type { ColumnDef } from "@tanstack/react-table"

import { RankingBars, Sparkline, StackedAreaChart } from "@/components/charts"
import { DataTable } from "@/components/data-table"
import { Note, PageHeader, Panel, SLICES } from "@/components/page"
import { useMoney } from "@/hooks/use-money"
import { EmptyState, ErrorState, PageSkeleton } from "@/components/states"
import { DeltaBadge } from "@/components/status"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useFilters } from "@/hooks/use-filters"
import { api, useApi } from "@/lib/api"
import { formatDay, formatPct } from "@/lib/format"
import { groupOther } from "@/lib/series"
import type { ServiceRow } from "@/lib/types"

export function ServicesPage() {
  const { filters, ready } = useFilters()
  const q = useApi("services", api.services, filters, ready)
  const regions = useApi("regions", api.regions, filters, ready)
  const { money } = useMoney()
  if (q.isPending) return <PageSkeleton />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  const columns: Array<ColumnDef<ServiceRow, unknown>> = [
    { accessorKey: "service", header: "Service", cell: ({ getValue }) => <span className="font-medium">{String(getValue())}</span> },
    { accessorKey: "cost", header: "Cost", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    { accessorKey: "share_pct", header: "Share", meta: { align: "right" }, cell: ({ getValue }) => formatPct(getValue() as number, 1, false) },
    { accessorKey: "previous", header: "Previous period", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    {
      accessorKey: "change_pct",
      header: "Change",
      meta: { align: "right" },
      sortUndefined: "last",
      cell: ({ getValue }) => <DeltaBadge pct={getValue() as number | null} suffix="vs previous period" />,
    },
    { id: "_spark", header: "Trend", enableSorting: false, cell: ({ row }) => <Sparkline values={row.original.sparkline} /> },
  ]
  return (
    <div className="space-y-4">
      <PageHeader
        title="Services"
        description={`${formatDay(d.window.from, true)} – ${formatDay(d.window.to, true)} · change compares with the previous period of equal length`}
      />
      <Tabs defaultValue="services">
        <TabsList>
          <TabsTrigger value="services">By service</TabsTrigger>
          <TabsTrigger value="regions">By region</TabsTrigger>
        </TabsList>
        <TabsContent value="services" className="space-y-4">
          <Panel title="Cost by service over time" description="Top 7 services, the rest grouped as Other">
            <StackedAreaChart stacked={d.stacked} label="Daily cost by service" />
          </Panel>
          <Panel title="All services">
            <DataTable label="Services" columns={columns} data={d.rows} initialSort={[{ id: "cost", desc: true }]} searchPlaceholder="Search services…" csvName="services" />
          </Panel>
        </TabsContent>
        <TabsContent value="regions" className="space-y-4">
          <Note>
            {SLICES} {regions.data?.note}
          </Note>
          {regions.isPending ? null : regions.isError ? (
            <ErrorState error={regions.error} onRetry={() => regions.refetch()} />
          ) : regions.data.rows.length ? (
            <>
              <Panel title="Cost by region over time">
                <StackedAreaChart stacked={regions.data.stacked} label="Daily cost by region" />
              </Panel>
              <Panel title="Regions">
                <RankingBars label="Cost by region" items={groupOther(regions.data.rows, "region")} />
              </Panel>
            </>
          ) : (
            <EmptyState title="No region data in this period" />
          )}
        </TabsContent>
      </Tabs>
    </div>
  )
}
