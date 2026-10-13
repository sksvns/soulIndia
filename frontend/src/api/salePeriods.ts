import { apiClient } from './client'
import type { SalePeriod, SalePeriodName } from '../types'

export interface SalePeriodRequest {
  brandCode: string
  seasonLabel: string
  salePeriod: SalePeriodName
  startDate: string
  endDate: string
}

// brandCode omitted means every active brand's windows together -- what
// the Setup page loads on landing, before any brand is picked.
export async function fetchSalePeriods(brandCode?: string): Promise<SalePeriod[]> {
  const { data } = await apiClient.get<{ periods: SalePeriod[] }>('/masterdata/sale-periods/', {
    params: { brand_code: brandCode },
  })
  return data.periods
}

export async function createSalePeriod(request: SalePeriodRequest): Promise<SalePeriod> {
  const { data } = await apiClient.post<SalePeriod>('/masterdata/sale-periods/', {
    brand_code: request.brandCode,
    season_label: request.seasonLabel,
    sale_period: request.salePeriod,
    start_date: request.startDate,
    end_date: request.endDate,
  })
  return data
}

// brand is write-once server-side, so it is deliberately not sent here.
export async function updateSalePeriod(
  salePeriodId: number,
  request: Omit<SalePeriodRequest, 'brandCode'>,
): Promise<SalePeriod> {
  const { data } = await apiClient.patch<SalePeriod>(
    `/masterdata/sale-periods/${salePeriodId}/`,
    {
      season_label: request.seasonLabel,
      sale_period: request.salePeriod,
      start_date: request.startDate,
      end_date: request.endDate,
    },
  )
  return data
}

export async function deleteSalePeriod(salePeriodId: number): Promise<void> {
  await apiClient.delete(`/masterdata/sale-periods/${salePeriodId}/`)
}
