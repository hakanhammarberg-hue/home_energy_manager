import { useCallback, useEffect, useState } from 'react';
import api from '../lib/api';

// Mirrors GET /api/nibe/savings/advisor (backend/nibe_api.py) exactly,
// camelCase included — see core/nibe/savings_store.py, core/nibe/
// savings_calibration.py and core/nibe/advisor.py's own module docstrings
// for what each piece actually is and its own honesty caveats. All three
// figures (today, each history day, calibration) are MODELED estimates,
// never measurements — same framing useNibeSavings.ts's NibeSavingsCard
// already uses for the single-lever figure this extends.
export interface NibeSavingsToday {
  totalSavingsKr: number;
  totalAvoidedKwh: number;
  activeHours: number;
  totalShiftedValueKr: number;
  totalShiftedKwh: number;
  boostActiveHours: number;
  heatLossCoefficientKwPerC: number | null;
  assumedCop: number | null;
}

export interface NibeSavingsHistoryDay {
  date: string;
  totalSavingsKr: number;
  totalAvoidedKwh: number;
  activeHours: number;
  totalShiftedValueKr: number;
  totalShiftedKwh: number;
  boostActiveHours: number;
  heatLossCoefficientKwPerC: number;
  assumedCop: number;
}

export interface NibeCalibrationBucket {
  hourOfDay: number;
  baselineSamples: number;
  baselineAvgKwh: number | null;
  activeSamples: number;
  activeAvgKwh: number | null;
  observedAvoidedKwh: number | null;
  modelAvoidedKwh: number | null;
}

export interface NibeCalibration {
  buckets: NibeCalibrationBucket[];
  totalObservedAvoidedKwh: number;
  totalModelAvoidedKwh: number;
  qualifyingHourCount: number;
  minBaselineSamples: number;
  minActiveSamples: number;
}

export interface NibeAdvisorTip {
  text: string;
  category: 'trend' | 'calibration' | 'boost';
}

export interface NibeSavingsAdvisorResponse {
  today: NibeSavingsToday;
  history: NibeSavingsHistoryDay[];
  calibration: NibeCalibration | null;
  tips: NibeAdvisorTip[];
}

const EMPTY_TODAY: NibeSavingsToday = {
  totalSavingsKr: 0,
  totalAvoidedKwh: 0,
  activeHours: 0,
  totalShiftedValueKr: 0,
  totalShiftedKwh: 0,
  boostActiveHours: 0,
  heatLossCoefficientKwPerC: null,
  assumedCop: null,
};

const EMPTY_ADVISOR: NibeSavingsAdvisorResponse = {
  today: EMPTY_TODAY,
  history: [],
  calibration: null,
  tips: [],
};

/**
 * Polls GET /api/nibe/savings/advisor every 10 minutes — the persisted
 * trend/calibration/tips here change at most once an hour (backend/app.py's
 * hourly rollover), slower even than useNibeSavings.ts's own 5-minute
 * cadence for the single-lever today figure.
 */
export function useNibeSavingsAdvisor(days: number = 30) {
  const [data, setData] = useState<NibeSavingsAdvisorResponse>(EMPTY_ADVISOR);
  const [error, setError] = useState<string | null>(null);

  const fetchAdvisor = useCallback(async () => {
    try {
      const res = await api.get<NibeSavingsAdvisorResponse>('/api/nibe/savings/advisor', {
        params: { days },
      });
      setData(res.data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to reach Nibe savings advisor API');
    }
  }, [days]);

  useEffect(() => {
    fetchAdvisor();
    const interval = setInterval(fetchAdvisor, 10 * 60_000);
    return () => clearInterval(interval);
  }, [fetchAdvisor]);

  return { ...data, error };
}
