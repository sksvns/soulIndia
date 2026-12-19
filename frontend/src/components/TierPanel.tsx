import type { ReactNode } from 'react'
import { Space, Typography, theme } from 'antd'
import { InboxOutlined, ShopOutlined, ShoppingOutlined } from '@ant-design/icons'

export type Tier = 'primary' | 'secondary' | 'tertiary'

const TIER_TEXT: Record<Tier, { title: string; subtitle: string; icon: ReactNode }> = {
  primary: {
    title: 'Primary — Purchases',
    subtitle: 'Brand to Soul India',
    icon: <InboxOutlined />,
  },
  secondary: {
    title: 'Secondary — Sales',
    subtitle: 'Soul India to Retailers',
    icon: <ShopOutlined />,
  },
  tertiary: {
    title: 'Tertiary — Sell-Through',
    subtitle: 'Retailers to Consumers',
    icon: <ShoppingOutlined />,
  },
}

// One tier of the Dashboard in its own tinted panel (client feedback,
// 20 Dec: the three kinds of data should be told apart at a glance). Each
// tier keeps one colour family everywhere it appears -- the Overview and
// its own page -- drawn from antd's preset palette so the shades stay in
// step with the theme. The cards inside stay white and read as cards on
// the tint.
export function TierPanel({ tier, children }: { tier: Tier; children: ReactNode }) {
  const { token } = theme.useToken()
  const palette = {
    primary: { background: token.blue1, border: token.blue3, accent: token.blue6 },
    secondary: { background: token.green1, border: token.green3, accent: token.green6 },
    tertiary: { background: token.purple1, border: token.purple3, accent: token.purple6 },
  }[tier]
  const text = TIER_TEXT[tier]

  return (
    <section
      style={{
        background: palette.background,
        border: `1px solid ${palette.border}`,
        borderLeft: `4px solid ${palette.accent}`,
        borderRadius: token.borderRadiusLG,
        padding: 16,
        marginTop: 16,
      }}
    >
      <Space align="baseline" size="small" wrap>
        <span style={{ color: palette.accent, fontSize: 18 }}>{text.icon}</span>
        <Typography.Title level={4} style={{ margin: 0 }}>
          {text.title}
        </Typography.Title>
        <Typography.Text type="secondary">{text.subtitle}</Typography.Text>
      </Space>
      {children}
    </section>
  )
}
