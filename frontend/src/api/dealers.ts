import { apiClient } from './client'
import type { Dealer, DealerImportResult, DealerInput, UnlistedRetailer } from '../types'

export interface DealerQuery {
  search?: string
  brandCode?: string
  businessType?: string
  page: number
  pageSize: number
}

export async function fetchDealers(
  query: DealerQuery,
): Promise<{ count: number; results: Dealer[] }> {
  const { data } = await apiClient.get<{ count: number; results: Dealer[] }>(
    '/masterdata/dealers/',
    {
      params: {
        search: query.search || undefined,
        brand_code: query.brandCode,
        business_type: query.businessType,
        page: query.page,
        page_size: query.pageSize,
      },
    },
  )
  return data
}

export async function createDealer(dealer: DealerInput): Promise<Dealer> {
  const { data } = await apiClient.post<Dealer>('/masterdata/dealers/', dealer)
  return data
}

export async function updateDealer(dealerId: number, dealer: DealerInput): Promise<Dealer> {
  const { data } = await apiClient.patch<Dealer>(`/masterdata/dealers/${dealerId}/`, dealer)
  return data
}

export async function importDealers(file: File): Promise<DealerImportResult> {
  const form = new FormData()
  form.append('file', file)
  const { data } = await apiClient.post<DealerImportResult>('/masterdata/dealers/import/', form)
  return data
}

export async function fetchUnlistedRetailers(): Promise<UnlistedRetailer[]> {
  const { data } = await apiClient.get<{ results: UnlistedRetailer[] }>(
    '/masterdata/dealers/unlisted-retailers/',
  )
  return data.results
}

export async function deleteDealer(dealerId: number): Promise<void> {
  await apiClient.delete(`/masterdata/dealers/${dealerId}/`)
}
