import { Table, Typography } from 'antd'
import type { UploadErrorGroup } from '../types'

// What was wrong with an upload, the way the person fixing the file sees
// it: their own column heading and the Excel row numbers (client, 23 Dec:
// "kuch error aaye to actual error do so that he can fix and reupload").
// The downloadable report has every row; this is the summary.
export function UploadErrorList({
  groups,
  total,
}: {
  groups: UploadErrorGroup[]
  total: number
}) {
  if (!groups.length) return null
  const sheet = groups.find((g) => g.sheet)?.sheet
  const shown = groups.reduce((sum, g) => sum + g.count, 0)

  return (
    <div style={{ marginTop: 16 }}>
      <Typography.Title level={5} style={{ marginTop: 0 }}>
        What to Fix{sheet ? ` — Sheet “${sheet}”` : ''}
      </Typography.Title>
      <Table
        size="small"
        pagination={false}
        rowKey={(g) => `${g.column}|${g.problem}`}
        dataSource={groups}
        scroll={{ x: true }}
        columns={[
          {
            title: 'Column',
            dataIndex: 'column',
            render: (column: string) => <Typography.Text strong>{column}</Typography.Text>,
          },
          {
            title: 'Problem',
            dataIndex: 'problem',
            render: (problem: string, g) => (
              <>
                <Typography.Text type="danger">{problem}</Typography.Text>
                {g.values.length > 0 && (
                  <div>
                    <Typography.Text type="secondary">
                      Values: {g.values.join(', ')}
                    </Typography.Text>
                  </div>
                )}
              </>
            ),
          },
          {
            title: 'Rows',
            dataIndex: 'count',
            align: 'right',
            render: (count: number) => count.toLocaleString('en-IN'),
          },
          {
            title: 'Excel Rows',
            dataIndex: 'rows',
            render: (rows: number[], g) =>
              rows.length === 0
                ? 'Whole file'
                : rows.join(', ') + (g.count > rows.length ? ', …' : ''),
          },
        ]}
      />
      {total > shown && (
        <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
          Showing {shown.toLocaleString('en-IN')} of {total.toLocaleString('en-IN')} problems —
          download the error report for every row.
        </Typography.Paragraph>
      )}
    </div>
  )
}
