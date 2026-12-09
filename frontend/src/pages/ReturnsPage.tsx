import { useCallback, useMemo, useState } from 'react'
import { Alert, Card, Segmented, Space, Spin, Statistic, Table, Tooltip, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  fetchPurchaseFilterOptions,
  fetchReturnsReport,
  fetchSalesFilterOptions,
} from '../api/analytics'
import { CacheStatus } from '../components/CacheStatus'
import { RegisterFilterBar } from '../components/RegisterFilterBar'
import { UniversalFilterBar } from '../components/UniversalFilterBar'
import { useDashboardScope } from '../filters/DashboardScopeContext'
import { useDashboardSection } from '../hooks/useDashboardSection'
import { formatINR, formatNumber } from '../utils/format'
import type { RegisterSectionFilters, ReturnsGrouping, ReturnsRow, ReturnsTier } from '../types'

const TIERS: { label: string; value: ReturnsTier }[] = [
  { label: 'Purchases · brand to Soul India', value: 'primary' },
  { label: 'Sales · Soul India to retailer', value: 'secondary' },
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
      title: `${moved} qty`,
      dataIndex: 'quantity',
      align: 'right',
      sorter: (a, b) => n(a.quantity) - n(b.quantity),
      render: (v: number) => formatNumber(n(v)),
    },
    {
      title: 'Returned qty',
      dataIndex: 'returned_quantity',
      align: 'right',
      sorter: (a, b) => Math.abs(n(a.returned_quantity)) - Math.abs(n(b.returned_quantity)),
      render: (v: number) => formatNumber(Math.abs(n(v))),
    },
    {
      title: `% of ${moved.toLowerCase()}`,
      dataIndex: 'return_pct',
      align: 'right',
      sorter: (a, b) => (a.return_pct ?? -1) - (b.return_pct ?? -1),
      render: pct,
    },
    {
      title: (
        <Tooltip title="Shown once order data is loaded">
          <span>% of ordered</span>
        </Tooltip>
      ),
      key: 'of_ordered',
      align: 'right',
      render: () => <Typography.Text type="secondary">—</Typography.Text>,
    },
    {
      title: `${moved} value`,
      dataIndex: 'net_value',
      align: 'right',
      sorter: (a, b) => n(a.net_value) - n(b.net_value),
      render: (v: number) => formatINR(n(v)),
    },
    {
      title: 'Returned value',
      dataIndex: 'returned_net_value',
      align: 'right',
      sorter: (a, b) => Math.abs(n(a.returned_net_value)) - Math.abs(n(b.returned_net_value)),
      render: (v: number) => formatINR(Math.abs(n(v))),
    },
  ]
}

/** Dispatched vs returned, with Return %, by brand, retailer or category
 * (client request, 5 Dec: "return % by brand and retailer"). The % of
 * ordered column fills in once order data is loaded. Shares the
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
                  <Space wrap size="large" style={{ marginBottom: 16 }}>
                    <Statistic
                      title={`${moved} qty`}
                      value={n(data.total.quantity)}
                      formatter={(v) => formatNumber(Number(v))}
                    />
                    <Statistic
                      title="Returned qty"
                      value={Math.abs(n(data.total.returned_quantity))}
                      formatter={(v) => formatNumber(Number(v))}
                    />
                    <Statistic
                      title={`Return % of ${moved.toLowerCase()}`}
                      value={pct(data.total.return_pct)}
                    />
                  </Space>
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
                    in the range.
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
