import type { ColumnDef } from "@tanstack/react-table"

import { DataTable } from "@/components/data-table"
import { PageHeader, Panel } from "@/components/page"
import { useMoney } from "@/hooks/use-money"
import { ErrorState, PageSkeleton } from "@/components/states"
import { StatusBadge } from "@/components/status"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useFilters } from "@/hooks/use-filters"
import { api, useApi } from "@/lib/api"
import { formatDay, formatPct, formatTimestamp } from "@/lib/format"
import type { AlertRow, CurrentAnomaly } from "@/lib/types"

export function AlertsPage() {
  const { filters, ready } = useFilters()
  const q = useApi("alerts", api.alerts, filters, ready)
  const { money } = useMoney()
  if (q.isPending) return <PageSkeleton />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const current: Array<ColumnDef<CurrentAnomaly, unknown>> = [
    { accessorKey: "severity", header: "Severity", cell: ({ row }) => <StatusBadge level={row.original.severity} /> },
    { accessorKey: "level", header: "Level" },
    { accessorKey: "date", header: "Day", cell: ({ getValue }) => formatDay(String(getValue()), true) },
    { accessorKey: "account", header: "Account" },
    { accessorKey: "service", header: "Service" },
    { accessorKey: "resource", header: "Resource", cell: ({ getValue }) => <span className="font-mono text-xs break-all">{String(getValue() ?? "")}</span> },
    { accessorKey: "current", header: "Cost", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    { accessorKey: "baseline", header: "Baseline / day", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    { accessorKey: "change_pct", header: "Change", meta: { align: "right" }, cell: ({ getValue }) => formatPct(getValue() as number | null, 0) },
  ]
  const history: Array<ColumnDef<AlertRow, unknown>> = [
    {
      accessorKey: "severity",
      header: "Severity",
      cell: ({ row }) => <StatusBadge level={row.original.severity === "critical" ? "critical" : "warning"} />,
    },
    { accessorKey: "created_at", header: "Recorded", cell: ({ getValue }) => <span className="tabular whitespace-nowrap">{formatTimestamp(String(getValue()))}</span> },
    { accessorKey: "kind", header: "Kind" },
    { accessorKey: "message", header: "Message", cell: ({ getValue }) => <span className="text-sm">{String(getValue())}</span> },
    { accessorKey: "emailed", header: "E-mailed", cell: ({ getValue }) => (getValue() ? "yes" : "no") },
  ]
  return (
    <div className="space-y-4">
      <PageHeader title="Alerts" description="Unusual increases vs each item's own baseline, budget thresholds and tag coverage" />
      <Tabs defaultValue="current">
        <TabsList>
          <TabsTrigger value="current">Latest complete day ({q.data.current.length})</TabsTrigger>
          <TabsTrigger value="history">Alert history ({q.data.history.length})</TabsTrigger>
        </TabsList>
        <TabsContent value="current">
          <Panel title="Anomalies on the latest complete UTC day" description="Today's partial day is never used for alerts">
            <DataTable label="Current anomalies" columns={current} data={q.data.current} csvName="anomalies" emptyText="No anomalies on the latest complete day." />
          </Panel>
        </TabsContent>
        <TabsContent value="history">
          <Panel title="Recorded alerts" description="Each alert is recorded once (de-duplicated) and e-mailed by the 6-hourly job">
            <DataTable label="Alert history" columns={history} data={q.data.history} csvName="alert-history" emptyText="No alerts recorded yet." />
          </Panel>
        </TabsContent>
      </Tabs>
    </div>
  )
}
