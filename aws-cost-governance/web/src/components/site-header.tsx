import { useQuery, useQueryClient } from "@tanstack/react-query"
import { Download, Moon, RefreshCw, Sun } from "lucide-react"
import * as React from "react"
import { toast } from "sonner"

import { AccountFilter, DateRangeControl, EnvironmentFilter } from "@/components/filters"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Progress } from "@/components/ui/progress"
import { Separator } from "@/components/ui/separator"
import { SidebarTrigger } from "@/components/ui/sidebar"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { useFilters } from "@/hooks/use-filters"
import { useTheme } from "@/hooks/use-theme"
import { ApiError, api, useMeta } from "@/lib/api"
import { formatTimestamp } from "@/lib/format"
import { cn } from "@/lib/utils"

export function ModeBadge() {
  const meta = useMeta()
  if (!meta.data) return null
  const demo = meta.data.is_demo
  return (
    <Tooltip>
      <TooltipTrigger
        className="rounded-md"
        aria-label={demo ? "Data mode: DEMO, synthetic data" : "Data mode: LIVE, real AWS data"}
      >
        <Badge
          className={cn(
            "tracking-wider font-semibold",
            demo
              ? "border-status-warning/50 bg-transparent text-status-warning-fg"
              : "border-status-ok/50 bg-transparent text-status-ok-fg",
          )}
          variant="outline"
        >
          <span aria-hidden className={cn("size-1.5 rounded-full", demo ? "bg-status-warning" : "bg-status-ok")} />
          {demo ? "DEMO" : "LIVE"}
        </Badge>
      </TooltipTrigger>
      <TooltipContent>{demo ? "Synthetic sample data (data/demo.db)" : "Real AWS data only (data/costgov.db)"}</TooltipContent>
    </Tooltip>
  )
}

function FetchButton() {
  const meta = useMeta()
  const qc = useQueryClient()
  const [open, setOpen] = React.useState(false)
  const status = useQuery({
    queryKey: ["fetch-status"],
    queryFn: api.fetchStatus,
    refetchInterval: (q) => (q.state.data?.running ? 1000 : false),
    enabled: !!meta.data,
  })
  const running = !!status.data?.running
  const prev = React.useRef(running)
  React.useEffect(() => {
    if (prev.current && !running && status.data) {
      if (status.data.error) toast.error("Fetch failed", { description: status.data.error })
      else if (status.data.result) {
        const r = status.data.result
        toast.success("Fetch complete", {
          description: `${r.service_rows} service rows, ${r.api_calls} API calls. ${r.data_changed ? "New data found." : "AWS data unchanged."}${r.warnings?.length ? ` ${r.warnings.length} warning(s) – see Data health.` : ""}`,
        })
      }
      qc.invalidateQueries()
    }
    prev.current = running
  }, [running, status.data, qc])

  const demo = meta.data?.is_demo
  const start = async () => {
    if (demo) {
      toast.info("Demo mode: nothing to fetch", { description: "Run 'run_monitor.py set-mode live' to use real AWS data." })
      return
    }
    try {
      await api.startFetch()
      setOpen(true)
      status.refetch()
    } catch (e) {
      toast.error("Could not start the fetch", { description: e instanceof ApiError ? e.message : String(e) })
    }
  }
  const steps = status.data?.steps_done ?? 0
  return (
    <Popover open={open && running} onOpenChange={setOpen}>
      <Tooltip>
        <TooltipTrigger asChild>
          <PopoverTrigger asChild>
            <Button
              size="sm"
              onClick={start}
              disabled={running || !meta.data}
              aria-disabled={demo || undefined}
              aria-label={demo ? "Fetch latest data (not available in demo mode)" : "Fetch latest data from AWS"}
            >
              <RefreshCw aria-hidden className={cn(running && "animate-spin")} />
              <span className="hidden lg:inline">{running ? "Fetching…" : "Fetch latest data"}</span>
            </Button>
          </PopoverTrigger>
        </TooltipTrigger>
        <TooltipContent className="max-w-xs">
          {demo
            ? "Demo mode: nothing to fetch. Run 'run_monitor.py set-mode live' to use real AWS data."
            : `Last fetch: ${formatTimestamp(meta.data?.last_fetch)}. ${meta.data?.refresh_note ?? ""}`}
        </TooltipContent>
      </Tooltip>
      <PopoverContent align="end" className="w-80 space-y-2">
        <p className="text-sm font-medium">Fetching from AWS Cost Explorer…</p>
        <Progress value={Math.min(95, steps * 9)} aria-label="Fetch progress" />
        <p className="text-muted-foreground text-xs" aria-live="polite">
          {status.data?.progress.at(-1) ?? "Starting…"}
        </p>
      </PopoverContent>
    </Popover>
  )
}

function ThemeToggle() {
  const { resolved, toggle } = useTheme()
  return (
    <Button variant="ghost" size="icon" className="size-8" onClick={toggle} aria-label={`Switch to ${resolved === "dark" ? "light" : "dark"} theme`}>
      {resolved === "dark" ? <Sun aria-hidden /> : <Moon aria-hidden />}
    </Button>
  )
}

function ExportButton() {
  const { filters } = useFilters()
  const meta = useMeta()
  return (
    <Button variant="outline" size="sm" asChild={!!meta.data?.has_data} disabled={!meta.data?.has_data}>
      {meta.data?.has_data ? (
        <a href={api.exportUrl(filters)} download aria-label="Export Excel management report">
          <Download aria-hidden />
          <span className="hidden xl:inline">Excel</span>
        </a>
      ) : (
        <span>
          <Download aria-hidden />
          <span className="hidden xl:inline">Excel</span>
        </span>
      )}
    </Button>
  )
}

/** Sticky top bar (adapted from the shadcn dashboard-01 SiteHeader). */
export function SiteHeader({ title }: { title: string }) {
  return (
    <header className="bg-background/90 supports-[backdrop-filter]:bg-background/75 sticky top-0 z-20 flex min-h-14 shrink-0 items-center border-b backdrop-blur">
      <div className="mx-auto flex w-full max-w-[1440px] flex-wrap items-center gap-2 px-4 py-2 lg:px-6">
        <SidebarTrigger className="-ml-1" aria-label="Toggle sidebar" />
        <Separator orientation="vertical" className="mx-1 data-[orientation=vertical]:h-4" />
        <span className="text-sm font-medium">{title}</span>
        <ModeBadge />
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <DateRangeControl />
          <AccountFilter />
          <EnvironmentFilter />
          <FetchButton />
          <ExportButton />
          <ThemeToggle />
        </div>
      </div>
    </header>
  )
}
