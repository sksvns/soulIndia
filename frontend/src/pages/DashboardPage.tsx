import { useCallback, useState } from 'react'
import { Card, Statistic, Spin, Empty, Alert, theme } from 'antd'
import ReactECharts from 'echarts-for-react'
import { fetchDashboardSummary } from '../api/analytics'
import { useFilters } from '../filters/FilterContext'
import { CacheStatus } from '../components/CacheStatus'
import { PurchaseSection, SalesSection } from '../components/RegisterSection'
import { SectionTitle } from '../components/SectionTitle'
import { useDashboardSection } from '../hooks/useDashboardSection'
import { DashboardFilterBar } from '../components/DashboardFilterBar'
import { formatINR, formatNumber } from '../utils/format'
import type { DashboardBreakdownRow, DashboardSummary, Filters } from '../types'

const GRANULARITY_TITLE = { year: 'year', month: 'month', week: 'week' } as const

// Discount % isn't part of a dashboard breakdown row (unlike the
// per-dimension ranking rows, which already carry it) -- same formula
// those rows are computed with server-side, just derived client-side
// here since mrp_value/net_value are already on hand per bar.
function discountPct(row: DashboardBreakdownRow): number | null {
  if (row.mrp_value === 0) return null
  return Math.round((1 - row.net_value / row.mrp_value) * 10000) / 100
}

// Per-bar tooltip content (client feedback: hovering one bar should show
// that bar's own pairing -- Units Sold with MRP, Units Sold with Net
// Sales, or Discount Amount with Discount % -- not all three bars'
// values at once). Requires trigger: 'item' (one bar at a time) rather
// than the default 'axis' (every bar at that x-position together) --
// the trade-off is it now takes three hovers to see all three bars,
// where axis trigger showed them together in one box.
function tooltipFormatter(summary: DashboardSummary) {
  return (params: { seriesName: string; dataIndex: number; marker: string }) => {
    const row = summary.breakdown[params.dataIndex]
    const header = `${row.label}<br/>`
    if (params.seriesName === 'MRP Sales') {
      return (
        header +
        `${params.marker}Units Sold: ${formatNumber(row.quantity)}<br/>` +
        `MRP Sales: ${formatINR(row.mrp_value)}`
      )
    }
    if (params.seriesName === 'Net Sales') {
      return (
        header +
        `${params.marker}Units Sold: ${formatNumber(row.quantity)}<br/>` +
        `Net Sales: ${formatINR(row.net_value)}`
      )
    }
    const pct = discountPct(row)
    return (
      header +
      `${params.marker}Discount Amount: ${formatINR(row.discount_value)}<br/>` +
      `Discount %: ${pct === null ? '—' : `${pct}%`}`
    )
  }
}

function breakdownChartOption(summary: DashboardSummary) {
  const labels = summary.breakdown.map((row) => row.label)
  return {
    tooltip: { trigger: 'item', formatter: tooltipFormatter(summary) },
    legend: { data: ['MRP Sales', 'Net Sales', 'Discount'], top: 0 },
    grid: { left: 90, right: 24, bottom: 32, top: 48 },
    xAxis: { type: 'category', data: labels },
    yAxis: { type: 'value', axisLabel: { formatter: (v: number) => formatINR(v) } },
    series: [
      {
        name: 'MRP Sales',
        type: 'bar',
        data: summary.breakdown.map((row) => row.mrp_value),
      },
      {
        name: 'Net Sales',
        type: 'bar',
        data: summary.breakdown.map((row) => row.net_value),
      },
      {
        name: 'Discount',
        type: 'bar',
        data: summary.breakdown.map((row) => row.discount_value),
      },
    ],
  }
}

// Active Doors is a store count, not a currency amount -- a separate
// line chart rather than folded into the MRP/Net/Discount bar chart
// above, which would either need a second Y-axis or get visually
// crushed next to numbers in the crores (client feedback: wants a
// trend, discussed and agreed as its own chart).
function activeDoorsChartOption(summary: DashboardSummary) {
  return {
    tooltip: {
      trigger: 'axis',
      formatter: (params: { name: string; value: number }[]) =>
        `${params[0].name}<br/>Active Doors: ${formatNumber(params[0].value)}`,
    },
    grid: { left: 60, right: 24, bottom: 32, top: 24 },
    xAxis: { type: 'category', data: summary.breakdown.map((row) => row.label) },
    yAxis: { type: 'value', minInterval: 1 },
    series: [
      {
        name: 'Active Doors',
        type: 'line',
        data: summary.breakdown.map((row) => row.active_doors),
      },
    ],
  }
}

export function DashboardPage() {
  const { token } = theme.useToken()
  // Deliberately local, not the shared FilterContext -- brand is optional
  // here (client feedback: "all brands combined" is the default view),
  // unlike Stores/Categories/Trends, which always require exactly one.
  const { brands, brandsLoading } = useFilters()
  const [brand, setBrand] = useState<string | undefined>(undefined)
  const [filters, setFilters] = useState<Filters>({})
  const fetcher = useCallback(
    (refresh: boolean) => fetchDashboardSummary(brand, filters, refresh),
    [brand, filters],
  )
  const {
    data: summary,
    loading,
    refreshing,
    error,
    reload,
  } = useDashboardSection(fetcher, 'Could not load the dashboard for this selection.')

  const setFilter = <K extends keyof Filters>(key: K, value: Filters[K]) => {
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

  const clearAll = () => {
    setBrand(undefined)
    setFilters({})
  }

  return (
    <>
      {/* One section per tier, in the order goods move (client doc:
          Purchase, Sales, then the existing sell-through). Each has its
          own filters: tiers are kept separate, so a selection in one does
          not carry into another. */}
      <SectionTitle>Purchases · brand to Soul India</SectionTitle>
      <PurchaseSection brands={brands} brandsLoading={brandsLoading} />

      <SectionTitle>Sales · Soul India to retailer</SectionTitle>
      <SalesSection brands={brands} brandsLoading={brandsLoading} />

      <SectionTitle>Sell-through · retailer to consumer</SectionTitle>
      <DashboardFilterBar
        brands={brands}
        brandsLoading={brandsLoading}
        brand={brand}
        onBrandChange={setBrand}
        filters={filters}
        onFilterChange={setFilter}
        onClear={clearAll}
      />

      {error ? (
        <Alert type="error" title={error} showIcon />
      ) : (
        <Spin spinning={loading}>
          {summary && (
            <>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
                  gap: 16,
                }}
              >
                <Card>
                  <Statistic
                    title="Quantity Sold"
                    value={summary.total.quantity}
                    formatter={(v) => formatNumber(Number(v))}
                  />
                </Card>
                <Card>
                  <Statistic
                    title="MRP Sales"
                    value={summary.total.mrp_value}
                    formatter={(v) => formatINR(Number(v))}
                  />
                </Card>
                <Card>
                  <Statistic
                    title="Net Sales"
                    value={summary.total.net_value}
                    formatter={(v) => formatINR(Number(v))}
                  />
                </Card>
                <Card>
                  <Statistic
                    title={
                      <span>
                        Total Discount
                        {summary.total.discount_pct !== null && (
                          <span style={{ color: token.colorPrimary, marginLeft: 8 }}>
                            ({summary.total.discount_pct}%)
                          </span>
                        )}
                      </span>
                    }
                    value={summary.total.discount_value}
                    formatter={(v) => formatINR(Number(v))}
                  />
                </Card>
                <Card>
                  <Statistic
                    title="Gross Earning"
                    value={summary.total.gross_earning}
                    formatter={(v) => formatINR(Number(v))}
                  />
                </Card>
                <Card>
                  <Statistic
                    title="Active Doors"
                    value={summary.total.active_doors}
                    formatter={(v) => formatNumber(Number(v))}
                  />
                </Card>
              </div>

              <Card
                title={`Sales by ${GRANULARITY_TITLE[summary.granularity]}`}
                style={{ marginTop: 16 }}
                extra={
                  <CacheStatus
                    cacheHit={summary.cache_hit}
                    cachedAt={summary.cached_at}
                    refreshing={refreshing}
                    onRefresh={() => reload(true)}
                  />
                }
              >
                {summary.breakdown.length > 0 ? (
                  <ReactECharts option={breakdownChartOption(summary)} style={{ height: 400 }} />
                ) : (
                  <Empty description="No data for this filter selection" />
                )}
              </Card>

              <Card
                title={`Active Doors by ${GRANULARITY_TITLE[summary.granularity]}`}
                style={{ marginTop: 16 }}
              >
                {summary.breakdown.length > 0 ? (
                  <ReactECharts option={activeDoorsChartOption(summary)} style={{ height: 260 }} />
                ) : (
                  <Empty description="No data for this filter selection" />
                )}
              </Card>
            </>
          )}
        </Spin>
      )}
    </>
  )
}
