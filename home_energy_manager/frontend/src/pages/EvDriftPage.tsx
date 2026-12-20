import EvSchedulerStatusCard from '../components/EvSchedulerStatusCard';
import EvLiveCard from '../components/EvLiveCard';
import EvCostCard from '../components/EvCostCard';
import EvHistoryCharts from '../components/EvHistoryCharts';

// Dedicated "Elbil" page (2026-12-20), built at Håkan's explicit request
// ("samla utökad data för elbilen på en egen sida ... redovisa allt som
// kan tänkas vara intressant för den") — same furniture decision as the
// /nibe page: detailed, rarely-glanced-at data belongs on its own page,
// Dashboard keeps only the compact "Zaptec Go 2"/"Elfordon" tiles in
// CompactStatusRow.tsx.
//
// Three sections, not the five the Nibe page has — see
// claude/elbil-sida-plan.md's own build plan for why: "Drift just nu"
// already carries EvSchedulerStatusCard, which has always included the
// one write control this feature has (the "Ladda till 100%" override
// button) — a separate "Styrning" section would just be that same button
// under a second heading, so it's skipped until/unless this grows a
// second control that actually needs its own section. EvSchedulerStatusCard
// itself moves here from DashboardPage.tsx (where it was mounted
// 2026-11-22, full width, as "Elbilsladdning") — same move Nibe's
// NibeStatusCard made onto /nibe.
//
// A tier-distribution breakdown (golv/mitt/topp time-share, how often the
// effektvakt throttled charging) is deliberately NOT here yet — see the
// plan doc's own "(Stretch, egen fas om du vill ha den)" section: it needs
// _poll_ev_charging to start logging its own decision history over time,
// which is materially more work than the rest of this page combined, and
// nothing below depends on it existing.
export default function EvDriftPage() {
  return (
    <div className="space-y-8">
      <div>
        <h2 className="text-xl font-semibold text-gray-900 dark:text-white mb-4">
          Elbil — drift just nu
        </h2>
        <div className="space-y-4">
          <EvSchedulerStatusCard />
          <EvLiveCard />
        </div>
      </div>

      <div>
        <h2 className="text-xl font-semibold text-gray-900 dark:text-white mb-4">
          Kostnad
        </h2>
        <EvCostCard />
      </div>

      <div>
        <h2 className="text-xl font-semibold text-gray-900 dark:text-white mb-4">
          Historik
        </h2>
        <EvHistoryCharts />
      </div>
    </div>
  );
}
