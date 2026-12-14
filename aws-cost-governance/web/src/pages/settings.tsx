import { useQuery } from "@tanstack/react-query"
import { Lock } from "lucide-react"

import { Note, PageHeader, Panel } from "@/components/page"
import { ErrorState, PageSkeleton } from "@/components/states"
import { api } from "@/lib/api"

function Value({ v }: { v: unknown }) {
  if (Array.isArray(v)) return <span>{v.length ? v.join(", ") : "[]"}</span>
  if (v && typeof v === "object")
    return (
      <span className="text-muted-foreground font-mono text-xs">
        {Object.entries(v as Record<string, unknown>)
          .map(([k, x]) => `${k}: ${Array.isArray(x) ? x.join("/") : String(x)}`)
          .join(" · ") || "{}"}
      </span>
    )
  if (typeof v === "boolean") return <span>{v ? "yes" : "no"}</span>
  return <span>{v === "" ? "(blank)" : String(v)}</span>
}

export function SettingsPage() {
  const q = useQuery({ queryKey: ["settings"], queryFn: api.settings })
  if (q.isPending) return <PageSkeleton />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const cfg = q.data.config
  const sections = Object.entries(cfg).filter(([, v]) => v && typeof v === "object" && !Array.isArray(v)) as Array<[string, Record<string, unknown>]>
  return (
    <div className="space-y-4">
      <PageHeader title="Settings" description={`Read-only view of ${q.data.config_path} (non-secret values only)`} />
      <Note>
        <span className="inline-flex items-center gap-1">
          <Lock aria-hidden className="size-3.5" /> {q.data.note}
        </span>
      </Note>
      <Panel title="General">
        <dl className="grid gap-x-8 sm:grid-cols-2">
          <div className="flex justify-between gap-4 border-b py-1.5 text-sm">
            <dt className="text-muted-foreground">mode</dt>
            <dd className="font-medium">{String(cfg.mode)}</dd>
          </div>
        </dl>
      </Panel>
      <div className="grid gap-4 lg:grid-cols-2">
        {sections.map(([name, values]) => (
          <Panel key={name} title={name}>
            <dl>
              {Object.entries(values).map(([k, v]) => (
                <div key={k} className="flex items-start justify-between gap-4 border-b py-1.5 text-sm last:border-0">
                  <dt className="text-muted-foreground font-mono text-xs">{k}</dt>
                  <dd className="text-right font-medium break-all">
                    <Value v={v} />
                  </dd>
                </div>
              ))}
            </dl>
          </Panel>
        ))}
      </div>
    </div>
  )
}
