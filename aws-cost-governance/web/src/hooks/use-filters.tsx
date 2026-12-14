import * as React from "react"
import { useSearchParams } from "react-router"

import { useMeta } from "@/lib/api"
import { detectPreset, presetRange, type Preset } from "@/lib/dates"
import type { Environment, Filters } from "@/lib/types"

/**
 * Global filters (date range, accounts, environment) live in the URL (?from=&to=&account=&environment=)
 * so every view is linkable and the browser back button works.
 */
interface FiltersCtx {
  filters: Filters
  preset: Preset
  ready: boolean
  setPreset: (p: Exclude<Preset, "custom">) => void
  setRange: (from: string, to: string) => void
  setAccounts: (ids: string[]) => void
  setEnvironment: (env: Environment | undefined) => void
}

const Ctx = React.createContext<FiltersCtx | null>(null)
const DEFAULT_PRESET = "14d" as const

export function FiltersProvider({ children }: { children: React.ReactNode }) {
  const [params, setParams] = useSearchParams()
  const meta = useMeta()
  const today = meta.data?.today_utc
  const maxDate = meta.data?.max_date

  const update = React.useCallback(
    (patch: Record<string, string | undefined>) => {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          for (const [k, v] of Object.entries(patch)) {
            if (v) next.set(k, v)
            else next.delete(k)
          }
          return next
        },
        { replace: false },
      )
    },
    [setParams],
  )

  const value = React.useMemo<FiltersCtx>(() => {
    let from = params.get("from") ?? undefined
    let to = params.get("to") ?? undefined
    if ((!from || !to) && today) ({ from, to } = presetRange(DEFAULT_PRESET, today, maxDate))
    const account = (params.get("account") ?? "").split(",").filter(Boolean)
    const envRaw = params.get("environment")
    const environment = envRaw === "Production" || envRaw === "Non-Production" ? envRaw : undefined
    const filters: Filters = { from, to, account: account.length ? account : undefined, environment }
    return {
      filters,
      ready: !!today,
      preset: today ? detectPreset(from, to, today, maxDate) : DEFAULT_PRESET,
      setPreset: (p) => {
        if (!today) return
        const r = presetRange(p, today, maxDate)
        update({ from: r.from, to: r.to })
      },
      setRange: (f, t) => update({ from: f, to: t }),
      setAccounts: (ids) => update({ account: ids.length ? ids.join(",") : undefined }),
      setEnvironment: (env) => update({ environment: env }),
    }
  }, [params, today, maxDate, update])

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

// eslint-disable-next-line react/only-export-components
export function useFilters(): FiltersCtx {
  const c = React.useContext(Ctx)
  if (!c) throw new Error("useFilters must be used inside <FiltersProvider>")
  return c
}
