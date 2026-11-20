import { useState, useEffect, useCallback } from 'react';

/**
 * "Klassiskt" vs "Pro" UI-tema (2026-11-20, Håkans designgenomgång av tre
 * mockup-förslag — se claude/home-energy-manager-live-status-and-next-steps.md).
 * Håkan valde förslag B ("Mörk Pro Dashboard": sidonavigering, tätare
 * informationsdensitet, accentfärgad kant per systemtyp) och bad om att
 * kunna växla mellan det gamla och det nya utseendet, inte ett tvingande
 * byte — så båda lever sida vid sida bakom den här väljaren.
 *
 * Helt oberoende av det befintliga ljust/mörkt-läget (App.tsx's `darkMode`,
 * som togglar `.dark` på <html>): detta sätter ENDAST `data-ui-theme` på
 * <html>, och pro-theme.css:s regler är själva skrivna att respektera BÅDA
 * axlarna (`html.dark[data-ui-theme="pro"]` och
 * `html:not(.dark)[data-ui-theme="pro"]`) — exakt samma mönster som
 * mockup B:s egen fristående "Tema"-knapp använde. Fyra kombinationer,
 * alla definierade, aldrig kopplade till varandra.
 *
 * Samma localStorage+useEffect-mönster som App.tsx:s darkMode-state, för
 * att bete sig förutsägbart identiskt (persisteras, ingen flash-of-wrong-
 * theme eftersom body förblir osynlig tills React hydrerar — samma
 * begränsning som redan finns för darkMode idag).
 */
export type UITheme = 'classic' | 'pro';

const STORAGE_KEY = 'hem-ui-theme';

function readStoredTheme(): UITheme {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    return saved === 'pro' ? 'pro' : 'classic';
  } catch {
    // localStorage can throw in locked-down/private-browsing contexts —
    // fall back to the default rather than crashing the whole app.
    return 'classic';
  }
}

export function useUITheme() {
  const [theme, setThemeState] = useState<UITheme>(readStoredTheme);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, theme);
    } catch {
      // Ignore — persistence is a nicety, not a requirement.
    }
    document.documentElement.setAttribute('data-ui-theme', theme);
  }, [theme]);

  const setTheme = useCallback((next: UITheme) => setThemeState(next), []);
  const toggleTheme = useCallback(
    () => setThemeState((prev) => (prev === 'pro' ? 'classic' : 'pro')),
    []
  );

  return { theme, setTheme, toggleTheme, isPro: theme === 'pro' };
}
