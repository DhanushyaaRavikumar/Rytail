import { CalendarDays, Check, ChevronsUpDown, Layers } from "lucide-react"
import * as React from "react"
import type { DateRange } from "react-day-picker"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Calendar } from "@/components/ui/calendar"
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { useFilters } from "@/hooks/use-filters"
import { useMeta } from "@/lib/api"
import { PRESETS, parseDay, toDay } from "@/lib/dates"
import { formatDay } from "@/lib/format"
import { envColor } from "@/lib/series"

export function DateRangeControl() {
  const { filters, preset, setPreset, setRange } = useFilters()
  const meta = useMeta()
  const [open, setOpen] = React.useState(false)
  const [draft, setDraft] = React.useState<DateRange | undefined>()
  const label = filters.from && filters.to ? `${formatDay(filters.from)} – ${formatDay(filters.to, true)}` : "Select dates"
  const max = meta.data?.today_utc ? parseDay(meta.data.today_utc) : undefined
  return (
    <div className="flex items-center gap-1">
      <Select value={preset === "custom" ? "" : preset} onValueChange={(v) => setPreset(v as (typeof PRESETS)[number]["id"])}>
        <SelectTrigger size="sm" className="w-[140px]" aria-label="Date range preset">
          <SelectValue placeholder="Custom range" />
        </SelectTrigger>
        <SelectContent>
          {PRESETS.map((p) => (
            <SelectItem key={p.id} value={p.id}>
              {p.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <Popover
        open={open}
        onOpenChange={(o) => {
          setOpen(o)
          if (o && filters.from && filters.to) setDraft({ from: parseDay(filters.from), to: parseDay(filters.to) })
        }}
      >
        <PopoverTrigger asChild>
          <Button variant="outline" size="sm" className="tabular hidden font-normal md:inline-flex" aria-label={`Custom date range: ${label}`}>
            <CalendarDays aria-hidden />
            {label}
          </Button>
        </PopoverTrigger>
        <PopoverContent className="w-auto p-0" align="end">
          <Calendar
            mode="range"
            numberOfMonths={2}
            selected={draft}
            onSelect={setDraft}
            defaultMonth={draft?.from}
            disabled={max ? { after: max } : undefined}
            timeZone="UTC"
          />
          <div className="flex items-center justify-between gap-2 border-t p-3">
            <span className="text-muted-foreground text-xs">Dates are UTC days</span>
            <Button
              size="sm"
              disabled={!draft?.from || !draft?.to}
              onClick={() => {
                if (draft?.from && draft?.to) setRange(toDay(draft.from), toDay(draft.to))
                setOpen(false)
              }}
            >
              Apply
            </Button>
          </div>
        </PopoverContent>
      </Popover>
    </div>
  )
}

export function AccountFilter() {
  const { filters, setAccounts } = useFilters()
  const meta = useMeta()
  const [open, setOpen] = React.useState(false)
  const selected = new Set(filters.account ?? [])
  const accounts = meta.data?.accounts ?? []
  const toggle = (id: string) => {
    const next = new Set(selected)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    setAccounts([...next])
  }
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm" aria-haspopup="dialog" aria-expanded={open} aria-label="Filter accounts" className="font-normal">
          <Layers aria-hidden />
          {selected.size ? `${selected.size} account${selected.size > 1 ? "s" : ""}` : "All accounts"}
          <ChevronsUpDown aria-hidden className="opacity-50" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-72 p-0" align="end">
        <Command>
          <CommandInput placeholder="Search accounts…" />
          <CommandList>
            <CommandEmpty>No account found.</CommandEmpty>
            <CommandGroup>
              {accounts.map((a) => (
                <CommandItem key={a.account_id} value={`${a.name} ${a.account_id}`} onSelect={() => toggle(a.account_id)}>
                  <Check aria-hidden className={selected.has(a.account_id) ? "opacity-100" : "opacity-0"} />
                  <span aria-hidden className="size-2 rounded-full" style={{ background: envColor(a.environment) }} />
                  <span className="truncate">{a.name}</span>
                  <span className="text-muted-foreground tabular ml-auto text-xs">{a.account_id}</span>
                </CommandItem>
              ))}
            </CommandGroup>
          </CommandList>
          {selected.size > 0 && (
            <div className="border-t p-2">
              <Button variant="ghost" size="sm" className="w-full" onClick={() => setAccounts([])}>
                Clear selection
              </Button>
            </div>
          )}
        </Command>
      </PopoverContent>
    </Popover>
  )
}

export function EnvironmentFilter() {
  const { filters, setEnvironment } = useFilters()
  return (
    <Select
      value={filters.environment ?? "all"}
      onValueChange={(v) => setEnvironment(v === "all" ? undefined : (v as "Production" | "Non-Production"))}
    >
      <SelectTrigger size="sm" className="w-[160px]" aria-label="Filter environment">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="all">All environments</SelectItem>
        <SelectItem value="Production">Production</SelectItem>
        <SelectItem value="Non-Production">Non-Production</SelectItem>
      </SelectContent>
    </Select>
  )
}

export function ActiveFilterBadges() {
  const { filters } = useFilters()
  if (!filters.environment && !filters.account?.length) return null
  return (
    <div className="flex flex-wrap gap-1">
      {filters.environment && <Badge variant="secondary">{filters.environment}</Badge>}
      {filters.account?.length ? <Badge variant="secondary">{filters.account.length} account(s)</Badge> : null}
    </div>
  )
}
