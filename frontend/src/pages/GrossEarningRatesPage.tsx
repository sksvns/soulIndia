import { useEffect, useState } from 'react'
import {
  Alert,
  Button,
  Card,
  DatePicker,
  Form,
  InputNumber,
  Modal,
  Select,
  Space,
  Switch,
  Table,
} from 'antd'
import { ExclamationCircleFilled } from '@ant-design/icons'
import dayjs, { type Dayjs } from 'dayjs'
import {
  applyGrossEarningRateChange,
  deleteGrossEarningRate,
  fetchGrossEarningRates,
  previewGrossEarningRateChange,
} from '../api/grossEarning'
import { useFilters } from '../filters/FilterContext'
import type { GrossEarningRate, GrossEarningRatePlan } from '../types'

const DATE_FORMAT = 'YYYY-MM-DD'

function formatPeriod(startDate: string, endDate: string | null): string {
  return `${startDate} to ${endDate ?? 'open-ended'}`
}

// Every side effect a submission causes, in one plain-language list --
// shown before anything is written whenever it would truncate/split/
// delete another period, so overriding an existing one is never silent
// (client feedback). A pure create/edit with no overlaps skips this
// and just saves directly.
function planDescription(plan: GrossEarningRatePlan): string[] {
  const lines: string[] = []
  for (const update of plan.updates) {
    lines.push(
      `${formatPeriod(update.old_start_date, update.old_end_date)} (${update.percentage}%) ` +
        `will be shortened to ${formatPeriod(update.new_start_date, update.new_end_date)}`,
    )
  }
  for (const create of plan.creates) {
    lines.push(
      `A new period ${formatPeriod(create.start_date, create.end_date)} at ${create.percentage}% ` +
        `will be created (split off from an existing period)`,
    )
  }
  for (const del of plan.deletes) {
    lines.push(
      `${formatPeriod(del.start_date, del.end_date)} (${del.percentage}%) will be removed entirely`,
    )
  }
  return lines
}

export function GrossEarningRatesPage() {
  const { brands, brandsLoading } = useFilters()
  const [brandCode, setBrandCode] = useState<string | undefined>(undefined)
  const [periods, setPeriods] = useState<GrossEarningRate[]>([])
  const [periodsLoading, setPeriodsLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [editingRateId, setEditingRateId] = useState<number | null>(null)
  const [startDate, setStartDate] = useState<Dayjs | null>(null)
  const [endDate, setEndDate] = useState<Dayjs | null>(null)
  const [openEnded, setOpenEnded] = useState(false)
  const [percentage, setPercentage] = useState<number | null>(5)

  const loadPeriods = () => {
    if (!brandCode) {
      setPeriods([])
      return
    }
    setPeriodsLoading(true)
    setError(null)
    fetchGrossEarningRates(brandCode)
      .then(setPeriods)
      .catch(() => setError('Could not load gross-earning periods for this brand.'))
      .finally(() => setPeriodsLoading(false))
  }

  useEffect(loadPeriods, [brandCode])

  const resetForm = () => {
    setEditingRateId(null)
    setStartDate(null)
    setEndDate(null)
    setOpenEnded(false)
    setPercentage(5)
  }

  const startEdit = (period: GrossEarningRate) => {
    setEditingRateId(period.rate_id)
    setStartDate(dayjs(period.start_date))
    setEndDate(period.end_date ? dayjs(period.end_date) : null)
    setOpenEnded(period.end_date === null)
    setPercentage(Number(period.percentage))
  }

  const handleDelete = (period: GrossEarningRate) => {
    Modal.confirm({
      title: 'Delete this period?',
      icon: <ExclamationCircleFilled style={{ color: '#ff4d4f' }} />,
      okText: 'Delete',
      okButtonProps: { danger: true },
      content: (
        <p>
          {formatPeriod(period.start_date, period.end_date)} ({period.percentage}%) will be
          removed. Dates it covered fall back to the default rate.
        </p>
      ),
      onOk: async () => {
        await deleteGrossEarningRate(period.rate_id)
        loadPeriods()
      },
    })
  }

  const handleSubmit = async () => {
    if (!brandCode || !startDate || (!openEnded && !endDate) || percentage === null) return
    const request = {
      brandCode,
      startDate: startDate.format(DATE_FORMAT),
      endDate: openEnded ? null : (endDate as Dayjs).format(DATE_FORMAT),
      percentage: percentage.toFixed(2),
      rateId: editingRateId,
    }

    setSaving(true)
    setError(null)
    try {
      const plan = await previewGrossEarningRateChange(request)
      const sideEffects = planDescription(plan)

      const apply = async () => {
        await applyGrossEarningRateChange(request)
        resetForm()
        loadPeriods()
      }

      if (sideEffects.length === 0) {
        await apply()
        return
      }

      Modal.confirm({
        title: 'This overrides existing periods',
        icon: <ExclamationCircleFilled style={{ color: '#faad14' }} />,
        okText: 'Override and save',
        width: 520,
        content: (
          <ul style={{ paddingLeft: 20 }}>
            {sideEffects.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        ),
        onOk: apply,
      })
    } catch {
      setError('Could not save this period.')
    } finally {
      setSaving(false)
    }
  }

  const canSubmit = brandCode && startDate && (openEnded || endDate) && percentage !== null

  return (
    <Card title="Gross Earning % by Brand">
      <Space orientation="vertical" size="large" style={{ width: '100%' }}>
        <Select
          style={{ width: 220 }}
          placeholder="Brand"
          loading={brandsLoading}
          value={brandCode}
          onChange={(v) => {
            setBrandCode(v)
            resetForm()
          }}
          options={brands.map((b) => ({ label: b.brand_name, value: b.brand_code }))}
        />

        {error && <Alert type="error" title={error} showIcon />}

        {brandCode && (
          <>
            <Table<GrossEarningRate>
              size="small"
              rowKey="rate_id"
              loading={periodsLoading}
              dataSource={periods}
              pagination={false}
              locale={{ emptyText: 'No periods yet -- every date uses the 5% default.' }}
              columns={[
                { title: 'Start date', dataIndex: 'start_date' },
                {
                  title: 'End date',
                  dataIndex: 'end_date',
                  render: (v: string | null) => v ?? 'Open-ended',
                },
                {
                  title: 'Percentage',
                  dataIndex: 'percentage',
                  render: (v: string) => `${v}%`,
                },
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

            <Card size="small" title={editingRateId ? 'Edit period' : 'Add a new period'}>
              <Form layout="inline">
                <Form.Item label="Start date">
                  <DatePicker value={startDate} onChange={setStartDate} format={DATE_FORMAT} />
                </Form.Item>
                <Form.Item label="End date">
                  <DatePicker
                    value={endDate}
                    onChange={setEndDate}
                    format={DATE_FORMAT}
                    disabled={openEnded}
                  />
                </Form.Item>
                <Form.Item label="Open-ended">
                  <Switch
                    checked={openEnded}
                    onChange={(checked) => {
                      setOpenEnded(checked)
                      if (checked) setEndDate(null)
                    }}
                  />
                </Form.Item>
                <Form.Item label="Percentage">
                  <InputNumber
                    value={percentage}
                    onChange={setPercentage}
                    min={0}
                    max={100}
                    step={0.5}
                    suffix="%"
                  />
                </Form.Item>
                <Form.Item>
                  <Space>
                    <Button type="primary" loading={saving} disabled={!canSubmit} onClick={handleSubmit}>
                      {editingRateId ? 'Save changes' : 'Add period'}
                    </Button>
                    {editingRateId && <Button onClick={resetForm}>Cancel</Button>}
                  </Space>
                </Form.Item>
              </Form>
            </Card>
          </>
        )}
      </Space>
    </Card>
  )
}
