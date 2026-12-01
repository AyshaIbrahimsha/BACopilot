"use client";

import clsx from "clsx";
import { Loader2 } from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode } from "react";

export function Button({
  variant = "primary",
  size = "md",
  loading,
  className,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "ghost" | "outline" | "danger";
  /** sm: compact, to sit on one line with inputs and selects in a toolbar. */
  size?: "sm" | "md";
  loading?: boolean;
}) {
  return (
    <button
      {...props}
      disabled={props.disabled || loading}
      className={clsx(
        "inline-flex items-center rounded-lg font-semibold transition disabled:cursor-not-allowed disabled:opacity-50",
        size === "sm" ? "gap-1.5 px-3 py-1 text-[13px]" : "gap-2 px-3.5 py-2 text-sm",
        variant === "primary" && "bg-accent text-white shadow-[0_0_0_1px_rgba(255,122,31,.4)] hover:bg-accent-strong",
        variant === "secondary" && "border border-line-strong bg-transparent text-fg hover:bg-panel-2",
        variant === "outline" && "border border-line-strong bg-transparent text-accent hover:border-accent",
        variant === "ghost" && "text-muted hover:bg-panel-2 hover:text-fg",
        variant === "danger" && "bg-rose-600 text-white hover:bg-rose-700",
        className,
      )}
    >
      {loading && <Loader2 className={size === "sm" ? "h-3.5 w-3.5 animate-spin" : "h-4 w-4 animate-spin"} />}
      {children}
    </button>
  );
}

export function Card({ title, actions, children, className }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={clsx("rounded-2xl border border-line bg-panel", className)}>
      {(title || actions) && (
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 pb-2 pt-4">
          <h2 className="font-display text-[15px] font-extrabold uppercase tracking-wider text-muted">{title}</h2>
          <div className="flex flex-wrap items-center gap-2">{actions}</div>
        </div>
      )}
      <div className="p-5 pt-3">{children}</div>
    </section>
  );
}

const GOOD = "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30";
const BAD = "bg-rose-500/15 text-rose-300 ring-rose-500/30";
const WARN = "bg-amber-500/15 text-amber-300 ring-amber-500/30";
const INFO = "bg-sky-500/15 text-sky-300 ring-sky-500/30";

const TONES: Record<string, string> = {
  critical: "bg-red-500/20 text-red-300 ring-red-500/40",
  high: "bg-orange-500/20 text-orange-300 ring-orange-500/40",
  medium: "bg-yellow-500/15 text-yellow-300 ring-yellow-500/30",
  low: "bg-zinc-500/20 text-zinc-300 ring-zinc-500/30",
  positive: GOOD,
  negative: BAD,
  boundary: "bg-violet-500/15 text-violet-300 ring-violet-500/30",
  validation: INFO,
  succeeded: GOOD,
  extracted: GOOD,
  parsed: INFO,
  passed: GOOD,
  approved: GOOD,
  Verified: GOOD,
  Covered: INFO,
  failed: BAD,
  Failed: BAD,
  "No story": BAD,
  "No functional requirement": BAD,
  "Not covered": WARN,
  "Story not approved": "bg-zinc-500/20 text-zinc-300 ring-zinc-500/30",
  Blocked: WARN,
  rejected: "bg-zinc-600/30 text-zinc-400 ring-zinc-500/30",
  open: WARN,
  resolved: GOOD,
  dismissed: "bg-zinc-600/30 text-zinc-400 ring-zinc-500/30",
  parsing: WARN,
  extracting: WARN,
  uploaded: WARN,
  "sev-high": BAD,
  "sev-medium": WARN,
  "sev-low": INFO,
  domain: "bg-yellow-900/40 text-yellow-400 ring-yellow-600/40",
  accent: "bg-accent text-white ring-accent",
};

export function Badge({ children, tone }: { children: ReactNode; tone?: string }) {
  const key = tone ?? String(children);
  return (
    <span
      className={clsx(
        "inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-semibold ring-1 ring-inset",
        TONES[key] ?? "bg-panel-2 text-muted ring-line-strong",
      )}
    >
      {children}
    </span>
  );
}

export function CountPill({ value }: { value: number | string }) {
  return <span className="rounded-full bg-accent px-2 py-0.5 text-xs font-extrabold text-white">{value}</span>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-xl border border-dashed border-line-strong p-8 text-center text-sm text-muted">{children}</div>;
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p className="rounded-lg bg-rose-500/10 px-3 py-2 text-sm text-rose-300 ring-1 ring-inset ring-rose-500/30">
      {error instanceof Error ? error.message : String(error)}
    </p>
  );
}

export function Spinner() {
  return <Loader2 className="h-5 w-5 animate-spin text-subtle" />;
}

export function ScorePill({ score }: { score: number | null }) {
  if (score == null) return <span className="text-xs text-subtle">—</span>;
  const tone = score >= 80 ? GOOD : score >= 65 ? WARN : BAD;
  return <span className={clsx("rounded-full px-2 py-0.5 text-xs font-bold ring-1 ring-inset", tone)}>{score}/100</span>;
}
