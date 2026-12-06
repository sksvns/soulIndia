import dayjs, { type Dayjs } from 'dayjs'

// Indian financial year, April to March, labelled the way the data is:
// "25-26" runs 1 Apr 2025 to 31 Mar 2026.

const ISO = 'YYYY-MM-DD'

export interface DateRange {
  date_from: string
  date_to: string
}

function fyStartYear(day: Dayjs): number {
  // month() is 0-based: 3 is April.
  return day.month() >= 3 ? day.year() : day.year() - 1
}

function label(startYear: number): string {
  const two = (y: number) => String(y % 100).padStart(2, '0')
  return `${two(startYear)}-${two(startYear + 1)}`
}

function startYearOf(fy: string): number {
  // "25-26" -> 2025. Every year in the data is 20xx.
  return 2000 + Number(fy.split('-')[0])
}

export function financialYearOf(isoDate: string): string {
  return label(fyStartYear(dayjs(isoDate)))
}

// The Dashboard's default (client feedback, 5 Dec): 1 April of the
// current financial year to today. Before 1 April that is last year's
// 1 April, which fyStartYear already handles.
export function defaultDateRange(today: Dayjs = dayjs()): DateRange {
  return {
    date_from: dayjs(`${fyStartYear(today)}-04-01`).format(ISO),
    date_to: today.format(ISO),
  }
}

export function financialYearRange(fy: string): DateRange {
  const start = startYearOf(fy)
  return { date_from: `${start}-04-01`, date_to: `${start + 1}-03-31` }
}

// month is 1-12. January to March belong to the second calendar year of
// the financial year.
export function monthRange(fy: string, month: number): DateRange {
  const year = month >= 4 ? startYearOf(fy) : startYearOf(fy) + 1
  const first = dayjs(`${year}-${String(month).padStart(2, '0')}-01`)
  return { date_from: first.format(ISO), date_to: first.endOf('month').format(ISO) }
}
