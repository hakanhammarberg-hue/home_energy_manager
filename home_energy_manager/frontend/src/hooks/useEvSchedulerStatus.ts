import { useCallback, useEffect, useState } from 'react';
import api from '../lib/api';

// Mirrors the backend response shape from GET /api/ev-scheduler/status
// (backend/ev_scheduler_api.py) exactly, camelCase included.
export interface EvSchedulerStatusResponse {
  enabled: boolean;
  evSocPercent: number | null;
  /** Fas 5d (2026-10-30): the old single socCapPercent is gone — see
   * core/zaptec/scheduler.py's module docstring for the three-tier model
   * these two fields drive instead. */
  floorSocCapPercent: number | null;
  midSocCapPercent: number | null;
  lowPriceThresholdOre: number | null;
  cheapPricePercentile: number | null;
  veryCheapPricePercentile: number | null;
  minSolarSurplusKw: number | null;
  overrideRequested: boolean;
  status:
    | 'no_data'
    | 'not_plugged_in'
    | 'blocked_battery_discharging'
    | 'already_full'
    | 'allowed_override'
    | 'allowed_floor_unconditional'
    | 'allowed_mid_cheap_price'
    | 'allowed_mid_solar_surplus'
    | 'blocked_mid_tier_waiting'
    | 'allowed_top_cheap_price'
    | 'allowed_top_solar_surplus'
    | 'blocked_top_tier_waiting'
    | null;
  chargingAllowed: boolean | null;
  reason: string | null;
  /** The live solar surplus (kW) that justified this tick's decision — only
   * set on the two "..._solar_surplus" statuses above, same as
   * core/zaptec/scheduler.py's SchedulerDecision.solar_surplus_kw. */
  solarSurplusKw: number | null;
  /** The car's own ground truth, independent of enabled/status/
   * chargingAllowed above (whether the car is ACTUALLY drawing power right
   * now, vs. whether this app is gating it) — see ev_scheduler_api.py. */
  chargingActive: boolean | null;
  /** Kia UVO's own "time to full" estimate (minutes), via whatever charger
   * is currently connected — null when not charging or not yet reported. */
  estimatedChargeDurationMin: number | null;
  /** The Zaptec charger's own measured output power (kW) — 0 when idle/
   * disconnected, null only before the first poll tick since startup. See
   * app.py's EV_CHARGING_POWER_ENTITY for why this is the charger's own
   * reading rather than something derived from the car. */
  chargingPowerKw: number | null;
}

/**
 * Polls GET /api/ev-scheduler/status every 30s — the same cadence
 * app.py's _poll_ev_charging itself runs on, so this hook never shows a
 * decision staler than the scheduler's own next tick. Mirrors
 * useGovernorStatus's shape exactly; see that hook for the "status/reason
 * are null while off or before the first tick — not an error" note, which
 * applies here identically (see ev_scheduler_api.py's docstring).
 */
export function useEvSchedulerStatus() {
  const [data, setData] = useState<EvSchedulerStatusResponse>({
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
  });
  const [error, setError] = useState<string | null>(null);
  const [requestingOverride, setRequestingOverride] = useState(false);

  const fetchStatus = useCallback(async () => {
    try {
      const res = await api.get<EvSchedulerStatusResponse>('/api/ev-scheduler/status');
      setData(res.data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to reach EV scheduler status API');
    }
  }, []);

  useEffect(() => {
    fetchStatus();
    const interval = setInterval(fetchStatus, 30_000);
    return () => clearInterval(interval);
  }, [fetchStatus]);

  // POST /api/ev-scheduler/override returns the same shape GET does, so
  // the button's effect is visible immediately without waiting for the
  // next 30s poll.
  const requestOverride = useCallback(async () => {
    setRequestingOverride(true);
    try {
      const res = await api.post<EvSchedulerStatusResponse>('/api/ev-scheduler/override');
      setData(res.data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to request override');
    } finally {
      setRequestingOverride(false);
    }
  }, []);

  return { ...data, error, requestingOverride, requestOverride };
}
