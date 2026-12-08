import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, Card, Empty, Modal, Select, Space, Spin, Switch, Table, Typography } from 'antd'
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
// every other chart in the app. The month-detail modal reuses them too,
// so a row there carries the same swatch as its bar.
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

/** Shared by the chart's tooltip and the month-detail modal, so a value
 * reads identically whichever one you're looking at. */
function formatValue(value: number | null, metric: OrderBy): string {
  if (value === null || value === undefined) return '—'
  if (metric === 'discount_pct') return `${value}%`
  if (metric === 'quantity') return formatNumber(value)
  return formatINR(value)
}

/** Year-on-year growth for one month, the client's formula verbatim:
 * (current - previous) / previous * 100, rounded to whole numbers.
 *
 * "Previous" is the previous *selected* year, so the figure always
 * relates two bars actually on the chart -- with 24-25 and 26-27 ticked
 * but not 25-26, 26-27 is compared against 24-25, and the modal says so.
 * Returns null wherever the number would be meaningless rather than
 * showing a misleading one; callers render that as an em dash.
 *
 * hasData matters as much as the value: a zero-filled month (no sales
 * recorded) is not a real zero, and treating it as one would report a
 * flat -100% for every month the previous year hadn't reached yet --
 * the same trap the trend line fell into before has_data existed. */
function growthPct(
  current: { value: number | null; hasData: boolean },
  previous: { value: number | null; hasData: boolean },
): number | null {
  if (!current.hasData || !previous.hasData) return null
  if (current.value === null || previous.value === null) return null
  // Zero would divide by zero; negative (returns can push net below zero)
  // would flip the sign and report a collapse as growth.
  if (previous.value <= 0) return null
  return Math.round(((current.value - previous.value) / previous.value) * 100)
}

interface MonthDetailRow {
  financialYear: string
  color: string
  value: number | null
  growth: number | null
  previousYear: string | null
}

/** One row per selected year for a single month -- the same values the
 * tooltip shows, plus the growth column. Series order is chronological
 * (the backend sorts financial_years), so the previous year is simply
 * the row above. */
function monthDetailRows(chart: L2LResponse, metric: OrderBy, monthIndex: number): MonthDetailRow[] {
  const field = METRIC_FIELD[metric]
  return chart.series.map((series, i) => {
    const row = series.breakdown[monthIndex]
    const previousSeries = i > 0 ? chart.series[i - 1] : null
    const previousRow = previousSeries?.breakdown[monthIndex]
    return {
      financialYear: series.financial_year,
      color: SERIES_COLORS[i % SERIES_COLORS.length],
      value: row[field] as number | null,
      growth: previousRow
        ? growthPct(
            { value: row[field] as number | null, hasData: row.has_data },
            { value: previousRow[field] as number | null, hasData: previousRow.has_data },
          )
        : null,
      previousYear: previousSeries?.financial_year ?? null,
    }
  })
}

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
  const valueFormatter = (v: number | null) => formatValue(v, metric)

  const bars = chart.series.map((s, i) => ({
    name: s.financial_year,
    type: 'bar',
    // The bars open the month-detail modal, so they have to look clickable.
    cursor: 'pointer',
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
    tooltip: { trigger: 'axis', valueFormatter },
    legend: { data: [...bars, ...trends].map((s) => s.name), top: 0, type: 'scroll' },
    grid: { left: 90, right: 24, bottom: 32, top: 56 },
    // triggerEvent makes the month labels themselves clickable: ECharts
    // only fires 'click' on real marks, so without this the gaps between
    // bars are dead space and a month with no bars can't be opened at all.
    xAxis: { type: 'category', data: chart.months, triggerEvent: true },
    yAxis: { type: 'value', axisLabel: { formatter: valueFormatter } },
    series: [...bars, ...trends],
  }
}

export function L2LPage() {
  const { brands, brandsLoading } = useFilters()
  const [brand, setBrand] = useState<string | undefined>(undefined)
  const [store, setStore] = useState<string | undefined>(undefined)
  const [category, setCategory] = useState<string | undefined>(undefined)
  const [fit, setFit] = useState<string | undefined>(undefined)
  const [metric, setMetric] = useState<OrderBy>('quantity')
  const [showTrend, setShowTrend] = useState(false)
  const [openMonth, setOpenMonth] = useState<number | null>(null)

  const [financialYears, setFinancialYears] = useState<string[]>([])
  const [selectedYears, setSelectedYears] = useState<string[]>([])
  const [stores, setStores] = useState<string[]>([])
  const [categories, setCategories] = useState<string[]>([])
  const [fits, setFits] = useState<string[]>([])
  const [optionsLoading, setOptionsLoading] = useState(false)

  const [chart, setChart] = useState<L2LResponse | null>(null)
  const [chartLoading, setChartLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const chartRequestId = useRef(0)

  // Years/retailers/categories/fits all come from one filter-options
  // call, and all are brand-dependent -- switching brand drops any
  // selection the new brand doesn't have rather than silently querying a
  // year it can't chart. Fits also depend on the category, so changing
  // category drops a fit that category doesn't have.
  useEffect(() => {
    let cancelled = false
    setOptionsLoading(true)
    fetchDashboardFilterOptions(brand, undefined, category)
      .then((options) => {
        if (cancelled) return
        setFinancialYears(options.financial_years)
        setStores(options.stores)
        setStore((prev) => (prev && options.stores.includes(prev) ? prev : undefined))
        setCategories(options.categories)
        setCategory((prev) => (prev && options.categories.includes(prev) ? prev : undefined))
        setFits(options.fits)
        setFit((prev) => (prev && options.fits.includes(prev) ? prev : undefined))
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
  }, [brand, category])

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
      fetchL2LComparison(brand, selectedYears, { store, category, fit }, refresh)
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
    [brand, store, category, fit, selectedYears],
  )

  useEffect(() => {
    loadChart(false)
  }, [loadChart])

  // A month that's open while the selection changes underneath would show
  // the new data under the old month's heading -- close it instead.
  useEffect(() => {
    setOpenMonth(null)
  }, [brand, store, category, fit, selectedYears])

  const handleChartClick = (params: {
    componentType?: string
    dataIndex?: number
    value?: unknown
  }) => {
    if (!chart) return
    if (params.componentType === 'series' && typeof params.dataIndex === 'number') {
      setOpenMonth(params.dataIndex)
      return
    }
    if (params.componentType === 'xAxis') {
      const index = chart.months.indexOf(String(params.value))
      if (index >= 0) setOpenMonth(index)
    }
  }

  if (error) {
    return <Alert type="error" title={error} showIcon />
  }

  const metricLabel = METRIC_OPTIONS.find((o) => o.value === metric)?.label ?? 'Value'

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
        categories={categories}
        category={category}
        onCategoryChange={setCategory}
        fits={fits}
        fit={fit}
        onFitChange={setFit}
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
            <>
              <ReactECharts
                option={chartOption(chart, metric, showTrend)}
                notMerge
                style={{ height: 440 }}
                onEvents={{ click: handleChartClick }}
              />
              <Typography.Text type="secondary">
                Click a month for the year-on-year detail.
              </Typography.Text>
            </>
          ) : (
            <Empty description="No data for this selection" />
          )}
        </Spin>
      </Card>
      <Modal
        open={openMonth !== null && chart !== null}
        title={chart && openMonth !== null ? chart.months[openMonth] : undefined}
        onCancel={() => setOpenMonth(null)}
        footer={null}
        width={520}
      >
        {chart && openMonth !== null && (
          <Table<MonthDetailRow>
            size="small"
            pagination={false}
            rowKey="financialYear"
            dataSource={monthDetailRows(chart, metric, openMonth)}
            columns={[
              {
                title: 'Financial year',
                dataIndex: 'financialYear',
                render: (_, row) => (
                  <Space size={8}>
                    <span
                      style={{
                        display: 'inline-block',
                        width: 10,
                        height: 10,
                        borderRadius: 2,
                        background: row.color,
                      }}
                    />
                    {row.financialYear}
                  </Space>
                ),
              },
              {
                title: metricLabel,
                dataIndex: 'value',
                align: 'right',
                render: (v: number | null) => formatValue(v, metric),
              },
              {
                title: 'Growth',
                dataIndex: 'growth',
                align: 'right',
                render: (_, row) =>
                  row.growth === null ? (
                    '—'
                  ) : (
                    <>
                      <div>{row.growth > 0 ? `+${row.growth}%` : `${row.growth}%`}</div>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        vs {row.previousYear}
                      </Typography.Text>
                    </>
                  ),
              },
            ]}
          />
        )}
      </Modal>
    </>
  )
}
