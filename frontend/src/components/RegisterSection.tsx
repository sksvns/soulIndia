import { useCallback, useMemo, useState } from 'react'
import { Alert, Card, Spin, Statistic, Typography } from 'antd'
import {
  fetchPurchaseDetail,
  fetchPurchaseFilterOptions,
  fetchPurchaseSummary,
  fetchSalesDetail,
  fetchSalesFilterOptions,
  fetchSalesSummary,
} from '../api/analytics'
import { useDashboardSection } from '../hooks/useDashboardSection'
import { useDashboardScope } from '../filters/DashboardScopeContext'
import { CacheStatus } from './CacheStatus'
import { RegisterFilterBar } from './RegisterFilterBar'
import { RegisterCharts, type ChartLabels } from './RegisterCharts'
import { formatINR, formatNumber } from '../utils/format'
import type {
  RegisterDetail,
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
  // Dashboard > Purchase / Sales: charts and a ranking below the cards.
  // Omitted on the Overview, which shows cards only (client feedback,
  // 5 Dec).
  charts?: {
    fetchDetail: (
      brandCode: string | undefined,
      filters: RegisterFilters,
      refresh: boolean,
    ) => Promise<RegisterDetail>
    labels: ChartLabels
  }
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
  charts,
}: RegisterSectionProps) {
  const { scope } = useDashboardScope()
  const { brand, financial_year, month, date_from, date_to } = scope
  const [filters, setFilters] = useState<RegisterSectionFilters>({})
  // Year and month ride along with the range they set: they change no
  // total, but they pick the charts' granularity, as on sell-through.
  const query = useMemo<RegisterFilters>(
    () => ({ ...filters, financial_year, month, date_from, date_to }),
    [filters, financial_year, month, date_from, date_to],
  )
  const fetcher = useCallback(
    (refresh: boolean) => fetchSummary(brand, query, refresh),
    [fetchSummary, brand, query],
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

      {charts && (
        <RegisterCharts
          brand={brand}
          filters={query}
          fetchDetail={charts.fetchDetail}
          labels={charts.labels}
        />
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

const moneyCards = (cards: CardSpec[]) =>
  cards.filter((c) => c.field !== 'quantity').map(({ title, field }) => ({ title, field }))

const PURCHASE_CHARTS = {
  fetchDetail: fetchPurchaseDetail,
  labels: {
    values: moneyCards(PURCHASE_CARDS),
    quantity: 'Quantity Purchased',
    returned: 'Returned to supplier',
    rankingTitle: 'By category',
    rankingColumn: 'Category',
  },
}

const SALES_CHARTS = {
  fetchDetail: fetchSalesDetail,
  labels: {
    values: moneyCards(SALES_CARDS),
    quantity: 'Quantity Sold',
    returned: 'Returned by retailers',
    rankingTitle: 'By retailer',
    rankingColumn: 'Retailer',
  },
}

interface SectionProps {
  withCharts?: boolean
}

export function PurchaseSection({ withCharts = false }: SectionProps) {
  return (
    <RegisterSection
      cards={PURCHASE_CARDS}
      fetchSummary={fetchPurchaseSummary}
      fetchOptions={fetchPurchaseFilterOptions}
      returnsLabel="Returned to supplier"
      errorMessage="Could not load purchases for this selection."
      charts={withCharts ? PURCHASE_CHARTS : undefined}
    />
  )
}

export function SalesSection({ withCharts = false }: SectionProps) {
  return (
    <RegisterSection
      cards={SALES_CARDS}
      fetchSummary={fetchSalesSummary}
      fetchOptions={fetchSalesFilterOptions}
      partyLabel="Retailer"
      returnsLabel="Returned by retailers"
      errorMessage="Could not load sales for this selection."
      charts={withCharts ? SALES_CHARTS : undefined}
    />
  )
}
