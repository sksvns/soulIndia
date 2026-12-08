import { Checkbox, Select, Space, Typography } from 'antd'
import type { Brand } from '../types'

interface L2LFilterBarProps {
  brands: Brand[]
  brandsLoading: boolean
  brand: string | undefined
  onBrandChange: (brand: string | undefined) => void
  stores: string[]
  store: string | undefined
  onStoreChange: (store: string | undefined) => void
  categories: string[]
  category: string | undefined
  onCategoryChange: (category: string | undefined) => void
  // Already narrowed to the chosen category.
  fits: string[]
  fit: string | undefined
  onFitChange: (fit: string | undefined) => void
  financialYears: string[]
  selectedYears: string[]
  onSelectedYearsChange: (years: string[]) => void
  optionsLoading: boolean
}

// The L2L page's own controls (client spec): financial years as
// checkboxes rather than a multi-select dropdown -- they're the primary
// thing being compared here, so they stay visible rather than collapsed
// behind a dropdown. Brand and retailer are both optional; omitted means
// every brand / every retailer combined, same convention as the
// Dashboard's own filter bar. Category and Fit likewise (client feedback,
// 5 Dec); Fit lists only the chosen category's fits.
export function L2LFilterBar({
  brands,
  brandsLoading,
  brand,
  onBrandChange,
  stores,
  store,
  onStoreChange,
  categories,
  category,
  onCategoryChange,
  fits,
  fit,
  onFitChange,
  financialYears,
  selectedYears,
  onSelectedYearsChange,
  optionsLoading,
}: L2LFilterBarProps) {
  return (
    <Space orientation="vertical" size="small" style={{ padding: '12px 16px', width: '100%' }}>
      <Space wrap size="small">
        <Select
          style={{ width: 200 }}
          placeholder="Brand (all brands)"
          allowClear
          loading={brandsLoading}
          value={brand}
          onChange={onBrandChange}
          options={brands.map((b) => ({ label: b.brand_name, value: b.brand_code }))}
        />
        <Select
          style={{ width: 280 }}
          placeholder="Retailer (all retailers)"
          allowClear
          showSearch
          optionFilterProp="label"
          loading={optionsLoading}
          value={store}
          onChange={onStoreChange}
          options={stores.map((s) => ({ label: s, value: s }))}
        />
        <Select
          style={{ width: 180 }}
          placeholder="Category (all)"
          allowClear
          showSearch
          optionFilterProp="label"
          loading={optionsLoading}
          value={category}
          onChange={onCategoryChange}
          options={categories.map((c) => ({ label: c, value: c }))}
        />
        <Select
          style={{ width: 220 }}
          placeholder="Fit (all)"
          allowClear
          showSearch
          optionFilterProp="label"
          loading={optionsLoading}
          value={fit}
          onChange={onFitChange}
          options={fits.map((f) => ({ label: f, value: f }))}
        />
      </Space>
      <Space wrap size="small">
        <Typography.Text type="secondary">Financial years</Typography.Text>
        <Checkbox.Group
          value={selectedYears}
          onChange={(values) => onSelectedYearsChange(values as string[])}
          options={financialYears.map((y) => ({ label: y, value: y }))}
        />
      </Space>
    </Space>
  )
}
