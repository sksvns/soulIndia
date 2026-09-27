import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, Card, Empty, Select, Space, Spin, Switch, Typography } from 'antd'
import ReactECharts from 'echarts-for-react'
import { fetchDashboardFilterOptions, fetchL2LComparison } from '../api/analytics'
import { useFilters } from '../filters/FilterContext'
import { CacheStatus } from '../components/CacheStatus'
import { L2LFilterBar } from '../components/L2LFilterBar'
import { formatINR, formatNumber } from '../utils/format'
import type { CategoryChartRow, L2LResponse, OrderBy } from '../types'

const METRIC_OPTIONS: { label: string; value: OrderBy }[] = [
  { label: 'QTY', value: 'quantity' },
  { label: 'Net Sales', value: 'net' },
  { label: 'MRP Sales', value: 'mrp' },
  { label: 'Discount %', value: 'discount_pct' },
]

const METRIC_FIELD: Record<OrderBy, keyof CategoryChartRow> = {
  net: 'net_value',
  mrp: 'mrp_value',
  quantity: 'quantity',
  discount_pct: 'discount_pct',
}

// Pinned rather than left to ECharts' automatic per-series assignment:
// each year's dotted trend line has to take the same colour as that
// year's bars, and they're separate series, so the mapping can't be
// implicit. These are ECharts' own defaults, so the chart still matches
// every other chart in the app.
const SERIES_COLORS = ['#5470c6', '#91cc75', '#fac858', '#ee6666', '#73c0de', '#3ba272', '#fc8452']

// How many years to tick on first load -- a like-for-like read is
// usually "this year against the last couple", and 5+ series over 12
// months gets noisy fast. Every year stays one checkbox away.
const DEFAULT_YEAR_COUNT = 3

// Built, tested and working, but held back from this release at the
// client's request -- they'll take it in a later drop. Flip to true to
// ship it; nothing else needs to change. Deliberately a flag rather
// than commented-out code, so the trend logic below stays type-checked
// and can't quietly rot while it's switched off.
const TREND_LINE_ENABLED = false

/** Least-squares fit drawn as a straight dashed line -- a trend, rather
 * than a second copy of the wiggly series.
 *
 * Only months that actually have data are fitted, and the line is only
 * drawn across the span between the first and last of them. A partial
 * year (say data through May, the rest of the year still to come) is
 * zero-filled so its bars line up, and fitting those zeros used to drag
 * the trend down through zero into negative quantities -- nonsense, and
 * a forecast nobody asked for. Clamping is per-metric: quantity and
 * sales can't sensibly trend negative, but discount % can (a markup is
 * a real bucket in this data). */
function trendLine(
  rows: { value: number | null; hasData: boolean }[],
  allowNegative: boolean,
): (number | null)[] {
  const points = rows
    .map((row, index) => ({ x: index, y: row.value, hasData: row.hasData }))
    .filter((p): p is { x: number; y: number; hasData: boolean } => p.hasData && p.y !== null)
  if (points.length < 2) return rows.map(() => null)

  const n = points.length
  const sumX = points.reduce((acc, p) => acc + p.x, 0)
  const sumY = points.reduce((acc, p) => acc + p.y, 0)
  const sumXY = points.reduce((acc, p) => acc + p.x * p.y, 0)
  const sumXX = points.reduce((acc, p) => acc + p.x * p.x, 0)
  const denominator = n * sumXX - sumX * sumX
  if (denominator === 0) return rows.map(() => null)

  const slope = (n * sumXY - sumX * sumY) / denominator
  const intercept = (sumY - slope * sumX) / n
  const firstX = points[0].x
  const lastX = points[points.length - 1].x

  return rows.map((_, index) => {
    if (index < firstX || index > lastX) return null
    const fitted = slope * index + intercept
    return Number((allowNegative ? fitted : Math.max(fitted, 0)).toFixed(2))
  })
}

function chartOption(chart: L2LResponse, metric: OrderBy, showTrend: boolean) {
  const field = METRIC_FIELD[metric]
  const formatValue = (v: number | null) =>
    v === null || v === undefined
      ? '—'
      : metric === 'discount_pct'
        ? `${v}%`
        : metric === 'quantity'
          ? formatNumber(v)
          : formatINR(v)

  const bars = chart.series.map((s, i) => ({
    name: s.financial_year,
    type: 'bar',
    itemStyle: { color: SERIES_COLORS[i % SERIES_COLORS.length] },
    data: s.breakdown.map((row) => row[field] as number | null),
  }))

  const trends = showTrend
    ? chart.series.map((s, i) => ({
        name: `${s.financial_year} trend`,
        type: 'line',
        smooth: false,
        symbol: 'none',
        lineStyle: { type: 'dashed', width: 2, color: SERIES_COLORS[i % SERIES_COLORS.length] },
        itemStyle: { color: SERIES_COLORS[i % SERIES_COLORS.length] },
        data: trendLine(
          s.breakdown.map((row) => ({
            value: row[field] as number | null,
            hasData: row.has_data,
          })),
          metric === 'discount_pct',
        ),
      }))
    : []

  return {
    tooltip: { trigger: 'axis', valueFormatter: formatValue },
    legend: { data: [...bars, ...trends].map((s) => s.name), top: 0, type: 'scroll' },
    grid: { left: 90, right: 24, bottom: 32, top: 56 },
    xAxis: { type: 'category', data: chart.months },
    yAxis: { type: 'value', axisLabel: { formatter: formatValue } },
    series: [...bars, ...trends],
  }
}

export function L2LPage() {
  const { brands, brandsLoading } = useFilters()
  const [brand, setBrand] = useState<string | undefined>(undefined)
  const [store, setStore] = useState<string | undefined>(undefined)
  const [metric, setMetric] = useState<OrderBy>('quantity')
  const [showTrend, setShowTrend] = useState(false)

  const [financialYears, setFinancialYears] = useState<string[]>([])
  const [selectedYears, setSelectedYears] = useState<string[]>([])
  const [stores, setStores] = useState<string[]>([])
  const [optionsLoading, setOptionsLoading] = useState(false)

  const [chart, setChart] = useState<L2LResponse | null>(null)
  const [chartLoading, setChartLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const chartRequestId = useRef(0)

  // Years/retailers both come from one filter-options call, and both are
  // brand-dependent -- switching brand drops any selection the new brand
  // doesn't have rather than silently querying a year it can't chart.
  useEffect(() => {
    let cancelled = false
    setOptionsLoading(true)
    fetchDashboardFilterOptions(brand)
      .then((options) => {
        if (cancelled) return
        setFinancialYears(options.financial_years)
        setStores(options.stores)
        setStore((prev) => (prev && options.stores.includes(prev) ? prev : undefined))
        setSelectedYears((prev) => {
          const stillValid = prev.filter((y) => options.financial_years.includes(y))
          return stillValid.length > 0
            ? stillValid
            : options.financial_years.slice(-DEFAULT_YEAR_COUNT)
        })
      })
      .catch(() => {
        if (!cancelled) setError('Could not load years and retailers for this brand.')
      })
      .finally(() => {
        if (!cancelled) setOptionsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [brand])

  const loadChart = useCallback(
    (refresh: boolean) => {
      if (selectedYears.length === 0) {
        setChart(null)
        return
      }
      const id = ++chartRequestId.current
      const setBusy = refresh ? setRefreshing : setChartLoading
      setBusy(true)
      setError(null)
      fetchL2LComparison(brand, selectedYears, store ? { store } : {}, refresh)
        .then((data) => {
          if (id === chartRequestId.current) setChart(data)
        })
        .catch(() => {
          if (id === chartRequestId.current) setError('Could not load the comparison.')
        })
        .finally(() => {
          if (id === chartRequestId.current) setBusy(false)
        })
    },
    [brand, store, selectedYears],
  )

  useEffect(() => {
    loadChart(false)
  }, [loadChart])

  if (error) {
    return <Alert type="error" title={error} showIcon />
  }

  return (
    <>
      <L2LFilterBar
        brands={brands}
        brandsLoading={brandsLoading}
        brand={brand}
        onBrandChange={setBrand}
        stores={stores}
        store={store}
        onStoreChange={setStore}
        financialYears={financialYears}
        selectedYears={selectedYears}
        onSelectedYearsChange={setSelectedYears}
        optionsLoading={optionsLoading}
      />
      <Card
        title="Like-for-like by month"
        extra={
          <Space wrap>
            <Typography.Text type="secondary">Metric</Typography.Text>
            <Select
              style={{ width: 150 }}
              value={metric}
              onChange={setMetric}
              options={METRIC_OPTIONS}
            />
            {TREND_LINE_ENABLED && (
              <>
                <Typography.Text type="secondary">Trend line</Typography.Text>
                <Switch checked={showTrend} onChange={setShowTrend} />
              </>
            )}
            {chart && (
              <CacheStatus
                cacheHit={chart.cache_hit}
                cachedAt={chart.cached_at}
                refreshing={refreshing}
                onRefresh={() => loadChart(true)}
              />
            )}
          </Space>
        }
      >
        <Spin spinning={chartLoading}>
          {selectedYears.length === 0 ? (
            <Empty description="Tick at least one financial year to compare" />
          ) : chart && chart.series.length > 0 ? (
            <ReactECharts option={chartOption(chart, metric, showTrend)} notMerge style={{ height: 440 }} />
          ) : (
            <Empty description="No data for this selection" />
          )}
        </Spin>
      </Card>
    </>
  )
}
