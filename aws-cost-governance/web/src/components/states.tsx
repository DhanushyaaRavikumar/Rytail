import { CircleAlert, Inbox, RotateCw } from "lucide-react"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"

export function KpiSkeletons({ n = 5 }: { n?: number }) {
  return (
    <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5" aria-busy="true" aria-label="Loading figures">
      {Array.from({ length: n }).map((_, i) => (
        <Card key={i} className="gap-3 py-4">
          <CardHeader className="px-4">
            <Skeleton className="h-4 w-24" />
          </CardHeader>
          <CardContent className="px-4">
            <Skeleton className="h-8 w-32" />
          </CardContent>
        </Card>
      ))}
    </div>
  )
}

export function BlockSkeleton({ className }: { className?: string }) {
  return <Skeleton aria-busy="true" aria-label="Loading" className={cn("h-64 w-full", className)} />
}

export function PageSkeleton() {
  return (
    <div className="space-y-4">
      <KpiSkeletons />
      <div className="grid gap-4 lg:grid-cols-12">
        <BlockSkeleton className="h-80 lg:col-span-8" />
        <BlockSkeleton className="h-80 lg:col-span-4" />
      </div>
    </div>
  )
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const msg = error instanceof Error ? error.message : String(error)
  return (
    <Alert variant="destructive" role="alert">
      <CircleAlert aria-hidden />
      <AlertTitle>Could not load this data</AlertTitle>
      <AlertDescription>
        <p>{msg}</p>
        {onRetry && (
          <Button variant="outline" size="sm" className="mt-2" onClick={onRetry}>
            <RotateCw aria-hidden /> Try again
          </Button>
        )}
      </AlertDescription>
    </Alert>
  )
}

export function EmptyState({ title, hint, className }: { title: string; hint?: string; className?: string }) {
  return (
    <div
      className={cn("flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed p-8 text-center", className)}
    >
      <Inbox aria-hidden className="text-muted-foreground size-6" />
      <p className="text-sm font-medium">{title}</p>
      {hint && <p className="text-muted-foreground max-w-xl text-sm">{hint}</p>}
    </div>
  )
}
