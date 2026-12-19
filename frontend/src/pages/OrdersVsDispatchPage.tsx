import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  Alert,
  Button,
  Card,
  Empty,
  Segmented,
  Select,
  Space,
  Spin,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { DownloadOutlined } from '@ant-design/icons'
import { fetchOrderVariance, fetchSalesFilterOptions } from '../api/analytics'
import { CacheStatus } from '../components/CacheStatus'
import { StatGrid } from '../components/StatGrid'
import { UniversalFilterBar } from '../components/UniversalFilterBar'
import { useDashboardScope } from '../filters/DashboardScopeContext'
import { useDashboardSection } from '../hooks/useDashboardSection'
import { formatNumber } from '../utils/format'
import type {
  VarianceFilters,
  VarianceGrouping,
  VarianceMeasures,
  VarianceOutcome,
  VarianceRow,
  VarianceTier,
} from '../types'

const TIERS: { label: string; value: VarianceTier }[] = [
  { label: 'Brand → Soul India', value: 'primary' },
  { label: 'Soul India → Retailer', value: 'secondary' },
]

// The primary tier has no retailer: the order on the brand is every
// retailer's order summed.
const GROUPINGS: Record<VarianceTier, { label: string; value: VarianceGrouping }[]> = {
  primary: [
    { label: 'Category', value: 'category' },
    { label: 'Brand', value: 'brand' },
    { label: 'EAN', value: 'ean' },
  ],
  secondary: [
    { label: 'Category', value: 'category' },
    { label: 'Brand', value: 'brand' },
    { label: 'Retailer', value: 'party' },
    { label: 'EAN', value: 'ean' },
  ],
}

const GROUPING_TITLE: Record<VarianceGrouping, string> = {
  category: 'Category',
  brand: 'Brand',
  party: 'Retailer',
  ean: 'EAN',
}

const OUTCOMES: { label: string; value: VarianceOutcome; color: string }[] = [
  { label: 'Short', value: 'short', color: 'orange' },
  { label: 'Nothing Delivered', value: 'nothing', color: 'red' },
  { label: 'Never Ordered', value: 'not_ordered', color: 'purple' },
  { label: 'Complete', value: 'complete', color: 'green' },
]
const OUTCOME_BY_VALUE = Object.fromEntries(OUTCOMES.map((o) => [o.value, o]))

const BUSINESS_TYPES = [
  { label: 'SIS', value: 'SIS' },
  { label: 'Non-SIS (MBO, TOI)', value: 'NON-SIS' },
  { label: 'Not in Dealer List', value: 'UNLISTED' },
]

const n = (v: number | string | null | undefined) => Number(v ?? 0)
const pct = (v: number | string | null | undefined) =>
  v === null || v === undefined ? '—' : `${Number(v).toFixed(2)}%`

function numberColumn(
  title: ReactNode,
  field: keyof VarianceMeasures,
): ColumnsType<VarianceRow>[number] {
  return {
    title,
    dataIndex: field,
    align: 'right',
    sorter: (a, b) => n(a[field]) - n(b[field]),
    render: (v: number) => formatNumber(n(v)),
  }
}

function pctColumn(
  title: ReactNode,
  field: keyof VarianceMeasures,
): ColumnsType<VarianceRow>[number] {
  return {
    title,
    dataIndex: field,
    align: 'right',
    sorter: (a, b) =>
      (a[field] === null ? -1 : n(a[field])) - (b[field] === null ? -1 : n(b[field])),
    render: pct,
  }
}

function columns(
  tier: VarianceTier,
  by: VarianceGrouping,
  onDrill: ((row: VarianceRow) => void) | null,
): ColumnsType<VarianceRow> {
  const moved = tier === 'primary' ? 'Purchased' : 'Dispatched'
  const label: ColumnsType<VarianceRow>[number] = {
    title: GROUPING_TITLE[by],
    dataIndex: 'label',
    fixed: 'left',
    render: (value: string, row) => {
      if (by === 'ean') {
        const outcome = row.outcome ? OUTCOME_BY_VALUE[row.outcome] : undefined
        return (
          <Space orientation="vertical" size={0}>
            <Space size={4}>
              <Typography.Text copyable>{value}</Typography.Text>
              {outcome && <Tag color={outcome.color}>{outcome.label}</Tag>}
            </Space>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {[row.category, row.article_code, row.color, row.size].filter(Boolean).join(' · ')}
            </Typography.Text>
          </Space>
        )
      }
      return onDrill ? (
        <Button type="link" style={{ padding: 0 }} onClick={() => onDrill(row)}>
          {value}
        </Button>
      ) : (
        value
      )
    },
  }
  return [
    label,
    numberColumn('Ordered', 'ordered'),
    numberColumn(moved, 'dispatched'),
    pctColumn('% Dispatch', 'dispatch_pct'),
    numberColumn(
      <Tooltip title="Units ordered but not delivered, counted per EAN — an over-delivery on one EAN does not hide a shortfall on another">
        <span>Short</span>
      </Tooltip>,
      'short',
    ),
    numberColumn(
      <Tooltip title="Units delivered beyond the order, per EAN">
        <span>Over</span>
      </Tooltip>,
      'over',
    ),
    numberColumn(
      <Tooltip title="In-season units delivered with no order behind them">
        <span>Never Ordered</span>
      </Tooltip>,
      'not_ordered',
    ),
    numberColumn('Returned', 'returned'),
    pctColumn('% Returned (of Ordered)', 'return_pct_of_ordered'),
    pctColumn('% Returned (of Dispatched)', 'return_pct_of_dispatched'),
  ]
}

function downloadCsv(
  rows: VarianceRow[],
  by: VarianceGrouping,
  tier: VarianceTier,
  season: string,
) {
  const fields: (keyof VarianceRow)[] = [
    'label',
    ...(by === 'ean' ? (['category', 'article_code', 'color', 'size', 'outcome'] as const) : []),
    'ordered',
    'dispatched',
    'dispatch_pct',
    'short',
    'over',
    'not_ordered',
    'returned',
    'return_pct_of_ordered',
    'return_pct_of_dispatched',
  ]
  const escape = (v: unknown) => {
    const text = v === null || v === undefined ? '' : String(v)
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
  }
  const header = fields.map((f) => (f === 'label' ? GROUPING_TITLE[by] : f)).join(',')
  const body = rows.map((row) => fields.map((f) => escape(row[f])).join(',')).join('\n')
  const blob = new Blob([`${header}\n${body}\n`], { type: 'text/csv' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `orders-vs-dispatch_${season}_${tier}_${by}.csv`
  link.click()
  URL.revokeObjectURL(link.href)
}

/** Orders vs Dispatch (client requirements, and his top priority on
 * 5 Dec): for a season, what was ordered against what was delivered --
 * by the brand to Soul India, and by Soul India to each retailer. A
 * category or retailer row opens its EANs, so a mismatch can be traced to
 * the exact EAN. Shares the Dashboard's universal brand and dates; the
 * dates bound what counts as delivered. */
export function OrdersVsDispatchPage() {
  const { scope } = useDashboardScope()
  const { brand, date_from, date_to } = scope
  const [tier, setTier] = useState<VarianceTier>('primary')
  const [by, setBy] = useState<VarianceGrouping>('category')
  const [season, setSeason] = useState<string | undefined>(undefined)
  const [category, setCategory] = useState<string | undefined>(undefined)
  const [party, setParty] = useState<string | undefined>(undefined)
  const [businessType, setBusinessType] = useState<string | undefined>(undefined)
  const [outcome, setOutcome] = useState<VarianceOutcome | undefined>(undefined)
  const [retailers, setRetailers] = useState<string[]>([])

  useEffect(() => {
    let cancelled = false
    fetchSalesFilterOptions(brand)
      .then((options) => {
        if (!cancelled) setRetailers(options.parties)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [brand])

  const filters = useMemo<VarianceFilters>(
    () => ({
      season,
      category,
      outcome,
      date_from,
      date_to,
      ...(tier === 'secondary' ? { party, business_type: businessType } : {}),
    }),
    [season, category, outcome, date_from, date_to, tier, party, businessType],
  )
  const fetcher = useCallback(
    (refresh: boolean) => fetchOrderVariance(tier, by, brand, filters, refresh),
    [tier, by, brand, filters],
  )
  const { data, loading, refreshing, error, reload } = useDashboardSection(
    fetcher,
    'Could not load orders vs dispatch for this selection.',
  )

  const changeTier = (next: VarianceTier) => {
    setTier(next)
    if (next === 'primary' && by === 'party') setBy('category')
  }

  // A category or retailer row opens that row's EANs.
  const drill =
    by === 'category'
      ? (row: VarianceRow) => {
          setCategory(row.label)
          setBy('ean')
        }
      : by === 'party'
        ? (row: VarianceRow) => {
            setParty(row.label)
            setBy('ean')
          }
        : null

  const total = data?.total
  const moved = tier === 'primary' ? 'Purchased' : 'Dispatched'

  return (
    <>
      <UniversalFilterBar />
      <Card
        title="Orders vs Dispatch"
        extra={
          data?.cached_at && (
            <CacheStatus
              cacheHit={Boolean(data.cache_hit)}
              cachedAt={data.cached_at}
              refreshing={refreshing}
              onRefresh={() => reload(true)}
            />
          )
        }
      >
        <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
          <Space wrap size="middle">
            <Select
              style={{ width: 130 }}
              placeholder="Season"
              value={season ?? data?.season ?? undefined}
              onChange={setSeason}
              options={(data?.seasons ?? []).map((s) => ({ label: s, value: s }))}
            />
            <Segmented options={TIERS} value={tier} onChange={changeTier} />
            <Space>
              <Typography.Text type="secondary">By</Typography.Text>
              <Segmented options={GROUPINGS[tier]} value={by} onChange={setBy} />
            </Space>
          </Space>
          <Space wrap size="small">
            <Select
              style={{ width: 190 }}
              allowClear
              placeholder="Result (All)"
              value={outcome}
              onChange={setOutcome}
              options={OUTCOMES.map(({ label, value }) => ({ label, value }))}
            />
            {tier === 'secondary' && (
              <>
                <Select
                  style={{ width: 260 }}
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  placeholder="Retailer (All)"
                  value={party}
                  onChange={setParty}
                  options={retailers.map((r) => ({ label: r, value: r }))}
                />
                <Select
                  style={{ width: 190 }}
                  allowClear
                  placeholder="Business Type"
                  value={businessType}
                  onChange={setBusinessType}
                  options={BUSINESS_TYPES}
                />
              </>
            )}
            {category && (
              <Tag closable onClose={() => setCategory(undefined)}>
                Category: {category}
              </Tag>
            )}
            {data && data.rows.length > 0 && data.season && (
              <Button
                icon={<DownloadOutlined />}
                onClick={() => downloadCsv(data.rows, by, tier, data.season ?? '')}
              >
                Download CSV
              </Button>
            )}
          </Space>

          {error ? (
            <Alert type="error" title={error} showIcon />
          ) : (
            <Spin spinning={loading}>
              {data && !total ? (
                <Empty description="No order sheet has been uploaded yet. Upload one under Upload › Order placed on the brand." />
              ) : (
                data &&
                total && (
                  <>
                    <StatGrid
                      items={[
                        { title: 'Ordered', value: formatNumber(n(total.ordered)) },
                        { title: moved, value: formatNumber(n(total.dispatched)) },
                        { title: '% Dispatch', value: pct(total.dispatch_pct) },
                        {
                          title: 'Short',
                          value: formatNumber(n(total.short)),
                          tone: n(total.short) > 0 ? 'warning' : undefined,
                        },
                        { title: 'Over', value: formatNumber(n(total.over)) },
                        { title: 'Never Ordered', value: formatNumber(n(total.not_ordered)) },
                        { title: 'Returned', value: formatNumber(n(total.returned)) },
                        {
                          title: '% Returned (of Ordered)',
                          value: pct(total.return_pct_of_ordered),
                        },
                      ]}
                    />
                    <Space wrap size="small" style={{ marginBottom: 12 }}>
                      <Typography.Text type="secondary">
                        {tier === 'primary' ? 'EANs:' : 'Retailer × EAN lines:'}
                      </Typography.Text>
                      {OUTCOMES.map(({ label, value, color }) => (
                        <Tag
                          key={value}
                          color={color}
                          style={{ cursor: 'pointer' }}
                          onClick={() => {
                            setOutcome(value)
                            setBy('ean')
                          }}
                        >
                          {label}{' '}
                          {formatNumber(n(total[`${value}_lines` as keyof VarianceMeasures]))}
                        </Tag>
                      ))}
                    </Space>
                    <Table<VarianceRow>
                      rowKey="label"
                      size="small"
                      columns={columns(tier, by, drill)}
                      dataSource={data.rows}
                      scroll={{ x: true }}
                      pagination={{ pageSize: by === 'ean' ? 50 : 20, hideOnSinglePage: true }}
                    />
                    <Typography.Paragraph type="secondary" style={{ marginTop: 8 }}>
                      {tier === 'primary'
                        ? "Orders are every retailer's order summed, including Soul India's own buffer stock, against purchases from the brand."
                        : "Each retailer's order against what it was sold; Soul India's own buffer stock is no retailer's order and is left out."}{' '}
                      Only deliveries within the selected dates count. “Never Ordered” covers this
                      season's and fashion-basic products only, so another season's stock is not
                      reported as unordered.
                    </Typography.Paragraph>
                  </>
                )
              )}
            </Spin>
          )}
        </Space>
      </Card>
    </>
  )
}
