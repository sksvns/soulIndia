import { useCallback, useEffect, useState } from 'react'
import {
  Alert,
  Badge,
  Button,
  Card,
  Collapse,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  Upload,
  message,
} from 'antd'
import { PlusOutlined, UploadOutlined } from '@ant-design/icons'
import { isAxiosError } from 'axios'
import {
  createDealer,
  deleteDealer,
  fetchDealers,
  fetchUnlistedRetailers,
  importDealers,
  updateDealer,
} from '../api/dealers'
import { useFilters } from '../filters/FilterContext'
import { formatNumber } from '../utils/format'
import type {
  Brand,
  BusinessType,
  Dealer,
  DealerImportResult,
  DealerInput,
  UnlistedRetailer,
} from '../types'

const BUSINESS_TYPES: BusinessType[] = ['SIS', 'MBO', 'TOI']
const PAGE_SIZE = 20

// The "billed but not on the dealer list" section, hidden for now (client,
// 20 Dec). The endpoint stays; flip this to bring the section back.
const SHOW_UNLISTED_RETAILERS = false

// The form's shape: one business-type field per brand, flattened from
// DealerInput.brand_types so each is a plain Select.
type DealerFormValues = Omit<DealerInput, 'brand_types'> & {
  types: Record<string, BusinessType | undefined>
}

const blankToNull = (v: string | null | undefined) => (v && v.trim() ? v.trim() : null)

function toInput(values: DealerFormValues): DealerInput {
  return {
    name: values.name.trim(),
    erp_name: blankToNull(values.erp_name),
    city: blankToNull(values.city),
    mobile: blankToNull(values.mobile),
    gst_no: blankToNull(values.gst_no),
    address: blankToNull(values.address),
    dealer_code: blankToNull(values.dealer_code),
    brand_types: Object.entries(values.types ?? {})
      .filter((entry): entry is [string, BusinessType] => Boolean(entry[1]))
      .map(([brand_code, business_type]) => ({ brand_code, business_type })),
  }
}

function toFormValues(dealer: Partial<Dealer>): Partial<DealerFormValues> {
  return {
    ...dealer,
    types: Object.fromEntries(
      (dealer.brand_types ?? []).map((t) => [t.brand_code, t.business_type]),
    ),
  }
}

interface DealerFormModalProps {
  brands: Brand[]
  // undefined: closed. dealer_id absent: adding (possibly prefilled).
  dealer: Partial<Dealer> | undefined
  onClose: () => void
  onSaved: () => void
}

function DealerFormModal({ brands, dealer, onClose, onSaved }: DealerFormModalProps) {
  const [form] = Form.useForm<DealerFormValues>()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (dealer) {
      form.resetFields()
      form.setFieldsValue(toFormValues(dealer))
      setError(null)
    }
  }, [dealer, form])

  const submit = async () => {
    const values = await form.validateFields()
    setSaving(true)
    setError(null)
    try {
      if (dealer?.dealer_id) {
        await updateDealer(dealer.dealer_id, toInput(values))
      } else {
        await createDealer(toInput(values))
      }
      onSaved()
    } catch (err) {
      // Field errors from the server (a duplicate name, say) go on the
      // field; anything else above the form.
      const data = isAxiosError(err) ? err.response?.data : undefined
      const fieldNames = ['name', 'erp_name', 'city', 'mobile', 'gst_no', 'address', 'dealer_code']
      const fieldErrors = data
        ? fieldNames
            .filter((name) => data[name])
            .map((name) => ({ name, errors: [String(data[name])] }))
        : []
      if (fieldErrors.length > 0) {
        form.setFields(fieldErrors as Parameters<typeof form.setFields>[0])
      } else {
        setError(data?.brand_types ? String(data.brand_types) : 'Could not save the dealer.')
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={dealer !== undefined}
      title={dealer?.dealer_id ? 'Edit dealer' : 'Add dealer'}
      okText="Save"
      confirmLoading={saving}
      onOk={submit}
      onCancel={onClose}
      destroyOnHidden
      width={640}
    >
      {error && <Alert type="error" title={error} showIcon style={{ marginBottom: 16 }} />}
      <Form form={form} layout="vertical" requiredMark="optional">
        <Form.Item
          name="name"
          label="Dealer Name"
          rules={[{ required: true, whitespace: true, message: 'Name is required.' }]}
        >
          <Input />
        </Form.Item>
        <Form.Item
          name="erp_name"
          label="Name in the ERP"
          extra="As it appears on bills. Links the dealer to the sales register; leave blank if it is the same as the dealer name."
        >
          <Input />
        </Form.Item>
        <Space wrap style={{ width: '100%' }} size="middle">
          <Form.Item name="city" label="City / Town">
            <Input style={{ width: 180 }} />
          </Form.Item>
          <Form.Item name="mobile" label="Mobile">
            <Input style={{ width: 160 }} />
          </Form.Item>
          <Form.Item name="gst_no" label="GST no.">
            <Input style={{ width: 180 }} />
          </Form.Item>
          <Form.Item name="dealer_code" label="Dealer Code">
            <Input style={{ width: 140 }} />
          </Form.Item>
        </Space>
        <Form.Item name="address" label="Address">
          <Input.TextArea rows={2} />
        </Form.Item>
        <Typography.Text strong>Business type by brand</Typography.Text>
        <Space wrap style={{ width: '100%', marginTop: 8 }} size="middle">
          {brands.map((brand) => (
            <Form.Item
              key={brand.brand_code}
              name={['types', brand.brand_code]}
              label={brand.brand_name}
            >
              <Select
                style={{ width: 130 }}
                allowClear
                placeholder="Not Carried"
                options={BUSINESS_TYPES.map((t) => ({ label: t, value: t }))}
              />
            </Form.Item>
          ))}
        </Space>
      </Form>
    </Modal>
  )
}

function ImportResultModal({
  result,
  onClose,
}: {
  result: DealerImportResult | null
  onClose: () => void
}) {
  return (
    <Modal
      open={result !== null}
      title="Dealer List Imported"
      onOk={onClose}
      onCancel={onClose}
      footer={null}
    >
      {result && (
        <Space orientation="vertical" style={{ width: '100%' }}>
          <Typography.Text>
            {result.created} added · {result.updated} updated · {result.unchanged} unchanged
          </Typography.Text>
          {result.rejected.length > 0 && (
            <Alert
              type="warning"
              showIcon
              title={`${result.rejected.length} row(s) not imported`}
              description={
                <ul style={{ margin: 0, paddingLeft: 16 }}>
                  {result.rejected.map((r) => (
                    <li key={r.row}>
                      Row {r.row}: {r.reason}
                    </li>
                  ))}
                </ul>
              }
            />
          )}
        </Space>
      )}
    </Modal>
  )
}

/** Setup 3 -- the dealer master (client request, 5 Dec). The client's
 * list is uploaded once and kept up to date here. Only the name is
 * mandatory. Retailers the sales register bills who are not on the list
 * are shown below it, one click from being added. */
export function DealersTab() {
  const { brands } = useFilters()
  const [search, setSearch] = useState('')
  const [brandCode, setBrandCode] = useState<string | undefined>(undefined)
  const [businessType, setBusinessType] = useState<string | undefined>(undefined)
  const [page, setPage] = useState(1)

  const [dealers, setDealers] = useState<Dealer[]>([])
  const [count, setCount] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [unlisted, setUnlisted] = useState<UnlistedRetailer[]>([])

  const [editing, setEditing] = useState<Partial<Dealer> | undefined>(undefined)
  const [importing, setImporting] = useState(false)
  const [importResult, setImportResult] = useState<DealerImportResult | null>(null)

  const brandName = (code: string) => brands.find((b) => b.brand_code === code)?.brand_name ?? code

  const load = useCallback(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    fetchDealers({ search, brandCode, businessType, page, pageSize: PAGE_SIZE })
      .then((data) => {
        if (cancelled) return
        setDealers(data.results)
        setCount(data.count)
      })
      .catch(() => {
        if (!cancelled) setError('Could not load the dealer list.')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    if (SHOW_UNLISTED_RETAILERS) {
      fetchUnlistedRetailers()
        .then((rows) => {
          if (!cancelled) setUnlisted(rows)
        })
        .catch(() => undefined)
    }
    return () => {
      cancelled = true
    }
  }, [search, brandCode, businessType, page])

  useEffect(() => load(), [load])

  const handleImport = async (file: File) => {
    setImporting(true)
    try {
      setImportResult(await importDealers(file))
      setPage(1)
      load()
    } catch (err) {
      const detail = isAxiosError(err) ? err.response?.data?.detail : undefined
      Modal.error({ title: 'Could Not Import the Dealer List', content: detail ?? String(err) })
    } finally {
      setImporting(false)
    }
  }

  return (
    <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
      <Space wrap>
        <Input.Search
          allowClear
          placeholder="Search name, city, mobile, code"
          style={{ width: 280 }}
          onSearch={(value) => {
            setSearch(value.trim())
            setPage(1)
          }}
        />
        <Select
          style={{ width: 170 }}
          allowClear
          placeholder="Brand"
          value={brandCode}
          onChange={(v) => {
            setBrandCode(v)
            setPage(1)
          }}
          options={brands.map((b) => ({ label: b.brand_name, value: b.brand_code }))}
        />
        <Select
          style={{ width: 150 }}
          allowClear
          placeholder="Business Type"
          value={businessType}
          onChange={(v) => {
            setBusinessType(v)
            setPage(1)
          }}
          options={BUSINESS_TYPES.map((t) => ({ label: t, value: t }))}
        />
        <Upload
          accept=".xlsx"
          showUploadList={false}
          beforeUpload={(file) => {
            handleImport(file)
            return false
          }}
        >
          <Button icon={<UploadOutlined />} loading={importing}>
            Upload dealer list
          </Button>
        </Upload>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing({})}>
          Add dealer
        </Button>
      </Space>

      {error && <Alert type="error" title={error} showIcon />}

      <Table<Dealer>
        rowKey="dealer_id"
        size="small"
        loading={loading}
        dataSource={dealers}
        scroll={{ x: true }}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total: count,
          showSizeChanger: false,
          showTotal: (total) => `${formatNumber(total)} dealers`,
          onChange: setPage,
        }}
        columns={[
          {
            title: 'Dealer',
            dataIndex: 'name',
            render: (name: string, dealer) => (
              <Space orientation="vertical" size={0}>
                <Typography.Text>{name}</Typography.Text>
                {dealer.erp_name && dealer.erp_name !== name && (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    ERP: {dealer.erp_name}
                  </Typography.Text>
                )}
              </Space>
            ),
          },
          { title: 'City / Town', dataIndex: 'city', render: (v) => v ?? '—' },
          { title: 'Mobile', dataIndex: 'mobile', render: (v) => v ?? '—' },
          { title: 'GST no.', dataIndex: 'gst_no', render: (v) => v ?? '—' },
          { title: 'Code', dataIndex: 'dealer_code', render: (v) => v ?? '—' },
          {
            title: 'Business Type',
            dataIndex: 'brand_types',
            render: (types: Dealer['brand_types']) =>
              types.length === 0
                ? '—'
                : types.map((t) => (
                    <Tag
                      key={t.brand_code}
                      color={t.business_type.includes('SIS') ? 'purple' : undefined}
                    >
                      {brandName(t.brand_code)}: {t.business_type}
                    </Tag>
                  )),
          },
          {
            title: '',
            key: 'edit',
            render: (_, dealer) => (
              <Space size={0}>
                <Button type="link" onClick={() => setEditing(dealer)}>
                  Edit
                </Button>
                {/* Removing duplicates (client, 20 Dec). */}
                <Popconfirm
                  title={`Delete ${dealer.name}?`}
                  description="Its business types go with it. Re-importing a list that still has this dealer brings it back."
                  okText="Delete"
                  okButtonProps={{ danger: true }}
                  onConfirm={async () => {
                    try {
                      await deleteDealer(dealer.dealer_id)
                      message.success(`Deleted ${dealer.name}.`)
                      load()
                    } catch {
                      message.error('Could not delete the dealer.')
                    }
                  }}
                >
                  <Button type="link" danger>
                    Delete
                  </Button>
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />

      {SHOW_UNLISTED_RETAILERS && unlisted.length > 0 && (
        <Collapse
          items={[
            {
              key: 'unlisted',
              label: (
                <Space>
                  Billed in the sales register but not on the dealer list
                  <Badge count={unlisted.length} overflowCount={999} />
                </Space>
              ),
              children: (
                <Card size="small" variant="borderless">
                  <Typography.Paragraph type="secondary">
                    Their sales are loaded and counted; they show as “Not in dealer list” in the
                    Sales section's Business Type filter until added here.
                  </Typography.Paragraph>
                  <Table<UnlistedRetailer>
                    rowKey="party_name"
                    size="small"
                    dataSource={unlisted}
                    pagination={{ pageSize: 10, hideOnSinglePage: true }}
                    columns={[
                      { title: 'Retailer (as Billed)', dataIndex: 'party_name' },
                      { title: 'City', dataIndex: 'city', render: (v) => v ?? '—' },
                      {
                        title: 'Brands',
                        dataIndex: 'brands',
                        render: (codes: string[]) => codes.map(brandName).join(', '),
                      },
                      {
                        title: 'Units Sold',
                        dataIndex: 'quantity',
                        align: 'right',
                        render: (v: number) => formatNumber(Number(v)),
                      },
                      {
                        title: '',
                        key: 'add',
                        render: (_, row) => (
                          <Button
                            type="link"
                            onClick={() =>
                              setEditing({
                                name: row.party_name,
                                erp_name: row.party_name,
                                city: row.city,
                              })
                            }
                          >
                            Add as dealer
                          </Button>
                        ),
                      },
                    ]}
                  />
                </Card>
              ),
            },
          ]}
        />
      )}

      <DealerFormModal
        brands={brands}
        dealer={editing}
        onClose={() => setEditing(undefined)}
        onSaved={() => {
          setEditing(undefined)
          load()
        }}
      />
      <ImportResultModal result={importResult} onClose={() => setImportResult(null)} />
    </Space>
  )
}
