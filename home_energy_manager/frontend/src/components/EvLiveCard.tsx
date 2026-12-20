import React from 'react';
import { Activity, Battery, Car, Gauge, Thermometer, Zap } from 'lucide-react';
import { useEvLive } from '../hooks/useEvLive';

// "Elbil"-sidan (2026-12-20): the real-time counterpart to EvHistoryCharts'
// multi-hour/day trends and EvSchedulerStatusCard's tier/override status —
// per-phase current/voltage, charging power, this session's energy, and
// the charger's own status/temperature, none of which the 30s-cached
// scheduler decision shows on its own. Same shape and update cadence as
// NibeLiveCard (10s poll via useEvLive) — see that component's own
// comment for why a dedicated live card exists alongside the slower
// status card.

// Swedish labels for the charger's own status sensor
// (sensor.gpn049831_laddstatus) — values confirmed live 2026-12-20 via
// ha_search; unrecognized values fall back to showing the raw string
// rather than hiding it, same "never hide an unrecognized but real value"
// convention as the rest of this app.
const CHARGE_STATUS_LABELS: Record<string, string> = {
  disconnected: 'Ej inkopplad',
  connected_requesting: 'Inkopplad — begär laddning',
  connected_charging: 'Laddar',
  connected_finished: 'Inkopplad — klar',
};

function formatNumber(value: number | null, digits = 1): string {
  return value === null ? '—' : value.toFixed(digits);
}

function formatText(value: string | null): string {
  if (value === null || value === '') return '—';
  return CHARGE_STATUS_LABELS[value] ?? value;
}

function formatBool(value: boolean | null, onLabel = 'Ja', offLabel = 'Nej'): string {
  return value === null ? '—' : value ? onLabel : offLabel;
}

interface TileProps {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  value: string;
  unit?: string;
  highlight?: 'yellow' | 'red';
}

// Same compact tile as NibeLiveCard's own Tile — kept here rather than
// extracted to a shared file since NibeLiveCard's own comment explains it
// was a page-specific sizing decision ("rutorna behöver vara hälften så
// stora"), not a general design-system component yet.
function Tile({ icon: Icon, label, value, unit, highlight }: TileProps) {
  const highlightClasses =
    highlight === 'red'
      ? 'border-red-300 bg-red-50 dark:border-red-800 dark:bg-red-900/20'
      : highlight === 'yellow'
        ? 'border-yellow-300 bg-yellow-50 dark:border-yellow-800 dark:bg-yellow-900/20'
        : 'border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-800';

  return (
    <div className={`border rounded-lg p-2 ${highlightClasses}`}>
      <div className="flex items-center text-[11px] leading-tight text-gray-500 dark:text-gray-400 mb-0.5">
        <Icon className="h-3 w-3 mr-1 flex-shrink-0" />
        <span className="truncate">{label}</span>
      </div>
      <div className="text-sm font-semibold text-gray-900 dark:text-gray-100">
        {value}
        {unit && <span className="text-xs font-normal text-gray-500 dark:text-gray-400 ml-1">{unit}</span>}
      </div>
    </div>
  );
}

const TILE_GRID = 'grid grid-cols-3 sm:grid-cols-6 gap-2';

export default function EvLiveCard() {
  const { live, error, loading } = useEvLive();

  const isCharging = live.charging === true;

  return (
    <div className="space-y-4">
      {error && (
        <div className="text-sm text-red-600 dark:text-red-400">
          Kunde inte nå live-API:t: {error}
        </div>
      )}

      {/* Headline: the charger's own status string, plus online/charging
          flags — mirrors NibeLiveCard's "pump's own Prio register" headline
          tile. */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div className="border rounded-lg p-4 border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-800">
          <div className="flex items-center text-sm text-gray-500 dark:text-gray-400 mb-1">
            <Car className="h-4 w-4 mr-1.5" />
            Status (laddaren själv)
          </div>
          <div className={`text-xl font-semibold ${isCharging ? 'text-green-600 dark:text-green-400' : 'text-gray-900 dark:text-gray-100'}`}>
            {formatText(live.status)}
          </div>
        </div>
        <div className="border rounded-lg p-4 border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-800">
          <div className="text-sm text-gray-500 dark:text-gray-400 mb-1">Online</div>
          <div className="text-base font-semibold text-gray-900 dark:text-gray-100">
            {formatBool(live.online)}
          </div>
        </div>
        <div className="border rounded-lg p-4 border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-800">
          <div className="text-sm text-gray-500 dark:text-gray-400 mb-1">Denna sessionen</div>
          <div className="text-base font-semibold text-gray-900 dark:text-gray-100">
            {formatNumber(live.sessionEnergyKwh, 2)}{' '}
            <span className="text-xs font-normal text-gray-500 dark:text-gray-400">kWh</span>
          </div>
        </div>
      </div>

      {/* Power/current detail */}
      <div className={TILE_GRID}>
        <Tile icon={Zap} label="Laddeffekt" value={formatNumber(live.chargePowerKw, 2)} unit="kW" />
        <Tile icon={Gauge} label="Tilldelad laddström" value={formatNumber(live.assignedCurrentA, 0)} unit="A" />
        <Tile icon={Thermometer} label="Intern temperatur" value={formatNumber(live.internalTempC, 0)} unit="°C" />
      </div>

      {/* Per-phase current/voltage — the three sensor.gpn049831_*_fas_*
          pairs confirmed live via ha_search (2026-12-20). */}
      <div className={TILE_GRID}>
        <Tile icon={Activity} label="Ström, fas 1" value={formatNumber(live.currentPhase1A, 1)} unit="A" />
        <Tile icon={Activity} label="Ström, fas 2" value={formatNumber(live.currentPhase2A, 1)} unit="A" />
        <Tile icon={Activity} label="Ström, fas 3" value={formatNumber(live.currentPhase3A, 1)} unit="A" />
        <Tile icon={Battery} label="Spänning, fas 1" value={formatNumber(live.voltagePhase1V, 0)} unit="V" />
        <Tile icon={Battery} label="Spänning, fas 2" value={formatNumber(live.voltagePhase2V, 0)} unit="V" />
        <Tile icon={Battery} label="Spänning, fas 3" value={formatNumber(live.voltagePhase3V, 0)} unit="V" />
      </div>

      {loading && live.status === null && (
        <div className="text-sm text-gray-400 dark:text-gray-500">Hämtar driftdata…</div>
      )}
    </div>
  );
}
