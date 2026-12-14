// Generic table on TanStack Table: sortable headers (keyboard accessible, aria-sort), global search,
// pagination when there are more than 100 rows, right-aligned numeric columns, optional CSV export.
import {
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type RowData,
  type SortingState,
} from "@tanstack/react-table"
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, Download, Search } from "lucide-react"
import * as React from "react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { downloadText, toCsv } from "@/lib/series"
import { cn } from "@/lib/utils"

declare module "@tanstack/react-table" {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  interface ColumnMeta<TData extends RowData, TValue> {
    align?: "right"
    /** value used for CSV export (defaults to the raw accessor value) */
    csv?: (row: TData) => unknown
  }
}

export const PAGINATE_ABOVE = 100

export function DataTable<T>({
  columns,
  data,
  label,
  searchPlaceholder = "Search…",
  initialSort,
  csvName,
  pageSize = 50,
  dense = false,
  emptyText = "No rows.",
  toolbar,
}: {
  columns: Array<ColumnDef<T, any>> // eslint-disable-line @typescript-eslint/no-explicit-any
  data: T[]
  label: string
  searchPlaceholder?: string | false
  initialSort?: SortingState
  csvName?: string
  pageSize?: number
  dense?: boolean
  emptyText?: string
  toolbar?: React.ReactNode
}) {
  const [sorting, setSorting] = React.useState<SortingState>(initialSort ?? [])
  const [globalFilter, setGlobalFilter] = React.useState("")
  const paginate = data.length > PAGINATE_ABOVE
  const table = useReactTable({
    data,
    columns,
    state: { sorting, globalFilter },
    onSortingChange: setSorting,
    onGlobalFilterChange: setGlobalFilter,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    ...(paginate ? { getPaginationRowModel: getPaginationRowModel() } : {}),
    initialState: { pagination: { pageSize, pageIndex: 0 } },
    globalFilterFn: "includesString",
  })

  const exportCsv = () => {
    const cols = table
      .getAllLeafColumns()
      .filter((c) => c.id !== "_spark" && c.columnDef.header)
      .map((c) => ({ key: c.id, label: typeof c.columnDef.header === "string" ? c.columnDef.header : c.id, col: c }))
    const rows = table.getFilteredRowModel().rows.map((r) =>
      Object.fromEntries(cols.map(({ key, col }) => [key, col.columnDef.meta?.csv ? col.columnDef.meta.csv(r.original) : r.getValue(key)])),
    )
    downloadText(`${csvName}.csv`, toCsv(rows, cols))
  }

  const rows = table.getRowModel().rows
  const filtered = table.getFilteredRowModel().rows.length
  return (
    <div className="space-y-3">
      {(searchPlaceholder !== false || csvName || toolbar) && (
        <div className="flex flex-wrap items-center gap-2">
          {searchPlaceholder !== false && (
            <div className="relative w-full max-w-xs">
              <Search aria-hidden className="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
              <Input
                value={globalFilter}
                onChange={(e) => {
                  setGlobalFilter(e.target.value)
                  table.setPageIndex(0)
                }}
                placeholder={searchPlaceholder}
                aria-label={`Search ${label}`}
                className="h-8 pl-8"
              />
            </div>
          )}
          {toolbar}
          <div className="text-muted-foreground ml-auto flex items-center gap-2 text-xs">
            <span aria-live="polite">
              {filtered.toLocaleString()} {filtered === 1 ? "row" : "rows"}
            </span>
            {csvName && (
              <Button variant="outline" size="sm" onClick={exportCsv} disabled={!filtered}>
                <Download aria-hidden /> CSV
              </Button>
            )}
          </div>
        </div>
      )}
      <div className="overflow-x-auto rounded-lg border">
        <Table aria-label={label}>
          <TableHeader className="bg-muted/50">
            {table.getHeaderGroups().map((hg) => (
              <TableRow key={hg.id}>
                {hg.headers.map((h) => {
                  const sort = h.column.getIsSorted()
                  const right = h.column.columnDef.meta?.align === "right"
                  return (
                    <TableHead
                      key={h.id}
                      aria-sort={sort === "asc" ? "ascending" : sort === "desc" ? "descending" : undefined}
                      className={cn("text-muted-foreground h-9 text-xs font-medium", right && "text-right")}
                    >
                      {h.isPlaceholder ? null : h.column.getCanSort() ? (
                        <button
                          type="button"
                          onClick={h.column.getToggleSortingHandler()}
                          className={cn(
                            "hover:text-foreground inline-flex items-center gap-1 rounded-sm",
                            right && "flex-row-reverse",
                          )}
                        >
                          {flexRender(h.column.columnDef.header, h.getContext())}
                          {sort === "asc" ? (
                            <ArrowUp aria-hidden className="size-3" />
                          ) : sort === "desc" ? (
                            <ArrowDown aria-hidden className="size-3" />
                          ) : (
                            <ArrowUpDown aria-hidden className="size-3 opacity-40" />
                          )}
                        </button>
                      ) : (
                        flexRender(h.column.columnDef.header, h.getContext())
                      )}
                    </TableHead>
                  )
                })}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {rows.length ? (
              rows.map((r) => (
                <TableRow key={r.id}>
                  {r.getVisibleCells().map((c) => (
                    <TableCell
                      key={c.id}
                      className={cn(dense ? "py-1.5" : "py-2", c.column.columnDef.meta?.align === "right" && "tabular text-right")}
                    >
                      {flexRender(c.column.columnDef.cell, c.getContext())}
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell colSpan={columns.length} className="text-muted-foreground h-20 text-center">
                  {emptyText}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>
      {paginate && (
        <nav className="flex items-center justify-end gap-2 text-sm" aria-label={`${label} pages`}>
          <span className="text-muted-foreground">
            Page {table.getState().pagination.pageIndex + 1} of {Math.max(1, table.getPageCount())}
          </span>
          <Button variant="outline" size="sm" onClick={() => table.previousPage()} disabled={!table.getCanPreviousPage()} aria-label="Previous page">
            <ChevronLeft aria-hidden />
          </Button>
          <Button variant="outline" size="sm" onClick={() => table.nextPage()} disabled={!table.getCanNextPage()} aria-label="Next page">
            <ChevronRight aria-hidden />
          </Button>
        </nav>
      )}
    </div>
  )
}
