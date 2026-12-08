import { useCallback } from 'react'
import { Alert, Card, Empty, Spin, Table } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import ReactECharts from 'echarts-for-react'
import { useDashboardSection } from '../hooks/useDashboardSection'
import { CacheStatus } from './CacheStatus'
import { formatINR, formatNumber } from '../utils/format'
import type { RegisterDetail, RegisterDetailRow, RegisterFilters, RegisterTotals } from '../types'

const GRANULARITY_TITLE = { year: 'year', month: 'month', week: 'week' } as const

export interface ChartLabels {
  // Card titles, reused so a chart never names a figure differently from
  // the card above it.
  values: { title: string; field: keyof RegisterTotals }[]
  quantity: string
  returned: string
  rankingTitle: string
  rankingColumn: string
}

interface RegisterChartsProps {
  brand: string | undefined
  filters: RegisterFilters
  fetchDetail: (
    brandCode: string | undefined,
    filters: RegisterFilters,
    refresh: boolean,
  ) => Promise<RegisterDetail>
  labels: ChartLabels
}

const n = (v: number | string | null | undefined) => Number(v ?? 0)

// Returned as a share of what moved -- the "% of dispatched" basis. The %
// of ordered arrives with the orders data.
function returnPct(row: RegisterDetailRow): number | null {
  const moved = n(row.quantity)
  return moved ? Math.round((Math.abs(n(row.returned_quantity)) / moved) * 10000) / 100 : null
}

function valuesChartOption(detail: RegisterDetail, labels: ChartLabels) {
  return {
    tooltip: { trigger: 'axis', valueFormatter: (v: number) => formatINR(v) },
    legend: { data: labels.values.map((v) => v.title), top: 0 },
    grid: { left: 90, right: 24, bottom: 32, top: 48 },
    xAxis: { type: 'category', data: detail.breakdown.map((row) => row.label) },
    yAxis: { type: 'value', axisLabel: { formatter: (v: number) => formatINR(v) } },
    series: labels.values.map(({ title, field }) => ({
      name: title,
      type: 'bar',
      data: detail.breakdown.map((row) => n(row[field])),
    })),
  }
}

function quantityChartOption(detail: RegisterDetail, labels: ChartLabels) {
  return {
    tooltip: { trigger: 'axis', valueFormatter: (v: number) => formatNumber(v) },
    legend: { data: [labels.quantity, labels.returned], top: 0 },
    grid: { left: 60, right: 24, bottom: 32, top: 48 },
    xAxis: { type: 'category', data: detail.breakdown.map((row) => row.label) },
    yAxis: { type: 'value', minInterval: 1 },
    series: [
      {
        name: labels.quantity,
        type: 'bar',
        data: detail.breakdown.map((row) => n(row.quantity)),
      },
      {
        name: labels.returned,
        type: 'bar',
        data: detail.breakdown.map((row) => Math.abs(n(row.returned_quantity))),
      },
    ],
  }
}

function rankingColumns(detail: RegisterDetail, labels: ChartLabels) {
  const money = labels.values.map(({ title, field }) => ({
    title,
    dataIndex: field,
    align: 'right' as const,
    sorter: (a: RegisterDetailRow, b: RegisterDetailRow) => n(a[field]) - n(b[field]),
    render: (v: number) => formatINR(n(v)),
  }))
  const columns: ColumnsType<RegisterDetailRow> = [
    { title: labels.rankingColumn, dataIndex: 'label' },
    ...(detail.ranking_by === 'party'
      ? [{ title: 'City', dataIndex: 'city', render: (v: string | null) => v ?? '—' }]
      : []),
    {
      title: labels.quantity,
      dataIndex: 'quantity',
      align: 'right',
      sorter: (a, b) => n(a.quantity) - n(b.quantity),
      render: (v: number) => formatNumber(n(v)),
    },
    ...money,
    {
      title: labels.returned,
      dataIndex: 'returned_quantity',
      align: 'right',
      sorter: (a, b) => Math.abs(n(a.returned_quantity)) - Math.abs(n(b.returned_quantity)),
      render: (v: number) => formatNumber(Math.abs(n(v))),
    },
    {
      title: 'Return %',
      key: 'return_pct',
      align: 'right',
      sorter: (a, b) => (returnPct(a) ?? -1) - (returnPct(b) ?? -1),
      render: (_: unknown, row: RegisterDetailRow) => {
        const pct = returnPct(row)
        return pct === null ? '—' : `${pct}%`
      },
    },
  ]
  return columns
}

// A register page's charts and ranking, below its cards (Dashboard >
// Purchase / Sales). Fetched separately from the cards so the Overview,
// which shows only cards, never pays for them.
export function RegisterCharts({ brand, filters, fetchDetail, labels }: RegisterChartsProps) {
  const fetcher = useCallback(
    (refresh: boolean) => fetchDetail(brand, filters, refresh),
    [fetchDetail, brand, filters],
  )
  const { data, loading, refreshing, error, reload } = useDashboardSection(
    fetcher,
    'Could not load the charts for this selection.',
  )

  if (error) return <Alert type="error" title={error} showIcon style={{ marginTop: 16 }} />

  return (
    <Spin spinning={loading}>
      {data && (
        <>
          <Card
            title={`Value by ${GRANULARITY_TITLE[data.granularity]}`}
            style={{ marginTop: 16 }}
            extra={
              <CacheStatus
                cacheHit={data.cache_hit}
                cachedAt={data.cached_at}
                refreshing={refreshing}
                onRefresh={() => reload(true)}
              />
            }
          >
            {data.breakdown.length > 0 ? (
              <ReactECharts option={valuesChartOption(data, labels)} style={{ height: 380 }} />
            ) : (
              <Empty description="No data for this filter selection" />
            )}
          </Card>

          <Card
            title={`Quantity by ${GRANULARITY_TITLE[data.granularity]}`}
            style={{ marginTop: 16 }}
          >
            {data.breakdown.length > 0 ? (
              <ReactECharts option={quantityChartOption(data, labels)} style={{ height: 280 }} />
            ) : (
              <Empty description="No data for this filter selection" />
            )}
          </Card>

          <Card title={labels.rankingTitle} style={{ marginTop: 16 }}>
            <Table
              rowKey="label"
              size="small"
              columns={rankingColumns(data, labels)}
              dataSource={data.ranking}
              pagination={{ pageSize: 20, hideOnSinglePage: true }}
              scroll={{ x: true }}
            />
          </Card>
        </>
      )}
    </Spin>
  )
}
