import React, { useState, useEffect } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { useZaptecHistory, ZaptecHistoryPeriod, ZaptecHistoryWindow } from '../hooks/useZaptecHistory';

const WINDOW_OPTIONS: { label: string; window: ZaptecHistoryWindow }[] = [
  { label: '24h', window: '24h' },
  { label: '48h', window: '48h' },
  { label: '7 dagar', window: '7d' },
  { label: '30 dagar', window: '30d' },
  { label: '90 dagar', window: '90d' },
  { label: 'Sedan start', window: 'all' },
];

// Buckets are hourly for 24h/48h/7d, daily for 30d/90d/all — see
// backend/zaptec_history_api.py's _WINDOWS. Label formatting switches to
// match, same reasoning as NibeHistoryCharts' single formatHourLabel but
// split in two since a day-bucket chart showing "14:00" would be
// meaningless (every bucket on a daily chart starts at midnight).
const HOURLY_WINDOWS: ZaptecHistoryWindow[] = ['24h', '48h', '7d'];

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

function formatHourLabel(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString('sv-SE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function formatDayLabel(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString('sv-SE', { day: '2-digit', month: '2-digit' });
}

// Same defensive typeof/Array.isArray guards as NibeHistoryCharts'
// formatters — see that component's own comment for why (a shared
// Tooltip formatter runs against every series in the chart, so it must
// tolerate any value shape, not just the one series it was written for).
function formatEnergy(v: unknown): string {
  return typeof v === 'number' ? `${v.toFixed(2)} kWh` : '–';
}

function formatPrice(v: unknown): string {
  return typeof v === 'number' ? `${v.toFixed(2)} kr/kWh` : '–';
}

function formatCost(v: unknown): string {
  return typeof v === 'number' ? `${v.toFixed(0)} kr` : '–';
}

function ChartCard({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="bg-white dark:bg-gray-800 p-6 rounded-lg shadow">
      <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3">{title}</h3>
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          {children as React.ReactElement}
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/**
 * "Elbil"-sidan (2026-12-20): EV charging history charts, same visual
 * family as NibeHistoryCharts (dark-mode-aware recharts, ChartCard
 * wrapper, period-selector buttons) — see that component's own docstring
 * for the shared design language this reuses rather than reinventing.
 *
 * Backed by GET /api/zaptec/history (core/zaptec/history.py) — unlike
 * Nibe's history (bounded to HA's ~10-day recorder retention), this reads
 * HA's long-term statistics, confirmed to reach back to 2026-08-20 for
 * both the Zaptec energy counter and the Nord Pool price sensor — so
 * "Sedan start" is a real, nearly four-month view, not just a longer
 * recent window.
 */
export default function EvHistoryCharts() {
  const [window, setWindow] = useState<ZaptecHistoryWindow>('48h');
  const { periods, loading, error, refetch } = useZaptecHistory(window);
  const isDarkMode = useDarkMode();

  const colors = {
    grid: isDarkMode ? '#374151' : '#e5e7eb',
    text: isDarkMode ? '#9CA3AF' : '#374151',
    tooltipBg: isDarkMode ? '#374151' : '#ffffff',
    tooltipBorder: isDarkMode ? '#4b5563' : '#d1d5db',
    energy: '#3b82f6',
    paidPrice: '#dc2626',
    spotPrice: isDarkMode ? '#6b7280' : '#9ca3af',
    cumulativeCost: '#f59e0b',
  };

  const formatLabel = HOURLY_WINDOWS.includes(window) ? formatHourLabel : formatDayLabel;

  let cumulativeKwh = 0;
  let cumulativeCostSek = 0;
  const chartData = periods.map((p: ZaptecHistoryPeriod) => {
    cumulativeKwh += p.kwhCharged;
    cumulativeCostSek += p.kwhCharged * p.avgPaidSekPerKwh;
    return {
      ...p,
      label: formatLabel(p.timestamp),
      cumulativeKwh,
      cumulativeCostSek,
    };
  });

  const tooltipStyle = {
    backgroundColor: colors.tooltipBg,
    border: `1px solid ${colors.tooltipBorder}`,
    borderRadius: '8px',
    padding: '8px 10px',
    color: colors.text,
    fontSize: 12,
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div className="flex gap-2 flex-wrap">
          {WINDOW_OPTIONS.map((opt) => (
            <button
              key={opt.window}
              type="button"
              onClick={() => setWindow(opt.window)}
              className={`text-xs font-medium px-2.5 py-1 rounded-md border transition-colors ${
                window === opt.window
                  ? 'bg-blue-100 text-blue-800 border-blue-300 dark:bg-blue-900/30 dark:text-blue-400 dark:border-blue-700'
                  : 'bg-white text-gray-700 border-gray-300 hover:bg-gray-50 dark:bg-gray-700 dark:text-gray-200 dark:border-gray-600 dark:hover:bg-gray-600'
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={refetch}
          disabled={loading}
          className="text-xs font-medium px-2.5 py-1 rounded-md border bg-white text-gray-700 border-gray-300 hover:bg-gray-50 dark:bg-gray-700 dark:text-gray-200 dark:border-gray-600 dark:hover:bg-gray-600 disabled:opacity-50"
        >
          {loading ? 'Uppdaterar…' : 'Uppdatera'}
        </button>
      </div>

      {error && (
        <p className="text-sm text-red-600 dark:text-red-400">Kunde inte hämta historik: {error}</p>
      )}
      {!error && !loading && periods.length === 0 && (
        <p className="text-sm text-gray-500 dark:text-gray-400">
          Ingen laddning registrerad för valt intervall.
        </p>
      )}

      {periods.length > 0 && (
        <>
          <ChartCard
            title={
              HOURLY_WINDOWS.includes(window)
                ? 'Laddad energi per timme (kWh)'
                : 'Laddad energi per dag (kWh)'
            }
          >
            <BarChart data={chartData} margin={{ top: 5, right: 20, left: 0, bottom: 5 }}>
              <CartesianGrid stroke={colors.grid} strokeOpacity={0.3} strokeWidth={0.5} />
              <XAxis dataKey="label" tick={{ fill: colors.text, fontSize: 11 }} interval="preserveStartEnd" />
              <YAxis
                tick={{ fill: colors.text, fontSize: 12 }}
                tickFormatter={(v: number) => `${v} kWh`}
                width={55}
              />
              <Tooltip contentStyle={tooltipStyle} formatter={formatEnergy} />
              <Bar dataKey="kwhCharged" name="Laddat" fill={colors.energy} />
            </BarChart>
          </ChartCard>

          <ChartCard title="Snittpris betalt vs. rent spotpris (kr/kWh)">
            <LineChart data={chartData} margin={{ top: 5, right: 20, left: 0, bottom: 5 }}>
              <CartesianGrid stroke={colors.grid} strokeOpacity={0.3} strokeWidth={0.5} />
              <XAxis dataKey="label" tick={{ fill: colors.text, fontSize: 11 }} interval="preserveStartEnd" />
              <YAxis
                tick={{ fill: colors.text, fontSize: 12 }}
                tickFormatter={(v: number) => `${v.toFixed(1)}`}
                width={40}
              />
              <Tooltip contentStyle={tooltipStyle} formatter={formatPrice} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Line
                type="monotone"
                dataKey="avgSpotPriceSekPerKwh"
                name="Spotpris"
                stroke={colors.spotPrice}
                strokeDasharray="4 3"
                strokeWidth={1.5}
                dot={false}
                connectNulls
              />
              <Line
                type="monotone"
                dataKey="avgPaidSekPerKwh"
                name="Betalt (allt inkl.)"
                stroke={colors.paidPrice}
                strokeWidth={2}
                dot={false}
                connectNulls
              />
            </LineChart>
          </ChartCard>

          <ChartCard title="Kumulativt sedan valt intervalls start: kr och kWh">
            <LineChart data={chartData} margin={{ top: 5, right: 20, left: 0, bottom: 5 }}>
              <CartesianGrid stroke={colors.grid} strokeOpacity={0.3} strokeWidth={0.5} />
              <XAxis dataKey="label" tick={{ fill: colors.text, fontSize: 11 }} interval="preserveStartEnd" />
              <YAxis
                yAxisId="kwh"
                tick={{ fill: colors.text, fontSize: 12 }}
                tickFormatter={(v: number) => `${v.toFixed(0)}`}
                width={45}
              />
              <YAxis
                yAxisId="cost"
                orientation="right"
                tick={{ fill: colors.text, fontSize: 12 }}
                tickFormatter={(v: number) => `${v.toFixed(0)} kr`}
                width={55}
              />
              <Tooltip
                contentStyle={tooltipStyle}
                formatter={(value: unknown, name: string) =>
                  name === 'Totalt kr' ? formatCost(value) : formatEnergy(value)
                }
              />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Line
                yAxisId="kwh"
                type="monotone"
                dataKey="cumulativeKwh"
                name="Totalt kWh"
                stroke={colors.energy}
                strokeWidth={2}
                dot={false}
              />
              <Line
                yAxisId="cost"
                type="monotone"
                dataKey="cumulativeCostSek"
                name="Totalt kr"
                stroke={colors.cumulativeCost}
                strokeWidth={2}
                dot={false}
              />
            </LineChart>
          </ChartCard>
        </>
      )}
    </div>
  );
}
