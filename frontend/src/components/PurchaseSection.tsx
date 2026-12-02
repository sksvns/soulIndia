import { useCallback, useState } from 'react'
import { Alert, Card, Spin, Statistic, Typography } from 'antd'
import { fetchPurchaseFilterOptions, fetchPurchaseSummary } from '../api/analytics'
import { useDashboardSection } from '../hooks/useDashboardSection'
import { CacheStatus } from './CacheStatus'
import { RegisterFilterBar } from './RegisterFilterBar'
import { formatINR, formatNumber } from '../utils/format'
import type { Brand, RegisterFilters, RegisterTotals } from '../types'

const CARDS: { title: string; field: keyof RegisterTotals; format: (v: number) => string }[] = [
  { title: 'Quantity Purchased', field: 'quantity', format: formatNumber },
  { title: 'Billed Amount', field: 'net_value', format: formatINR },
  { title: 'MRP Amount', field: 'mrp_value', format: formatINR },
  { title: 'Tax Amount', field: 'tax_amount', format: formatINR },
]

interface PurchaseSectionProps {
  brands: Brand[]
  brandsLoading: boolean
}

// The Dashboard's Purchase section (client doc: QTY PURCHASED, BILLED
// AMOUNT, MRP AMOUNT, TAX AMOUNT). Returns to the supplier are shown
// under each card rather than netted into it: they arrive in a different
// file from the purchases, so a netted figure would never match the
// purchase register it is checked against.
export function PurchaseSection({ brands, brandsLoading }: PurchaseSectionProps) {
  const [brand, setBrand] = useState<string | undefined>(undefined)
  const [filters, setFilters] = useState<RegisterFilters>({})
  const fetcher = useCallback(
    (refresh: boolean) => fetchPurchaseSummary(brand, filters, refresh),
    [brand, filters],
  )
  const { data, loading, refreshing, error, reload } = useDashboardSection(
    fetcher,
    'Could not load purchases for this selection.',
  )

  const setFilter = <K extends keyof RegisterFilters>(key: K, value: RegisterFilters[K]) => {
    setFilters((prev) => {
      const next = { ...prev }
      if (value === undefined || value === '') {
        delete next[key]
      } else {
        next[key] = value
      }
      return next
    })
  }

  return (
    <>
      <RegisterFilterBar
        brands={brands}
        brandsLoading={brandsLoading}
        brand={brand}
        onBrandChange={setBrand}
        filters={filters}
        onFilterChange={setFilter}
        onClear={() => {
          setBrand(undefined)
          setFilters({})
        }}
        fetchOptions={fetchPurchaseFilterOptions}
        dateLabel="Bill date"
      />

      {error ? (
        <Alert type="error" title={error} showIcon />
      ) : (
        <Spin spinning={loading}>
          {data && (
            <>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
                  gap: 16,
                }}
              >
                {CARDS.map(({ title, field, format }) => (
                  <Card key={field}>
                    <Statistic
                      title={title}
                      value={data.total[field]}
                      formatter={(v) => format(Number(v))}
                    />
                    {Number(data.returns[field]) !== 0 && (
                      <Typography.Text type="secondary">
                        Returned to supplier: {format(Math.abs(Number(data.returns[field])))}
                      </Typography.Text>
                    )}
                  </Card>
                ))}
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 8 }}>
                <CacheStatus
                  cacheHit={data.cache_hit}
                  cachedAt={data.cached_at}
                  refreshing={refreshing}
                  onRefresh={() => reload(true)}
                />
              </div>
            </>
          )}
        </Spin>
      )}
    </>
  )
}
