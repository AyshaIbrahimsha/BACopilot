"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, XCircle } from "lucide-react";
import { useEffect } from "react";
import { RefineResult, type RefineJobResult } from "@/components/RefineResult";
import { api } from "@/lib/api";

/** Polls a background job and invalidates the given query keys when it finishes. */
export function JobTracker({
  projectId,
  jobId,
  invalidate,
  onDone,
}: {
  projectId: string;
  jobId: string;
  invalidate: string[][];
  onDone?: () => void;
}) {
  const qc = useQueryClient();
  const { data: job } = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api.jobs.get(projectId, jobId),
    refetchInterval: (q) => (q.state.data && ["succeeded", "failed"].includes(q.state.data.status) ? false : 1500),
  });

  const finished = job?.status === "succeeded" || job?.status === "failed";
  useEffect(() => {
    if (!finished) return;
    invalidate.forEach((key) => qc.invalidateQueries({ queryKey: key }));
    onDone?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [finished]);

  if (!job) return null;
  if (job.status === "failed") {
    return (
      <div className="flex items-start gap-2 rounded-md bg-rose-500/10 px-3 py-2 text-sm text-rose-300">
        <XCircle className="mt-0.5 h-4 w-4 shrink-0" /> {job.kind.replaceAll("_", " ")} failed: {job.error}
      </div>
    );
  }
  const criteria = job.result?.criteria as { reworded?: unknown } | undefined;
  if (job.status === "succeeded" && job.kind === "refine_story" && Array.isArray(criteria?.reworded)) {
    return <RefineResult result={job.result as unknown as RefineJobResult} />;
  }
  if (job.status === "succeeded" && typeof job.result?.message === "string") {
    return (
      <div className="flex items-center gap-2 rounded-md bg-amber-500/10 px-3 py-2 text-sm text-amber-300">
        <CheckCircle2 className="h-4 w-4" /> {job.result.message}
      </div>
    );
  }
  if (job.status === "succeeded") {
    const skipped = Number(job.result?.skipped_not_approved ?? 0);
    return (
      <div className="flex items-center gap-2 rounded-md bg-emerald-500/10 px-3 py-2 text-sm text-emerald-300">
        <CheckCircle2 className="h-4 w-4" /> {job.kind.replaceAll("_", " ")} completed
        {skipped > 0 && (
          <span className="text-muted">
            · {skipped} not-approved {job.kind === "generate_stories" ? "requirement" : "stor"}
            {job.kind === "generate_stories" ? (skipped === 1 ? "" : "s") : skipped === 1 ? "y" : "ies"} skipped
          </span>
        )}
      </div>
    );
  }
  return (
    <div className="rounded-md bg-accent/10 px-3 py-2 text-sm text-accent">
      <div className="mb-1 flex justify-between">
        <span>{job.message || job.kind.replaceAll("_", " ")}</span>
        <span>{job.progress}%</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded bg-accent/20">
        <div className="h-full bg-accent transition-all" style={{ width: `${Math.max(job.progress, 4)}%` }} />
      </div>
    </div>
  );
}
