import type { ColumnDef } from "@tanstack/react-table"
import { Clock, Info } from "lucide-react"

import { DataTable } from "@/components/data-table"
import { Note, PageHeader, Panel, SLICES } from "@/components/page"
import { useMoney } from "@/hooks/use-money"
import { EmptyState, ErrorState, PageSkeleton } from "@/components/states"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { useFilters } from "@/hooks/use-filters"
import { api, useApi } from "@/lib/api"
import { formatDay } from "@/lib/format"
import type { ResourceRow, ServiceRecon } from "@/lib/types"
import { EnvLabel } from "@/pages/accounts"

const NO_RID_HELP =
  "Cost AWS reports without a resource ID (e.g. data transfer, support, some shared charges, or services that do not report resource IDs). It is kept as its own row so each service total reconciles."

export function ResourcesPage() {
  const { filters, ready } = useFilters()
  const q = useApi("resources", api.resources, filters, ready)
  const { money } = useMoney()
  if (q.isPending) return <PageSkeleton />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  const columns: Array<ColumnDef<ResourceRow, unknown>> = [
    {
      accessorKey: "resource_id",
      header: "Resource",
      cell: ({ row }) =>
        row.original.no_resource_id ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <button type="button" className="text-muted-foreground inline-flex items-center gap-1 text-left text-xs underline decoration-dotted">
                <span aria-hidden className="bg-neutral-series size-2 rounded-full" />
                (no resource ID)
                <Info aria-hidden className="size-3" />
              </button>
            </TooltipTrigger>
            <TooltipContent className="max-w-xs">{NO_RID_HELP}</TooltipContent>
          </Tooltip>
        ) : (
          <span className="font-mono text-xs break-all">{row.original.resource_id}</span>
        ),
    },
    { accessorKey: "service", header: "Service" },
    { accessorKey: "account", header: "Account" },
    { accessorKey: "environment", header: "Environment", cell: ({ getValue }) => <EnvLabel env={String(getValue())} /> },
    { accessorKey: "cost", header: "Cost", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
  ]
  const reconCols: Array<ColumnDef<ServiceRecon, unknown>> = [
    { accessorKey: "service", header: "Service" },
    { accessorKey: "service_total", header: "Service total", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    { accessorKey: "resource_total", header: "Sum of resources", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    { accessorKey: "no_resource_id", header: "of which (no resource ID)", meta: { align: "right" }, cell: ({ getValue }) => money(getValue() as number) },
    {
      accessorKey: "difference",
      header: "Difference",
      meta: { align: "right" },
      cell: ({ getValue }) => money(getValue() as number, { digits: 2 }),
    },
  ]
  return (
    <div className="space-y-4">
      <PageHeader title="Resources" description={`${formatDay(d.window.from, true)} – ${formatDay(d.window.to, true)} (UTC)`} />
      <Alert>
        <Clock aria-hidden />
        <AlertTitle>Last 14 days only</AlertTitle>
        <AlertDescription>
          {d.limit_note}
          {d.clamped && " The selected range was shortened to the last 14 days on this page."}
        </AlertDescription>
      </Alert>
      <Note>{SLICES} Resource rows include the “(no resource ID)” row so each service total reconciles.</Note>
      {d.no_resource_data.length > 0 && (
        <Alert className="border-status-warning/50">
          <Info aria-hidden className="text-status-warning" />
          <AlertTitle>No resource-level data for {d.no_resource_data.length} service(s)</AlertTitle>
          <AlertDescription>
            {d.no_resource_data.join(", ")}. Enable them in Billing and Cost Management → Cost Management preferences → Resource-level data at daily granularity.
          </AlertDescription>
        </Alert>
      )}
      {d.rows.length ? (
        <>
          <Panel title="Resources">
            <DataTable
              label="Resources"
              columns={columns}
              data={d.rows}
              initialSort={[{ id: "cost", desc: true }]}
              searchPlaceholder="Search resource, service or account…"
              csvName="resources-last-14-days"
              dense
            />
          </Panel>
          <Panel title="Service totals reconcile" description="Resource rows (including “(no resource ID)”) add up to each service's total for the same days">
            <DataTable label="Service reconciliation" columns={reconCols} data={d.service_reconciliation} searchPlaceholder={false} dense />
          </Panel>
        </>
      ) : (
        <EmptyState title="No resource-level data in this period" hint={d.empty_hint} />
      )}
    </div>
  )
}
