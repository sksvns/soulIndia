import { PurchaseSection } from '../components/RegisterSection'
import { TierPanel } from '../components/TierPanel'
import { UniversalFilterBar } from '../components/UniversalFilterBar'

// Dashboard > Purchase: Purchases with their charts and a by-category table (client feedback, 5 Dec). Shares the
// universal filters with the Overview and the other tier pages.
export function PurchaseDashboardPage() {
  return (
    <>
      <UniversalFilterBar />
      <TierPanel tier="primary">
        <PurchaseSection withCharts />
      </TierPanel>
    </>
  )
}
