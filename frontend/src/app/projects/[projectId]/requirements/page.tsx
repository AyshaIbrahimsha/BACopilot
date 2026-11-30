"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { FileText } from "lucide-react";
import { useParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { JobTracker } from "@/components/JobTracker";
import { Badge, Button, Card, Empty, ErrorNote, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import type { Requirement } from "@/lib/types";

/** "17 Non Functional Requirements" -> "Section 17 · Non Functional Requirements"; "3.1" -> "Section 3.1". */
function sectionLabel(ref: string): string {
  const m = /^(\d+(?:\.\d+)*)\.?\s*(.*)$/.exec(ref.trim());
  if (m) return m[2] ? `Section ${m[1]} · ${m[2]}` : `Section ${m[1]}`;
  return `Section: ${ref.trim()}`;
}

/** Drop list bullets the source document had in front of the quoted line ("- Reduce TAT" -> "Reduce TAT"). */
const cleanQuote = (q: string) => q.trim().replace(/^[-•*–]\s+/, "");

const TYPES = [
  ["", "All"],
  ["business", "Business"],
  ["functional", "Functional"],
  ["non_functional", "Non-functional"],
  ["business_rule", "Business rules"],
  ["regulatory", "Regulatory"],
  ["dependency", "Dependencies"],
  ["assumption", "Assumptions"],
  ["constraint", "Constraints"],
] as const;

export default function RequirementsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const qc = useQueryClient();
  const [type, setType] = useState("");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [jobId, setJobId] = useState<string | null>(null);

  const reqs = useQuery({ queryKey: ["requirements", projectId], queryFn: () => api.requirements.list(projectId) });
  const byId = useMemo(() => new Map((reqs.data ?? []).map((r) => [r.id, r])), [reqs.data]);
  const rows = useMemo(() => {
    const needle = q.toLowerCase();
    return (reqs.data ?? []).filter(
      (r) =>
        (!type || r.req_type === type) &&
        (!needle || `${r.req_key} ${r.title} ${r.description}`.toLowerCase().includes(needle)),
    );
  }, [reqs.data, type, q]);

  const update = useMutation({
    mutationFn: ({ id, status }: { id: string; status: Requirement["status"] }) => api.requirements.update(projectId, id, { status }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["requirements", projectId] }),
  });
  const generate = useMutation({
    mutationFn: () =>
      api.stories.generate(projectId, { requirement_ids: selected.size ? [...selected] : undefined, regenerate: selected.size > 0 }),
    onSuccess: (r) => setJobId(r.job_id),
  });

  const toggle = (id: string) =>
    setSelected((s) => {
      const next = new Set(s);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });

  // Only approved requirements can become stories (the API enforces the same rule).
  const selectable = (r: Requirement) => r.status === "approved";
  // If a selected requirement is moved back to draft or rejected, drop it from the selection.
  useEffect(() => {
    setSelected((s) => {
      const next = new Set([...s].filter((id) => byId.get(id)?.status === "approved"));
      return next.size === s.size ? s : next;
    });
  }, [byId]);

  // Header checkbox acts on the selectable rows currently shown (respects the type filter and search).
  const selectableRows = rows.filter(selectable);
  const visibleSelected = selectableRows.filter((r) => selected.has(r.id)).length;
  const allVisibleSelected = selectableRows.length > 0 && visibleSelected === selectableRows.length;
  const someVisibleSelected = visibleSelected > 0 && !allVisibleSelected;
  const hiddenSelected = selected.size - visibleSelected;
  const toggleAllVisible = () =>
    setSelected((s) => {
      const next = new Set(s);
      if (allVisibleSelected) selectableRows.forEach((r) => next.delete(r.id));
      else selectableRows.forEach((r) => next.add(r.id));
      return next;
    });
  const approvedFunctional = (reqs.data ?? []).filter((r) => r.req_type === "functional" && selectable(r)).length;
  const lockedShown = rows.length - selectableRows.length;
  const headerBox = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (headerBox.current) headerBox.current.indeterminate = someVisibleSelected;
  }, [someVisibleSelected]);

  return (
    <Card
      title={`Requirements (${rows.length})`}
      actions={
        <>
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search…" className="rounded-md border border-line-strong px-2 py-1 text-sm" />
          <select value={type} onChange={(e) => setType(e.target.value)} className="rounded-md border border-line-strong px-2 py-1 text-sm">
            {TYPES.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
          <Button
            onClick={() => generate.mutate()}
            loading={generate.isPending}
            disabled={!selected.size && approvedFunctional === 0}
            title={
              selected.size
                ? `Generate stories for the ${selected.size} selected approved requirements`
                : approvedFunctional
                  ? `Generate stories for all ${approvedFunctional} approved functional requirements`
                  : "Approve at least one functional requirement first"
            }
          >
            {selected.size
              ? `Generate stories for ${selected.size}`
              : `Generate stories (${approvedFunctional} approved functional)`}
          </Button>
        </>
      }
    >
      <div className="mb-3 space-y-2">
        {rows.length > 0 && (
          <p className="text-sm text-muted">
            Only <span className="font-semibold text-emerald-400">approved</span> requirements can be selected for story
            generation. Set a requirement&apos;s status to approved to enable its checkbox
            {lockedShown > 0 && ` (${lockedShown} shown here are not approved yet)`}.
          </p>
        )}
        {selected.size > 0 && (
          <div className="flex flex-wrap items-center gap-3 rounded-lg bg-accent/10 px-3 py-2 text-sm text-accent">
            <span className="font-semibold">
              {selected.size} selected
              {hiddenSelected > 0 && <span className="font-normal text-muted"> ({hiddenSelected} hidden by the current filter)</span>}
            </span>
            <button type="button" onClick={() => setSelected(new Set())} className="text-muted underline-offset-2 hover:text-fg hover:underline">
              Clear selection
            </button>
          </div>
        )}
        <ErrorNote error={generate.error ?? update.error} />
        {jobId && (
          <JobTracker
            projectId={projectId}
            jobId={jobId}
            invalidate={[["stories", projectId], ["stats", projectId]]}
            onDone={() => setSelected(new Set())}
          />
        )}
      </div>
      {reqs.isLoading ? (
        <Spinner />
      ) : rows.length ? (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase tracking-wide text-muted [&_th]:px-3 [&_th]:py-2.5 [&_th]:whitespace-nowrap">
              <tr className="border-b border-line">
                <th className="w-10 !pl-1">
                  <input
                    ref={headerBox}
                    type="checkbox"
                    checked={allVisibleSelected}
                    onChange={toggleAllVisible}
                    disabled={selectableRows.length === 0}
                    aria-label={allVisibleSelected ? "Deselect all approved requirements shown" : "Select all approved requirements shown"}
                    title={
                      selectableRows.length === 0
                        ? "No approved requirements shown"
                        : allVisibleSelected
                          ? "Deselect all shown"
                          : `Select all ${selectableRows.length} approved shown`
                    }
                    className="h-4 w-4 cursor-pointer accent-[var(--color-accent)] disabled:cursor-not-allowed disabled:opacity-30"
                  />
                </th>
                <th>ID</th>
                <th>Requirement</th>
                <th>Type</th>
                <th>Priority</th>
                <th>Parent</th>
                <th className="text-right">Confidence</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line [&_td]:px-3 [&_td]:py-3">
              {rows.map((r) => (
                <tr
                  key={r.id}
                  className={clsx("align-top", r.status === "rejected" && "opacity-50", selected.has(r.id) && "bg-accent/5")}
                >
                  <td className="!pl-1">
                    <input
                      type="checkbox"
                      checked={selected.has(r.id)}
                      onChange={() => toggle(r.id)}
                      disabled={!selectable(r)}
                      aria-label={selectable(r) ? `Select ${r.req_key}` : `${r.req_key} is ${r.status}; approve it to select`}
                      title={selectable(r) ? undefined : `Status is ${r.status} - approve this requirement to select it`}
                      className="h-4 w-4 cursor-pointer accent-[var(--color-accent)] disabled:cursor-not-allowed disabled:opacity-30"
                    />
                  </td>
                  <td className="whitespace-nowrap font-mono text-xs">{r.req_key}</td>
                  <td className="max-w-xl">
                    <div className="font-medium">{r.title}</div>
                    <div className="text-muted">{r.description}</div>
                    {r.source_quote && (
                      <div className="mt-1.5 border-l-2 border-line pl-2 text-xs text-muted">
                        <div className="italic">“{cleanQuote(r.source_quote)}”</div>
                        {r.source_ref && (
                          <div className="mt-0.5 flex items-center gap-1 text-subtle">
                            <FileText className="h-3 w-3 shrink-0" aria-hidden />
                            <span>{sectionLabel(r.source_ref)}</span>
                          </div>
                        )}
                      </div>
                    )}
                  </td>
                  <td>
                    <Badge>{r.req_type.replaceAll("_", " ")}</Badge>
                  </td>
                  <td>
                    <Badge>{r.priority}</Badge>
                  </td>
                  <td className="whitespace-nowrap font-mono text-xs text-muted">
                    {r.parent_id ? byId.get(r.parent_id)?.req_key : "—"}
                  </td>
                  <td className={clsx("text-right text-xs", r.confidence < 0.6 ? "text-amber-300" : "text-muted")}>
                    {Math.round(r.confidence * 100)}%
                  </td>
                  <td>
                    <select
                      value={r.status}
                      onChange={(e) => update.mutate({ id: r.id, status: e.target.value as Requirement["status"] })}
                      className="rounded border border-line px-1 py-0.5 text-xs"
                    >
                      <option value="draft">draft</option>
                      <option value="approved">approved</option>
                      <option value="rejected">rejected</option>
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty>No requirements yet. Upload a document - extraction runs automatically.</Empty>
      )}
    </Card>
  );
}
