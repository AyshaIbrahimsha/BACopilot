"use client";

import clsx from "clsx";
import { ArrowDown, ArrowRight, ArrowUp, CheckCircle2, RotateCcw } from "lucide-react";

/** Result of an "apply recommendations & re-review" job, as returned by the refine_story job. */
export interface RefineJobResult {
  story: string;
  recommendations_applied: number;
  instruction_used: boolean;
  changes: string[];
  criteria: { total: number; reworded: string[]; added: string[]; removed: string[] };
  previous_score: number | null;
  review_score: number | null;
  readiness: { status: "ready" | "needs_clarification" | "high_risk"; label: string } | null;
  previous_status: string;
  status_reset: boolean;
}

const READINESS_DOT = {
  ready: "bg-emerald-400",
  needs_clarification: "bg-amber-400",
  high_risk: "bg-rose-400",
} as const;

// "US-001.AC2" -> "AC2"
const short = (keys: string[]) => keys.map((k) => k.split(".").pop()).join(", ");

function criteriaLine(c: RefineJobResult["criteria"]): string {
  const parts = [
    c.reworded.length && `${c.reworded.length} reworded (${short(c.reworded)})`,
    c.added.length && `${c.added.length} added (${short(c.added)})`,
    c.removed.length && `${c.removed.length} removed (${short(c.removed)})`,
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : "No changes";
}

function appliedLine(r: RefineJobResult): string {
  const recs = r.recommendations_applied === 1 ? "1 recommendation" : `${r.recommendations_applied} recommendations`;
  if (r.recommendations_applied && r.instruction_used) return `with ${recs} and your instruction`;
  if (r.instruction_used) return "with your instruction";
  return `with ${recs}`;
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[96px_1fr] gap-2">
      <dt className="text-subtle">{label}</dt>
      <dd className="text-fg">{children}</dd>
    </div>
  );
}

function ScoreChange({ before, after }: { before: number | null; after: number | null }) {
  if (after == null) return <span className="text-subtle">Not re-scored</span>;
  if (before == null) return <span className="font-semibold">{after}/100</span>;
  const diff = after - before;
  const Icon = diff > 0 ? ArrowUp : diff < 0 ? ArrowDown : ArrowRight;
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <span className="text-muted">{before}</span>
      <ArrowRight className="h-3 w-3 text-subtle" />
      <span className="font-semibold">{after}/100</span>
      <span
        className={clsx(
          "inline-flex items-center text-[11px]",
          diff > 0 ? "text-emerald-300" : diff < 0 ? "text-rose-300" : "text-subtle",
        )}
      >
        <Icon className="h-3 w-3" />
        {diff > 0 ? `improved by ${diff}` : diff < 0 ? `dropped by ${-diff}` : "no change"}
      </span>
    </span>
  );
}

/** Plain-language summary for a BA: what the AI changed in the story and what the new review says. */
export function RefineResult({ result }: { result: RefineJobResult }) {
  return (
    <div className="space-y-2 rounded-md bg-emerald-500/10 p-3 text-xs ring-1 ring-inset ring-emerald-500/30">
      <p className="flex items-start gap-1.5 text-sm font-semibold text-emerald-300">
        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
        <span>
          {result.story} updated {appliedLine(result)}
        </span>
      </p>

      {result.changes.length > 0 && (
        <div>
          <p className="mb-0.5 text-subtle">What changed</p>
          <ul className="list-disc space-y-0.5 pl-4 text-fg">
            {result.changes.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </div>
      )}

      <dl className="space-y-1">
        <Row label="Acceptance criteria">{criteriaLine(result.criteria)}</Row>
        <Row label="AI review score">
          <ScoreChange before={result.previous_score} after={result.review_score} />
        </Row>
        {result.readiness && (
          <Row label="Readiness">
            <span className="inline-flex items-center gap-1.5">
              <span className={clsx("h-2 w-2 rounded-full", READINESS_DOT[result.readiness.status])} />
              {result.readiness.label}
            </span>
          </Row>
        )}
      </dl>

      {result.status_reset && (
        <p className="flex items-start gap-1.5 rounded bg-amber-500/10 p-2 text-amber-300">
          <RotateCcw className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            The story was {result.previous_status}, so it is back to <b>Draft</b>. Re-approve it when you are happy with
            the changes.
          </span>
        </p>
      )}
      <p className="text-[11px] text-subtle">The previous version is saved in the activity log.</p>
    </div>
  );
}
