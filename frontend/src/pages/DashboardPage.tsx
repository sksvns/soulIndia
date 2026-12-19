import { PurchaseSection, SalesSection } from '../components/RegisterSection'
import { TertiarySection } from '../components/TertiarySection'
import { TierPanel } from '../components/TierPanel'
import { UniversalFilterBar } from '../components/UniversalFilterBar'

// The Dashboard overview (client feedback, 5 Dec): all three tiers as
// cards, no charts -- those live on each tier's own page. One panel per
// tier, in the order goods move, each in its own shade (20 Dec). Brand,
// year, month and dates are universal and apply to every panel; each
// panel's other filters sit just above its own data.
export function DashboardPage() {
  return (
    <>
      <UniversalFilterBar />
      <TierPanel tier="primary">
        <PurchaseSection />
      </TierPanel>
      <TierPanel tier="secondary">
        <SalesSection />
      </TierPanel>
      <TierPanel tier="tertiary">
        <TertiarySection />
      </TierPanel>
    </>
  )
}
