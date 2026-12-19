import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Alert, Button, Card, Descriptions, Modal, Select, Space, Table, message } from 'antd'
import { DeleteOutlined, ExclamationCircleFilled } from '@ant-design/icons'
import { isAxiosError } from 'axios'
import { fetchPurchaseFilterOptions, fetchSalesFilterOptions } from '../api/analytics'
import {
  deleteOrders,
  deleteRegisters,
  fetchOrderDeletePreview,
  fetchOrderSeasons,
  fetchRegisterDeletePreview,
  fetchRegisterMonths,
} from '../api/ingestion'
import { useFilters } from '../filters/FilterContext'
import { formatINR, formatNumber } from '../utils/format'
import type {
  MonthWithData,
  OrderDeletePreview,
  OrderSeasonWithData,
  RegisterDeletePreview,
  RegisterDeleteType,
} from '../types'

const KIND_LABEL: Record<RegisterDeleteType | 'order', string> = {
  primary_purchase: 'purchase',
  secondary_sales: 'secondary sales',
  order: 'order',
}

const errorDetail = (err: unknown, fallback: string) =>
  (isAxiosError(err) ? err.response?.data?.detail : undefined) || fallback

function confirmDelete(content: ReactNode, onOk: () => Promise<void>) {
  Modal.confirm({
    title: 'Permanently Delete This Data?',
    icon: <ExclamationCircleFilled style={{ color: '#ff4d4f' }} />,
    okText: 'Delete Permanently',
    okButtonProps: { danger: true },
    cancelText: 'Cancel',
    width: 480,
    content: (
      <div>
        {content}
        <p>It can be restored only by uploading the file again. Are you sure?</p>
      </div>
    ),
    onOk,
  })
}

/** Purchase and secondary sales registers: brand, financial year, then
 * months of bill date. Per brand -- Junior Killer and Pepe Kids are picked
 * on their own, even though Killer's and Pepe's files load them too. */
function RegisterDelete({ documentType }: { documentType: RegisterDeleteType }) {
  const { brands } = useFilters()
  const [brandCode, setBrandCode] = useState<string | undefined>(undefined)
  const [years, setYears] = useState<string[]>([])
  const [financialYear, setFinancialYear] = useState<string | undefined>(undefined)
  const [months, setMonths] = useState<MonthWithData[]>([])
  const [monthsLoading, setMonthsLoading] = useState(false)
  const [selected, setSelected] = useState<number[]>([])
  const [preview, setPreview] = useState<RegisterDeletePreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)

  useEffect(() => {
    setYears([])
    if (!brandCode) return
    const fetchOptions =
      documentType === 'primary_purchase' ? fetchPurchaseFilterOptions : fetchSalesFilterOptions
    fetchOptions(brandCode)
      .then((options) => setYears(options.financial_years))
      .catch(() => setError('Could not load years for this brand.'))
  }, [brandCode, documentType])

  const loadMonths = useCallback(() => {
    setMonths([])
    setSelected([])
    setError(null)
    if (!brandCode || !financialYear) return
    setMonthsLoading(true)
    fetchRegisterMonths(documentType, brandCode, financialYear)
      .then(setMonths)
      .catch((err) => setError(errorDetail(err, 'Could not load months for this selection.')))
      .finally(() => setMonthsLoading(false))
  }, [documentType, brandCode, financialYear])

  useEffect(loadMonths, [loadMonths])

  useEffect(() => {
    setPreview(null)
    if (!brandCode || !financialYear || selected.length === 0) return
    let cancelled = false
    fetchRegisterDeletePreview(documentType, brandCode, financialYear, selected)
      .then((data) => {
        if (!cancelled) setPreview(data)
      })
      .catch((err) => {
        if (!cancelled) setError(errorDetail(err, 'Could not load a preview.'))
      })
    return () => {
      cancelled = true
    }
  }, [documentType, brandCode, financialYear, selected])

  const monthNames = months.filter((m) => selected.includes(m.month_no)).map((m) => m.month_name)

  const handleDelete = () => {
    if (!brandCode || !financialYear || !preview) return
    confirmDelete(
      <p>
        This will permanently delete <strong>{formatNumber(preview.row_count)}</strong>{' '}
        {KIND_LABEL[documentType]} line(s) on <strong>{formatNumber(preview.bill_count)}</strong>{' '}
        bill(s) for <strong>{brandCode}</strong>, FY <strong>{financialYear}</strong>,{' '}
        <strong>{monthNames.join(', ')}</strong>, returns included.
      </p>,
      async () => {
        setDeleting(true)
        try {
          const result = await deleteRegisters(documentType, brandCode, financialYear, selected)
          message.success(`Deleted ${formatNumber(result.deleted_count)} line(s).`)
          loadMonths()
        } catch (err) {
          message.error(errorDetail(err, 'Delete failed.'))
        } finally {
          setDeleting(false)
        }
      },
    )
  }

  return (
    <Space orientation="vertical" size="large" style={{ width: '100%' }}>
      <Space wrap>
        <Select
          style={{ width: 200 }}
          placeholder="Brand"
          value={brandCode}
          onChange={(v) => {
            setBrandCode(v)
            setFinancialYear(undefined)
          }}
          options={brands.map((b) => ({ label: b.brand_name, value: b.brand_code }))}
        />
        <Select
          style={{ width: 160 }}
          placeholder="Financial Year"
          value={financialYear}
          onChange={setFinancialYear}
          disabled={!brandCode}
          options={years.map((fy) => ({ label: fy, value: fy }))}
        />
      </Space>

      {error && <Alert type="error" title={error} showIcon />}

      {financialYear && (
        <Table<MonthWithData>
          size="small"
          loading={monthsLoading}
          dataSource={months}
          rowKey="month_no"
          pagination={false}
          locale={{ emptyText: 'No data for this brand and year.' }}
          rowSelection={{
            selectedRowKeys: selected,
            onChange: (keys) => setSelected(keys as number[]),
          }}
          columns={[
            { title: 'Month (by Bill Date)', dataIndex: 'month_name' },
            {
              title: 'Lines',
              dataIndex: 'row_count',
              align: 'right',
              render: (v: number) => formatNumber(v),
            },
            {
              title: 'Quantity (Net of Returns)',
              dataIndex: 'quantity',
              align: 'right',
              render: (v: number) => formatNumber(v),
            },
          ]}
        />
      )}

      {preview && (
        <Card size="small" title="What This Will Delete">
          <Descriptions column={1} size="small">
            <Descriptions.Item label="Months">{monthNames.join(', ')}</Descriptions.Item>
            <Descriptions.Item label="Lines">{formatNumber(preview.row_count)}</Descriptions.Item>
            <Descriptions.Item label="Bills">{formatNumber(preview.bill_count)}</Descriptions.Item>
            <Descriptions.Item
              label={documentType === 'primary_purchase' ? 'Suppliers' : 'Retailers'}
            >
              {formatNumber(preview.party_count)}
            </Descriptions.Item>
            <Descriptions.Item label="Net Value">
              {preview.total_net_value !== null ? formatINR(Number(preview.total_net_value)) : '--'}
            </Descriptions.Item>
            <Descriptions.Item label="Bill Dates">
              {preview.min_date && preview.max_date
                ? `${preview.min_date} to ${preview.max_date}`
                : '--'}
            </Descriptions.Item>
          </Descriptions>
        </Card>
      )}

      <Button
        danger
        type="primary"
        icon={<DeleteOutlined />}
        disabled={!preview || preview.row_count === 0}
        loading={deleting}
        onClick={handleDelete}
      >
        Delete
      </Button>
    </Space>
  )
}

/** Order sheets: brand, then the season -- the unit an order sheet is
 * loaded and replaced in. */
function OrderDelete() {
  const { brands } = useFilters()
  const [brandCode, setBrandCode] = useState<string | undefined>(undefined)
  const [seasons, setSeasons] = useState<OrderSeasonWithData[]>([])
  const [season, setSeason] = useState<string | undefined>(undefined)
  const [preview, setPreview] = useState<OrderDeletePreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)

  const loadSeasons = useCallback(() => {
    setSeasons([])
    setSeason(undefined)
    setError(null)
    if (!brandCode) return
    fetchOrderSeasons(brandCode)
      .then(setSeasons)
      .catch((err) => setError(errorDetail(err, 'Could not load seasons for this brand.')))
  }, [brandCode])

  useEffect(loadSeasons, [loadSeasons])

  useEffect(() => {
    setPreview(null)
    if (!brandCode || !season) return
    let cancelled = false
    fetchOrderDeletePreview(brandCode, season)
      .then((data) => {
        if (!cancelled) setPreview(data)
      })
      .catch((err) => {
        if (!cancelled) setError(errorDetail(err, 'Could not load a preview.'))
      })
    return () => {
      cancelled = true
    }
  }, [brandCode, season])

  const handleDelete = () => {
    if (!brandCode || !season || !preview) return
    confirmDelete(
      <p>
        This will permanently delete <strong>{formatNumber(preview.row_count)}</strong> order
        line(s) ({formatNumber(Number(preview.quantity ?? 0))} units) for{' '}
        <strong>{brandCode}</strong>, season <strong>{season}</strong>.
      </p>,
      async () => {
        setDeleting(true)
        try {
          const result = await deleteOrders(brandCode, season)
          message.success(`Deleted ${formatNumber(result.deleted_count)} order line(s).`)
          loadSeasons()
        } catch (err) {
          message.error(errorDetail(err, 'Delete failed.'))
        } finally {
          setDeleting(false)
        }
      },
    )
  }

  return (
    <Space orientation="vertical" size="large" style={{ width: '100%' }}>
      <Space wrap>
        <Select
          style={{ width: 200 }}
          placeholder="Brand"
          value={brandCode}
          onChange={setBrandCode}
          options={brands.map((b) => ({ label: b.brand_name, value: b.brand_code }))}
        />
        <Select
          style={{ width: 240 }}
          placeholder={brandCode && seasons.length === 0 ? 'No orders loaded' : 'Season'}
          value={season}
          onChange={setSeason}
          disabled={!brandCode || seasons.length === 0}
          options={seasons.map((s) => ({
            label: `${s.season} — ${formatNumber(s.row_count)} lines, ${formatNumber(s.quantity)} units`,
            value: s.season,
          }))}
        />
      </Space>

      {error && <Alert type="error" title={error} showIcon />}

      {preview && (
        <Card size="small" title="What This Will Delete">
          <Descriptions column={1} size="small">
            <Descriptions.Item label="Season">{preview.season}</Descriptions.Item>
            <Descriptions.Item label="Order Lines">
              {formatNumber(preview.row_count)}
            </Descriptions.Item>
            <Descriptions.Item label="Units">
              {formatNumber(Number(preview.quantity ?? 0))}
            </Descriptions.Item>
            <Descriptions.Item label="Retailers">
              {formatNumber(preview.party_count)}
            </Descriptions.Item>
            <Descriptions.Item label="MRP Value">
              {preview.total_mrp_value !== null ? formatINR(Number(preview.total_mrp_value)) : '--'}
            </Descriptions.Item>
          </Descriptions>
        </Card>
      )}

      <Button
        danger
        type="primary"
        icon={<DeleteOutlined />}
        disabled={!preview || preview.row_count === 0}
        loading={deleting}
        onClick={handleDelete}
      >
        Delete
      </Button>
    </Space>
  )
}

export function RegisterDeletePanel({ kind }: { kind: RegisterDeleteType | 'order' }) {
  return (
    <Space orientation="vertical" size="large" style={{ width: '100%' }}>
      <Alert
        type="warning"
        showIcon
        title={
          kind === 'order'
            ? "This permanently removes the selected brand's orders for one season. Re-uploading the order sheet restores them."
            : `This permanently removes the selected brand's ${KIND_LABEL[kind]} lines, returns included, for the selected month(s). Re-uploading the register restores them.`
        }
      />
      {kind === 'order' ? <OrderDelete /> : <RegisterDelete key={kind} documentType={kind} />}
    </Space>
  )
}
