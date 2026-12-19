import { useEffect, useState } from 'react'
import {
  Alert,
  Button,
  Card,
  Col,
  DatePicker,
  Form,
  Input,
  Modal,
  Row,
  Select,
  Space,
  Table,
} from 'antd'
import { ExclamationCircleFilled } from '@ant-design/icons'
import dayjs, { type Dayjs } from 'dayjs'
import {
  createSalePeriod,
  deleteSalePeriod,
  fetchSalePeriods,
  updateSalePeriod,
} from '../api/salePeriods'
import { useFilters } from '../filters/FilterContext'
import type { SalePeriod, SalePeriodName } from '../types'

const DATE_FORMAT = 'YYYY-MM-DD'

const SALE_PERIOD_OPTIONS: { label: string; value: SalePeriodName }[] = [
  { label: 'ATV', value: 'ATV' },
  { label: 'EOSS', value: 'EOSS' },
  { label: 'FRESH', value: 'FRESH' },
]

// The client's rule, verbatim: "Add Season (Free form Text, will always
// be 4 chars long)". Free-form, so no character restriction -- only the
// length, matched by the database CheckConstraint behind it.
const SEASON_LENGTH = 4

/** Setup 2 -- the per-brand selling windows the Dashboard's
 * Season > Sale Period filter reads.
 *
 * Deliberately simpler than Setup 1: windows are allowed to overlap, so
 * saving one has no side effects on any other and there is nothing to
 * preview or confirm. */
export function SalePeriodsTab() {
  const { brands, brandsLoading } = useFilters()
  // Same split as Setup 1: filterBrand narrows the table and defaults to
  // every brand, formBrandCode is what the form writes to.
  const [filterBrand, setFilterBrand] = useState<string | undefined>(undefined)
  const [formBrandCode, setFormBrandCode] = useState<string | undefined>(undefined)
  const [periods, setPeriods] = useState<SalePeriod[]>([])
  const [periodsLoading, setPeriodsLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const [editingId, setEditingId] = useState<number | null>(null)
  const [seasonLabel, setSeasonLabel] = useState('')
  const [salePeriod, setSalePeriod] = useState<SalePeriodName | undefined>(undefined)
  const [startDate, setStartDate] = useState<Dayjs | null>(null)
  const [endDate, setEndDate] = useState<Dayjs | null>(null)

  const loadPeriods = () => {
    setPeriodsLoading(true)
    setError(null)
    fetchSalePeriods(filterBrand)
      .then(setPeriods)
      .catch(() => setError('Could not load the stored sale periods.'))
      .finally(() => setPeriodsLoading(false))
  }

  useEffect(loadPeriods, [filterBrand])

  const resetForm = () => {
    setEditingId(null)
    setFormBrandCode(undefined)
    setSeasonLabel('')
    setSalePeriod(undefined)
    setStartDate(null)
    setEndDate(null)
  }

  const startEdit = (period: SalePeriod) => {
    setEditingId(period.sale_period_id)
    setFormBrandCode(period.brand_code)
    setSeasonLabel(period.season_label)
    setSalePeriod(period.sale_period)
    setStartDate(dayjs(period.start_date))
    setEndDate(dayjs(period.end_date))
  }

  const handleDelete = (period: SalePeriod) => {
    Modal.confirm({
      title: 'Delete This Sale Period?',
      icon: <ExclamationCircleFilled style={{ color: '#ff4d4f' }} />,
      okText: 'Delete',
      okButtonProps: { danger: true },
      content: (
        <p>
          {period.brand_code} {period.season_label} / {period.sale_period} (
          {period.start_date} to {period.end_date}) will be removed. The Dashboard will stop
          offering it as a filter.
        </p>
      ),
      onOk: async () => {
        await deleteSalePeriod(period.sale_period_id)
        loadPeriods()
      },
    })
  }

  const canSubmit =
    formBrandCode &&
    seasonLabel.trim().length === SEASON_LENGTH &&
    salePeriod &&
    startDate &&
    endDate

  const handleSubmit = async () => {
    if (!canSubmit) return
    setSaving(true)
    setError(null)
    try {
      const shared = {
        seasonLabel: seasonLabel.trim().toUpperCase(),
        salePeriod: salePeriod as SalePeriodName,
        startDate: (startDate as Dayjs).format(DATE_FORMAT),
        endDate: (endDate as Dayjs).format(DATE_FORMAT),
      }
      if (editingId === null) {
        await createSalePeriod({ brandCode: formBrandCode as string, ...shared })
      } else {
        await updateSalePeriod(editingId, shared)
      }
      resetForm()
      loadPeriods()
    } catch {
      setError('Could not save this sale period.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Space orientation="vertical" size="large" style={{ width: '100%' }}>
      <Select
        style={{ width: 220 }}
        placeholder="All Brands"
        allowClear
        loading={brandsLoading}
        value={filterBrand}
        onChange={setFilterBrand}
        options={brands.map((b) => ({ label: b.brand_name, value: b.brand_code }))}
      />

      {error && <Alert type="error" title={error} showIcon />}

      <Table<SalePeriod>
        size="small"
        rowKey="sale_period_id"
        loading={periodsLoading}
        dataSource={periods}
        pagination={false}
        locale={{
          emptyText: 'No sale periods yet -- the Dashboard filter stays empty until one is added.',
        }}
        columns={[
          { title: 'Brand', dataIndex: 'brand_code' },
          { title: 'Season', dataIndex: 'season_label' },
          { title: 'Sale Period', dataIndex: 'sale_period' },
          { title: 'Start Date', dataIndex: 'start_date' },
          { title: 'End Date', dataIndex: 'end_date' },
          {
            title: '',
            key: 'actions',
            render: (_, period) => (
              <Space>
                <Button size="small" onClick={() => startEdit(period)}>
                  Edit
                </Button>
                <Button size="small" danger onClick={() => handleDelete(period)}>
                  Delete
                </Button>
              </Space>
            ),
          },
        ]}
      />

      <Card size="small" title={editingId ? 'Edit sale period' : 'Add a sale period'}>
        {/* The same grid as Setup 1, labels above: which window, then its
            dates. Stacks to one column on a narrow screen. */}
        <Form layout="vertical">
          <Row gutter={16}>
            <Col xs={24} md={8}>
              <Form.Item label="Brand">
                <Select
                  style={{ width: '100%' }}
                  placeholder="Brand"
                  loading={brandsLoading}
                  value={formBrandCode}
                  onChange={setFormBrandCode}
                  // Write-once server-side: moving a window to another brand
                  // is a delete-and-recreate, not an edit.
                  disabled={editingId !== null}
                  options={brands.map((b) => ({ label: b.brand_name, value: b.brand_code }))}
                />
              </Form.Item>
            </Col>
            <Col xs={12} md={8}>
              <Form.Item label="Sale Period">
                <Select
                  style={{ width: '100%' }}
                  placeholder="Sale Period"
                  value={salePeriod}
                  onChange={setSalePeriod}
                  options={SALE_PERIOD_OPTIONS}
                />
              </Form.Item>
            </Col>
            <Col xs={12} md={8}>
              <Form.Item
                label="Season"
                validateStatus={
                  seasonLabel.length > 0 && seasonLabel.trim().length !== SEASON_LENGTH
                    ? 'error'
                    : undefined
                }
                help={
                  seasonLabel.length > 0 && seasonLabel.trim().length !== SEASON_LENGTH
                    ? 'Exactly 4 characters'
                    : undefined
                }
              >
                <Input
                  style={{ width: '100%' }}
                  placeholder="SS26"
                  maxLength={SEASON_LENGTH}
                  value={seasonLabel}
                  onChange={(e) => setSeasonLabel(e.target.value.toUpperCase())}
                />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col xs={12} md={8}>
              <Form.Item label="Start Date">
                <DatePicker
                  style={{ width: '100%' }}
                  value={startDate}
                  onChange={setStartDate}
                  format={DATE_FORMAT}
                />
              </Form.Item>
            </Col>
            <Col xs={12} md={8}>
              <Form.Item label="End Date">
                <DatePicker
                  style={{ width: '100%' }}
                  value={endDate}
                  onChange={setEndDate}
                  format={DATE_FORMAT}
                />
              </Form.Item>
            </Col>
          </Row>
          <Space>
            <Button type="primary" loading={saving} disabled={!canSubmit} onClick={handleSubmit}>
              {editingId ? 'Save changes' : 'Add sale period'}
            </Button>
            {editingId && <Button onClick={resetForm}>Cancel</Button>}
          </Space>
        </Form>
      </Card>
    </Space>
  )
}
