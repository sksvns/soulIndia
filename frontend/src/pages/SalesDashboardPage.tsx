import { SalesSection } from '../components/RegisterSection'
import { TierPanel } from '../components/TierPanel'
import { UniversalFilterBar } from '../components/UniversalFilterBar'

// Dashboard > Sales: Sales to retailers with their charts and a by-retailer table (client feedback, 5 Dec). Shares the
// universal filters with the Overview and the other tier pages.
export function SalesDashboardPage() {
  return (
    <>
      <UniversalFilterBar />
      <TierPanel tier="secondary">
        <SalesSection withCharts />
      </TierPanel>
    </>
  )
}
