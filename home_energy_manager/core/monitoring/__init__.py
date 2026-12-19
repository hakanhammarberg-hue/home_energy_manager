"""core.monitoring — cross-cutting health checks that don't belong to any
single device integration (Nibe, BESS, Zaptec, Perific).

STATUS: staleness_watchdog.py (Fas 11, 2026-12-19) — detects sensors that
keep reporting the same frozen value far longer than is plausible, even
though Home Assistant never marks them unavailable. See that module's own
docstring for the incident that motivated it.
"""
