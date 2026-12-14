import { FlaskConical, TriangleAlert } from "lucide-react"
import { Outlet, useLocation } from "react-router"

import { AppSidebar } from "@/components/app-sidebar"
import { SiteHeader } from "@/components/site-header"
import { ErrorState, PageSkeleton } from "@/components/states"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
import { useMeta } from "@/lib/api"
import { titleFor } from "@/lib/nav"

/** Live mode with an empty costgov.db: say so, never show synthetic numbers. */
export function NoDataYet() {
  return (
    <div className="mx-auto max-w-2xl space-y-4 py-12 text-center">
      <h1 className="text-2xl font-semibold">No data yet: run backfill</h1>
      <p className="text-muted-foreground text-sm">
        Live mode reads only <code>data/costgov.db</code>, which is still empty. Nothing is shown rather than anything being
        invented. Run the first backfill in PowerShell from the project folder:
      </p>
      <pre className="bg-muted overflow-x-auto rounded-lg p-4 text-left text-sm">
        <code>.\venv\Scripts\python.exe run_monitor.py test-aws --profile costgov{"\n"}.\venv\Scripts\python.exe run_monitor.py backfill --profile costgov</code>
      </pre>
      <p className="text-muted-foreground text-sm">
        Then reload this page. To explore with sample data instead, run <code>run_monitor.py set-mode demo</code>.
      </p>
    </div>
  )
}

export function Layout() {
  const { pathname } = useLocation()
  const meta = useMeta()
  const systemPage = pathname.startsWith("/health") || pathname.startsWith("/settings")
  let body: React.ReactNode
  if (meta.isPending) body = <PageSkeleton />
  else if (meta.isError) body = <ErrorState error={meta.error} onRetry={() => meta.refetch()} />
  else if (!meta.data.has_data && !systemPage) body = <NoDataYet />
  else body = <Outlet />
  return (
    <SidebarProvider style={{ "--sidebar-width": "15rem" } as React.CSSProperties}>
      <a href="#main" className="bg-primary text-primary-foreground sr-only z-50 rounded-md px-3 py-2 focus:not-sr-only focus:fixed focus:top-2 focus:left-2">
        Skip to content
      </a>
      <AppSidebar />
      <SidebarInset>
        <SiteHeader title={titleFor(pathname)} />
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1440px] flex-1 space-y-4 p-4 outline-none lg:p-6">
          {meta.data?.is_demo && (
            <Alert className="border-status-warning/50">
              <FlaskConical aria-hidden className="text-status-warning" />
              <AlertTitle>Demo data, not real costs</AlertTitle>
              <AlertDescription>
                <p>
                  Every number is synthetic sample data (fake accounts and resources). Switch with{" "}
                  <code className="bg-muted rounded px-1 py-0.5 text-xs">run_monitor.py set-mode live</code>.
                </p>
              </AlertDescription>
            </Alert>
          )}
          {meta.data?.metric_mismatch && (
            <Alert className="border-status-warning/50">
              <TriangleAlert aria-hidden className="text-status-warning" />
              <AlertTitle>Metric changed</AlertTitle>
              <AlertDescription>
                config.json asks for {meta.data.configured_metric} but stored data is {meta.data.metric}. The next fetch clears
                the old rows and back-fills with the configured metric.
              </AlertDescription>
            </Alert>
          )}
          {meta.data && meta.data.currencies.length > 1 && (
            <Alert className="border-status-warning/50">
              <TriangleAlert aria-hidden className="text-status-warning" />
              <AlertTitle>More than one currency</AlertTitle>
              <AlertDescription>Stored data contains {meta.data.currencies.join(", ")}; totals mix currencies.</AlertDescription>
            </Alert>
          )}
          {body}
        </main>
      </SidebarInset>
    </SidebarProvider>
  )
}
