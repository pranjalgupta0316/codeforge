import { keepPreviousData, useInfiniteQuery } from '@tanstack/react-query'
import { api } from '../services/api'

type Query = Record<string, string | number | boolean | undefined | null>

interface Options<T> {
  query?: Query
  enabled?: boolean
  pageSize?: number
  /** Poll while this returns a number (ms), e.g. while a run is still queued. */
  refetchInterval?: (items: T[]) => number | false
}

/** A list endpoint loaded a page at a time (limit/offset + X-Total-Count). */
export function usePagedList<T>(key: unknown[], path: string, { query, enabled = true, pageSize = 50, refetchInterval }: Options<T> = {}) {
  const result = useInfiniteQuery({
    queryKey: key,
    queryFn: ({ pageParam }) => api.getPage<T>(path, { ...query, limit: pageSize, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((n, p) => n + p.items.length, 0)
      return loaded < last.total && last.items.length > 0 ? loaded : undefined
    },
    enabled,
    placeholderData: keepPreviousData,
    refetchInterval: refetchInterval ? (q) => (q.state.data ? refetchInterval(q.state.data.pages.flatMap((p) => p.items)) : false) : undefined,
  })
  const pages = result.data?.pages
  return {
    ...result,
    data: pages?.flatMap((p) => p.items),
    total: pages?.[pages.length - 1]?.total ?? 0,
  }
}
