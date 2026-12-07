import { useState, useEffect } from 'react';
import { Lightbulb, TrendingUp } from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { useNibeSavingsAdvisor } from '../hooks/useNibeSavingsAdvisor';

// Savings/advisor view (Fas 9, 2026-12-07), built on Håkans "Förbättra HEM
// med detta som grund" request after the NibePilot comparison. Extends
// NibeSavingsCard's single-lever "idag" figure with three more pieces, all
// backed by GET /api/nibe/savings/advisor — see core/nibe/savings_store.py,
// core/nibe/savings_calibration.py and core/nibe/advisor.py's own module
// docstrings for the full methodology and honesty caveats behind each:
//   1. Historik/trend — persisted daily totals, chartable once enough days
//      have accumulated (the store starts empty and grows from here on;
//      there's no retroactive backfill, see savings_store.py's docstring).
//   2. Boost-spakarnas värde ("kr flyttat till billigare timmar") —
//      previously-deferred second half of the degree-hour model.
//   3. Kalibreringspanel — uppmätt vs. antagen besparing, using whatever
//      HA recorder history (~10 days) is available right now.
//   4. Enkla textrådgivnings-tips — a handful of rule-based observations
//      from the above, each with its own minimum-data bar (no tip shown at
//      all until there's enough to say something).
// All figures here are MODELS, not measurements — same "uppskattad" framing
// as NibeSavingsCard.

function useDarkMode() {
  const [isDarkMode, setIsDarkMode] = useState(
    document.documentElement.classList.contains('dark')
  );
  useEffect(() => {
    const observer = new MutationObserver(() => {
      setIsDarkMode(document.documentElement.classList.contains('dark'));
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    return () => observer.disconnect();
  }, []);
  return isDarkMode;
}

function formatDayLabel(iso: string): string {
  const d = new Date(`${iso}T00:00:00`);
  return d.toLocaleDateString('sv-SE', { day: '2-digit', month: '2-digit' });
}

function Stat({ label, value, unit }: { label: string; value: string; unit: string }) {
  return (
    <div>
      <div className="text-xs text-gray-500 dark:text-gray-400">{label}</div>
      <div className="text-lg font-semibold text-gray-900 dark:text-gray-100">
        {value} <span className="text-xs font-normal text-gray-500 dark:text-gray-400">{unit}</span>
      </div>
    </div>
  );
}

export default function NibeSavingsAdvisorCard() {
  const { today, history, calibration, tips, error } = useNibeSavingsAdvisor(30);
  const isDarkMode = useDarkMode();

  const colors = {
    grid: isDarkMode ? '#374151' : '#e5e7eb',
    text: isDarkMode ? '#9CA3AF' : '#374151',
    tooltipBg: isDarkMode ? '#374151' : '#ffffff',
    tooltipBorder: isDarkMode ? '#4b5563' : '#d1d5db',
    savings: '#16a34a',
    shifted: '#3b82f6',
  };

  const tooltipStyle = {
    backgroundColor: colors.tooltipBg,
    border: `1px solid ${colors.tooltipBorder}`,
    borderRadius: '8px',
    padding: '8px 10px',
    color: colors.text,
    fontSize: 12,
  };

  const chartData = history.map((day) => ({
    label: formatDayLabel(day.date),
    'Besparing (kr)': Number(day.totalSavingsKr.toFixed(1)),
    'Flyttat värde (kr)': Number(day.totalShiftedValueKr.toFixed(1)),
  }));

  return (
    <div className="space-y-4">
      <div className="border rounded-lg p-4 border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-800">
        <div className="flex items-center text-sm text-gray-500 dark:text-gray-400 mb-3">
          <TrendingUp className="h-4 w-4 mr-1.5" />
          Idag — båda sidorna av modellen
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
          <Stat label="Besparing (sänkt kurva)" value={today.totalSavingsKr.toFixed(1)} unit="kr" />
          <Stat label="Flyttat värde (boost)" value={today.totalShiftedValueKr.toFixed(1)} unit="kr" />
          <Stat label="Timmar sänkt" value={String(today.activeHours)} unit="h" />
          <Stat label="Timmar boost" value={String(today.boostActiveHours)} unit="h" />
        </div>
        <div className="text-xs text-gray-400 dark:text-gray-500 mt-3">
          Båda siffrorna är modellantaganden (värmeförlust/COP), inte uppmätta värden — se
          kalibreringen nedan. "Flyttat värde" kan vara negativt om boost råkade köras under en
          timme med pris över dagens snitt.
        </div>
        {error && (
          <div className="text-xs text-red-500 dark:text-red-400 mt-2">
            Kunde inte nå API:t: {error}
          </div>
        )}
      </div>

      <div className="bg-white dark:bg-gray-800 p-6 rounded-lg shadow">
        <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3">
          Historik — uppskattad besparing per dag
        </h3>
        {history.length === 0 ? (
          <div className="text-xs text-gray-500 dark:text-gray-400">
            Ingen historik ännu — börjar byggas upp en dag i taget från och med nu (ingen
            bakåtfyllning, se core/nibe/savings_store.py).
          </div>
        ) : (
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chartData}>
                <CartesianGrid strokeDasharray="3 3" stroke={colors.grid} />
                <XAxis dataKey="label" stroke={colors.text} fontSize={12} />
                <YAxis stroke={colors.text} fontSize={12} />
                <Tooltip contentStyle={tooltipStyle} />
                <Legend wrapperStyle={{ fontSize: 12, color: colors.text }} />
                <Bar dataKey="Besparing (kr)" fill={colors.savings} />
                <Bar dataKey="Flyttat värde (kr)" fill={colors.shifted} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>

      <div className="bg-white dark:bg-gray-800 p-6 rounded-lg shadow">
        <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-2">
          Kalibrering — uppmätt vs. antagen
        </h3>
        {calibration === null || calibration.qualifyingHourCount === 0 ? (
          <div className="text-xs text-gray-500 dark:text-gray-400">
            Inte tillräckligt med jämförbara timmar ännu (behöver minst{' '}
            {calibration?.minBaselineSamples ?? 2} normal-timmar och{' '}
            {calibration?.minActiveSamples ?? 1} sänkt timme på samma timme-på-dygnet, inom HA:s
            historikfönster).
          </div>
        ) : (
          <div className="text-xs text-gray-600 dark:text-gray-300">
            Baserat på {calibration.qualifyingHourCount} jämförbara timmar på dygnet: modellen
            förutsäger {calibration.totalModelAvoidedKwh.toFixed(2)} kWh undviken förbrukning,
            uppmätt skillnad mot normala timmar är {calibration.totalObservedAvoidedKwh.toFixed(2)}{' '}
            kWh.
          </div>
        )}
      </div>

      {tips.length > 0 && (
        <div className="bg-white dark:bg-gray-800 p-6 rounded-lg shadow">
          <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3 flex items-center">
            <Lightbulb className="h-4 w-4 mr-1.5" />
            Observationer
          </h3>
          <ul className="space-y-2">
            {tips.map((tip, i) => (
              <li key={i} className="text-xs text-gray-600 dark:text-gray-300">
                {tip.text}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
