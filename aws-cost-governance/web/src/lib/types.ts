// Shapes returned by the read-only FastAPI server (costgov/api.py).

export type Environment = "Production" | "Non-Production"
export type Level = "ok" | "warning" | "critical"

export interface Window {
  from: string
  to: string
  days: number
  account: string[]
  environment: Environment | null
  today_utc: string
  includes_partial_today: boolean
}

export interface AccountRef {
  account_id: string
  name: string
  environment: Environment
  rule: string
  env_tag_value: string
}

export interface Meta {
  mode: "demo" | "live"
  is_demo: boolean
  has_data: boolean
  metric: string
  configured_metric: string
  currency: string
  currencies: string[]
  metric_mismatch: boolean
  today_utc: string
  latest_usage_date: string | null
  latest_is_partial: boolean
  last_fetch: string | null
  last_collect_ok: string | null
  last_data_change: string | null
  min_date: string | null
  max_date: string | null
  accounts: AccountRef[]
  environments: Environment[]
  refresh_note: string
  include_credits_refunds: boolean
  fetch_running: boolean
  window: Window
}

export interface DailyPoint {
  date: string
  cost: number
  partial: boolean
  anomaly?: Level | null
}

export interface Share {
  cost: number
  share_pct: number
  [key: string]: string | number | null
}

export interface AlertRow {
  id: number
  created_at: string
  severity: Level
  kind: string
  scope: string
  message: string
  emailed: number
}

export interface Overview {
  window: Window
  has_data: boolean
  kpis: {
    mtd: number | null
    forecast: number | null
    mom_pct: number | null
    last_day: string | null
    last_day_cost: number | null
    day_change_pct: number | null
    budget_used_pct: number | null
    budget_source: string | null
    budget_status: Level | null
    open_alerts: number
    range_total: number
    range_change_pct: number | null
  }
  trend: DailyPoint[]
  top_services: Share[]
  by_account: Share[]
  by_environment: Share[]
  recent_alerts: AlertRow[]
}

export interface BudgetBrief {
  used_pct: number
  status: string
  level: Level
  source: string
  limit: number
}

export interface AccountRow {
  account_id: string
  name: string
  environment: Environment
  rule: string
  cost: number
  mtd: number
  change_pct: number | null
  sparkline: number[]
  budget: BudgetBrief | null
}

export interface Stacked {
  keys: string[]
  rows: Array<{ date: string; partial: boolean; [series: string]: number | string | boolean }>
}

export interface AccountDetail {
  window: Window
  account_id: string
  name: string
  environment: Environment
  rule: string
  cost: number
  change_pct: number | null
  trend: DailyPoint[]
  services: Share[]
  stacked: Stacked
  top_resources: Array<{ service: string; resource_id: string; cost: number }>
  budgets: BudgetRow[]
}

export interface ServiceRow {
  service: string
  cost: number
  share_pct: number
  previous: number
  change_pct: number | null
  sparkline: number[]
}

export interface ResourceRow {
  account_id: string
  account: string
  environment: Environment
  service: string
  resource_id: string
  cost: number
  no_resource_id: boolean
}

export interface ServiceRecon {
  service: string
  service_total: number
  resource_total: number
  no_resource_id: number
  difference: number
}

export interface Resources {
  window: Window
  limit_note: string
  clamped: boolean
  rows: ResourceRow[]
  service_reconciliation: ServiceRecon[]
  no_resource_data: string[]
  empty_hint: string
  slices_note: string
}

export interface CoverageRow {
  tag_key: string
  account_id?: string
  account?: string
  total: number
  tagged: number
  untagged: number
  coverage_pct: number | null
}

export interface GovTags {
  coverage: CoverageRow[]
  coverage_by_account: CoverageRow[]
  untagged: Array<{ tag_key: string; account_id: string; account: string; environment: Environment; untagged_cost: number }>
  tag_keys: Array<{ tag_key: string; seen_in_cost_explorer: number; status: string; type: string; last_used: string }>
  tracked_keys: string[]
  min_coverage_pct: number
  untagged_label: string
  empty_hint: string
  slices_note: string
}

export interface GovCategories {
  categories: string[]
  split: Array<{ category: string; value: string; cost: number; share_pct: number | null }>
  uncategorized_label: string
  empty_hint: string
  slices_note: string
}

export interface BudgetRow {
  scope: string
  name: string
  budget: number
  mtd: number
  utilization_pct: number
  forecast: number | null
  forecast_pct: number | null
  status: string
  source: string
  time_unit: string
  account_id: string
  level?: Level
}

export interface GovBudgets {
  rows: BudgetRow[]
  warnings: string[]
  warn_pct: number
  critical_pct: number
  snapshot_date: string | null
  empty_hint: string
  note: string
}

export interface CurrentAnomaly {
  level: string
  date: string
  account: string
  environment: string
  service: string
  resource: string
  current: number
  baseline: number
  change: number
  change_pct: number | null
  severity: Level
  message: string
}

export interface Alerts {
  history: AlertRow[]
  current: CurrentAnomaly[]
}

export interface ReconDay {
  usage_date: string
  metric: string
  currency: string
  aws_total: number
  app_total: number
  diff: number
  diff_pct: number | null
  status: "match" | "mismatch"
  partial: number
  record_type_filter: string
  checked_at: string
}

export interface RunRow {
  id: number
  started_at: string
  finished_at: string | null
  kind: string
  status: string
  message: string
  api_calls: number
  rows_service: number
  rows_resource: number
  data_changed: number | null
}

export interface Health {
  mode: "demo" | "live"
  metric: string
  currency: string
  currencies: string[]
  last_fetch: string | null
  last_collect_ok: string | null
  last_data_change: string | null
  latest_usage_date: string | null
  today_utc: string
  refresh_note: string
  reconciliation: {
    summary: {
      checked_at: string
      window: [string, string]
      metric: string
      record_type_filter: string
      days: number
      mismatched_days: string[]
      aws_total: number
      app_total: number
      diff: number
      max_abs_diff: number
      status: "match" | "mismatch"
      currency: string | null
    } | null
    days: ReconDay[]
    filters: { metric: string; granularity: string; group_by: string; record_type: string }
    tolerance: { abs: number; pct: number }
    console_steps: string[]
    available: boolean
    note: string | null
  }
  no_resource_data: string[]
  no_resource_data_at: string | null
  resource_history: { oldest: string | null; newest: string | null; days_stored: number; gaps: string[] }
  runs: RunRow[]
}

export interface Settings {
  config: Record<string, unknown>
  config_path: string
  note: string
}

export interface FetchStatus {
  running: boolean
  progress: string[]
  steps_done: number
  result: null | {
    ok: boolean
    api_calls: number
    service_rows: number
    resource_rows: number
    data_changed: boolean
    warnings: string[]
  }
  error: string | null
  started_at: string | null
  finished_at: string | null
}

export interface Filters {
  from?: string
  to?: string
  account?: string[]
  environment?: Environment
}
