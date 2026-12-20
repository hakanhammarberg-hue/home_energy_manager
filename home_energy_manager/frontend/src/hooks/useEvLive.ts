import { useCallback, useEffect, useState } from 'react';
import api from '../lib/api';
import { EvSchedulerStatusResponse } from './useEvSchedulerStatus';

// Mirrors GET /api/ev-scheduler/live's response shape (backend/
// ev_scheduler_api.py) — the same fields GET /api/ev-scheduler/status
// returns, plus `live`, a fresh read straight from Home Assistant. Any
// `live` field can be null (that entity unavailable right now), and the
// whole `live` object is `{}` only if Home Assistant couldn't be reached
// at all — see core/zaptec/live.py's docstring. Same convention as
// useNibeLive/NibeLiveResponse.
export interface EvLiveResponse extends EvSchedulerStatusResponse {
  live: {
    chargePowerKw: number | null;
    sessionEnergyKwh: number | null;
    status: string | null;
    assignedCurrentA: number | null;
    currentPhase1A: number | null;
    currentPhase2A: number | null;
    currentPhase3A: number | null;
    voltagePhase1V: number | null;
    voltagePhase2V: number | null;
    voltagePhase3V: number | null;
    internalTempC: number | null;
    online: boolean | null;
    charging: boolean | null;
  };
}

const EMPTY_LIVE: EvLiveResponse = {
  enabled: false,
  evSocPercent: null,
  floorSocCapPercent: null,
  midSocCapPercent: null,
  lowPriceThresholdOre: null,
  cheapPricePercentile: null,
  veryCheapPricePercentile: null,
  minSolarSurplusKw: null,
  overrideRequested: false,
  status: null,
  chargingAllowed: null,
  reason: null,
  solarSurplusKw: null,
  chargingActive: null,
  estimatedChargeDurationMin: null,
  chargingPowerKw: null,
  live: {
    chargePowerKw: null,
    sessionEnergyKwh: null,
    status: null,
    assignedCurrentA: null,
    currentPhase1A: null,
    currentPhase2A: null,
    currentPhase3A: null,
    voltagePhase1V: null,
    voltagePhase2V: null,
    voltagePhase3V: null,
    internalTempC: null,
    online: null,
    charging: null,
  },
};

// Same 10s cadence as useNibeLive — this page's whole point is "what's
// happening right now" (per-phase current can swing within seconds of a
// car's own charging controller adjusting), much faster than
// useEvSchedulerStatus's 30s (which only needs to track _poll_ev_charging's
// own tick rate).
const LIVE_REFRESH_MS = 10_000;

export function useEvLive() {
  const [data, setData] = useState<EvLiveResponse>(EMPTY_LIVE);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const fetchLive = useCallback(async () => {
    try {
      const res = await api.get<EvLiveResponse>('/api/ev-scheduler/live');
      setData(res.data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to reach EV live API');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchLive();
    const interval = setInterval(fetchLive, LIVE_REFRESH_MS);
    return () => clearInterval(interval);
  }, [fetchLive]);

  return { ...data, loading, error };
}
