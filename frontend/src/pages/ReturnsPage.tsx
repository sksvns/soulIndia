import { useCallback, useMemo, useState } from 'react'
import { Alert, Card, Segmented, Space, Spin, Table, Typography } from 'antd'
import { Link } from 'react-router-dom'
import type { ColumnsType } from 'antd/es/table'
import {
  fetchPurchaseFilterOptions,
  fetchReturnsReport,
  fetchSalesFilterOptions,
} from '../api/analytics'
import { CacheStatus } from '../components/CacheStatus'
import { StatGrid } from '../components/StatGrid'
import { RegisterFilterBar } from '../components/RegisterFilterBar'
import { UniversalFilterBar } from '../components/UniversalFilterBar'
import { useDashboardScope } from '../filters/DashboardScopeContext'
import { useDashboardSection } from '../hooks/useDashboardSection'
import { formatINR, formatNumber } from '../utils/format'
import type { RegisterSectionFilters, ReturnsGrouping, ReturnsRow, ReturnsTier } from '../types'

const TIERS: { label: string; value: ReturnsTier }[] = [
  { label: 'Purchases · Brand to Soul India', value: 'primary' },
  { label: 'Sales · Soul India to Retailer', value: 'secondary' },
]

const GROUPINGS: Record<ReturnsTier, { label: string; value: ReturnsGrouping }[]> = {
  // A purchase's party is the supplier -- one per brand -- so purchases
  // have no "by retailer".
  primary: [
    { label: 'Brand', value: 'brand' },
    { label: 'Category', value: 'category' },
  ],
  secondary: [
    { label: 'Brand', value: 'brand' },
    { label: 'Retailer', value: 'party' },
    { label: 'Category', value: 'category' },
  ],
}

const GROUPING_TITLE: Record<ReturnsGrouping, string> = {
  brand: 'Brand',
  party: 'Retailer',
  category: 'Category',
}

const n = (v: number | string | null | undefined) => Number(v ?? 0)
const pct = (v: number | string | null) => (v === null ? '—' : `${Number(v).toFixed(2)}%`)

function columns(tier: ReturnsTier, by: ReturnsGrouping): ColumnsType<ReturnsRow> {
  const moved = tier === 'primary' ? 'Purchased' : 'Dispatched'
  return [
    { title: GROUPING_TITLE[by], dataIndex: 'label' },
    ...(by === 'party'
      ? [{ title: 'City', dataIndex: 'city', render: (v: string | null) => v ?? '—' }]
      : []),
    {
      title: `${moved} Qty`,
      dataIndex: 'quantity',
      align: 'right',
      sorter: (a, b) => n(a.quantity) - n(b.quantity),
      render: (v: number) => formatNumber(n(v)),
    },
    {
      title: 'Returned Qty',
      dataIndex: 'returned_quantity',
      align: 'right',
      sorter: (a, b) => Math.abs(n(a.returned_quantity)) - Math.abs(n(b.returned_quantity)),
      render: (v: number) => formatNumber(Math.abs(n(v))),
    },
    {
      title: `% of ${moved}`,
      dataIndex: 'return_pct',
      align: 'right',
      sorter: (a, b) => (a.return_pct ?? -1) - (b.return_pct ?? -1),
      render: pct,
    },
    {
      title: `${moved} Value`,
      dataIndex: 'net_value',
      align: 'right',
      sorter: (a, b) => n(a.net_value) - n(b.net_value),
      render: (v: number) => formatINR(n(v)),
    },
    {
      title: 'Returned Value',
      dataIndex: 'returned_net_value',
      align: 'right',
      sorter: (a, b) => Math.abs(n(a.returned_net_value)) - Math.abs(n(b.returned_net_value)),
      render: (v: number) => formatINR(Math.abs(n(v))),
    },
  ]
}

/** Dispatched vs returned, with Return %, by brand, retailer or category
 * (client request, 5 Dec: "return % by brand and retailer"). Return % of
 * ordered needs a season's orders, so it lives on Orders vs Dispatch,
 * which is per season; this page is per date range. Shares the
 * Dashboard's universal brand and dates. */
export function ReturnsPage() {
  const { scope } = useDashboardScope()
  const { brand, financial_year, month, date_from, date_to } = scope
  const [tier, setTier] = useState<ReturnsTier>('secondary')
  const [by, setBy] = useState<ReturnsGrouping>('brand')
  const [filters, setFilters] = useState<RegisterSectionFilters>({})

  const query = useMemo(
    () => ({ ...filters, financial_year, month, date_from, date_to }),
    [filters, financial_year, month, date_from, date_to],
  )
  const fetcher = useCallback(
    (refresh: boolean) => fetchReturnsReport(tier, by, brand, query, refresh),
    [tier, by, brand, query],
  )
  const { data, loading, refreshing, error, reload } = useDashboardSection(
    fetcher,
    'Could not load returns for this selection.',
  )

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

  const changeTier = (next: ReturnsTier) => {
    setTier(next)
    // Retailer and business type mean nothing on purchases.
    if (next === 'primary') {
      setBy((prev) => (prev === 'party' ? 'brand' : prev))
      setFilters(({ party: _party, business_type: _type, ...rest }) => rest)
    }
  }

  const moved = tier === 'primary' ? 'Purchased' : 'Dispatched'

  return (
    <>
      <UniversalFilterBar />
      <Card
        title="Returns"
        extra={
          data && (
            <CacheStatus
              cacheHit={data.cache_hit}
              cachedAt={data.cached_at}
              refreshing={refreshing}
              onRefresh={() => reload(true)}
            />
          )
        }
      >
        <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
          <Space wrap size="middle">
            <Segmented options={TIERS} value={tier} onChange={changeTier} />
            <Space>
              <Typography.Text type="secondary">By</Typography.Text>
              <Segmented options={GROUPINGS[tier]} value={by} onChange={setBy} />
            </Space>
          </Space>
          <RegisterFilterBar
            key={tier}
            brand={brand}
            filters={filters}
            onFilterChange={setFilter}
            onClear={() => setFilters({})}
            fetchOptions={tier === 'primary' ? fetchPurchaseFilterOptions : fetchSalesFilterOptions}
            partyLabel={tier === 'secondary' ? 'Retailer' : undefined}
          />

          {error ? (
            <Alert type="error" title={error} showIcon />
          ) : (
            <Spin spinning={loading}>
              {data && (
                <>
                  <StatGrid
                    items={[
                      { title: `${moved} Qty`, value: formatNumber(n(data.total.quantity)) },
                      {
                        title: 'Returned Qty',
                        value: formatNumber(Math.abs(n(data.total.returned_quantity))),
                      },
                      { title: `Return % of ${moved}`, value: pct(data.total.return_pct) },
                      {
                        title: `${moved} Value`,
                        value: formatINR(n(data.total.net_value)),
                      },
                      {
                        title: 'Returned Value',
                        value: formatINR(Math.abs(n(data.total.returned_net_value))),
                      },
                    ]}
                  />
                  <Table<ReturnsRow>
                    rowKey="label"
                    size="small"
                    columns={columns(tier, by)}
                    dataSource={data.rows}
                    scroll={{ x: true }}
                    pagination={{ pageSize: 20, hideOnSinglePage: true }}
                  />
                  <Typography.Paragraph type="secondary" style={{ marginTop: 8 }}>
                    Return % compares returns and {moved.toLowerCase()} quantities within the
                    selected dates. A return can be of goods sent before the range starts, so over a
                    short range a row can pass 100%; a dash means nothing was {moved.toLowerCase()}{' '}
                    in the range. Return % against a season's orders is on{' '}
                    <Link to="/orders-vs-dispatch">Orders vs Dispatch</Link>.
                  </Typography.Paragraph>
                </>
              )}
            </Spin>
          )}
        </Space>
      </Card>
    </>
  )
}
