import type { ReactNode } from 'react'
import { Card, Statistic, theme } from 'antd'

export interface StatItem {
  title: ReactNode
  value: ReactNode
  // Colours the figure when it is a problem to look at, e.g. units short.
  tone?: 'warning' | 'danger' | 'success'
}

// A page's headline figures as boxed cards on a responsive grid -- the
// same white-card look as the Dashboard (client feedback, 20 Dec: the
// bare numbers on Orders vs Dispatch and Returns looked basic).
export function StatGrid({ items }: { items: StatItem[] }) {
  const { token } = theme.useToken()
  const toneColor = {
    warning: token.colorWarningText,
    danger: token.colorErrorText,
    success: token.colorSuccessText,
  }
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))',
        gap: 12,
        marginBottom: 16,
      }}
    >
      {items.map((item, i) => (
        <Card key={i} size="small">
          <Statistic
            title={item.title}
            value={item.value as string}
            styles={{ content: item.tone ? { color: toneColor[item.tone] } : undefined }}
          />
        </Card>
      ))}
    </div>
  )
}
