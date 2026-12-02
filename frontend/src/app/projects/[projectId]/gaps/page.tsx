"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, FileText, ScanSearch } from "lucide-react";
import { useParams } from "next/navigation";
import { useMemo, useState } from "react";
import { JobTracker } from "@/components/JobTracker";
import { Badge, Button, Card, Empty, ErrorNote, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import type { Gap } from "@/lib/types";

const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 } as const;
const READY = ["parsed", "extracted"];

const shorten = (raw: string, max = 42) => {
  const name = raw.replace(/\s+/g, " ").trim();
  return name.length > max ? `${name.slice(0, max - 1)}…` : name;
};

export default function GapsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const qc = useQueryClient();
  const gaps = useQuery({ queryKey: ["gaps", projectId], queryFn: () => api.gaps.list(projectId) });
  const docs = useQuery({ queryKey: ["documents", projectId], queryFn: () => api.documents.list(projectId) });
  const [doc, setDoc] = useState(""); // "" = all documents
  const [jobs, setJobs] = useState<string[]>([]);

  const setStatus = useMutation({
    mutationFn: ({ id, status }: { id: string; status: Gap["status"] }) => api.gaps.setStatus(projectId, id, status),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["gaps", projectId] });
      qc.invalidateQueries({ queryKey: ["stats", projectId] });
    },
  });

  // Runs gap analysis for the selected document, or for every analysable document when "All documents" is chosen.
  const ready = (docs.data ?? []).filter((d) => READY.includes(d.status));
  const targets = doc ? ready.filter((d) => d.id === doc) : ready;
  const run = useMutation({
    mutationFn: async () => {
      const started: string[] = [];
      for (const d of targets) started.push((await api.documents.analyzeGaps(projectId, d.id)).job_id);
      return started;
    },
    onSuccess: (ids) => setJobs(ids),
  });

  const docName = useMemo(() => new Map((docs.data ?? []).map((d) => [d.id, d.filename])), [docs.data]);
  const counts = useMemo(() => {
    const c = new Map<string, number>();
    for (const g of gaps.data ?? []) if (g.status === "open" && g.document_id) c.set(g.document_id, (c.get(g.document_id) ?? 0) + 1);
    return c;
  }, [gaps.data]);
  const multipleDocs = (docs.data?.length ?? 0) > 1;

  const rows = [...(gaps.data ?? [])]
    .filter((g) => !doc || g.document_id === doc)
    .sort(
      (a, b) => Number(a.status !== "open") - Number(b.status !== "open") || SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity],
    );
  const openCount = rows.filter((g) => g.status === "open").length;

  return (
    <Card
      title={`Requirement gaps (${openCount} open)`}
      actions={
        <>
          {(docs.data?.length ?? 0) > 0 && (
            <select
              value={doc}
              onChange={(e) => setDoc(e.target.value)}
              aria-label="Filter by document"
              className="max-w-[260px] rounded-md border border-line-strong px-2 py-1 text-sm"
            >
              <option value="">All documents</option>
              {(docs.data ?? []).map((d) => (
                <option key={d.id} value={d.id}>
                  {shorten(d.filename)} ({counts.get(d.id) ?? 0} open)
                </option>
              ))}
            </select>
          )}
          <Button
            size="sm"
            variant="secondary"
            onClick={() => run.mutate()}
            loading={run.isPending}
            disabled={targets.length === 0}
            title={
              targets.length === 0
                ? "Upload a document first"
                : `Find missing requirements, ambiguities, contradictions and missing exception handling in ${
                    doc ? "this document" : `all ${targets.length} documents`
                  }. Open gaps are replaced; resolved and dismissed ones are kept.`
            }
          >
            <ScanSearch className="h-3.5 w-3.5" /> Run gap analysis{!doc && targets.length > 1 ? ` (${targets.length} docs)` : ""}
          </Button>
        </>
      }
    >
      <div className="mb-3 space-y-2">
        <ErrorNote error={setStatus.error ?? run.error} />
        {jobs.map((id) => (
          <JobTracker key={id} projectId={projectId} jobId={id} invalidate={[["gaps", projectId], ["stats", projectId]]} />
        ))}
      </div>
      {gaps.isLoading ? (
        <Spinner />
      ) : rows.length ? (
        <ul className="space-y-3">
          {rows.map((g) => (
            <li key={g.id} className={`rounded-md border p-3 ${g.status === "open" ? "border-line" : "border-line opacity-60"}`}>
              <div className="flex flex-wrap items-center gap-2">
                <AlertTriangle className={`h-4 w-4 ${g.severity === "high" ? "text-rose-400" : "text-amber-500"}`} />
                <span className="font-mono text-xs text-subtle">{g.gap_key}</span>
                <span className="font-medium">{g.title}</span>
                <Badge>{g.gap_type.replaceAll("_", " ")}</Badge>
                <Badge tone={g.severity}>{g.severity}</Badge>
                <span className="flex-1" />
                {g.status === "open" ? (
                  <>
                    <Button variant="secondary" size="sm" onClick={() => setStatus.mutate({ id: g.id, status: "resolved" })}>
                      Resolved
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => setStatus.mutate({ id: g.id, status: "dismissed" })}>
                      Dismiss
                    </Button>
                  </>
                ) : (
                  <Badge tone={g.status}>{g.status}</Badge>
                )}
              </div>
              <p className="mt-2 text-sm font-medium text-fg">{g.question}</p>
              <p className="mt-1 text-sm text-muted">{g.evidence}</p>
              <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-subtle">
                {g.related_requirement_keys.length > 0 && <span className="font-mono">Related: {g.related_requirement_keys.join(", ")}</span>}
                {multipleDocs && !doc && g.document_id && docName.get(g.document_id) && (
                  <span className="flex items-center gap-1">
                    <FileText className="h-3 w-3" aria-hidden /> {docName.get(g.document_id)}
                  </span>
                )}
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <Empty>
          {ready.length
            ? "No gaps recorded yet. New uploads are checked automatically; for documents uploaded earlier, click “Run gap analysis”."
            : "No gaps recorded. Upload a document - it is checked for gaps automatically."}
        </Empty>
      )}
    </Card>
  );
}
