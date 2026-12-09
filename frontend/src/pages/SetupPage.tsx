import { Card, Tabs } from 'antd'
import { GrossEarningRatesTab } from './GrossEarningRatesPage'
import { DealersTab } from './DealersTab'
import { SalePeriodsTab } from './SalePeriodsTab'

/** The client's "SETUP" screen, their own Setup 1 / Setup 2 numbering.
 *
 * Tabs rather than two stacked sections: each half is a full table plus
 * an add/edit form, and stacking them would put Setup 2 well below the
 * fold. Setup 1 is the default tab, so landing on the page shows what's
 * already stored -- which was the point of the request. */
export function SetupPage() {
  return (
    <Card title="Setup">
      <Tabs
        items={[
          {
            key: 'gross-earning',
            label: 'Setup 1 — Gross Earning %',
            children: <GrossEarningRatesTab />,
          },
          {
            key: 'sale-periods',
            label: 'Setup 2 — Sale Periods',
            children: <SalePeriodsTab />,
          },
          {
            key: 'dealers',
            label: 'Setup 3 — Dealers',
            children: <DealersTab />,
          },
        ]}
      />
    </Card>
  )
}
