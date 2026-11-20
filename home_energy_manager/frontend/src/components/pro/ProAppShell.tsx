import { Link, useLocation } from 'react-router-dom';
import {
  Home,
  TrendingUp,
  Brain,
  Zap,
  Thermometer,
  Info,
  Settings,
  Sun,
  Moon,
  LayoutGrid,
} from 'lucide-react';
import houseImage from '../../assets/house.jpg';

/**
 * "Pro" app shell (2026-11-20) — the sidebar-navigation layout from
 * designförslag B, the one Håkan picked after reviewing three mockups
 * (see claude/home-energy-manager-live-status-and-next-steps.md). Swapped
 * in by App.tsx in place of the classic sticky-header + horizontal-nav
 * layout when `useUITheme().isPro` is true; renders the exact same
 * <Routes> children either way, so every page keeps working unchanged —
 * only the chrome around it differs.
 *
 * Styling lives in frontend/src/theme/pro-theme.css (`.pro-*` classes),
 * not Tailwind utility classes — the point of the pro theme is a
 * genuinely different visual language (dark-by-default, accent-left-edge
 * panels, tabular numerals) rather than a palette swap within the same
 * component shapes, so it gets its own small stylesheet instead of
 * fighting Tailwind's utility classes with overrides.
 *
 * iPad: the sidebar collapses to a 48px icon-only rail under 1024px —
 * see pro-theme.css's own comment for why that breakpoint and why a rail
 * rather than a horizontal bar (Håkan's Playwright test against real
 * iPad device profiles, 2026-11-20).
 */

interface NavLink {
  to: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  title: string;
}

const NAV_LINKS: NavLink[] = [
  { to: '/', label: 'Dashboard', icon: Home, title: 'Quick overview & live monitoring' },
  { to: '/savings', label: 'Besparing', icon: TrendingUp, title: 'Financial analysis & detailed reports' },
  { to: '/inverter', label: 'Inverter', icon: Zap, title: 'Inverter status & battery schedule management' },
  { to: '/insights', label: 'Insights', icon: Brain, title: 'Prediction vs actual analysis' },
  { to: '/nibe', label: 'Nibe', icon: Thermometer, title: 'Nibe drift just nu & historik' },
  { to: '/hardware', label: 'Hårdvara', icon: Info, title: 'Serienummer, firmware- och modellversioner' },
  { to: '/settings', label: 'Inställningar', icon: Settings, title: 'Battery, grid, pricing, sensors and health' },
];

function isLinkActive(pathname: string, to: string): boolean {
  if (to === '/') {
    const otherPaths = NAV_LINKS.filter((l) => l.to !== '/').map((l) => l.to);
    return pathname === '/' || !otherPaths.some((p) => pathname.startsWith(p));
  }
  return pathname.startsWith(to);
}

interface ProAppShellProps {
  children: React.ReactNode;
  darkMode: boolean;
  onToggleDarkMode: () => void;
  onResetDarkModeToSystem: () => void;
  onSwitchToClassic: () => void;
}

export default function ProAppShell({
  children,
  darkMode,
  onToggleDarkMode,
  onResetDarkModeToSystem,
  onSwitchToClassic,
}: ProAppShellProps) {
  const location = useLocation();

  return (
    <div className="pro-shell">
      <nav className="pro-sidebar" aria-label="Huvudnavigering">
        <div className="pro-brand">
          <img src={houseImage} alt="Hammarbergs hus" />
          <div className="pro-label">
            <b>H.E.M.</b>
            <span className="pro-sub">Hammarberg Energy Mgr</span>
          </div>
        </div>

        {NAV_LINKS.map(({ to, label, icon: Icon, title }) => (
          <Link
            key={to}
            to={to}
            title={title}
            className={`pro-navitem${isLinkActive(location.pathname, to) ? ' active' : ''}`}
          >
            <Icon className="h-5 w-5 shrink-0" />
            <span className="pro-label">{label}</span>
          </Link>
        ))}

        <div className="pro-sidebar-footer">
          <button
            onClick={onToggleDarkMode}
            onDoubleClick={onResetDarkModeToSystem}
            title={`${darkMode ? 'Ljust' : 'Mörkt'} läge • dubbelklicka för systeminställning`}
          >
            {darkMode ? <Sun className="h-4 w-4 shrink-0" /> : <Moon className="h-4 w-4 shrink-0" />}
            <span className="pro-label">Tema</span>
          </button>
          <button onClick={onSwitchToClassic} title="Byt tillbaka till det klassiska gränssnittet">
            <LayoutGrid className="h-4 w-4 shrink-0" />
            <span className="pro-label">Klassiskt läge</span>
          </button>
        </div>
      </nav>

      <main className="pro-main">{children}</main>
    </div>
  );
}
