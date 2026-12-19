import { Car } from 'lucide-react';
import { StatusCard } from './SystemStatusCard';
import { useEvSchedulerStatus, EvSchedulerStatusResponse } from '../hooks/useEvSchedulerStatus';

// Swedish labels for scheduler.decide()'s status values
// (core/zaptec/scheduler.py's three-tier model, Fas 5d 2026-10-30; the
// "blocked_battery_discharging" status that used to live here was removed
// in Fas 10, 2026-12-19 — see that module's own docstring), plus the one
// state that never comes from decide() itself: on but not yet ticked once
// since startup (status === null).
const STATUS_LABELS: Record<string, string> = {
  no_data: 'Ingen data',
  not_plugged_in: 'Ej inkopplad',
  already_full: 'Fulladdad',
  allowed_override: 'Laddar — override aktiv',
  allowed_floor_unconditional: 'Laddar — under golvet',
  allowed_mid_cheap_price: 'Laddar — billig timme',
  allowed_mid_solar_surplus: 'Laddar — solöverskott',
  blocked_mid_tier_waiting: 'Väntar — mitt-tak, inget undantag än',
  allowed_top_cheap_price: 'Laddar — mycket billig timme',
  allowed_top_solar_surplus: 'Laddar — solöverskott',
  blocked_top_tier_waiting: 'Väntar — nära fullt, inget undantag än',
};

const STATUS_COLORS: Record<string, 'blue' | 'green' | 'yellow' | 'red' | 'purple'> = {
  no_data: 'red',
  not_plugged_in: 'blue',
  already_full: 'blue',
  allowed_override: 'green',
  allowed_floor_unconditional: 'green',
  allowed_mid_cheap_price: 'green',
  allowed_mid_solar_surplus: 'green',
  blocked_mid_tier_waiting: 'blue',
  allowed_top_cheap_price: 'green',
  allowed_top_solar_surplus: 'green',
  blocked_top_tier_waiting: 'blue',
};

function statusLabel(status: EvSchedulerStatusResponse['status']): string {
  if (status === null) return 'Väntar på första mätningen…';
  return STATUS_LABELS[status] ?? status;
}

function statusColor(
  status: EvSchedulerStatusResponse['status'],
): 'blue' | 'green' | 'yellow' | 'red' | 'purple' {
  if (status === null) return 'blue';
  return STATUS_COLORS[status] ?? 'blue';
}

/**
 * Fas 5c's one visible piece of EV-scheduler UI: what the price/SOC/solar
 * gate is doing right now, plus the one-shot override button. Mirrors
 * GovernorStatusCard's shape (reuse StatusCard, self-fetching hook) and
 * the same "never a recomputed hypothetical" contract — this reflects
 * _poll_ev_charging's last applied decision exactly as ev_scheduler_api.py
 * returns it.
 */
export default function EvSchedulerStatusCard() {
  const {
    enabled,
    evSocPercent,
    floorSocCapPercent,
    midSocCapPercent,
    overrideRequested,
    status,
    reason,
    error,
    requestingOverride,
    requestOverride,
  } = useEvSchedulerStatus();

  const keyValue = !enabled ? 'Av' : statusLabel(status);
  const color = !enabled ? 'blue' : statusColor(status);

  return (
    <StatusCard
      title="EV-laddning (pris/SOC)"
      icon={Car}
      color={color}
      keyMetric="Status"
      keyValue={keyValue}
      keyUnit=""
      keyAnnotation={
        error
          ? [`Kunde inte nå API:t: ${error}`]
          : enabled && reason
            ? [reason]
            : undefined
      }
      metrics={[
        {
          label: 'SOC (nu)',
          value: evSocPercent !== null ? evSocPercent.toFixed(0) : '—',
          unit: '%',
        },
        {
          label: 'Golv / Mitt-tak',
          value: `${floorSocCapPercent !== null ? floorSocCapPercent.toFixed(0) : '—'} / ${
            midSocCapPercent !== null ? midSocCapPercent.toFixed(0) : '—'
          }`,
          unit: '%',
        },
      ]}
      headerRight={
        enabled ? (
          <button
            type="button"
            onClick={requestOverride}
            disabled={requestingOverride || overrideRequested}
            className={`text-xs font-medium px-2.5 py-1 rounded-md border transition-colors ${
              overrideRequested
                ? 'bg-green-100 text-green-800 border-green-300 dark:bg-green-900/30 dark:text-green-400 dark:border-green-700 cursor-default'
                : 'bg-white text-gray-700 border-gray-300 hover:bg-gray-50 dark:bg-gray-700 dark:text-gray-200 dark:border-gray-600 dark:hover:bg-gray-600 disabled:opacity-50'
            }`}
            title="Ladda till 100% under denna laddsession, oavsett SOC-tak/pris/sol. Nollställs automatiskt nästa gång bilen kopplas in."
          >
            {overrideRequested ? 'Override aktiv' : 'Ladda till 100 % (denna session)'}
          </button>
        ) : undefined
      }
    />
  );
}
