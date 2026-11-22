import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Activity, Battery, Download, Home, Settings, Sun, Zap } from 'lucide-react';
import api from '../lib/api';
import { downloadDebugBundle } from '../lib/reportProblem';
import SystemHealthComponent from '../components/SystemHealth';
import type { HealthStatus } from '../types';
import { HomeFormSection } from '../components/settings/HomeFormSection';
import type { HomeForm } from '../components/settings/HomeFormSection';
import { PricingFormSection } from '../components/settings/PricingFormSection';
import type { PricingForm } from '../components/settings/PricingFormSection';
import { BatteryFormSection } from '../components/settings/BatteryFormSection';
import type { BatteryForm } from '../components/settings/BatteryFormSection';
import { SensorConfigSection } from '../components/settings/SensorConfigSection';
import type { InverterForm } from '../components/settings/SensorConfigSection';
import { AIAnalystSettings } from '../components/settings/AIAnalystSettings';
import type { AIAnalystForm } from '../components/settings/AIAnalystSettings';
import { SavingsHistorySection } from '../components/settings/SavingsHistorySection';
import { emptyPerPlatformSensors, getActiveSensorsFlat } from '../lib/sensorDefinitions';
import type { PerPlatformSensors } from '../lib/sensorDefinitions';
import { SectionCard, toggle, numField } from '../components/settings/FormHelpers';

// ---------------------------------------------------------------------------
// Local types
// ---------------------------------------------------------------------------

type Tab = 'home' | 'pricing' | 'battery' | 'sensors' | 'system';

interface Toast {
  type: 'success' | 'error';
  message: string;
}

// ---------------------------------------------------------------------------
// Empty form defaults
// ---------------------------------------------------------------------------

const EMPTY_BATTERY: BatteryForm = {
  totalCapacity: 0, minSoc: 0, maxSoc: 100,
  maxChargeDischargePowerKw: 0,
  cycleCostPerKwh: 0,
  efficiencyCharge: 97, efficiencyDischarge: 97,
  temperatureDeratingEnabled: false,
  inverterMaxAcPowerKw: 0, inverterAcPowerMargin: 0.05,
  exportCurtailmentEnabled: false, exportCurtailmentPriceFloor: 0,
};
const EMPTY_HOME: HomeForm = {
  consumption: 3.5, consumptionStrategy: 'fixed',
  maxFuseCurrent: 25, voltage: 230, safetyMarginFactor: 1.0,
  phaseCount: 3, powerMonitoringEnabled: true,
  managedLoadSensors: [],
};
const EMPTY_PRICING: PricingForm = {
  currency: 'SEK',
  provider: 'nordpool_official', nordpoolConfigEntryId: '',
  nordpoolEntity: '',
  octopusImportTodayEntity: '', octopusImportTomorrowEntity: '',
  octopusExportTodayEntity: '', octopusExportTomorrowEntity: '',
  entsoeEntity: '',
  area: '', markupRate: 0, vatMultiplier: 1.25, additionalCosts: 0,
  taxReduction: 0, spotMultiplier: 1.0, exportSpotMultiplier: 1.0,
};
const EMPTY_INVERTER: InverterForm = { inverterPlatform: 'growatt_server_min', deviceId: '', controlMode: 'tou' };

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const SettingsPage: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  // ── active tab ─────────────────────────────────────────────────────────
  const validTabs: Tab[] = ['home', 'pricing', 'battery', 'sensors', 'system'];
  const initialTab = searchParams.get('tab') as Tab;
  const [tab, setTab] = useState<Tab>(validTabs.includes(initialTab) ? initialTab : 'sensors');

  // ── form state ─────────────────────────────────────────────────────────
  const [batteryForm, setBatteryForm] = useState<BatteryForm>(EMPTY_BATTERY);
  const [homeForm, setHomeForm] = useState<HomeForm>(EMPTY_HOME);
  const [pricingForm, setPricingForm] = useState<PricingForm>(EMPTY_PRICING);
  const [inverterForm, setInverterForm] = useState<InverterForm>(EMPTY_INVERTER);
  const [sensors, setSensors] = useState<PerPlatformSensors>(emptyPerPlatformSensors());
  const [aiForm, setAiForm] = useState<AIAnalystForm>({ apiKey: '', model: 'claude-sonnet-4-6', enabled: true });
  const [demoEnabled, setDemoEnabled] = useState(false);
  const [savedDemoEnabled, setSavedDemoEnabled] = useState(false);
  const [showEnableDemoConfirm, setShowEnableDemoConfirm] = useState(false);
  // Fas 3b: peak-power governor (EV lever). A feature flag, not the safety
  // switch — no confirm dialog like Demo Mode's, since ZaptecController's
  // writes are already gated by the shared demo_mode/test_mode flag above.
  const [governorEnabled, setGovernorEnabled] = useState(false);
  const [savedGovernorEnabled, setSavedGovernorEnabled] = useState(false);
  const [governorTargetKw, setGovernorTargetKw] = useState(12.0);
  const [savedGovernorTargetKw, setSavedGovernorTargetKw] = useState(12.0);
  // Added 2026-10-05 — the ceiling peak_governor restores Zaptec's current
  // toward when back under budget. Was hard-coded; see backend/app.py's
  // ev_max_current_a comment. 16 matches Håkan's previously-confirmed
  // real installation limit, not a code default picked arbitrarily here.
  const [governorEvMaxCurrentA, setGovernorEvMaxCurrentA] = useState(16.0);
  const [savedGovernorEvMaxCurrentA, setSavedGovernorEvMaxCurrentA] = useState(16.0);
  // Fas 5c: EV price/SOC/solar scheduler. Same feature-flag reasoning as
  // the governor above — no confirm dialog, ZaptecController's writes are
  // already gated by demo_mode/test_mode. overrideRequested isn't a form
  // field here — it's set via the dashboard card's own button (POST
  // /api/ev-scheduler/override), not saved from this page.
  const [evSchedulerEnabled, setEvSchedulerEnabled] = useState(false);
  const [savedEvSchedulerEnabled, setSavedEvSchedulerEnabled] = useState(false);
  // Fas 5d (2026-10-30): the old single evSocCapPercent is gone — see
  // core/zaptec/scheduler.py's module docstring for the three-tier model
  // (floor/mid/top) these two fields drive instead.
  const [evFloorSocCapPercent, setEvFloorSocCapPercent] = useState(40.0);
  const [savedEvFloorSocCapPercent, setSavedEvFloorSocCapPercent] = useState(40.0);
  const [evMidSocCapPercent, setEvMidSocCapPercent] = useState(75.0);
  const [savedEvMidSocCapPercent, setSavedEvMidSocCapPercent] = useState(75.0);
  const [evLowPriceThresholdOre, setEvLowPriceThresholdOre] = useState(0.0);
  const [savedEvLowPriceThresholdOre, setSavedEvLowPriceThresholdOre] = useState(0.0);
  const [evCheapPricePercentile, setEvCheapPricePercentile] = useState(0.5);
  const [savedEvCheapPricePercentile, setSavedEvCheapPricePercentile] = useState(0.5);
  const [evVeryCheapPricePercentile, setEvVeryCheapPricePercentile] = useState(0.15);
  const [savedEvVeryCheapPricePercentile, setSavedEvVeryCheapPricePercentile] = useState(0.15);
  const [evMinSolarSurplusKw, setEvMinSolarSurplusKw] = useState(0.0);
  const [savedEvMinSolarSurplusKw, setSavedEvMinSolarSurplusKw] = useState(0.0);
  // Fas 4b: Nibe F750 heat-pump comfort levers. Same feature-flag reasoning
  // as the governor/EV scheduler above — writes are already gated by the
  // shared demo_mode/test_mode flag via NibeController.test_mode.
  const [nibeEnabled, setNibeEnabled] = useState(false);
  const [savedNibeEnabled, setSavedNibeEnabled] = useState(false);
  const [nibeDhwLuxuryEnabled, setNibeDhwLuxuryEnabled] = useState(false);
  const [savedNibeDhwLuxuryEnabled, setSavedNibeDhwLuxuryEnabled] = useState(false);
  const [nibeCheapPricePercentile, setNibeCheapPricePercentile] = useState(0.5);
  const [savedNibeCheapPricePercentile, setSavedNibeCheapPricePercentile] = useState(0.5);
  const [nibeMinSolarSurplusKw, setNibeMinSolarSurplusKw] = useState(0.0);
  const [savedNibeMinSolarSurplusKw, setSavedNibeMinSolarSurplusKw] = useState(0.0);
  // NINTH LEVER (2026-10-13): nibe.dhw_price_control_enabled — a second,
  // independent DHW comfort-mode lever that structurally can never command
  // Lyxläge ("aldrig mha elpatron"), built so Håkan can get price-aware
  // varmvatten savings without the Lyxläge toggle's reward state. Mutually
  // exclusive with nibeDhwLuxuryEnabled above — both write
  // select.hot_water_comfort_mode_47041, so the backend (PATCH /api/settings)
  // rejects turning both on at once; see core/nibe/decision.py's
  // decide_dhw_price_control().
  const [nibeDhwPriceControlEnabled, setNibeDhwPriceControlEnabled] = useState(false);
  const [savedNibeDhwPriceControlEnabled, setSavedNibeDhwPriceControlEnabled] = useState(false);
  const [nibeDhwPriceControlCheapPercentile, setNibeDhwPriceControlCheapPercentile] =
    useState(0.35);
  const [
    savedNibeDhwPriceControlCheapPercentile,
    setSavedNibeDhwPriceControlCheapPercentile,
  ] = useState(0.35);
  const [nibeDhwPriceControlExpensivePercentile, setNibeDhwPriceControlExpensivePercentile] =
    useState(0.65);
  const [
    savedNibeDhwPriceControlExpensivePercentile,
    setSavedNibeDhwPriceControlExpensivePercentile,
  ] = useState(0.65);
  const [nibeDhwTankFloorC, setNibeDhwTankFloorC] = useState(42.0);
  const [savedNibeDhwTankFloorC, setSavedNibeDhwTankFloorC] = useState(42.0);
  const [nibeDhwPriceControlMaxEconomyS, setNibeDhwPriceControlMaxEconomyS] = useState(72000.0);
  const [
    savedNibeDhwPriceControlMaxEconomyS,
    setSavedNibeDhwPriceControlMaxEconomyS,
  ] = useState(72000.0);
  // TENTH LEVER (2026-11-21): nibe.dhw_boost_enabled — "Ok bygg det så".
  // Layered on top of dhwPriceControlEnabled above, not a replacement for
  // it: boosts DHW toward ~55°C only when that lever's own cheap-price/
  // solar-surplus condition is proven, instead of a constant 55°C target
  // (explicitly NOT what Håkan asked for — "Jag vill inte att pumpen
  // konstant ska sikta på 55 grader"). Requires dhwPriceControlEnabled to
  // already be on (backend/api.py refuses to persist it otherwise) — see
  // core/nibe/decision.py's TENTH LEVER section.
  const [nibeDhwBoostEnabled, setNibeDhwBoostEnabled] = useState(false);
  const [savedNibeDhwBoostEnabled, setSavedNibeDhwBoostEnabled] = useState(false);
  const [nibeDhwBoostStartTempC, setNibeDhwBoostStartTempC] = useState(50.0);
  const [savedNibeDhwBoostStartTempC, setSavedNibeDhwBoostStartTempC] = useState(50.0);
  const [nibeDhwBoostStopTempC, setNibeDhwBoostStopTempC] = useState(55.0);
  const [savedNibeDhwBoostStopTempC, setSavedNibeDhwBoostStopTempC] = useState(55.0);
  const [nibeDhwBoostMaxElAddPowerKw, setNibeDhwBoostMaxElAddPowerKw] = useState(0.1);
  const [
    savedNibeDhwBoostMaxElAddPowerKw,
    setSavedNibeDhwBoostMaxElAddPowerKw,
  ] = useState(0.1);
  // Added 2026-10-05, revised 2026-10-06 — effektvakt (power-guard) lever.
  // effektvaktGovernorEnabled is the master on/off switch, still False by
  // default. effektvaktBaselineKw/effektvaktFloorKw replace the old single
  // effektvaktMaxPowerKw guess (6.0) with two real, Håkan-confirmed values:
  // 3.0kW is what he's manually dialled in at the pump's own panel, 1.0kW
  // is the floor he approved in chat ("som lägst 1 kw låter bra") — see
  // core/governor/peak_governor.py's decide_nibe_effektvakt() for how both
  // are actually used now that this toggle does something.
  const [effektvaktGovernorEnabled, setEffektvaktGovernorEnabled] = useState(false);
  const [savedEffektvaktGovernorEnabled, setSavedEffektvaktGovernorEnabled] = useState(false);
  const [effektvaktBaselineKw, setEffektvaktBaselineKw] = useState(3.0);
  const [savedEffektvaktBaselineKw, setSavedEffektvaktBaselineKw] = useState(3.0);
  const [effektvaktFloorKw, setEffektvaktFloorKw] = useState(1.0);
  const [savedEffektvaktFloorKw, setSavedEffektvaktFloorKw] = useState(1.0);
  // Fas 6 (2026-10-09): anti-dormancy wake-up pulse — see
  // core/bess/battery_override.py's module docstring. Only the automatic
  // pulse's settings live here; the manual force-charge override itself
  // (overrideForceChargeUntil) is managed exclusively by the dashboard
  // button/BatteryOverrideCard, not editable from Settings — see
  // backend/battery_override_api.py's PATCH validation for why.
  const [antiDormancyEnabled, setAntiDormancyEnabled] = useState(false);
  const [savedAntiDormancyEnabled, setSavedAntiDormancyEnabled] = useState(false);
  const [antiDormancySocThreshold, setAntiDormancySocThreshold] = useState(15.0);
  const [savedAntiDormancySocThreshold, setSavedAntiDormancySocThreshold] = useState(15.0);
  const [antiDormancyIdleMinutes, setAntiDormancyIdleMinutes] = useState(30.0);
  const [savedAntiDormancyIdleMinutes, setSavedAntiDormancyIdleMinutes] = useState(30.0);
  const [antiDormancyPulseMinutes, setAntiDormancyPulseMinutes] = useState(5.0);
  const [savedAntiDormancyPulseMinutes, setSavedAntiDormancyPulseMinutes] = useState(5.0);

  // ── saved snapshots (for dirty detection) ──────────────────────────────
  const savedBattery = useRef<string>('');
  const savedHome = useRef<string>('');
  const savedPricing = useRef<string>('');
  const savedInverter = useRef<string>('');
  const savedSensors = useRef<string>('');
  const savedAi = useRef<string>('');

  // Sensor keys arrive in arbitrary order from different sources (backend
  // load vs. auto-configure merge), so sort keys recursively before comparing.
  const stableStringify = (obj: unknown): string => {
    const sortKeys = (val: unknown): unknown => {
      if (val && typeof val === 'object' && !Array.isArray(val)) {
        const sorted: Record<string, unknown> = {};
        for (const k of Object.keys(val as Record<string, unknown>).sort()) {
          sorted[k] = sortKeys((val as Record<string, unknown>)[k]);
        }
        return sorted;
      }
      return val;
    };
    return JSON.stringify(sortKeys(obj));
  };

  const isDirty: Record<Tab, boolean> = {
    home: JSON.stringify(homeForm) !== savedHome.current,
    pricing: JSON.stringify(pricingForm) !== savedPricing.current,
    battery:
      JSON.stringify(batteryForm) !== savedBattery.current ||
      JSON.stringify(inverterForm) !== savedInverter.current,
    sensors: stableStringify(sensors) !== savedSensors.current,
    system:
      demoEnabled !== savedDemoEnabled ||
      JSON.stringify(aiForm) !== savedAi.current ||
      governorEnabled !== savedGovernorEnabled ||
      governorTargetKw !== savedGovernorTargetKw ||
      governorEvMaxCurrentA !== savedGovernorEvMaxCurrentA ||
      evSchedulerEnabled !== savedEvSchedulerEnabled ||
      evFloorSocCapPercent !== savedEvFloorSocCapPercent ||
      evMidSocCapPercent !== savedEvMidSocCapPercent ||
      evLowPriceThresholdOre !== savedEvLowPriceThresholdOre ||
      evCheapPricePercentile !== savedEvCheapPricePercentile ||
      evVeryCheapPricePercentile !== savedEvVeryCheapPricePercentile ||
      evMinSolarSurplusKw !== savedEvMinSolarSurplusKw ||
      nibeEnabled !== savedNibeEnabled ||
      nibeDhwLuxuryEnabled !== savedNibeDhwLuxuryEnabled ||
      nibeCheapPricePercentile !== savedNibeCheapPricePercentile ||
      nibeMinSolarSurplusKw !== savedNibeMinSolarSurplusKw ||
      nibeDhwPriceControlEnabled !== savedNibeDhwPriceControlEnabled ||
      nibeDhwPriceControlCheapPercentile !== savedNibeDhwPriceControlCheapPercentile ||
      nibeDhwPriceControlExpensivePercentile !== savedNibeDhwPriceControlExpensivePercentile ||
      nibeDhwTankFloorC !== savedNibeDhwTankFloorC ||
      nibeDhwPriceControlMaxEconomyS !== savedNibeDhwPriceControlMaxEconomyS ||
      nibeDhwBoostEnabled !== savedNibeDhwBoostEnabled ||
      nibeDhwBoostStartTempC !== savedNibeDhwBoostStartTempC ||
      nibeDhwBoostStopTempC !== savedNibeDhwBoostStopTempC ||
      nibeDhwBoostMaxElAddPowerKw !== savedNibeDhwBoostMaxElAddPowerKw ||
      effektvaktGovernorEnabled !== savedEffektvaktGovernorEnabled ||
      effektvaktBaselineKw !== savedEffektvaktBaselineKw ||
      effektvaktFloorKw !== savedEffektvaktFloorKw ||
      antiDormancyEnabled !== savedAntiDormancyEnabled ||
      antiDormancySocThreshold !== savedAntiDormancySocThreshold ||
      antiDormancyIdleMinutes !== savedAntiDormancyIdleMinutes ||
      antiDormancyPulseMinutes !== savedAntiDormancyPulseMinutes,
  };

  // ── loading / saving / error state ────────────────────────────────────
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<Toast | null>(null);

  // ── health status map (sensor_key → status) ────────────────────────────
  const [sensorStatus, setSensorStatus] = useState<Record<string, HealthStatus>>({});


  // ── sensor group expand state ─────────────────────────────────────────

  // ── auto-configure ────────────────────────────────────────────────────
  const [discovering, setDiscovering] = useState(false);
  const [lastDiscoveredAt, setLastDiscoveredAt] = useState<string | null>(null);

  // ── auto-dismiss toast ────────────────────────────────────────────────
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 4000);
    return () => clearTimeout(t);
  }, [toast]);

  // ── load all settings on mount ────────────────────────────────────────
  const loadAll = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [settingsRes, healthRes] = await Promise.all([
        api.get('/api/settings'),
        api.get('/api/system-health').catch(() => ({ data: null })),
      ]);

      const s = settingsRes.data;
      const bat_s = s.battery ?? {};
      const home_s = s.home ?? {};
      const elec_s = s.electricityPrice ?? {};
      const prov_s = s.energyProvider ?? {};
      const growatt_s = s.growatt ?? {};
      const nordpool = prov_s.nordpoolOfficial ?? {};
      const nordpoolCustom = prov_s.nordpoolHacs ?? {};
      const octopus = prov_s.octopus ?? {};
      const entsoe = prov_s.entsoe ?? {};

      const bat: BatteryForm = {
        totalCapacity: bat_s.totalCapacity ?? 0,
        minSoc: bat_s.minSoc ?? 0,
        maxSoc: bat_s.maxSoc ?? 100,
        maxChargeDischargePowerKw: bat_s.maxChargePowerKw ?? 0,
        cycleCostPerKwh: bat_s.cycleCostPerKwh ?? 0,
        efficiencyCharge: bat_s.efficiencyCharge ?? 0.97,
        efficiencyDischarge: bat_s.efficiencyDischarge ?? 0.95,
        temperatureDeratingEnabled: bat_s.temperatureDerating?.enabled ?? false,
        inverterMaxAcPowerKw: bat_s.inverterMaxAcPowerKw ?? 0,
        inverterAcPowerMargin: bat_s.inverterAcPowerMargin ?? 0.05,
        exportCurtailmentEnabled: bat_s.exportCurtailmentEnabled ?? false,
        exportCurtailmentPriceFloor: bat_s.exportCurtailmentPriceFloor ?? 0,
      };
      setBatteryForm(bat);
      savedBattery.current = JSON.stringify(bat);

      const h: HomeForm = {
        consumption: home_s.defaultHourly ?? 3.5,
        consumptionStrategy: home_s.consumptionStrategy ?? 'fixed',
        maxFuseCurrent: home_s.maxFuseCurrent ?? 25,
        voltage: home_s.voltage ?? 230,
        safetyMarginFactor: home_s.safetyMargin ?? 1.0,
        phaseCount: home_s.phaseCount ?? 3,
        powerMonitoringEnabled: home_s.powerMonitoringEnabled ?? true,
        managedLoadSensors: home_s.managedLoadSensors ?? [],
      };
      setHomeForm(h);
      savedHome.current = JSON.stringify(h);

      const p: PricingForm = {
        currency: home_s.currency ?? '',
        provider: prov_s.provider ?? 'nordpool_official',
        nordpoolConfigEntryId: nordpool.configEntryId ?? '',
        nordpoolEntity: nordpoolCustom.entity ?? '',
        octopusImportTodayEntity: octopus.importTodayEntity ?? '',
        octopusImportTomorrowEntity: octopus.importTomorrowEntity ?? '',
        octopusExportTodayEntity: octopus.exportTodayEntity ?? '',
        octopusExportTomorrowEntity: octopus.exportTomorrowEntity ?? '',
        entsoeEntity: entsoe.entity ?? '',
        area: elec_s.area ?? '',
        markupRate: elec_s.markupRate ?? 0,
        vatMultiplier: elec_s.vatMultiplier ?? 1.25,
        additionalCosts: elec_s.additionalCosts ?? 0,
        taxReduction: elec_s.taxReduction ?? 0,
        spotMultiplier: elec_s.spotMultiplier ?? 1.0,
        exportSpotMultiplier: elec_s.exportSpotMultiplier ?? 1.0,
      };
      setPricingForm(p);
      savedPricing.current = JSON.stringify(p);

      const invNew = s.inverter ?? {};
      const uiType = invNew.platform ?? 'growatt_server_min';
      // The Huawei battery device_id lives on the inverter section; every
      // other platform's device_id is the Growatt cloud one. Loading the
      // wrong one leaves the field blank on a Huawei install and a save
      // then cross-writes it into the other platform's section.
      const isHuawei = uiType === 'huawei_solar_luna2000';
      const inv: InverterForm = {
        inverterPlatform: uiType,
        deviceId: (isHuawei ? invNew.deviceId : growatt_s.deviceId) ?? '',
        controlMode: (invNew.controlMode as 'tou' | 'vpp' | undefined) ?? 'tou',
        serviceDomain: (invNew.serviceDomain as string | undefined) ?? '',
        resolvedServiceDomain: (invNew.resolvedServiceDomain as string | undefined) ?? '',
      };
      setInverterForm(inv);
      savedInverter.current = JSON.stringify(inv);

      const sen: PerPlatformSensors = s.sensors && 'platform' in s.sensors
        ? s.sensors as PerPlatformSensors
        : emptyPerPlatformSensors();
      setSensors(sen);
      savedSensors.current = stableStringify(sen);

      const ai_s = s.aiAnalyst ?? {};
      const ai: AIAnalystForm = {
        apiKey: ai_s.apiKey ?? '',
        model: ai_s.model ?? 'claude-sonnet-4-6',
        enabled: ai_s.enabled ?? true,
      };
      setAiForm(ai);
      savedAi.current = JSON.stringify(ai);

      const dm = s.demoMode || s.demo_mode || {};
      setDemoEnabled(dm.enabled ?? false);
      setSavedDemoEnabled(dm.enabled ?? false);

      const gov = s.governor ?? {};
      setGovernorEnabled(gov.enabled ?? false);
      setSavedGovernorEnabled(gov.enabled ?? false);
      setGovernorTargetKw(gov.targetKw ?? 12.0);
      setSavedGovernorTargetKw(gov.targetKw ?? 12.0);
      setGovernorEvMaxCurrentA(gov.evMaxCurrentA ?? 16.0);
      setSavedGovernorEvMaxCurrentA(gov.evMaxCurrentA ?? 16.0);

      const evSched = s.evScheduler ?? {};
      setEvSchedulerEnabled(evSched.enabled ?? false);
      setSavedEvSchedulerEnabled(evSched.enabled ?? false);
      setEvFloorSocCapPercent(evSched.floorSocCapPercent ?? 40.0);
      setSavedEvFloorSocCapPercent(evSched.floorSocCapPercent ?? 40.0);
      setEvMidSocCapPercent(evSched.midSocCapPercent ?? 75.0);
      setSavedEvMidSocCapPercent(evSched.midSocCapPercent ?? 75.0);
      setEvLowPriceThresholdOre(evSched.lowPriceThresholdOre ?? 0.0);
      setSavedEvLowPriceThresholdOre(evSched.lowPriceThresholdOre ?? 0.0);
      setEvCheapPricePercentile(evSched.cheapPricePercentile ?? 0.5);
      setSavedEvCheapPricePercentile(evSched.cheapPricePercentile ?? 0.5);
      setEvVeryCheapPricePercentile(evSched.veryCheapPricePercentile ?? 0.15);
      setSavedEvVeryCheapPricePercentile(evSched.veryCheapPricePercentile ?? 0.15);
      setEvMinSolarSurplusKw(evSched.minSolarSurplusKw ?? 0.0);
      setSavedEvMinSolarSurplusKw(evSched.minSolarSurplusKw ?? 0.0);

      const nibe = s.nibe ?? {};
      setNibeEnabled(nibe.enabled ?? false);
      setSavedNibeEnabled(nibe.enabled ?? false);
      setNibeDhwLuxuryEnabled(nibe.dhwLuxuryEnabled ?? false);
      setSavedNibeDhwLuxuryEnabled(nibe.dhwLuxuryEnabled ?? false);
      setNibeCheapPricePercentile(nibe.cheapPricePercentile ?? 0.5);
      setSavedNibeCheapPricePercentile(nibe.cheapPricePercentile ?? 0.5);
      setNibeMinSolarSurplusKw(nibe.minSolarSurplusKw ?? 0.0);
      setSavedNibeMinSolarSurplusKw(nibe.minSolarSurplusKw ?? 0.0);
      setNibeDhwPriceControlEnabled(nibe.dhwPriceControlEnabled ?? false);
      setSavedNibeDhwPriceControlEnabled(nibe.dhwPriceControlEnabled ?? false);
      setNibeDhwPriceControlCheapPercentile(nibe.dhwPriceControlCheapPercentile ?? 0.35);
      setSavedNibeDhwPriceControlCheapPercentile(
        nibe.dhwPriceControlCheapPercentile ?? 0.35,
      );
      setNibeDhwPriceControlExpensivePercentile(
        nibe.dhwPriceControlExpensivePercentile ?? 0.65,
      );
      setSavedNibeDhwPriceControlExpensivePercentile(
        nibe.dhwPriceControlExpensivePercentile ?? 0.65,
      );
      setNibeDhwTankFloorC(nibe.dhwTankFloorC ?? 42.0);
      setSavedNibeDhwTankFloorC(nibe.dhwTankFloorC ?? 42.0);
      setNibeDhwPriceControlMaxEconomyS(nibe.dhwPriceControlMaxEconomyS ?? 72000.0);
      setSavedNibeDhwPriceControlMaxEconomyS(
        nibe.dhwPriceControlMaxEconomyS ?? 72000.0,
      );
      setNibeDhwBoostEnabled(nibe.dhwBoostEnabled ?? false);
      setSavedNibeDhwBoostEnabled(nibe.dhwBoostEnabled ?? false);
      setNibeDhwBoostStartTempC(nibe.dhwBoostStartTempC ?? 50.0);
      setSavedNibeDhwBoostStartTempC(nibe.dhwBoostStartTempC ?? 50.0);
      setNibeDhwBoostStopTempC(nibe.dhwBoostStopTempC ?? 55.0);
      setSavedNibeDhwBoostStopTempC(nibe.dhwBoostStopTempC ?? 55.0);
      setNibeDhwBoostMaxElAddPowerKw(nibe.dhwBoostMaxElAddPowerKw ?? 0.1);
      setSavedNibeDhwBoostMaxElAddPowerKw(nibe.dhwBoostMaxElAddPowerKw ?? 0.1);
      setEffektvaktGovernorEnabled(nibe.effektvaktGovernorEnabled ?? false);
      setSavedEffektvaktGovernorEnabled(nibe.effektvaktGovernorEnabled ?? false);
      setEffektvaktBaselineKw(nibe.effektvaktBaselineKw ?? 3.0);
      setSavedEffektvaktBaselineKw(nibe.effektvaktBaselineKw ?? 3.0);
      setEffektvaktFloorKw(nibe.effektvaktFloorKw ?? 1.0);
      setSavedEffektvaktFloorKw(nibe.effektvaktFloorKw ?? 1.0);

      const batteryOverride = s.batteryOverride ?? {};
      setAntiDormancyEnabled(batteryOverride.antiDormancyEnabled ?? false);
      setSavedAntiDormancyEnabled(batteryOverride.antiDormancyEnabled ?? false);
      setAntiDormancySocThreshold(batteryOverride.antiDormancySocThreshold ?? 15.0);
      setSavedAntiDormancySocThreshold(batteryOverride.antiDormancySocThreshold ?? 15.0);
      setAntiDormancyIdleMinutes(batteryOverride.antiDormancyIdleMinutes ?? 30.0);
      setSavedAntiDormancyIdleMinutes(batteryOverride.antiDormancyIdleMinutes ?? 30.0);
      setAntiDormancyPulseMinutes(batteryOverride.antiDormancyPulseMinutes ?? 5.0);
      setSavedAntiDormancyPulseMinutes(batteryOverride.antiDormancyPulseMinutes ?? 5.0);

      if (healthRes.data?.checks) {
        const map: Record<string, HealthStatus> = {};
        for (const component of healthRes.data.checks) {
          for (const check of component.checks ?? []) {
            if (check.key) map[check.key] = check.status;
          }
        }
        setSensorStatus(map);
      }
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : 'Failed to load settings');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { loadAll(); }, [loadAll]);

  // ── auto-configure (in-place discovery) ──────────────────────────────
  const runAutoDiscover = async () => {
    setDiscovering(true);
    try {
      const res = await api.post('/api/setup/discover');
      const d = res.data;

      if (d.platformSensors && typeof d.platformSensors === 'object') {
        setSensors(prev => {
          const next = { ...prev };
          // Merge discovered platform sensors into each platform sub-dict
          for (const [platId, platMap] of Object.entries(d.platformSensors as Record<string, Record<string, string>>)) {
            if (platId in next && platId !== 'platform' && platId !== 'shared') {
              const existing = (next as Record<string, Record<string, string>>)[platId] ?? {};
              const merged: Record<string, string> = { ...existing };
              for (const [k, v] of Object.entries(platMap)) {
                if (v) merged[k] = v;
              }
              (next as Record<string, Record<string, string>>)[platId] = merged;
            }
          }
          // Merge shared sensors from flat discovery result
          if (d.sensors) {
            const shared = { ...(next.shared ?? {}) };
            for (const [k, v] of Object.entries(d.sensors as Record<string, string>)) {
              // Only merge keys that belong to shared integrations
              if (v && !(k in ((next as Record<string, Record<string, string>>)[next.platform] ?? {}))) {
                shared[k] = v;
              }
            }
            next.shared = shared;
          }
          return next;
        });
      }

      const detected = d.detectedInverterPlatforms ?? [];
      const detectedPlatform = detected[0] ?? null;
      if (detectedPlatform) {
        setInverterForm(f => ({ ...f, inverterPlatform: detectedPlatform }));
      }
      if (d.growattDeviceId) {
        setInverterForm(f => ({ ...f, deviceId: d.growattDeviceId }));
      }

      // Only update discovery fields that actually changed.
      // Never overwrite user-configured price calculation fields
      // (vatMultiplier, markupRate, additionalCosts, taxReduction).
      // Use area from matching integration: official if available,
      // otherwise HACS custom — never mix the two.
      const discoveredArea = d.nordpoolConfigEntryId
        ? d.nordpoolArea : d.nordpoolCustomArea;

      setPricingForm(f => {
        const next = { ...f };
        let changed = false;
        if (d.nordpoolConfigEntryId && d.nordpoolConfigEntryId !== f.nordpoolConfigEntryId) {
          next.nordpoolConfigEntryId = d.nordpoolConfigEntryId; changed = true;
        }
        if (discoveredArea && discoveredArea !== f.area) {
          next.area = discoveredArea; changed = true;
        }
        if (d.currency && d.currency !== f.currency) {
          next.currency = d.currency; changed = true;
        }
        return changed ? next : f;
      });

      if (d.detectedPhaseCount) {
        setHomeForm(f => ({ ...f, phaseCount: d.detectedPhaseCount }));
      }

      setLastDiscoveredAt(new Date().toLocaleTimeString());
      const sensorCount = d.sensors ? Object.keys(d.sensors).filter(k => d.sensors[k]).length : 0;
      setToast({
        type: 'success',
        message: `Auto-configure found ${sensorCount} sensors${detectedPlatform ? `, ${detectedPlatform} inverter` : ''}${discoveredArea ? `, area ${discoveredArea}` : ''}. Review and save.`,
      });

      const healthRes = await api.get('/api/system-health').catch(() => ({ data: null }));
      if (healthRes.data?.checks) {
        const map: Record<string, HealthStatus> = {};
        for (const component of healthRes.data.checks) {
          for (const check of component.checks ?? []) {
            if (check.key) map[check.key] = check.status;
          }
        }
        setSensorStatus(map);
      }
    } catch (err) {
      setToast({ type: 'error', message: err instanceof Error ? err.message : 'Auto-configure failed' });
    } finally {
      setDiscovering(false);
    }
  };

  // ── health check refresh ──────────────────────────────────────────────
  const checkAndUpdateSensorHealth = async (currentSensors: Record<string, string>): Promise<string[]> => {
    try {
      const res = await api.get('/api/system-health').catch(() => ({ data: null }));
      if (res.data?.checks) {
        const map: Record<string, HealthStatus> = {};
        for (const component of res.data.checks) {
          for (const check of component.checks ?? []) {
            if (check.key) map[check.key] = check.status;
          }
        }
        setSensorStatus(map);
        return Object.entries(currentSensors)
          .filter(([k, v]) => v && map[k] === 'ERROR')
          .map(([, v]) => v);
      }
    } catch { /* non-fatal */ }
    return [];
  };

  // ── save handlers ─────────────────────────────────────────────────────

  const saveHome = async () => {
    setSaving(true);
    try {
      await api.patch('/api/settings', {
        home: {
          defaultHourly: homeForm.consumption,
          consumptionStrategy: homeForm.consumptionStrategy,
          maxFuseCurrent: homeForm.maxFuseCurrent,
          voltage: homeForm.voltage,
          safetyMargin: homeForm.safetyMarginFactor,
          phaseCount: homeForm.phaseCount,
          powerMonitoringEnabled: homeForm.powerMonitoringEnabled,
          // Drop blank rows left by "+ Add managed load sensor" — the API
          // rejects an empty string as an invalid entity ID.
          managedLoadSensors: homeForm.managedLoadSensors.filter(Boolean),
          currency: pricingForm.currency,
        },
      });
      savedHome.current = JSON.stringify(homeForm);
      setToast({ type: 'success', message: 'Home settings saved.' });
    } catch (err) {
      setToast({ type: 'error', message: err instanceof Error ? err.message : 'Save failed.' });
    } finally {
      setSaving(false);
    }
  };

  const savePricing = async () => {
    setSaving(true);
    try {
      await api.patch('/api/settings', {
        electricityPrice: {
          area: pricingForm.area,
          markupRate: pricingForm.markupRate,
          vatMultiplier: pricingForm.vatMultiplier,
          additionalCosts: pricingForm.additionalCosts,
          taxReduction: pricingForm.taxReduction,
          spotMultiplier: pricingForm.spotMultiplier,
          exportSpotMultiplier: pricingForm.exportSpotMultiplier,
          useActualPrice: false,
        },
        energyProvider: {
          provider: pricingForm.provider,
          nordpoolOfficial: { configEntryId: pricingForm.nordpoolConfigEntryId },
          nordpoolHacs: { entity: pricingForm.nordpoolEntity },
          octopus: {
            importTodayEntity: pricingForm.octopusImportTodayEntity,
            importTomorrowEntity: pricingForm.octopusImportTomorrowEntity,
            exportTodayEntity: pricingForm.octopusExportTodayEntity,
            exportTomorrowEntity: pricingForm.octopusExportTomorrowEntity,
          },
          entsoe: { entity: pricingForm.entsoeEntity },
        },
        home: { currency: pricingForm.currency },
      });
      savedPricing.current = JSON.stringify(pricingForm);
      savedHome.current = JSON.stringify(homeForm);
      setToast({ type: 'success', message: 'Electricity pricing settings saved.' });
    } catch (err) {
      setToast({ type: 'error', message: err instanceof Error ? err.message : 'Save failed.' });
    } finally {
      setSaving(false);
    }
  };

  const saveBattery = async () => {
    setSaving(true);
    try {
      const saved = await api.patch('/api/settings', {
        battery: {
          totalCapacity: batteryForm.totalCapacity,
          minSoc: batteryForm.minSoc,
          maxSoc: batteryForm.maxSoc,
          maxChargePowerKw: batteryForm.maxChargeDischargePowerKw,
          maxDischargePowerKw: batteryForm.maxChargeDischargePowerKw,
          cycleCostPerKwh: batteryForm.cycleCostPerKwh,
          efficiencyCharge: batteryForm.efficiencyCharge,
          efficiencyDischarge: batteryForm.efficiencyDischarge,
          inverterMaxAcPowerKw: batteryForm.inverterMaxAcPowerKw,
          inverterAcPowerMargin: batteryForm.inverterAcPowerMargin,
          exportCurtailmentEnabled: batteryForm.exportCurtailmentEnabled,
          exportCurtailmentPriceFloor: batteryForm.exportCurtailmentPriceFloor,
          temperatureDerating: {
            enabled: batteryForm.temperatureDeratingEnabled,
            weatherEntity: sensors.shared?.['weather_entity'] ?? '',
          },
        },
        ...(inverterForm.inverterPlatform === 'huawei_solar_luna2000'
          ? {}
          : { growatt: { deviceId: inverterForm.deviceId } }),
        inverter: {
          platform: inverterForm.inverterPlatform,
          controlMode: inverterForm.controlMode ?? 'tou',
          serviceDomain: inverterForm.serviceDomain ?? '',
          ...(inverterForm.inverterPlatform === 'huawei_solar_luna2000'
            ? { deviceId: inverterForm.deviceId }
            : {}),
        },
      });
      savedBattery.current = JSON.stringify(batteryForm);
      // The effective domain is computed server-side and changes when the
      // platform or override does — take it from the save response rather
      // than leaving the placeholder showing the value fetched at page load.
      const resolved = (saved as { inverter?: { resolvedServiceDomain?: string } })
        ?.inverter?.resolvedServiceDomain;
      const updatedInverter = resolved === undefined
        ? inverterForm
        : { ...inverterForm, resolvedServiceDomain: resolved };
      setInverterForm(updatedInverter);
      savedInverter.current = JSON.stringify(updatedInverter);
      setToast({ type: 'success', message: 'Battery settings saved.' });
    } catch (err) {
      setToast({ type: 'error', message: err instanceof Error ? err.message : 'Save failed.' });
    } finally {
      setSaving(false);
    }
  };

  const saveSensors = async () => {
    setSaving(true);
    try {
      await api.patch('/api/settings', {
        sensors,
        energyProvider: {
          provider: pricingForm.provider,
          nordpoolOfficial: { configEntryId: pricingForm.nordpoolConfigEntryId },
          nordpoolHacs: { entity: pricingForm.nordpoolEntity },
          octopus: {
            importTodayEntity: pricingForm.octopusImportTodayEntity,
            importTomorrowEntity: pricingForm.octopusImportTomorrowEntity,
            exportTodayEntity: pricingForm.octopusExportTodayEntity,
            exportTomorrowEntity: pricingForm.octopusExportTomorrowEntity,
          },
          entsoe: { entity: pricingForm.entsoeEntity },
        },
      });
      savedSensors.current = stableStringify(sensors);
      savedPricing.current = JSON.stringify(pricingForm);
      const failed = await checkAndUpdateSensorHealth(getActiveSensorsFlat(sensors));
      if (failed.length > 0) {
        setToast({
          type: 'error',
          message: `Saved — but ${failed.length} sensor(s) not found in HA: ${failed.slice(0, 2).join(', ')}${failed.length > 2 ? ` (+${failed.length - 2} more)` : ''}`,
        });
      } else {
        setToast({ type: 'success', message: 'Sensor settings saved.' });
      }
    } catch (err) {
      setToast({ type: 'error', message: err instanceof Error ? err.message : 'Save failed.' });
    } finally {
      setSaving(false);
    }
  };

  const saveSystem = async () => {
    setSaving(true);
    try {
      await api.patch('/api/settings', {
        demoMode: { enabled: demoEnabled },
        aiAnalyst: aiForm,
        governor: {
          enabled: governorEnabled,
          targetKw: governorTargetKw,
          evMaxCurrentA: governorEvMaxCurrentA,
        },
        evScheduler: {
          enabled: evSchedulerEnabled,
          floorSocCapPercent: evFloorSocCapPercent,
          midSocCapPercent: evMidSocCapPercent,
          lowPriceThresholdOre: evLowPriceThresholdOre,
          cheapPricePercentile: evCheapPricePercentile,
          veryCheapPricePercentile: evVeryCheapPricePercentile,
          minSolarSurplusKw: evMinSolarSurplusKw,
        },
        nibe: {
          enabled: nibeEnabled,
          dhwLuxuryEnabled: nibeDhwLuxuryEnabled,
          cheapPricePercentile: nibeCheapPricePercentile,
          minSolarSurplusKw: nibeMinSolarSurplusKw,
          dhwPriceControlEnabled: nibeDhwPriceControlEnabled,
          dhwPriceControlCheapPercentile: nibeDhwPriceControlCheapPercentile,
          dhwPriceControlExpensivePercentile: nibeDhwPriceControlExpensivePercentile,
          dhwTankFloorC: nibeDhwTankFloorC,
          dhwPriceControlMaxEconomyS: nibeDhwPriceControlMaxEconomyS,
          dhwBoostEnabled: nibeDhwBoostEnabled,
          dhwBoostStartTempC: nibeDhwBoostStartTempC,
          dhwBoostStopTempC: nibeDhwBoostStopTempC,
          dhwBoostMaxElAddPowerKw: nibeDhwBoostMaxElAddPowerKw,
          effektvaktGovernorEnabled: effektvaktGovernorEnabled,
          effektvaktBaselineKw: effektvaktBaselineKw,
          effektvaktFloorKw: effektvaktFloorKw,
        },
        batteryOverride: {
          antiDormancyEnabled: antiDormancyEnabled,
          antiDormancySocThreshold: antiDormancySocThreshold,
          antiDormancyIdleMinutes: antiDormancyIdleMinutes,
          antiDormancyPulseMinutes: antiDormancyPulseMinutes,
        },
      });
      setSavedDemoEnabled(demoEnabled);
      savedAi.current = JSON.stringify(aiForm);
      setSavedGovernorEnabled(governorEnabled);
      setSavedGovernorTargetKw(governorTargetKw);
      setSavedGovernorEvMaxCurrentA(governorEvMaxCurrentA);
      setSavedEvSchedulerEnabled(evSchedulerEnabled);
      setSavedEvFloorSocCapPercent(evFloorSocCapPercent);
      setSavedEvMidSocCapPercent(evMidSocCapPercent);
      setSavedEvLowPriceThresholdOre(evLowPriceThresholdOre);
      setSavedEvCheapPricePercentile(evCheapPricePercentile);
      setSavedEvVeryCheapPricePercentile(evVeryCheapPricePercentile);
      setSavedEvMinSolarSurplusKw(evMinSolarSurplusKw);
      setSavedNibeEnabled(nibeEnabled);
      setSavedNibeDhwLuxuryEnabled(nibeDhwLuxuryEnabled);
      setSavedNibeCheapPricePercentile(nibeCheapPricePercentile);
      setSavedNibeMinSolarSurplusKw(nibeMinSolarSurplusKw);
      setSavedNibeDhwPriceControlEnabled(nibeDhwPriceControlEnabled);
      setSavedNibeDhwPriceControlCheapPercentile(nibeDhwPriceControlCheapPercentile);
      setSavedNibeDhwPriceControlExpensivePercentile(nibeDhwPriceControlExpensivePercentile);
      setSavedNibeDhwTankFloorC(nibeDhwTankFloorC);
      setSavedNibeDhwPriceControlMaxEconomyS(nibeDhwPriceControlMaxEconomyS);
      setSavedNibeDhwBoostEnabled(nibeDhwBoostEnabled);
      setSavedNibeDhwBoostStartTempC(nibeDhwBoostStartTempC);
      setSavedNibeDhwBoostStopTempC(nibeDhwBoostStopTempC);
      setSavedNibeDhwBoostMaxElAddPowerKw(nibeDhwBoostMaxElAddPowerKw);
      setSavedEffektvaktGovernorEnabled(effektvaktGovernorEnabled);
      setSavedEffektvaktBaselineKw(effektvaktBaselineKw);
      setSavedEffektvaktFloorKw(effektvaktFloorKw);
      setSavedAntiDormancyEnabled(antiDormancyEnabled);
      setSavedAntiDormancySocThreshold(antiDormancySocThreshold);
      setSavedAntiDormancyIdleMinutes(antiDormancyIdleMinutes);
      setSavedAntiDormancyPulseMinutes(antiDormancyPulseMinutes);
      window.dispatchEvent(new Event('bess:demo-mode-changed'));
      setToast({ type: 'success', message: 'System settings saved.' });
    } catch (err) {
      setToast({ type: 'error', message: err instanceof Error ? err.message : 'Save failed.' });
    } finally {
      setSaving(false);
    }
  };

  const saveHandlers: Record<Tab, (() => Promise<void>) | null> = {
    home: saveHome,
    pricing: savePricing,
    battery: saveBattery,
    sensors: saveSensors,
    system: saveSystem,
  };

  // ── tab definitions ───────────────────────────────────────────────────
  const tabs: { id: Tab; label: string; icon: React.ReactNode }[] = [
    { id: 'sensors', label: 'Integrations', icon: <Sun className="h-4 w-4" /> },
    { id: 'pricing', label: 'Electricity Pricing', icon: <Zap className="h-4 w-4" /> },
    { id: 'battery', label: 'Battery', icon: <Battery className="h-4 w-4" /> },
    { id: 'home', label: 'Home', icon: <Home className="h-4 w-4" /> },
    { id: 'system', label: 'System', icon: <Activity className="h-4 w-4" /> },
  ];

  // ── render ────────────────────────────────────────────────────────────
  return (
    <div className="max-w-3xl mx-auto pb-12 space-y-4">
      {/* Page header */}
      <div>
        <div className="flex items-center space-x-2">
          <Settings className="h-5 w-5 text-gray-500 dark:text-gray-400" />
          <h1 className="text-2xl font-bold text-gray-900 dark:text-white">Settings</h1>
        </div>
        <p className="text-sm text-gray-500 dark:text-gray-400 mt-1">Manage your H.E.M. configuration</p>
      </div>

      {/* Toast */}
      {toast && (
        <div className={`rounded-lg px-4 py-3 text-sm font-medium ${
          toast.type === 'success'
            ? 'bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-700 text-green-800 dark:text-green-300'
            : 'bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-700 text-red-800 dark:text-red-300'
        }`}>
          {toast.message}
        </div>
      )}

      {/* Load error */}
      {loadError && (
        <div className="rounded-lg bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 px-4 py-3 text-sm text-red-800 dark:text-red-300">
          {loadError}
          <button onClick={loadAll} className="ml-3 underline font-medium">Retry</button>
        </div>
      )}

      {loading ? (
        <div className="flex items-center space-x-3 text-gray-500 dark:text-gray-400 py-8">
          <div className="h-5 w-5 border-2 border-blue-500 rounded-full border-t-transparent animate-spin" />
          <span>Loading settings…</span>
        </div>
      ) : (
        <>
          {/* Tab navigation card */}
          <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 overflow-hidden">
            <div className="flex border-b border-gray-200 dark:border-gray-700 overflow-x-auto">
              {tabs.map(t => (
                <button
                  key={t.id}
                  onClick={() => {
                    setTab(t.id);
                    if (t.id === 'sensors' && Object.keys(sensorStatus).length === 0) {
                      checkAndUpdateSensorHealth(getActiveSensorsFlat(sensors));
                    }
                  }}
                  className={`flex items-center space-x-2 px-4 py-3 text-sm font-medium whitespace-nowrap border-b-2 transition-colors ${
                    tab === t.id
                      ? 'border-blue-500 text-blue-600 dark:text-blue-400'
                      : 'border-transparent text-gray-600 dark:text-gray-400 hover:text-gray-900 dark:hover:text-gray-100'
                  }`}
                >
                  {t.icon}
                  <span>{t.label}</span>
                  {isDirty[t.id] && (
                    <span className="inline-block h-2 w-2 rounded-full bg-amber-400" title="Unsaved changes" />
                  )}
                </button>
              ))}
            </div>
            <div className="px-4 py-2 bg-gray-50 dark:bg-gray-800/60 flex items-center justify-between gap-3">
              <p className="text-xs text-gray-500 dark:text-gray-400 flex-1 min-w-0 truncate">
                {tab === 'home' && 'Home electrical setup and consumption prediction for the optimizer.'}
                {tab === 'pricing' && 'Electricity price source and cost calculation (markup, VAT, tax reduction).'}
                {tab === 'battery' && 'Growatt inverter type and battery parameters.'}
                {tab === 'sensors' && 'Inverter platform selection and sensor entity IDs for each integration.'}
                {tab === 'system' && 'Demo mode, AI analyst, diagnostics and debug tools.'}
              </p>
              <div className="flex items-center gap-2 flex-shrink-0">
                <button
                  onClick={runAutoDiscover}
                  disabled={discovering}
                  className="px-4 py-1 bg-green-600 text-white rounded-lg hover:bg-green-700 font-medium text-xs disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-1.5"
                >
                  {discovering
                    ? <div className="h-3 w-3 border-2 border-white rounded-full border-t-transparent animate-spin" />
                    : <Zap className="h-3 w-3" />}
                  <span>{discovering ? 'Scanning…' : 'Auto-Configure'}</span>
                </button>
                <button
                  onClick={() => saveHandlers[tab]?.()}
                  disabled={saving || !isDirty[tab] || !saveHandlers[tab]}
                  className="px-4 py-1 bg-blue-500 text-white rounded-lg hover:bg-blue-600 font-medium text-xs disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-1.5"
                >
                  {saving && <div className="h-3 w-3 border-2 border-white rounded-full border-t-transparent animate-spin" />}
                  <span>Save</span>
                </button>
              </div>
            </div>
          </div>

          {/* ── Home ─────────────────────────────────────────────────────── */}
          {tab === 'home' && (
            <HomeFormSection form={homeForm} onChange={setHomeForm} sensors={getActiveSensorsFlat(sensors)} />
          )}

          {/* ── Electricity Pricing ──────────────────────────────────────── */}
          {tab === 'pricing' && (
            <PricingFormSection form={pricingForm} onChange={setPricingForm} />
          )}

          {/* ── Battery ──────────────────────────────────────────────────── */}
          {tab === 'battery' && (
            <BatteryFormSection
              form={batteryForm}
              onChange={setBatteryForm}
              currency={pricingForm.currency}
              weatherEntity={sensors.shared?.['weather_entity']}
            />
          )}

          {/* ── Sensors ──────────────────────────────────────────────────── */}
          {tab === 'sensors' && (
            <div className="space-y-3">
              {lastDiscoveredAt && (
                <p className="text-xs text-gray-400 dark:text-gray-500 px-1">Last scanned: {lastDiscoveredAt}</p>
              )}
              <SensorConfigSection
                sensors={sensors}
                onChange={setSensors}
                inverterForm={inverterForm}
                onInverterChange={(newForm) => {
                  setInverterForm(newForm);
                  // SensorConfigSection handles updating sensors.platform via onChange
                }}
                sensorStatus={sensorStatus}
              />
            </div>
          )}

          {/* ── System ───────────────────────────────────────────────────── */}
          {tab === 'system' && (
            <div className="space-y-6">
              {/* Demo Mode */}
              <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 p-4 space-y-3">
                <h3 className="text-sm font-semibold text-gray-900 dark:text-white">Demo Mode</h3>
                <div className="flex items-center justify-between">
                  <p className="text-sm text-gray-500 dark:text-gray-400">
                    Read-only — optimizer runs but does not control the inverter
                  </p>
                  <button
                    onClick={() => {
                      if (!demoEnabled) {
                        setShowEnableDemoConfirm(true);
                      } else {
                        setDemoEnabled(false);
                      }
                    }}
                    className={`relative inline-flex h-6 w-11 flex-shrink-0 items-center rounded-full transition-colors ${
                      demoEnabled ? 'bg-blue-600' : 'bg-gray-400'
                    }`}
                    role="switch"
                    aria-checked={demoEnabled}
                  >
                    <span
                      className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                        demoEnabled ? 'translate-x-6' : 'translate-x-1'
                      }`}
                    />
                  </button>
                </div>
                {demoEnabled && (
                  <div className="p-2 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-700 rounded-md text-xs text-blue-700 dark:text-blue-300">
                    Currently in demo mode. Savings shown are theoretical estimates.
                  </div>
                )}
                {showEnableDemoConfirm && (
                  <div className="bg-yellow-50 dark:bg-yellow-900/20 border border-yellow-300 dark:border-yellow-700 rounded-lg p-4">
                    <p className="text-sm text-yellow-800 dark:text-yellow-300 font-medium">Switch to demo mode?</p>
                    <p className="text-xs text-gray-600 dark:text-gray-400 mt-1">The system will stop sending commands to your inverter.</p>
                    <div className="flex gap-2 mt-3">
                      <button
                        onClick={() => setShowEnableDemoConfirm(false)}
                        className="px-3 py-1.5 text-xs text-gray-600 dark:text-gray-400 bg-gray-200 dark:bg-gray-700 rounded hover:bg-gray-300 dark:hover:bg-gray-600"
                      >
                        Cancel
                      </button>
                      <button
                        onClick={() => {
                          setDemoEnabled(true);
                          setShowEnableDemoConfirm(false);
                        }}
                        className="px-3 py-1.5 text-xs text-white bg-blue-600 rounded hover:bg-blue-500"
                      >
                        Enable Demo Mode
                      </button>
                    </div>
                  </div>
                )}
              </div>

              {/* Fas 3b: peak-power governor (EV lever) */}
              <SectionCard
                title="Effektvakt (EV-laddning)"
                description="Sänker automatiskt Zaptecs laddström (och pausar vid behov) när hushållets totaleffekt går över måleffekten."
              >
                {toggle('Aktiverad', governorEnabled, setGovernorEnabled)}
                {numField('Måleffekt', governorTargetKw, setGovernorTargetKw, {
                  min: 3,
                  max: 25,
                  step: 0.5,
                  unit: 'kW',
                })}
                {numField(
                  'Max laddström (normalläge)',
                  governorEvMaxCurrentA,
                  setGovernorEvMaxCurrentA,
                  { min: 6, max: 20, step: 1, unit: 'A' },
                )}
                <p className="text-xs text-gray-500 dark:text-gray-400">
                  Denna brytare styr bara om Effektvakten är aktiv — den är inte samma sak som
                  Demo Mode ovan. Är Demo Mode påslaget skickas ändå inga kommandon till Zaptec,
                  precis som för batteriet, eftersom båda delar samma säkerhetsspärr. Max
                  laddström är taket Effektvakten återställer mot när hushållet är under
                  måleffekten igen — golvet är alltid 6 A (laddarens eget golv). Håkans tidigare
                  bekräftade installationsgräns var 16 A/3-fas; högre än det är bara säkert om
                  säkring/kabeldragning faktiskt klarar det.
                </p>
              </SectionCard>

              {/* Fas 5d: EV price/SOC/solar scheduler — three-tier SOC model */}
              <SectionCard
                title="EV-laddning (pris/SOC/sol)"
                description="Tre nivåer: under golvet laddas bilen alltid, oavsett pris eller sol. Mellan golv och mitt-tak krävs billigt pris ELLER solöverskott. Över mitt-taket, upp till 100 %, krävs gratis/väldigt billigt pris ELLER solöverskott. Override-knappen för att ladda till 100 % oavsett nivå finns på Dashboard-kortet, inte här."
              >
                {toggle('Aktiverad', evSchedulerEnabled, setEvSchedulerEnabled)}
                {numField('Golv — ladda alltid upp till', evFloorSocCapPercent, setEvFloorSocCapPercent, {
                  min: 0,
                  max: 100,
                  step: 1,
                  unit: '%',
                })}
                {numField('Mitt-tak — "goda förutsättningar" upp till', evMidSocCapPercent, setEvMidSocCapPercent, {
                  min: 0,
                  max: 100,
                  step: 1,
                  unit: '%',
                })}
                {numField(
                  'Andel billigaste timmar (golv–mitt-tak)',
                  evCheapPricePercentile,
                  setEvCheapPricePercentile,
                  { min: 0, max: 1, step: 0.05 },
                )}
                {numField(
                  'Andel billigaste timmar (mitt-tak–100 %)',
                  evVeryCheapPricePercentile,
                  setEvVeryCheapPricePercentile,
                  { min: 0, max: 1, step: 0.05 },
                )}
                {numField(
                  'Gratisgräns (öre/kWh, gäller båda övre nivåerna)',
                  evLowPriceThresholdOre,
                  setEvLowPriceThresholdOre,
                  { min: -1000, max: 1000, step: 1, unit: 'öre/kWh' },
                )}
                {numField(
                  'Min. solöverskott för att ladda (över golvet)',
                  evMinSolarSurplusKw,
                  setEvMinSolarSurplusKw,
                  { min: 0, max: 20, step: 0.1, unit: 'kW' },
                )}
                <p className="text-xs text-gray-500 dark:text-gray-400">
                  Denna brytare styr bara om schemaläggaren är aktiv — inte samma sak som Demo
                  Mode ovan. Batteriet laddar aldrig ur till bilen oavsett dessa inställningar.
                  När laddning tillåts specifikt på grund av solöverskott (inte pris eller
                  golvet) begränsas laddströmmen till ungefär det överskottet räcker till,
                  istället för att dra Effektvaktens fulla "Max laddström" direkt.
                </p>
              </SectionCard>

              {/* Fas 4b: Nibe F750 heat-pump comfort levers */}
              <SectionCard
                title="Nibe F750"
                description="Höjer rumsuppvärmningens värmekurva-offset och/eller sätter varmvatten i Lyxläge vid billig el eller solöverskott — alltid inom effektvaktens utrymme om den är aktiv. 'Lyxläge varmvatten' är samma brytare som Dashboard-kortets egen — går att styra härifrån också, inte en andra oberoende inställning."
              >
                {toggle('Aktiverad (uppvärmning)', nibeEnabled, setNibeEnabled)}
                {toggle('Lyxläge varmvatten', nibeDhwLuxuryEnabled, setNibeDhwLuxuryEnabled)}
                {numField(
                  'Andel billigaste timmar',
                  nibeCheapPricePercentile,
                  setNibeCheapPricePercentile,
                  { min: 0, max: 1, step: 0.05 },
                )}
                {numField(
                  'Min. solöverskott för att boosta',
                  nibeMinSolarSurplusKw,
                  setNibeMinSolarSurplusKw,
                  { min: 0, max: 20, step: 0.1, unit: 'kW' },
                )}
                {toggle(
                  'Prisstyrning varmvatten (aldrig Lyxläge)',
                  nibeDhwPriceControlEnabled,
                  setNibeDhwPriceControlEnabled,
                )}
                {(nibeDhwPriceControlEnabled || nibeDhwLuxuryEnabled) && (
                  <p className="text-xs text-gray-500 dark:text-gray-400">
                    Ömsesidigt uteslutande med &quot;Lyxläge varmvatten&quot; ovan — båda
                    styr samma reglage (varmvattnets komfortläge) och kan inte vara
                    aktiva samtidigt. Den här bryts aldrig till Lyxläge/Smart Control,
                    bara Normal/Ekonomi, så elpatronen kan aldrig startas av den.
                  </p>
                )}
                {numField(
                  'Billig el under',
                  nibeDhwPriceControlCheapPercentile,
                  setNibeDhwPriceControlCheapPercentile,
                  { min: 0, max: 1, step: 0.05 },
                )}
                {numField(
                  'Dyr el över',
                  nibeDhwPriceControlExpensivePercentile,
                  setNibeDhwPriceControlExpensivePercentile,
                  { min: 0, max: 1, step: 0.05 },
                )}
                {numField(
                  'Tankgolv (aldrig lägre, oavsett pris)',
                  nibeDhwTankFloorC,
                  setNibeDhwTankFloorC,
                  { min: 30, max: 65, step: 0.5, unit: '°C' },
                )}
                {numField(
                  'Max sammanhängande Ekonomi',
                  nibeDhwPriceControlMaxEconomyS / 3600,
                  (hours: number) => setNibeDhwPriceControlMaxEconomyS(hours * 3600),
                  { min: 1, max: 48, step: 1, unit: 'h' },
                )}
                {toggle(
                  'Boosta varmvatten mot ~55°C (billig el/solöverskott)',
                  nibeDhwBoostEnabled,
                  setNibeDhwBoostEnabled,
                )}
                {nibeDhwBoostEnabled && !nibeDhwPriceControlEnabled && (
                  <p className="text-xs text-amber-600 dark:text-amber-400">
                    Kräver &quot;Prisstyrning varmvatten&quot; ovan — utan den har denna
                    ingen effekt (sparas, men görs ingenting förrän du slår på den).
                  </p>
                )}
                {nibeDhwBoostEnabled && (
                  <p className="text-xs text-gray-500 dark:text-gray-400">
                    Lagd ovanpå Prisstyrningen ovan, inte ett konstant mål — höjer
                    temporärt Lyxlägets egna temperaturband (annars 58/64°C) mot
                    värdena nedan bara när Prisstyrningen redan bekräftat billig el
                    just nu, eller solöverskott, och elpatronen (int_el_add_power)
                    inte redan drar ström. Rör aldrig golvet eller
                    ekonomi-maxtiden ovan.
                  </p>
                )}
                {numField(
                  'Boost-band, start',
                  nibeDhwBoostStartTempC,
                  setNibeDhwBoostStartTempC,
                  { min: 0, max: 70, step: 0.5, unit: '°C' },
                )}
                {numField(
                  'Boost-band, stopp (~55°C-målet)',
                  nibeDhwBoostStopTempC,
                  setNibeDhwBoostStopTempC,
                  { min: 0, max: 70, step: 0.5, unit: '°C' },
                )}
                {numField(
                  'Elpatron-gräns (blockerar boost över denna)',
                  nibeDhwBoostMaxElAddPowerKw,
                  setNibeDhwBoostMaxElAddPowerKw,
                  { min: 0.01, max: 5, step: 0.01, unit: 'kW' },
                )}
                {toggle(
                  'Effektvakt-styrning (eltillsats)',
                  effektvaktGovernorEnabled,
                  setEffektvaktGovernorEnabled,
                )}
                {numField(
                  'Effektvakt, bas (manuellt satt på pumpen)',
                  effektvaktBaselineKw,
                  setEffektvaktBaselineKw,
                  { min: 0, max: 45, step: 0.5, unit: 'kW' },
                )}
                {numField(
                  'Effektvakt, golv (lägsta vid balansering)',
                  effektvaktFloorKw,
                  setEffektvaktFloorKw,
                  { min: 0, max: 45, step: 0.5, unit: 'kW' },
                )}
                <p className="text-xs text-gray-500 dark:text-gray-400">
                  Aktiv styrning (2026-10-06): när Zaptec-spaken ensam inte räcker för att hålla
                  hushållet under effektvaktens mål i 3 på varandra följande 30s-cykler (90s) sänks
                  pumpens eltillsatstak stegvis mot golvet ovan, och återställs mot basen igen så
                  snart Zaptec-spaken klarar sig själv. "Bas" måste matcha vad som faktiskt är
                  inställt på pumpens egen panel (Max int. add. power) — om du ändrar det där,
                  uppdatera detta fält till samma värde. Se Nibe drift-sidan för live-avläsningen
                  och aktuell status.
                </p>
              </SectionCard>

              {/* Fas 6 (2026-10-09): battery anti-dormancy wake-up pulse */}
              <SectionCard
                title="Batteri — väckning (anti-dvala)"
                description="Laddar batteriet med en kort puls då och då om SOC är lågt och batteriet stått stilla länge, för att förhindra att BMS:en somnar (se driftloggen, punkt 33/34/40). Den manuella tvångsladdningsknappen ligger på Dashboard, inte här."
              >
                {toggle('Väckningspuls aktiverad', antiDormancyEnabled, setAntiDormancyEnabled)}
                {numField(
                  'SOC-tröskel',
                  antiDormancySocThreshold,
                  setAntiDormancySocThreshold,
                  { min: 0, max: 100, step: 1, unit: '%' },
                )}
                {numField(
                  'Stillastående innan puls',
                  antiDormancyIdleMinutes,
                  setAntiDormancyIdleMinutes,
                  { min: 1, max: 180, step: 5, unit: 'min' },
                )}
                {numField(
                  'Pulslängd',
                  antiDormancyPulseMinutes,
                  setAntiDormancyPulseMinutes,
                  { min: 1, max: 60, step: 1, unit: 'min' },
                )}
                <p className="text-xs text-gray-500 dark:text-gray-400">
                  En puls startar bara om batteriets effekt (laddning/urladdning) legat under 10 W
                  i hela "stillastående innan puls"-perioden och SOC är på eller under tröskeln.
                  En redan startad puls körs klart även om du stänger av brytaren mitt i. Pulsen
                  skrivs till växelriktaren var 30:e sekund av samma logik som
                  tvångsladdningsknappen — effektvakten skyddar huvudsäkringen som vanligt.
                </p>
              </SectionCard>

              {/* AI Analyst */}
              <AIAnalystSettings form={aiForm} onChange={setAiForm} />

              {/* Diagnostics */}
              <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 p-4 space-y-4">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-gray-900 dark:text-white">Diagnostics</h3>
                  <button
                    onClick={async () => {
                      try {
                        const filename = await downloadDebugBundle();
                        setToast({ type: 'success', message: `Debug export saved as ${filename}` });
                      } catch {
                        setToast({ type: 'error', message: 'Failed to download debug export.' });
                      }
                    }}
                    className="px-3 py-1.5 text-xs font-medium text-gray-700 dark:text-gray-300 bg-gray-100 dark:bg-gray-700 rounded-lg hover:bg-gray-200 dark:hover:bg-gray-600 flex items-center gap-1.5"
                  >
                    <Download className="h-3.5 w-3.5" />
                    <span>Export Debug Data</span>
                  </button>
                </div>
                <SavingsHistorySection />
                <SystemHealthComponent />
              </div>
            </div>
          )}
        </>
      )}

      {/* Setup wizard re-entry */}
      <div className="mt-8 pt-6 border-t border-gray-200 dark:border-gray-700 text-center">
        <button
          onClick={() => navigate('/setup')}
          className="text-sm text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 underline transition-colors"
        >
          Re-run setup wizard
        </button>
      </div>
    </div>
  );
};

export default SettingsPage;
