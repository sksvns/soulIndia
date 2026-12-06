import { PurchaseSection, SalesSection } from '../components/RegisterSection'
import { SectionTitle } from '../components/SectionTitle'
import { TertiarySection } from '../components/TertiarySection'
import { UniversalFilterBar } from '../components/UniversalFilterBar'

// The Dashboard overview (client feedback, 5 Dec): all three tiers as
// cards, no charts -- those live on each tier's own page. One section per
// tier, in the order goods move. Brand, year, month and dates are
// universal and apply to every section; each section's other filters sit
// just above its own data.
export function DashboardPage() {
  return (
    <>
      <UniversalFilterBar />

      <SectionTitle>Purchases · brand to Soul India</SectionTitle>
      <PurchaseSection />

      <SectionTitle>Sales · Soul India to retailer</SectionTitle>
      <SalesSection />

      <SectionTitle>Sell-through · retailer to consumer</SectionTitle>
      <TertiarySection />
    </>
  )
}
