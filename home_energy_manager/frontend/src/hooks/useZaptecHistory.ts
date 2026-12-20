import { useCallback, useEffect, useState } from 'react';
import api from '../lib/api';

// Mirrors GET /api/zaptec/history's response shape exactly
// (backend/zaptec_history_api.py, core/zaptec/history.py) — one row per
// bucket (hour or day, depending on `window`), camelCase included.
export interface ZaptecHistoryPeriod {
  timestamp: string; // ISO 8601, bucket start
  kwhCharged: number;
  avgSpotPriceSekPerKwh: number;
  avgPaidSekPerKwh: number;
}

export interface ZaptecHistoryResponse {
  periods: ZaptecHistoryPeriod[];
}

export type ZaptecHistoryWindow = '24h' | '48h' | '7d' | '30d' | '90d' | 'all';

/**
 * Fetches GET /api/zaptec/history once on mount (and whenever `window`
 * changes) — charting data over a multi-hour/multi-day window, not a live
 * status value, so this deliberately does NOT poll the way useEvLive does.
 * Mirrors useNibeHistory's shape exactly; see that hook for the same
 * "call refetch() for a manual refresh" note.
 */
export function useZaptecHistory(window: ZaptecHistoryWindow = '48h') {
  const [periods, setPeriods] = useState<ZaptecHistoryPeriod[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchHistory = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.get<ZaptecHistoryResponse>('/api/zaptec/history', {
        params: { window },
      });
      setPeriods(res.data.periods ?? []);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to reach Zaptec history API');
    } finally {
      setLoading(false);
    }
  }, [window]);

  useEffect(() => {
    fetchHistory();
  }, [fetchHistory]);

  return { periods, loading, error, refetch: fetchHistory };
}
