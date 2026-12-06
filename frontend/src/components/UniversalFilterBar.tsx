import { useEffect, useState } from 'react'
import { Button, DatePicker, Select, Space } from 'antd'
import { ClearOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  fetchDashboardFilterOptions,
  fetchPurchaseFilterOptions,
  fetchSalesFilterOptions,
} from '../api/analytics'
import { useFilters } from '../filters/FilterContext'
import { useDashboardScope } from '../filters/DashboardScopeContext'
import { defaultDateRange, financialYearOf } from '../utils/financialYear'

const MONTH_OPTIONS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
].map((name, i) => ({ label: name, value: i + 1 }))

// Years with data in any of the three tiers, plus the current one: the
// default range is the current year, so it must be in the list even
// before anything is uploaded for it.
function useYearOptions(brand: string | undefined) {
  const [years, setYears] = useState<string[]>([])
  useEffect(() => {
    let cancelled = false
    const settled = (p: Promise<{ financial_years: string[] }>) =>
      p.then((o) => o.financial_years).catch(() => [] as string[])
    Promise.all([
      settled(fetchDashboardFilterOptions(brand)),
      settled(fetchPurchaseFilterOptions(brand)),
      settled(fetchSalesFilterOptions(brand)),
    ]).then((lists) => {
      if (cancelled) return
      const current = financialYearOf(defaultDateRange().date_from)
      setYears([...new Set([...lists.flat(), current])].sort())
    })
    return () => {
      cancelled = true
    }
  }, [brand])
  return years
}

// The Dashboard's universal filters (client feedback, 5 Dec): brand,
// year, month and date range, applied to every section. Each section's
// own filters sit just above its data.
export function UniversalFilterBar() {
  const { brands, brandsLoading } = useFilters()
  const { scope, setBrand, setYear, setMonth, setDateRange, reset } = useDashboardScope()
  const years = useYearOptions(scope.brand)
  const defaults = defaultDateRange()
  const isDefault =
    !scope.brand &&
    !scope.financial_year &&
    scope.date_from === defaults.date_from &&
    scope.date_to === defaults.date_to

  return (
    <Space wrap size="small" style={{ padding: '12px 16px', width: '100%' }}>
      <Select
        style={{ width: 180 }}
        placeholder="Brand (all brands)"
        allowClear
        loading={brandsLoading}
        value={scope.brand}
        onChange={setBrand}
        options={brands.map((b) => ({ label: b.brand_name, value: b.brand_code }))}
      />
      <Select
        style={{ width: 120 }}
        placeholder="Year"
        allowClear
        value={scope.financial_year}
        onChange={setYear}
        options={years.map((y) => ({ label: y, value: y }))}
      />
      <Select
        style={{ width: 130 }}
        placeholder="Month"
        allowClear
        value={scope.month}
        onChange={setMonth}
        options={MONTH_OPTIONS}
      />
      <DatePicker.RangePicker
        format="DD/MM/YYYY"
        // Never empty: clearing would leave no range at all. Clear (below)
        // goes back to the default instead.
        allowClear={false}
        value={[dayjs(scope.date_from), dayjs(scope.date_to)]}
        onChange={(range) => {
          if (range?.[0] && range[1]) {
            setDateRange({
              date_from: range[0].format('YYYY-MM-DD'),
              date_to: range[1].format('YYYY-MM-DD'),
            })
          }
        }}
      />
      {!isDefault && (
        <Button icon={<ClearOutlined />} onClick={reset}>
          Reset
        </Button>
      )}
    </Space>
  )
}
