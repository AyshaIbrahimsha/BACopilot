"use client";

import clsx from "clsx";
import { Monitor, Moon, Sun } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

export type ThemePreference = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";

import { THEME_DEFAULT, THEME_STORAGE_KEY } from "@/lib/theme-script";

const STORAGE_KEY = THEME_STORAGE_KEY;
const DEFAULT_PREFERENCE: ThemePreference = THEME_DEFAULT; // the avenza look; users can switch

function systemTheme(): ResolvedTheme {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}
const resolve = (p: ThemePreference): ResolvedTheme => (p === "system" ? systemTheme() : p);

function readPreference(): ThemePreference {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    return v === "light" || v === "dark" || v === "system" ? v : DEFAULT_PREFERENCE;
  } catch {
    return DEFAULT_PREFERENCE; // storage blocked (private mode, policy): fall back silently
  }
}

const ThemeContext = createContext<{
  preference: ThemePreference;
  resolved: ResolvedTheme;
  setPreference: (p: ThemePreference) => void;
}>({ preference: DEFAULT_PREFERENCE, resolved: "dark", setPreference: () => {} });

export const useTheme = () => useContext(ThemeContext);

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [preference, setPref] = useState<ThemePreference>(DEFAULT_PREFERENCE);
  const [resolved, setResolved] = useState<ResolvedTheme>("dark");

  const apply = useCallback((p: ThemePreference) => {
    const r = resolve(p);
    document.documentElement.dataset.theme = r;
    setResolved(r);
  }, []);

  // Pick up what the head script already applied, then enable transitions for later switches.
  useEffect(() => {
    const p = readPreference();
    setPref(p);
    apply(p);
    const id = requestAnimationFrame(() => document.documentElement.setAttribute("data-theme-ready", ""));
    return () => cancelAnimationFrame(id);
  }, [apply]);

  // Follow the OS while on "system".
  useEffect(() => {
    if (preference !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => apply("system");
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [preference, apply]);

  const setPreference = useCallback(
    (p: ThemePreference) => {
      setPref(p);
      try {
        localStorage.setItem(STORAGE_KEY, p);
      } catch {
        /* not persisted; still applied for this session */
      }
      apply(p);
    },
    [apply],
  );

  return <ThemeContext.Provider value={{ preference, resolved, setPreference }}>{children}</ThemeContext.Provider>;
}

const OPTIONS: { value: ThemePreference; label: string; icon: typeof Sun }[] = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
];

/** Segmented pill in the header: Light / Dark / System. */
export function ThemeSwitch() {
  const { preference, setPreference } = useTheme();
  return (
    <div role="radiogroup" aria-label="Colour theme" className="flex items-center rounded-full border border-line-strong p-1">
      {OPTIONS.map(({ value, label, icon: Icon }) => {
        const active = preference === value;
        return (
          <button
            key={value}
            type="button"
            role="radio"
            aria-checked={active}
            title={`${label} theme`}
            onClick={() => setPreference(value)}
            className={clsx(
              "flex items-center gap-1.5 rounded-full px-2.5 py-1.5 text-sm transition",
              active ? "bg-accent font-semibold text-white" : "text-muted hover:text-fg",
            )}
          >
            <Icon className="h-4 w-4" />
            <span className="hidden xl:inline">{label}</span>
          </button>
        );
      })}
    </div>
  );
}
