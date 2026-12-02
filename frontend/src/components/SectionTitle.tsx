import type { ReactNode } from 'react'
import { Typography } from 'antd'

export function SectionTitle({ children }: { children: ReactNode }) {
  return (
    <Typography.Title level={4} style={{ margin: '24px 16px 0' }}>
      {children}
    </Typography.Title>
  )
}
