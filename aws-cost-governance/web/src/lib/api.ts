// Typed client for the read-only API. Only startFetch() triggers an AWS call (server side, live mode only).
import { keepPreviousData, useQuery } from "@tanstack/react-query"

import type {
  AccountDetail,
  AccountRow,
  Alerts,
  FetchStatus,
  Filters,
  GovBudgets,
  GovCategories,
  GovTags,
  Health,
  Meta,
  Overview,
  Resources,
  ServiceRow,
  Settings,
  Share,
  Stacked,
  Window,
} from "./types"

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.name = "ApiError"
    this.status = status
  }
}

export function filterQuery(f: Filters): string {
  const p = new URLSearchParams()
  if (f.from) p.set("from", f.from)
  if (f.to) p.set("to", f.to)
  if (f.account?.length) p.set("account", f.account.join(","))
  if (f.environment) p.set("environment", f.environment)
  const s = p.toString()
  return s ? `?${s}` : ""
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, { headers: { Accept: "application/json" }, ...init })
  } catch {
    throw new ApiError("Cannot reach the dashboard server. Is run_dashboard.bat still running?", 0)
  }
  const text = await res.text()
  let body: unknown = null
  try {
    body = text ? JSON.parse(text) : null
  } catch {
    body = null
  }
  if (!res.ok) {
    const msg = (body as { error?: string } | null)?.error ?? `${res.status} ${res.statusText}`
    throw new ApiError(msg, res.status)
  }
  return body as T
}

export const api = {
  meta: (f: Filters) => request<Meta>(`/api/meta${filterQuery(f)}`),
  overview: (f: Filters) => request<Overview>(`/api/overview${filterQuery(f)}`),
  accounts: (f: Filters) => request<{ window: Window; rows: AccountRow[] }>(`/api/accounts${filterQuery(f)}`),
  account: (id: string, f: Filters) =>
    request<AccountDetail>(`/api/accounts/${encodeURIComponent(id)}${filterQuery({ from: f.from, to: f.to })}`),
  services: (f: Filters) => request<{ window: Window; stacked: Stacked; rows: ServiceRow[] }>(`/api/services${filterQuery(f)}`),
  regions: (f: Filters) =>
    request<{ window: Window; rows: Share[]; stacked: Stacked; note: string; slices_note: string }>(`/api/regions${filterQuery(f)}`),
  resources: (f: Filters) => request<Resources>(`/api/resources${filterQuery(f)}`),
  tags: (f: Filters) => request<GovTags>(`/api/governance/tags${filterQuery(f)}`),
  categories: (f: Filters) => request<GovCategories>(`/api/governance/categories${filterQuery(f)}`),
  budgets: (f: Filters) => request<GovBudgets>(`/api/governance/budgets${filterQuery(f)}`),
  alerts: (f: Filters) => request<Alerts>(`/api/alerts${filterQuery(f)}`),
  health: () => request<Health>(`/api/health`),
  settings: () => request<Settings>(`/api/settings`),
  fetchStatus: () => request<FetchStatus>(`/api/fetch/status`),
  startFetch: () =>
    request<{ started: boolean }>(`/api/fetch`, { method: "POST", headers: { "X-Costgov-Request": "1" } }),
  exportUrl: (f: Filters) => `/api/export.xlsx${filterQuery(f)}`,
}

type Loader<T> = (f: Filters) => Promise<T>

/** useQuery bound to the current filters; keeps the previous page while a new range loads. */
export function useApi<T>(name: string, loader: Loader<T>, filters: Filters, enabled = true) {
  return useQuery({
    queryKey: [name, filters],
    queryFn: () => loader(filters),
    placeholderData: keepPreviousData,
    enabled,
  })
}

export function useMeta() {
  return useQuery({ queryKey: ["meta"], queryFn: () => api.meta({}), staleTime: 30_000 })
}
