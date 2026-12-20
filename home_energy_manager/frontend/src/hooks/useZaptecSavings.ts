import { useCallback, useEffect, useState } from 'react';
import api from '../lib/api';

// Mirrors GET /api/zaptec/savings's response shape exactly
// (backend/zaptec_history_api.py, core/zaptec/history.py's summarize()).
export interface ZaptecSavingsResponse {
  window: string;
  totalKwh: number;
  totalCostSek: number;
  avgPaidSekPerKwh: number;
  avgSpotSekPerKwh: number;
  diffSekPerKwh: number;
}

export type ZaptecSavingsWindow = 'today' | '7d' | '30d' | 'all';

const EMPTY: ZaptecSavingsResponse = {
  window: '30d',
  totalKwh: 0,
  totalCostSek: 0,
  avgPaidSekPerKwh: 0,
  avgSpotSekPerKwh: 0,
  diffSekPerKwh: 0,
};

/**
 * Fetches GET /api/zaptec/savings once on mount (and whenever `window`
 * changes) — same one-shot-per-window-change convention as
 * useZaptecHistory, not a 30s poll (this is a cost summary, not a live
 * status value).
 */
export function useZaptecSavings(window: ZaptecSavingsWindow = '30d') {
  const [data, setData] = useState<ZaptecSavingsResponse>(EMPTY);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchSavings = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.get<ZaptecSavingsResponse>('/api/zaptec/savings', {
        params: { window },
      });
      setData(res.data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to reach Zaptec savings API');
    } finally {
      setLoading(false);
    }
  }, [window]);

  useEffect(() => {
    fetchSavings();
  }, [fetchSavings]);

  return { ...data, loading, error, refetch: fetchSavings };
}
