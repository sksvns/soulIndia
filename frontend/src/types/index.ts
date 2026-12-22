export interface Brand {
  brand_code: string
  brand_name: string
}

export interface Me {
  email: string
  full_name: string
  is_staff: boolean
  groups: string[]
  permissions: string[]
}

export interface FilterAttribute {
  canonical_name: string
  source: string
  is_dimension: boolean
  data_type: string
}

export interface Totals {
  mrp_value: number
  net_value: number
  discount_value: number
  quantity: number
}

export type DashboardGranularity = 'year' | 'month' | 'week'

export interface DashboardBreakdownRow extends Totals {
  label: string
  // Distinct stores with a sale in this one period -- not summed across
  // periods anywhere (a store active in more than one period is still
  // just 1 active door there, see total.active_doors below).
  active_doors: number
}

export interface DashboardSummary {
  // Blended discount_pct over the whole selection (SUM(net)/SUM(mrp),
  // same formula every ranking page uses) -- unlike breakdown rows,
  // which don't carry their own discount_pct (the Dashboard computes
  // that client-side per row for chart tooltips, see discountPct()).
  // gross_earning = MRP value x whichever GrossEarningRate period was
  // actually in effect on each sale's own date (period-aware, not one
  // flat rate for the whole selection -- see apps.analytics.queries.
  // gross_earning server-side). active_doors = distinct stores with a
  // sale anywhere in the whole filtered range -- queried fresh, never
  // summed from the breakdown rows (that would double-count a store
  // active in more than one period).
  total: Totals & { discount_pct: number | null; gross_earning: number; active_doors: number }
  breakdown: DashboardBreakdownRow[]
  granularity: DashboardGranularity
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// Distinct values actually present in a brand's data, for the Dashboard's
// own simplified filter bar (brand/year/month/category/sub_category/store).
// stores is store *names*, not codes -- deduped across brands so the same
// physical store (a different store_code per brand) appears once, not
// once per brand (client feedback).
// sale_seasons/sale_periods are the exception to the rule above: they
// come from the brand_sale_period config table, not from the sales data,
// so a window configured for a season still to come is offered and shows
// zeros rather than going missing. sale_periods narrows to one season
// when the request carries sale_season (the Season > Sale Period
// cascade).
export interface DashboardFilterOptions {
  financial_years: string[]
  categories: string[]
  sub_categories: string[]
  stores: string[]
  sale_seasons: string[]
  sale_periods: string[]
  // Narrowed to one category when the request names one (L2L's Fit
  // dropdown cascades from its Category dropdown).
  fits: string[]
}

// Shape shared by every analytics list endpoint (stores/categories/
// trends) -- cache_hit/cached_at ride alongside the actual results so the
// UI can show "as of <time>" and a manual refresh control consistently.
export interface AnalyticsResponse<T> {
  results: T
  brand_code: string
  cache_hit: boolean
  cached_at: string
}

export type PageSize = '10' | '20' | '50' | '100' | '200' | 'all'

// Stores: paged + sorted server-side over the complete result (client
// feedback), brand_code optional like the Dashboard's -- omitted means
// every active brand combined.
export interface PaginatedAnalyticsResponse<T> {
  results: T
  total_count: number
  page: number
  page_size: PageSize
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// Distinct financial years actually present, for the Stores page's own
// simplified filter bar's Year dropdown.
export interface StoreFilterOptions {
  financial_years: string[]
}

// Global filter bar state -- keys match attribute_registry canonical_name
// and analytics query params exactly (apps/analytics/views.py
// FILTER_PARAM_NAMES), so this object can be spread straight into a
// request's query params with no translation layer.
export interface Filters {
  financial_year?: string
  month?: number
  season?: string
  store?: string
  // Free-text substring match against store name OR code (Stores page's
  // search box) -- distinct from `store`, which is an exact-match
  // dropdown value used elsewhere.
  store_search?: string
  city?: string
  zone?: string
  category?: string
  sub_category?: string
  // L2L only: the one view the backend can filter by fit.
  fit?: string
  gender?: string
  discount_range?: string
  // Dashboard only. These two are not column attributes -- together they
  // select a configured date window out of brand_sale_period, which the
  // backend resolves before any query runs. Deliberately named apart
  // from `season` above, which is the brand-supplied value on each sale
  // row and means something different.
  sale_season?: string
  sale_period?: string
  // Dashboard only: the universal date range on the sale date,
  // YYYY-MM-DD, inclusive (client feedback, 5 Dec).
  date_from?: string
  date_to?: string
}

export type OrderBy = 'net' | 'mrp' | 'quantity' | 'discount_pct'

export type TrendDimension = 'financial_year' | 'month' | 'season'
export type TrendMetric = 'net' | 'mrp' | 'quantity'

export interface TrendPoint {
  label: string
  value: number
}

export interface StorePerfRow {
  store_id: number
  store_code: string
  store_name: string
  city: string | null
  zone: string | null
  mrp_value: number
  net_value: number
  discount_value: number
  quantity: number
  discount_pct: number | null
  // quantity / count of distinct months that actually have data --
  // never divided by a fixed 12 (client feedback: "avg qty per month").
  avg_qty_per_month: number
}

// Every category (client feedback: never capped at a top-N, grouped by
// top-level category only -- sub_category isn't a dimension the
// Categories page exposes anymore). Feeds both the ranking display and
// the line chart's multi-select (top 5 by net becomes the default).
export interface CategoryRankingRow extends Totals {
  category: string
  discount_pct: number | null
}

export interface CategoryRankingResponse {
  results: CategoryRankingRow[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// Distinct financial years/store names actually present, for the
// Categories page's own filter bar (brand/year/month/store -- client
// feedback, same convention as the Dashboard's).
export interface CategoryFilterOptions {
  financial_years: string[]
  stores: string[]
  genders: string[]
}

export interface CategoryChartRow extends Totals {
  label: string
  discount_pct: number | null
}

export interface CategorySeries {
  category: string
  breakdown: CategoryChartRow[]
}

// One line per selected category, granularity-adaptive x-axis (same
// year/month/week logic as the Dashboard) shared across every line --
// zero-filled per category so multi-line charts stay aligned point for
// point (see queries.category_line_chart).
export interface CategoryChartResponse {
  granularity: DashboardGranularity
  series: CategorySeries[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// L2L (like-for-like): the same fiscal month compared across several
// financial years at once. `months` is always all twelve, April..March,
// regardless of what data exists -- every series is zero-filled to match
// it, so a given month's bars line up year against year. Every metric
// rides on every point so switching the charted metric is a client-side
// re-plot, not a refetch (same convention as the Category chart).
// has_data separates "no sales recorded for this month" from "sales
// netted to zero" -- both come back as 0 so the bars stay aligned, but
// only the latter is a real data point. A partial year's remaining
// months are the former, and must not be fitted as zeros.
export interface L2LChartRow extends CategoryChartRow {
  has_data: boolean
}

export interface L2LSeries {
  financial_year: string
  breakdown: L2LChartRow[]
}

export interface L2LResponse {
  months: string[]
  series: L2LSeries[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// Subcategory: identical shape and conventions to Category, one level
// finer -- exactly the same brand/year/month/store filter set, no extra
// Category filter (client feedback).
export interface SubcategoryRankingRow extends Totals {
  sub_category: string
  discount_pct: number | null
}

export interface SubcategoryRankingResponse {
  results: SubcategoryRankingRow[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

export interface SubcategoryFilterOptions {
  financial_years: string[]
  stores: string[]
  genders: string[]
}

export interface SubcategoryChartRow extends Totals {
  label: string
  discount_pct: number | null
}

export interface SubcategorySeries {
  sub_category: string
  breakdown: SubcategoryChartRow[]
}

export interface SubcategoryChartResponse {
  granularity: DashboardGranularity
  series: SubcategorySeries[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// Color: same shape/conventions as Category, but its filter bar also has
// a Category filter (defaults to every category combined, narrow to one
// -- client feedback, same "all, or narrow to one" pattern as brand).
export interface ColorRankingRow extends Totals {
  color: string
  discount_pct: number | null
}

export interface ColorRankingResponse {
  results: ColorRankingRow[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

export interface ColorFilterOptions {
  financial_years: string[]
  stores: string[]
  categories: string[]
  genders: string[]
}

export interface ColorChartRow extends Totals {
  label: string
  discount_pct: number | null
}

export interface ColorSeries {
  color: string
  breakdown: ColorChartRow[]
}

export interface ColorChartResponse {
  granularity: DashboardGranularity
  series: ColorSeries[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// Size: same shape/conventions as Color.
export interface SizeRankingRow extends Totals {
  size: string
  discount_pct: number | null
}

export interface SizeRankingResponse {
  results: SizeRankingRow[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

export interface SizeFilterOptions {
  financial_years: string[]
  stores: string[]
  categories: string[]
  genders: string[]
}

export interface SizeChartRow extends Totals {
  label: string
  discount_pct: number | null
}

export interface SizeSeries {
  size: string
  breakdown: SizeChartRow[]
}

export interface SizeChartResponse {
  granularity: DashboardGranularity
  series: SizeSeries[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// Fit: same shape/conventions as Color/Size. Kraus never contributes any
// rows here (no FIT column in its real export) -- same as it already
// doesn't for Subcategory, not an error case the UI needs to handle
// specially.
export interface FitRankingRow extends Totals {
  fit: string
  discount_pct: number | null
}

export interface FitRankingResponse {
  results: FitRankingRow[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

export interface FitFilterOptions {
  financial_years: string[]
  stores: string[]
  categories: string[]
  genders: string[]
}

export interface FitChartRow extends Totals {
  label: string
  discount_pct: number | null
}

export interface FitSeries {
  fit: string
  breakdown: FitChartRow[]
}

export interface FitChartResponse {
  granularity: DashboardGranularity
  series: FitSeries[]
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// document_type tells apart the kinds of file one brand can send -- sell-
// through, purchase register, secondary sales, orders, closing stock. Phase
// 1 only had the first, so a brand with a single config needs no choice made
// and the Upload page keeps its two dropdowns.
export type DocumentType =
  | 'tertiary_sales'
  | 'primary_purchase'
  | 'secondary_sales'
  | 'order'
  | 'closing_stock'

export interface UploadConfig {
  brand_code: string
  product_line: string
  document_type: DocumentType
  name: string
}

export type UploadStatus =
  | 'received'
  | 'parsing'
  | 'validating'
  | 'failed'
  | 'loaded'
  | 'rolled_back'

export interface UploadErrorGroup {
  sheet: string | null
  // The heading as it is in the uploaded file.
  column: string
  problem: string
  count: number
  // The first few Excel row numbers; empty when the file as a whole is at
  // fault, e.g. a missing column.
  rows: number[]
  values: string[]
}

export interface UploadBatch {
  batch_id: number
  brand_code: string
  file_name: string
  status: UploadStatus
  row_count: number | null
  error_count: number | null
  slices: unknown[]
  error_report_key: string | null
  // The rejected rows grouped by column and problem (largest first, at most
  // 10 groups), with Excel row numbers -- what to fix before re-uploading.
  error_summary: UploadErrorGroup[]
  failure_reason: string | null
  // Order uploads only: the season the sheet was loaded as.
  season: string | null
  started_at: string | null
  finished_at: string | null
  created_at: string
}

// Delete Data page: brand + product_line + financial_year + one or more
// months is the full selection (no store filter -- deletes across every
// store for that brand/product_line/period). Preview always reflects
// exactly what a delete would remove (backend shares one query for both).
export interface DeletePreview {
  row_count: number
  store_count: number
  total_net_value: number | null
  min_date: string | null
  max_date: string | null
}

export interface DeleteResult {
  deleted_count: number
}

// One row in the Delete Data page's month checklist (client feedback:
// pick a brand + year, see every month that actually has data and how
// much, tick however many to delete in one pass).
export interface MonthWithData {
  month_no: number
  month_name: string
  row_count: number
  quantity: number
}

// A brand's gross-earning percentage for one date range (end_date null
// means open-ended, in effect until superseded). percentage arrives as
// a string (DRF DecimalField) -- rendered as-is, never re-rounded.
// What a gross-earning % is applied to (client, 20 Dec): MRP value or net
// sales -- the two values every brand's sell-through file carries.
export type GrossEarningBasis = 'MRP' | 'NSV'

export interface GrossEarningRate {
  rate_id: number
  brand_code: string
  start_date: string
  end_date: string | null
  percentage: string
  basis: GrossEarningBasis
}

// The exact side effects submitting one period causes -- shown to the
// user for confirmation before anything is written (preview), then
// returned again once actually applied (change). primary is the period
// being submitted (rate_id set means editing that one, null means a
// brand-new period); everything else is a side effect on *other*
// periods it overlaps (truncated/split/deleted), never silent.
export interface GrossEarningRatePlan {
  primary: {
    rate_id: number | null
    start_date: string
    end_date: string | null
    percentage: string
    basis: GrossEarningBasis
  }
  updates: {
    rate_id: number
    percentage: string
    basis: GrossEarningBasis
    old_start_date: string
    old_end_date: string | null
    new_start_date: string
    new_end_date: string | null
  }[]
  creates: {
    start_date: string
    end_date: string | null
    percentage: string
    basis: GrossEarningBasis
  }[]
  deletes: {
    rate_id: number
    start_date: string
    end_date: string | null
    percentage: string
    basis: GrossEarningBasis
  }[]
}

// A brand's configured selling window: which sale period ran for which
// season, between which dates. season_label is typed by the admin on the
// Setup screen and is deliberately NOT the brand-supplied `season` that
// arrives on each sale row -- see masterdata.models.BrandSalePeriod.
// Windows are allowed to overlap, so saving one never affects another
// and there is no preview/confirm step like gross-earning rates have.
export type SalePeriodName = 'ATV' | 'EOSS' | 'FRESH'

export interface SalePeriod {
  sale_period_id: number
  brand_code: string
  season_label: string
  sale_period: SalePeriodName
  start_date: string
  end_date: string
}

// The Dashboard's register sections (Purchase now, Sales next) -- read
// straight from the ERP registers, not the sell-through views. Returns
// come back apart from the movement they reverse and signed as stored,
// i.e. negative.
export interface RegisterTotals {
  quantity: number
  net_value: number
  mrp_value: number
  tax_amount: number
}

export interface RegisterSummary {
  total: RegisterTotals
  returns: RegisterTotals
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// One period, or one category / retailer, on a register page: the
// movement and its returns side by side. Returns are signed as stored,
// i.e. negative.
export interface RegisterDetailRow extends RegisterTotals {
  label: string
  returned_quantity: number
  returned_net_value: number
  // Retailer rankings only.
  city?: string | null
}

export interface RegisterDetail {
  granularity: DashboardGranularity
  breakdown: RegisterDetailRow[]
  ranking: RegisterDetailRow[]
  ranking_by: 'category' | 'party'
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// Each register section's own filters. date_from/date_to are the bill
// date, YYYY-MM-DD, inclusive.
export interface RegisterFilters {
  financial_year?: string
  month?: number
  season?: string
  category?: string
  // Sales only: the retailer's normalised name.
  party?: string
  // Sales only: SIS, NON-SIS (MBO and TOI), or UNLISTED for a retailer
  // the dealer list has no type for under this brand.
  business_type?: string
  date_from?: string
  date_to?: string
}

// The filters a register section owns itself, just above its data. Brand
// and dates come from the Dashboard's universal filters.
export type RegisterSectionFilters = Pick<
  RegisterFilters,
  'season' | 'category' | 'party' | 'business_type'
>

export interface RegisterFilterOptions {
  financial_years: string[]
  seasons: string[]
  categories: string[]
  parties: string[]
  // Sales only; empty on Purchase.
  business_types: string[]
  date_min: string | null
  date_max: string | null
}

// The dealer master (Setup > Dealers). Business type is per brand: one
// shop can be SIS for Killer and MBO for Pepe. Kept as the client's list
// has them, except NEW SIS, which the client says is SIS (9 Dec). TOI is
// tagged apart but treated as MBO, i.e. non-SIS, everywhere else.
export type BusinessType = 'SIS' | 'MBO' | 'TOI'

export interface DealerBrandType {
  brand_code: string
  business_type: BusinessType
}

export interface Dealer {
  dealer_id: number
  name: string
  // The name as the ERP writes it on bills; what links a dealer to the
  // sales register. Blank means the dealer's own name is used.
  erp_name: string | null
  match_name: string
  city: string | null
  mobile: string | null
  gst_no: string | null
  address: string | null
  dealer_code: string | null
  brand_types: DealerBrandType[]
  updated_at: string
}

export type DealerInput = Omit<Dealer, 'dealer_id' | 'match_name' | 'updated_at'>

export interface DealerImportResult {
  created: number
  updated: number
  unchanged: number
  rejected: { row: number; reason: string }[]
}

// Billed on the sales register but not on the dealer list.
export interface UnlistedRetailer {
  party_name: string
  city: string | null
  brands: string[]
  quantity: number
}

// Dispatched vs returned (Returns page). return_pct is of dispatched, in
// units; null where nothing was dispatched in the period.
export type ReturnsTier = 'primary' | 'secondary'
export type ReturnsGrouping = 'brand' | 'party' | 'category'

export interface ReturnsRow extends RegisterDetailRow {
  return_pct: number | null
}

export interface ReturnsReport {
  tier: ReturnsTier
  by: ReturnsGrouping
  rows: ReturnsRow[]
  total: {
    quantity: number
    net_value: number
    returned_quantity: number
    returned_net_value: number
    return_pct: number | null
  }
  brand_code: string | null
  cache_hit: boolean
  cached_at: string
}

// Orders vs Dispatch. Every comparison is made per EAN (primary) or per
// retailer x EAN (secondary) and then summed, so short and over are
// reported apart rather than netting out inside % Dispatch.
export type VarianceTier = 'primary' | 'secondary'
export type VarianceGrouping = 'category' | 'brand' | 'party' | 'ean'
export type VarianceOutcome = 'complete' | 'short' | 'nothing' | 'not_ordered'

export interface VarianceMeasures {
  ordered: number
  // Against an order; never-ordered dispatch is in not_ordered.
  dispatched: number
  short: number
  over: number
  not_ordered: number
  returned: number
  dispatch_pct: number | null
  return_pct_of_ordered: number | null
  return_pct_of_dispatched: number | null
  complete_lines: number
  short_lines: number
  nothing_lines: number
  not_ordered_lines: number
}

export interface VarianceRow extends VarianceMeasures {
  label: string
  // EAN rows only.
  article_code?: string | null
  size?: string | null
  color?: string | null
  category?: string | null
  outcome?: VarianceOutcome
}

export interface VarianceReport {
  rows: VarianceRow[]
  // null when no orders have been loaded at all.
  total: VarianceMeasures | null
  tier: VarianceTier
  by: VarianceGrouping
  season: string | null
  seasons: string[]
  brand_code?: string | null
  cache_hit?: boolean
  cached_at?: string
}

export interface VarianceFilters {
  season?: string
  category?: string
  party?: string
  business_type?: string
  outcome?: VarianceOutcome
  date_from?: string
  date_to?: string
}

// Delete Data for registers and order sheets. Registers delete by brand +
// financial year + months of bill date; orders by brand + season.
export type RegisterDeleteType = 'primary_purchase' | 'secondary_sales'

export interface RegisterDeletePreview {
  row_count: number
  bill_count: number
  party_count: number
  total_net_value: number | null
  min_date: string | null
  max_date: string | null
}

export interface OrderSeasonWithData {
  season: string
  row_count: number
  quantity: number
}

export interface OrderDeletePreview {
  season: string
  row_count: number
  party_count: number
  quantity: number | null
  total_mrp_value: number | null
}
