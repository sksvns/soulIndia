import { apiClient } from './client'
import type { GrossEarningBasis, GrossEarningRate, GrossEarningRatePlan } from '../types'

export interface GrossEarningRateChangeRequest {
  brandCode: string
  startDate: string
  endDate: string | null
  percentage: string
  basis: GrossEarningBasis
  rateId?: number | null
}

function toPayload(request: GrossEarningRateChangeRequest) {
  return {
    brand_code: request.brandCode,
    start_date: request.startDate,
    end_date: request.endDate,
    percentage: request.percentage,
    basis: request.basis,
    rate_id: request.rateId ?? null,
  }
}

// brandCode omitted means every active brand's periods together -- what
// the Setup page loads on landing, before any brand is picked.
export async function fetchGrossEarningRates(brandCode?: string): Promise<GrossEarningRate[]> {
  const { data } = await apiClient.get<{ periods: GrossEarningRate[] }>(
    '/masterdata/gross-earning-rates/',
    { params: { brand_code: brandCode } },
  )
  return data.periods
}

export async function previewGrossEarningRateChange(
  request: GrossEarningRateChangeRequest,
): Promise<GrossEarningRatePlan> {
  const { data } = await apiClient.post<GrossEarningRatePlan>(
    '/masterdata/gross-earning-rates/preview/',
    toPayload(request),
  )
  return data
}

export async function applyGrossEarningRateChange(
  request: GrossEarningRateChangeRequest,
): Promise<GrossEarningRatePlan> {
  const { data } = await apiClient.post<GrossEarningRatePlan>(
    '/masterdata/gross-earning-rates/change/',
    toPayload(request),
  )
  return data
}

export async function deleteGrossEarningRate(rateId: number): Promise<void> {
  await apiClient.delete(`/masterdata/gross-earning-rates/${rateId}/`)
}
