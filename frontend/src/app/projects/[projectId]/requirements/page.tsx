"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { FileText, Sparkles } from "lucide-react";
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

const NO_DOCUMENT = "none";

/** Long file names would stretch the dropdown; the full name is in its tooltip. */
const shorten = (raw: string, max = 42) => {
  const name = raw.replace(/\s+/g, " ").trim(); // web-page titles can carry runs of spaces
  return name.length > max ? `${name.slice(0, max - 1)}…` : name;
};

const TYPES = [
  ["", "All types"],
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
  const [doc, setDoc] = useState(""); // "" = all documents, NO_DOCUMENT = requirements without a source document
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [jobId, setJobId] = useState<string | null>(null);

  const reqs = useQuery({ queryKey: ["requirements", projectId], queryFn: () => api.requirements.list(projectId) });
  const docs = useQuery({ queryKey: ["documents", projectId], queryFn: () => api.documents.list(projectId) });
  const byId = useMemo(() => new Map((reqs.data ?? []).map((r) => [r.id, r])), [reqs.data]);
  const docName = useMemo(() => new Map((docs.data ?? []).map((d) => [d.id, d.filename])), [docs.data]);
  const multipleDocs = (docs.data?.length ?? 0) > 1;

  // Document filter options: every document with its requirement count, in upload order (oldest first).
  const docOptions = useMemo(() => {
    const counts = new Map<string, number>();
    for (const r of reqs.data ?? []) {
      const key = r.document_id ?? NO_DOCUMENT;
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    const list = [...(docs.data ?? [])]
      .sort((a, b) => a.created_at.localeCompare(b.created_at))
      .map((d) => ({ id: d.id, label: d.filename, count: counts.get(d.id) ?? 0 }));
    const orphans = counts.get(NO_DOCUMENT) ?? 0;
    return orphans ? [...list, { id: NO_DOCUMENT, label: "No source document", count: orphans }] : list;
  }, [reqs.data, docs.data]);
  // A filter on a document that was since deleted falls back to all documents.
  useEffect(() => {
    if (doc && docs.data && !docOptions.some((o) => o.id === doc)) setDoc("");
  }, [doc, docOptions, docs.data]);

  const inDoc = (r: Requirement) => !doc || (doc === NO_DOCUMENT ? !r.document_id : r.document_id === doc);
  const rows = useMemo(() => {
    const needle = q.toLowerCase();
    return (reqs.data ?? []).filter(
      (r) =>
        inDoc(r) &&
        (!type || r.req_type === type) &&
        (!needle || `${r.req_key} ${r.title} ${r.description}`.toLowerCase().includes(needle)),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reqs.data, type, q, doc]);

  const update = useMutation({
    mutationFn: ({ id, status }: { id: string; status: Requirement["status"] }) => api.requirements.update(projectId, id, { status }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["requirements", projectId] }),
  });
  // Nothing ticked: all approved functional requirements, limited to the chosen document when one is filtered.
  const approvedFunctionalIds = (reqs.data ?? [])
    .filter((r) => r.req_type === "functional" && r.status === "approved" && inDoc(r))
    .map((r) => r.id);
  const generate = useMutation({
    mutationFn: () =>
      selected.size
        ? api.stories.generate(projectId, { requirement_ids: [...selected], regenerate: true })
        : api.stories.generate(projectId, { requirement_ids: doc ? approvedFunctionalIds : undefined }),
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
  const approvedFunctional = approvedFunctionalIds.length;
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
          {docOptions.length > 0 && (
            <select
              value={doc}
              onChange={(e) => setDoc(e.target.value)}
              aria-label="Filter by document"
              title={doc ? docOptions.find((o) => o.id === doc)?.label : "Show requirements from every document"}
              className="max-w-[260px] rounded-md border border-line-strong px-2 py-1 text-sm"
            >
              <option value="">All documents ({reqs.data?.length ?? 0})</option>
              {docOptions.map((o) => (
                <option key={o.id} value={o.id}>
                  {shorten(o.label)} ({o.count})
                </option>
              ))}
            </select>
          )}
          <select
            value={type}
            onChange={(e) => setType(e.target.value)}
            aria-label="Filter by requirement type"
            className="rounded-md border border-line-strong px-2 py-1 text-sm"
          >
            {TYPES.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
          {/* Compact label; the tooltip spells out exactly which requirements will be used. */}
          <Button
            onClick={() => generate.mutate()}
            loading={generate.isPending}
            disabled={!selected.size && approvedFunctional === 0}
            size="sm"
            className="whitespace-nowrap"
            title={
              selected.size
                ? `Generate stories for the ${selected.size} selected approved requirement${selected.size === 1 ? "" : "s"}`
                : approvedFunctional
                  ? `Generate stories for ${approvedFunctional} approved functional requirement${approvedFunctional === 1 ? "" : "s"}${doc ? " in this document" : ""}`
                  : `Approve at least one functional requirement${doc ? " in this document" : ""} first`
            }
          >
            <Sparkles className="h-3.5 w-3.5" />
            {selected.size ? `Generate stories (${selected.size} selected)` : `Generate stories (${approvedFunctional})`}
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
                        {(r.source_ref || (multipleDocs && r.document_id)) && (
                          <div className="mt-0.5 flex items-center gap-1 text-subtle">
                            <FileText className="h-3 w-3 shrink-0" aria-hidden />
                            <span>
                              {/* With several documents, say which one the quote comes from (unless filtered to one). */}
                              {multipleDocs && !doc && r.document_id && docName.get(r.document_id) && (
                                <span className="text-muted">{docName.get(r.document_id)}</span>
                              )}
                              {multipleDocs && !doc && r.document_id && docName.get(r.document_id) && r.source_ref && " · "}
                              {r.source_ref && sectionLabel(r.source_ref)}
                            </span>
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
