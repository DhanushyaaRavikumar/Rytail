import { useMeta } from "@/lib/api"
import { formatMoney, type MoneyOptions } from "@/lib/format"

/** Money formatter bound to the currency stored with the data (from /api/meta). */
export function useMoney() {
  const meta = useMeta()
  const currency = meta.data?.currency ?? "USD"
  return {
    currency,
    money: (v: number | null | undefined, opts?: MoneyOptions) => formatMoney(v, currency, opts),
  }
}
