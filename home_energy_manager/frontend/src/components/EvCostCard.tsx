import { useState } from 'react';
import { DollarSign } from 'lucide-react';
import { useZaptecSavings, ZaptecSavingsWindow } from '../hooks/useZaptecSavings';

const WINDOW_OPTIONS: { label: string; window: ZaptecSavingsWindow }[] = [
  { label: 'Idag', window: 'today' },
  { label: '7 dagar', window: '7d' },
  { label: '30 dagar', window: '30d' },
  { label: 'Sedan start', window: 'all' },
];

// "Elbil"-sidan (2026-12-20): the living version of the one-off manual
// calculation from earlier the same day ("Räkna ut vad det kostat att
// ladda elbilen per kwh inkl alla avgifter i genomsnitt sedan den togs i
// bruk") — backed by GET /api/zaptec/savings (core/zaptec/history.py),
// which applies the exact same buy-price formula
// core/bess/price_manager.py uses for every other price decision in this
// app, so this card's number and the scheduler's own price gate can never
// quietly disagree.
//
// Unlike NibeSavingsCard (today-only, a MODEL estimate of avoided heat
// loss), this card shows an ACTUAL historical average, not a model — every
// kWh and kr here came from Home Assistant's own long-term statistics, not
// an assumption about what would have happened otherwise. "Sedan start"
// reaches back to 2026-08-20, the Zaptec energy counter's own HA
// integration start date.
export default function EvCostCard() {
  const [window, setWindow] = useState<ZaptecSavingsWindow>('30d');
  const { totalKwh, totalCostSek, avgPaidSekPerKwh, avgSpotSekPerKwh, diffSekPerKwh, loading, error } =
    useZaptecSavings(window);

  return (
    <div className="border rounded-lg p-4 border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-800">
      <div className="flex items-center justify-between mb-2">
        <div className="flex items-center text-sm text-gray-500 dark:text-gray-400">
          <DollarSign className="h-4 w-4 mr-1.5" />
          Snittkostnad elbilsladdning
        </div>
        <div className="flex gap-1.5">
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
      </div>

      {totalKwh > 0 ? (
        <>
          <div className="text-2xl font-bold text-gray-900 dark:text-gray-100">
            {avgPaidSekPerKwh.toFixed(2)}{' '}
            <span className="text-sm font-normal text-gray-500 dark:text-gray-400">kr/kWh</span>
          </div>
          <div className="text-xs text-gray-500 dark:text-gray-400 mt-1">
            {totalKwh.toFixed(1)} kWh laddat · {totalCostSek.toFixed(0)} kr totalt
          </div>
          <div className="text-xs text-gray-400 dark:text-gray-500 mt-2">
            Varav rent spotpris (Nord Pool SE3, momsinkl.): {avgSpotSekPerKwh.toFixed(2)} kr/kWh —
            påslag, nätöverföring och skatt står för {diffSekPerKwh.toFixed(2)} kr/kWh av
            snittpriset ovan. Fast abonnemangsavgift (nätavtalet) ingår inte, bara det
            rörliga priset per kWh.
          </div>
        </>
      ) : (
        <div className="text-sm text-gray-500 dark:text-gray-400">
          {loading ? 'Hämtar…' : 'Ingen laddning registrerad för vald period.'}
        </div>
      )}

      {error && (
        <div className="text-xs text-red-500 dark:text-red-400 mt-2">
          Kunde inte nå API:t: {error}
        </div>
      )}
    </div>
  );
}
