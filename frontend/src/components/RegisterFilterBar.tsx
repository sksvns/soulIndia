import { useEffect, useState } from 'react'
import { Button, Select, Space } from 'antd'
import { ClearOutlined } from '@ant-design/icons'
import type { RegisterFilterOptions, RegisterSectionFilters } from '../types'

// The SIS / non-SIS split (client, 9 Dec): TOI is treated as MBO.
const BUSINESS_TYPE_LABEL: Record<string, string> = {
  SIS: 'SIS',
  'NON-SIS': 'Non-SIS (MBO, TOI)',
  UNLISTED: 'Not in dealer list',
}

const EMPTY_OPTIONS: RegisterFilterOptions = {
  financial_years: [],
  seasons: [],
  categories: [],
  parties: [],
  business_types: [],
  date_min: null,
  date_max: null,
}

interface RegisterFilterBarProps {
  // From the universal filters; narrows the options to that brand.
  brand: string | undefined
  filters: RegisterSectionFilters
  onFilterChange: <K extends keyof RegisterSectionFilters>(
    key: K,
    value: RegisterSectionFilters[K],
  ) => void
  onClear: () => void
  fetchOptions: (brandCode: string | undefined) => Promise<RegisterFilterOptions>
  // Shown only when given: the Sales section filters by retailer, the
  // Purchase section has nothing to filter by (one supplier per brand).
  partyLabel?: string
}

// A register section's own filters, just above its data (client feedback,
// 5 Dec). Brand, year, month and dates are universal and live in
// UniversalFilterBar. Fully controlled, and populated only with values
// that have data behind them.
export function RegisterFilterBar({
  brand,
  filters,
  onFilterChange,
  onClear,
  fetchOptions,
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

  const activeCount = Object.keys(filters).length

  return (
    <Space wrap size="small" style={{ padding: '8px 0', width: '100%' }}>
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
      {options.business_types.length > 0 && (
        <Select
          style={{ width: 190 }}
          placeholder="Business type"
          allowClear
          loading={optionsLoading}
          value={filters.business_type}
          onChange={(v) => onFilterChange('business_type', v)}
          options={options.business_types.map((t) => ({
            label: BUSINESS_TYPE_LABEL[t] ?? t,
            value: t,
          }))}
        />
      )}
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
      {activeCount > 0 && (
        <Button icon={<ClearOutlined />} onClick={onClear}>
          Clear ({activeCount})
        </Button>
      )}
    </Space>
  )
}
