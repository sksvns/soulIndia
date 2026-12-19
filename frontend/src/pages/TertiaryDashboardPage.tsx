import { TertiarySection } from '../components/TertiarySection'
import { TierPanel } from '../components/TierPanel'
import { UniversalFilterBar } from '../components/UniversalFilterBar'

// Sell-through with its charts: what the Dashboard was before the
// overview took its place (client feedback, 5 Dec). Shares the universal
// filters with the overview, so moving between them keeps the selection.
export function TertiaryDashboardPage() {
  return (
    <>
      <UniversalFilterBar />
      <TierPanel tier="tertiary">
        <TertiarySection withCharts />
      </TierPanel>
    </>
  )
}
