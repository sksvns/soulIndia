import { useCallback, useState } from 'react'
import { Alert, Card, Spin, Statistic, Typography } from 'antd'
import {
  fetchPurchaseFilterOptions,
  fetchPurchaseSummary,
  fetchSalesFilterOptions,
  fetchSalesSummary,
} from '../api/analytics'
import { useDashboardSection } from '../hooks/useDashboardSection'
import { useDashboardScope } from '../filters/DashboardScopeContext'
import { CacheStatus } from './CacheStatus'
import { RegisterFilterBar } from './RegisterFilterBar'
import { formatINR, formatNumber } from '../utils/format'
import type {
  RegisterFilterOptions,
  RegisterFilters,
  RegisterSectionFilters,
  RegisterSummary,
  RegisterTotals,
} from '../types'

interface CardSpec {
  title: string
  field: keyof RegisterTotals
  format: (v: number) => string
}

interface RegisterSectionProps {
  cards: CardSpec[]
  fetchSummary: (
    brandCode: string | undefined,
    filters: RegisterFilters,
    refresh: boolean,
  ) => Promise<RegisterSummary>
  fetchOptions: (brandCode: string | undefined) => Promise<RegisterFilterOptions>
  partyLabel?: string
  returnsLabel: string
  errorMessage: string
}

// One register section of the Dashboard: the universal brand and dates,
// its own filters just above its data, four cards,
// and the returns shown under each card rather than netted into it.
// Purchase returns arrive in a different file from the purchases, so a
// netted figure would never match the register it is checked against;
// Sales does the same so the two sections read alike.
function RegisterSection({
  cards,
  fetchSummary,
  fetchOptions,
  partyLabel,
  returnsLabel,
  errorMessage,
}: RegisterSectionProps) {
  const { scope } = useDashboardScope()
  const { brand, date_from, date_to } = scope
  const [filters, setFilters] = useState<RegisterSectionFilters>({})
  const fetcher = useCallback(
    (refresh: boolean) => fetchSummary(brand, { ...filters, date_from, date_to }, refresh),
    [fetchSummary, brand, date_from, date_to, filters],
  )
  const { data, loading, refreshing, error, reload } = useDashboardSection(fetcher, errorMessage)

  const setFilter = <K extends keyof RegisterSectionFilters>(
    key: K,
    value: RegisterSectionFilters[K],
  ) => {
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
        brand={brand}
        filters={filters}
        onFilterChange={setFilter}
        onClear={() => setFilters({})}
        fetchOptions={fetchOptions}
        partyLabel={partyLabel}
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
                {cards.map(({ title, field, format }) => (
                  <Card key={field}>
                    <Statistic
                      title={title}
                      value={data.total[field]}
                      formatter={(v) => format(Number(v))}
                    />
                    {Number(data.returns[field]) !== 0 && (
                      <Typography.Text type="secondary">
                        {returnsLabel}: {format(Math.abs(Number(data.returns[field])))}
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

// Client doc: QTY PURCHASED, BILLED AMOUNT, MRP AMOUNT, TAX AMOUNT.
const PURCHASE_CARDS: CardSpec[] = [
  { title: 'Quantity Purchased', field: 'quantity', format: formatNumber },
  { title: 'Billed Amount', field: 'net_value', format: formatINR },
  { title: 'MRP Amount', field: 'mrp_value', format: formatINR },
  { title: 'Tax Amount', field: 'tax_amount', format: formatINR },
]

// Client doc: QTY SOLD, NET VALUE, SALES VALUE, TAX AMOUNT. Confirmed with
// the client (6 Dec): Net Value is the register's own NET AMOUNT, tax
// included; Sales Value is at MRP, and is labelled "MRP Sales Value".
const SALES_CARDS: CardSpec[] = [
  { title: 'Quantity Sold', field: 'quantity', format: formatNumber },
  { title: 'Net Value', field: 'net_value', format: formatINR },
  { title: 'MRP Sales Value', field: 'mrp_value', format: formatINR },
  { title: 'Tax Amount', field: 'tax_amount', format: formatINR },
]

export function PurchaseSection() {
  return (
    <RegisterSection
      cards={PURCHASE_CARDS}
      fetchSummary={fetchPurchaseSummary}
      fetchOptions={fetchPurchaseFilterOptions}
      returnsLabel="Returned to supplier"
      errorMessage="Could not load purchases for this selection."
    />
  )
}

export function SalesSection() {
  return (
    <RegisterSection
      cards={SALES_CARDS}
      fetchSummary={fetchSalesSummary}
      fetchOptions={fetchSalesFilterOptions}
      partyLabel="Retailer"
      returnsLabel="Returned by retailers"
      errorMessage="Could not load sales for this selection."
    />
  )
}
