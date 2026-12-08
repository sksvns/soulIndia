import { useEffect, useState } from 'react'
import { Button, Empty, Select, Space, Typography } from 'antd'
import { ClearOutlined } from '@ant-design/icons'
import { fetchDashboardFilterOptions } from '../api/analytics'
import type { DashboardFilterOptions, Filters } from '../types'

const EMPTY_OPTIONS: DashboardFilterOptions = {
  financial_years: [],
  categories: [],
  sub_categories: [],
  stores: [],
  sale_seasons: [],
  sale_periods: [],
  fits: [],
}

interface DashboardFilterBarProps {
  // From the universal filters; narrows the options to that brand.
  brand: string | undefined
  filters: Filters
  onFilterChange: <K extends keyof Filters>(key: K, value: Filters[K]) => void
  onClear: () => void
}

// The sell-through section's own filters, just above its data (client
// feedback, 5 Dec): category, sub-category, store and the Season > Sale
// Period cascade. Brand, year, month and dates are universal and live in
// UniversalFilterBar. All real dropdowns populated from what actually has
// data, and fully controlled: opening one never changes anything, only
// picking a new value does.
export function DashboardFilterBar({
  brand,
  filters,
  onFilterChange,
  onClear,
}: DashboardFilterBarProps) {
  const [options, setOptions] = useState<DashboardFilterOptions>(EMPTY_OPTIONS)
  const [optionsLoading, setOptionsLoading] = useState(false)

  // Also keyed on the selected season, because Sale Period cascades from
  // it: the options call narrows sale_periods to the periods actually
  // configured for that season.
  useEffect(() => {
    let cancelled = false
    setOptionsLoading(true)
    fetchDashboardFilterOptions(brand, filters.sale_season)
      .then((data) => {
        if (!cancelled) setOptions(data)
      })
      .finally(() => {
        if (!cancelled) setOptionsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [brand, filters.sale_season])

  const activeCount = Object.keys(filters).length

  return (
    <Space wrap size="small" style={{ padding: '8px 0', width: '100%' }}>
      <Select
        style={{ width: 160 }}
        placeholder="Category"
        allowClear
        loading={optionsLoading}
        value={filters.category}
        onChange={(v) => onFilterChange('category', v)}
        options={options.categories.map((c) => ({ label: c, value: c }))}
      />
      <Select
        style={{ width: 160 }}
        placeholder="Sub-category"
        allowClear
        loading={optionsLoading}
        value={filters.sub_category}
        onChange={(v) => onFilterChange('sub_category', v)}
        options={options.sub_categories.map((c) => ({ label: c, value: c }))}
      />
      <Select
        style={{ width: 220 }}
        placeholder="Store"
        allowClear
        showSearch
        optionFilterProp="label"
        loading={optionsLoading}
        value={filters.store}
        onChange={(v) => onFilterChange('store', v)}
        options={options.stores.map((name) => ({ label: name, value: name }))}
      />
      <Select
        style={{ width: 130 }}
        placeholder="Season"
        allowClear
        loading={optionsLoading}
        value={filters.sale_season}
        onChange={(v) => {
          onFilterChange('sale_season', v)
          // Sale Period means nothing without its season, and the backend
          // rejects that combination outright -- so clearing the season
          // clears the period with it rather than leaving a selection the
          // next request would 400 on.
          if (!v) onFilterChange('sale_period', undefined)
        }}
        // These two dropdowns are fed by the Setup screen, not by sales
        // data, so an empty one means "nothing configured yet" rather
        // than "this brand has no sales". antd's default "No data" says
        // the opposite of what's true and sends people looking for a
        // problem in their data.
        notFoundContent={
          <Empty
            image={null}
            description={
              <Typography.Text type="secondary">
                No sale periods set up for this brand yet. Add them under Setup.
              </Typography.Text>
            }
          />
        }
        options={options.sale_seasons.map((s) => ({ label: s, value: s }))}
      />
      <Select
        style={{ width: 140 }}
        placeholder="Sale period"
        allowClear
        loading={optionsLoading}
        // Disabled rather than hidden, so it's visible that picking a
        // season is what unlocks it.
        disabled={!filters.sale_season}
        value={filters.sale_period}
        onChange={(v) => onFilterChange('sale_period', v)}
        options={options.sale_periods.map((p) => ({ label: p, value: p }))}
      />
      {activeCount > 0 && (
        <Button icon={<ClearOutlined />} onClick={onClear}>
          Clear ({activeCount})
        </Button>
      )}
    </Space>
  )
}
