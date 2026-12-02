import { useEffect, useState } from 'react'
import { Button, DatePicker, Select, Space } from 'antd'
import { ClearOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import type { Brand, RegisterFilterOptions, RegisterFilters } from '../types'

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

const EMPTY_OPTIONS: RegisterFilterOptions = {
  financial_years: [],
  seasons: [],
  categories: [],
  parties: [],
  date_min: null,
  date_max: null,
}

interface RegisterFilterBarProps {
  brands: Brand[]
  brandsLoading: boolean
  brand: string | undefined
  onBrandChange: (brand: string | undefined) => void
  filters: RegisterFilters
  onFilterChange: <K extends keyof RegisterFilters>(key: K, value: RegisterFilters[K]) => void
  onClear: () => void
  fetchOptions: (brandCode: string | undefined) => Promise<RegisterFilterOptions>
  // "Bill date" on Purchase, "Sale date" on Sales -- the client's own
  // names for the same column.
  dateLabel: string
  // Shown only when given: the Sales section filters by retailer, the
  // Purchase section has nothing to filter by (one supplier per brand).
  partyLabel?: string
}

// Filter bar for a register section of the Dashboard. Fully controlled,
// like DashboardFilterBar, and populated only with values that have data
// behind them.
export function RegisterFilterBar({
  brands,
  brandsLoading,
  brand,
  onBrandChange,
  filters,
  onFilterChange,
  onClear,
  fetchOptions,
  dateLabel,
  partyLabel,
}: RegisterFilterBarProps) {
  const [options, setOptions] = useState<RegisterFilterOptions>(EMPTY_OPTIONS)
  const [optionsLoading, setOptionsLoading] = useState(false)

  useEffect(() => {
    let cancelled = false
    setOptionsLoading(true)
    fetchOptions(brand)
      .then((data) => {
        if (!cancelled) setOptions(data)
      })
      .finally(() => {
        if (!cancelled) setOptionsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [brand, fetchOptions])

  const activeCount = (brand ? 1 : 0) + Object.keys(filters).length
  const dateRange: [dayjs.Dayjs, dayjs.Dayjs] | null =
    filters.date_from && filters.date_to
      ? [dayjs(filters.date_from), dayjs(filters.date_to)]
      : null

  return (
    <Space wrap size="small" style={{ padding: '12px 16px', width: '100%' }}>
      <Select
        style={{ width: 180 }}
        placeholder="Brand (all brands)"
        allowClear
        loading={brandsLoading}
        value={brand}
        onChange={onBrandChange}
        options={brands.map((b) => ({ label: b.brand_name, value: b.brand_code }))}
      />
      {partyLabel && (
        <Select
          style={{ width: 260 }}
          placeholder={partyLabel}
          allowClear
          showSearch
          optionFilterProp="label"
          loading={optionsLoading}
          value={filters.party}
          onChange={(v) => onFilterChange('party', v)}
          options={options.parties.map((name) => ({ label: name, value: name }))}
        />
      )}
      <Select
        style={{ width: 120 }}
        placeholder="Year"
        allowClear
        loading={optionsLoading}
        value={filters.financial_year}
        onChange={(v) => onFilterChange('financial_year', v)}
        options={options.financial_years.map((y) => ({ label: y, value: y }))}
      />
      <Select
        style={{ width: 130 }}
        placeholder="Month"
        allowClear
        value={filters.month}
        onChange={(v) => onFilterChange('month', v)}
        options={MONTH_OPTIONS}
      />
      <Select
        style={{ width: 130 }}
        placeholder="Season"
        allowClear
        loading={optionsLoading}
        value={filters.season}
        onChange={(v) => onFilterChange('season', v)}
        options={options.seasons.map((s) => ({ label: s, value: s }))}
      />
      <Select
        style={{ width: 160 }}
        placeholder="Category"
        allowClear
        loading={optionsLoading}
        value={filters.category}
        onChange={(v) => onFilterChange('category', v)}
        options={options.categories.map((c) => ({ label: c, value: c }))}
      />
      <DatePicker.RangePicker
        placeholder={[`${dateLabel} from`, 'to']}
        format="DD/MM/YYYY"
        value={dateRange}
        // Opens on the period that has data, not on today -- registers
        // arrive weeks after the bills they list.
        defaultPickerValue={
          options.date_max ? [dayjs(options.date_max), dayjs(options.date_max)] : undefined
        }
        onChange={(range) => {
          onFilterChange('date_from', range?.[0]?.format('YYYY-MM-DD'))
          onFilterChange('date_to', range?.[1]?.format('YYYY-MM-DD'))
        }}
      />
      {activeCount > 0 && (
        <Button icon={<ClearOutlined />} onClick={onClear}>
          Clear ({activeCount})
        </Button>
      )}
    </Space>
  )
}
