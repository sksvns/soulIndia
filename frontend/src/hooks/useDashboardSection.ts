import { useCallback, useEffect, useRef, useState } from 'react'

export interface DashboardSection<T> {
  data: T | null
  loading: boolean
  refreshing: boolean
  error: string | null
  reload: (refresh: boolean) => void
}

// One Dashboard section's fetch state. Every section has the same five
// pieces and the same race to guard against: a slow response for an old
// filter selection landing after the response for the current one, and
// overwriting it. Each request takes a number; only the latest one is
// allowed to write anything back.
//
// fetcher must be memoised (useCallback) on the section's own filters --
// a new fetcher is what triggers a reload, so an unmemoised one would
// refetch on every render.
export function useDashboardSection<T>(
  fetcher: (refresh: boolean) => Promise<T>,
  errorMessage: string,
): DashboardSection<T> {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const requestId = useRef(0)

  const reload = useCallback(
    (refresh: boolean) => {
      const id = ++requestId.current
      // Both flags reset first: a superseded request never clears its own
      // flag (it is no longer the latest), so a refresh interrupted by a
      // filter change would otherwise leave the refresh button spinning.
      setLoading(!refresh)
      setRefreshing(refresh)
      setError(null)
      fetcher(refresh)
        .then((result) => {
          if (id === requestId.current) setData(result)
        })
        .catch(() => {
          if (id === requestId.current) setError(errorMessage)
        })
        .finally(() => {
          if (id === requestId.current) {
            setLoading(false)
            setRefreshing(false)
          }
        })
    },
    [fetcher, errorMessage],
  )

  useEffect(() => {
    reload(false)
  }, [reload])

  return { data, loading, refreshing, error, reload }
}
