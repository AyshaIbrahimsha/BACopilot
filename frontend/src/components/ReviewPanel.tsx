"use client";

import clsx from "clsx";
import { Check, ChevronDown, ChevronRight, Copy, RefreshCw, Wand2 } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Badge, Button } from "@/components/ui";
import type { ClarificationQuestion, ReviewFinding, StoryReview } from "@/lib/types";

const FINDING_TYPE: Record<string, string> = {
  duplicate: "Duplicate",
  ambiguity: "Ambiguity",
  risk: "Risk",
  missing_validation: "Missing validation",
  missing_exception_handling: "Missing exception handling",
  missing_business_rule: "Missing business rule",
  contradiction: "Contradiction",
};

const QUESTION_CATEGORY: Record<string, string> = {
  business_rule: "Business Rule",
  validation: "Validation",
  error_handling: "Error Handling",
  exception_flow: "Exception Flow",
  compliance: "Compliance",
  role_authorization: "Role/Authorization",
  performance: "Performance",
  data_requirement: "Data Requirement",
};

const DIMENSIONS: [string, string][] = [
  ["independent", "Independent"],
  ["negotiable", "Negotiable"],
  ["valuable", "Valuable"],
  ["estimable", "Estimable"],
  ["small", "Small"],
  ["testable", "Testable"],
  ["completeness", "Completeness"],
  ["clarity", "Clarity"],
  ["testability", "Testability"],
  ["consistency", "Consistency"],
];

const READINESS_STYLE = {
  ready: { box: "bg-emerald-500/10 ring-emerald-500/30", text: "text-emerald-300", dot: "bg-emerald-400" },
  needs_clarification: { box: "bg-amber-500/10 ring-amber-500/30", text: "text-amber-300", dot: "bg-amber-400" },
  high_risk: { box: "bg-rose-500/10 ring-rose-500/30", text: "text-rose-300", dot: "bg-rose-400" },
} as const;

const scoreTone = (v: number) => (v >= 9 ? "text-emerald-300" : v >= 7 ? "text-amber-300" : "text-rose-300");

const pretty = (map: Record<string, string>, key: string) =>
  map[key] ?? key.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());

/** "Independent 6/10: Split the story" -> { addresses: "Independent 6/10", action: "Split the story" } */
function splitRecommendation(text: string): { addresses: string | null; action: string } {
  const i = text.indexOf(": ");
  return i > 0 && i <= 60 ? { addresses: text.slice(0, i), action: text.slice(i + 2) } : { addresses: null, action: text };
}

function Section({
  title,
  count,
  defaultOpen,
  actions,
  children,
}: {
  title: string;
  count?: number;
  defaultOpen: boolean;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="rounded-lg border border-line">
      <div className="flex items-center gap-2 px-2.5 py-2">
        <button
          type="button"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          className="flex min-w-0 flex-1 items-center gap-1.5 text-left text-xs font-semibold uppercase tracking-wide text-muted hover:text-fg"
        >
          {open ? <ChevronDown className="h-3.5 w-3.5 shrink-0" /> : <ChevronRight className="h-3.5 w-3.5 shrink-0" />}
          <span className="truncate">{title}</span>
          {count != null && <span className="rounded-full bg-panel-2 px-1.5 font-mono text-[10px] text-subtle">{count}</span>}
        </button>
        {open && actions}
      </div>
      {open && <div className="border-t border-line px-2.5 py-2.5">{children}</div>}
    </div>
  );
}

function FindingItem({ f }: { f: ReviewFinding }) {
  return (
    <li className="space-y-1">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={`sev-${f.severity}`}>{f.severity === "high" ? "High" : f.severity === "medium" ? "Medium" : "Low"}</Badge>
        <span className="text-[11px] text-subtle">{pretty(FINDING_TYPE, f.type)}</span>
        <span className="ml-auto text-[11px] text-subtle">
          {f.source === "rule" ? "Rule check" : f.confidence != null ? `${f.confidence}% confidence` : "AI"}
        </span>
      </div>
      <p className="text-xs font-semibold text-fg">{f.title}</p>
      {f.description && <p className="text-xs text-muted">{f.description}</p>}
      {f.related_keys.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {f.related_keys.map((k) => (
            <span key={k} className="rounded-full border border-line-strong px-1.5 font-mono text-[10px] text-muted">
              {k}
            </span>
          ))}
        </div>
      )}
    </li>
  );
}

function questionsAsText(storyKey: string, title: string, questions: ClarificationQuestion[]) {
  return [
    `Clarification questions - ${storyKey} ${title}`,
    "",
    ...questions.map((q, i) => `${i + 1}. [${pretty(QUESTION_CATEGORY, q.category)}] ${q.question}`),
  ].join("\n");
}

export function ReviewPanel({
  review,
  storyKey,
  storyTitle,
  onRerun,
  rerunning,
  onApply,
  applying,
  applied,
}: {
  review: StoryReview;
  storyKey: string;
  storyTitle: string;
  onRerun?: () => void;
  rerunning?: boolean;
  /** Build the chosen recommendations (and an optional instruction) into the story, then re-review it. */
  onApply?: (recommendations: string[], instruction: string) => void;
  applying?: boolean;
  /** Shown under the button, e.g. the progress of the apply job. */
  applied?: ReactNode;
}) {
  const [copied, setCopied] = useState(false);
  // Recommendations ticked for applying; all of them by default. Reset when a new review arrives.
  const [picked, setPicked] = useState<Set<string>>(() => new Set(review.suggestions));
  const [instruction, setInstruction] = useState("");
  const [showInstruction, setShowInstruction] = useState(false);
  useEffect(() => {
    setPicked(new Set(review.suggestions));
    setInstruction("");
    setShowInstruction(false);
  }, [review.id, review.suggestions]);
  const toggle = (s: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(s)) next.delete(s);
      else next.add(s);
      return next;
    });
  const chosen = review.suggestions.filter((s) => picked.has(s));
  const canApply = chosen.length > 0 || instruction.trim().length > 0;
  const r = review.readiness;
  const style = READINESS_STYLE[r.status];
  const scores: Record<string, number> = {
    ...review.invest,
    completeness: review.completeness,
    clarity: review.clarity,
    testability: review.testability,
    consistency: review.consistency,
  };
  const questions = review.clarification_questions;
  const copyQuestions = async () => {
    try {
      await navigator.clipboard.writeText(questionsAsText(storyKey, storyTitle, questions));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard blocked: nothing to do */
    }
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-xs font-semibold uppercase text-muted">AI review</h4>
        {onRerun && (
          <button
            type="button"
            onClick={onRerun}
            disabled={rerunning}
            title="Run the AI review again for this story only"
            className="inline-flex items-center gap-1 text-[11px] text-subtle hover:text-accent disabled:opacity-50"
          >
            <RefreshCw className={clsx("h-3 w-3", rerunning && "animate-spin")} /> Re-run
          </button>
        )}
      </div>

      {/* 1. Readiness */}
      <div className={clsx("rounded-lg p-3 ring-1 ring-inset", style.box)}>
        <div className="flex items-center gap-2">
          <span className={clsx("h-2.5 w-2.5 shrink-0 rounded-full", style.dot)} aria-hidden />
          <span className={clsx("text-sm font-bold", style.text)}>{r.label}</span>
          <span className="ml-auto font-mono text-xs text-muted">{review.overall_score}/100</span>
        </div>
        {r.reasons.length > 0 && (
          <>
            <p className="mt-2 text-[11px] font-semibold uppercase tracking-wide text-subtle">
              {r.status === "ready" ? "Why" : "Reason"}
            </p>
            <ul className="mt-1 list-disc space-y-0.5 pl-4 text-xs text-muted">
              {r.reasons.map((x) => (
                <li key={x}>{x}</li>
              ))}
            </ul>
          </>
        )}
      </div>

      {!review.assistant && (
        <p className="rounded-lg bg-panel-2 px-2.5 py-2 text-[11px] text-subtle">
          This review predates the review assistant. Re-run it to get AI findings and stakeholder questions.
        </p>
      )}

      {/* 2. Critical findings */}
      <Section title="Critical findings" count={review.findings.length} defaultOpen>
        {review.findings.length ? (
          <ul className="space-y-3">
            {review.findings.map((f, i) => (
              <FindingItem key={`${f.title}-${i}`} f={f} />
            ))}
          </ul>
        ) : (
          <p className="text-xs text-subtle">No findings.</p>
        )}
        {!review.assistant && review.issues.length > 0 && (
          <ul className="mt-3 list-disc space-y-0.5 pl-4 text-xs text-amber-300">
            {review.issues.map((i) => (
              <li key={i}>{i}</li>
            ))}
          </ul>
        )}
      </Section>

      {/* 3. Clarification questions */}
      <Section
        title="Clarification questions"
        count={questions.length}
        defaultOpen={false}
        actions={
          questions.length > 0 && (
            <button
              type="button"
              onClick={copyQuestions}
              title="Copy the questions to send to stakeholders"
              className="inline-flex items-center gap-1 text-[11px] text-subtle hover:text-accent"
            >
              {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />} {copied ? "Copied" : "Copy"}
            </button>
          )
        }
      >
        {questions.length ? (
          <ol className="space-y-2.5">
            {questions.map((q, i) => (
              <li key={`${q.question}-${i}`} className="space-y-0.5">
                <span className="rounded-full bg-panel-2 px-1.5 py-0.5 text-[10px] font-semibold text-muted">
                  {pretty(QUESTION_CATEGORY, q.category)}
                </span>
                <p className="text-xs text-fg">{q.question}</p>
                {q.why_it_matters && <p className="text-[11px] text-subtle">{q.why_it_matters}</p>}
              </li>
            ))}
          </ol>
        ) : (
          <p className="text-xs text-subtle">{review.assistant ? "No questions." : "Re-run the review to generate questions."}</p>
        )}
      </Section>

      {/* 4. Recommendations */}
      <Section title="Recommendations" count={review.suggestions.length} defaultOpen={false}>
        {review.suggestions.length ? (
          <ul className="space-y-2">
            {review.suggestions.map((s) => {
              const { addresses, action } = splitRecommendation(s);
              return (
                <li key={s} className="text-xs">
                  <label className={clsx("flex gap-2", onApply && "cursor-pointer")}>
                    {onApply && (
                      <input
                        type="checkbox"
                        checked={picked.has(s)}
                        onChange={() => toggle(s)}
                        disabled={applying}
                        className="mt-0.5 shrink-0"
                        aria-label={`Apply: ${s}`}
                      />
                    )}
                    <span>
                      {addresses && <span className="block text-[11px] font-semibold text-accent">{addresses}</span>}
                      <span className="block text-muted">{action}</span>
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-xs text-subtle">No recommendations.</p>
        )}
        {onApply && (
          <div className="mt-3 space-y-2 border-t border-line pt-3">
            {showInstruction ? (
              <textarea
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                rows={3}
                maxLength={2000}
                disabled={applying}
                placeholder="Optional: anything else to change, e.g. answers from stakeholders (timeout is 10 seconds)"
                aria-label="Additional instruction"
                className="w-full rounded-lg border border-line-strong p-2 text-xs outline-none focus:border-accent"
              />
            ) : (
              <button type="button" onClick={() => setShowInstruction(true)} className="text-[11px] text-subtle hover:text-accent">
                + Add an instruction or stakeholder answer
              </button>
            )}
            <Button
              variant="outline"
              className="w-full justify-center text-xs"
              disabled={!canApply}
              loading={applying}
              onClick={() => onApply(chosen, instruction)}
              title="AI updates the story with the selected recommendations, then runs the review again"
            >
              <Wand2 className="h-3.5 w-3.5" />
              Apply {chosen.length ? `${chosen.length} ` : ""}to story &amp; re-review
            </Button>
            <p className="text-[11px] text-subtle">
              Missing facts become “Open question” lines, not guesses. An approved story goes back to draft.
            </p>
            {applied}
          </div>
        )}
      </Section>

      {/* 5. Quality assessment */}
      <Section title="Quality assessment" defaultOpen={false}>
        <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 text-xs text-muted">
          {DIMENSIONS.filter(([k]) => scores[k] != null).map(([k, label]) => (
            <div key={k} className="flex justify-between gap-2">
              <span>{label}</span>
              <span className={clsx("font-mono font-semibold", scoreTone(scores[k]))}>{scores[k]}/10</span>
            </div>
          ))}
        </div>
        {review.duplicate_of && <p className="mt-2 text-xs text-rose-400">Possible duplicate of {review.duplicate_of}</p>}
      </Section>
    </div>
  );
}
