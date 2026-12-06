import { createContext, use, useCallback, useMemo, useState, type ReactNode } from 'react'
import {
  defaultDateRange,
  financialYearOf,
  financialYearRange,
  monthRange,
  type DateRange,
} from '../utils/financialYear'

// The Dashboard's universal filters (client feedback, 5 Dec): brand, year,
// month and a date range that apply to every section, as opposed to each
// section's own filters, which sit just above its data.
//
// The date range is the filter; Year and Month are shortcuts that set it
// (decided 6 Dec). So the range is never empty, and the three can never
// disagree -- picking a year rewrites the range, editing the range by hand
// clears the year and month it no longer matches.
//
// Held in context rather than page state so the selection carries between
// the Overview and the per-tier pages.
export interface DashboardScope extends DateRange {
  brand?: string
  financial_year?: string
  month?: number
}

interface DashboardScopeValue {
  scope: DashboardScope
  setBrand: (brand: string | undefined) => void
  setYear: (fy: string | undefined) => void
  setMonth: (month: number | undefined) => void
  setDateRange: (range: DateRange) => void
  reset: () => void
}

const DashboardScopeContext = createContext<DashboardScopeValue | null>(null)

const initialScope = (): DashboardScope => defaultDateRange()

export function DashboardScopeProvider({ children }: { children: ReactNode }) {
  const [scope, setScope] = useState<DashboardScope>(initialScope)

  const setBrand = useCallback(
    (brand: string | undefined) => setScope((prev) => ({ ...prev, brand })),
    [],
  )

  const setYear = useCallback((fy: string | undefined) => {
    setScope((prev) => ({
      brand: prev.brand,
      ...(fy ? { financial_year: fy, ...financialYearRange(fy) } : defaultDateRange()),
    }))
  }, [])

  const setMonth = useCallback((month: number | undefined) => {
    setScope((prev) => {
      if (!month) {
        return {
          brand: prev.brand,
          financial_year: prev.financial_year,
          ...(prev.financial_year ? financialYearRange(prev.financial_year) : defaultDateRange()),
        }
      }
      // A month with no year picked means that month of the year the
      // range is already in -- and the year is filled in, so the screen
      // says which one.
      const fy = prev.financial_year ?? financialYearOf(prev.date_from)
      return { brand: prev.brand, financial_year: fy, month, ...monthRange(fy, month) }
    })
  }, [])

  const setDateRange = useCallback(
    (range: DateRange) => setScope((prev) => ({ brand: prev.brand, ...range })),
    [],
  )

  const reset = useCallback(() => setScope(initialScope()), [])

  const value = useMemo(
    () => ({ scope, setBrand, setYear, setMonth, setDateRange, reset }),
    [scope, setBrand, setYear, setMonth, setDateRange, reset],
  )
  return <DashboardScopeContext value={value}>{children}</DashboardScopeContext>
}

export function useDashboardScope(): DashboardScopeValue {
  const ctx = use(DashboardScopeContext)
  if (!ctx) throw new Error('useDashboardScope must be used within DashboardScopeProvider')
  return ctx
}
