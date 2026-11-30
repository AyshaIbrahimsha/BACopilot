"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle } from "lucide-react";
import { useParams } from "next/navigation";
import { Badge, Button, Card, Empty, ErrorNote, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import type { Gap } from "@/lib/types";

const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 } as const;

export default function GapsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const qc = useQueryClient();
  const gaps = useQuery({ queryKey: ["gaps", projectId], queryFn: () => api.gaps.list(projectId) });
  const setStatus = useMutation({
    mutationFn: ({ id, status }: { id: string; status: Gap["status"] }) => api.gaps.setStatus(projectId, id, status),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["gaps", projectId] });
      qc.invalidateQueries({ queryKey: ["stats", projectId] });
    },
  });
  const rows = [...(gaps.data ?? [])].sort(
    (a, b) => Number(a.status !== "open") - Number(b.status !== "open") || SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity],
  );

  return (
    <Card title={`Requirement gaps (${rows.filter((g) => g.status === "open").length} open)`}>
      <ErrorNote error={setStatus.error} />
      {gaps.isLoading ? (
        <Spinner />
      ) : rows.length ? (
        <ul className="space-y-3">
          {rows.map((g) => (
            <li key={g.id} className={`rounded-md border p-3 ${g.status === "open" ? "border-line" : "border-line opacity-60"}`}>
              <div className="flex items-center gap-2">
                <AlertTriangle className={`h-4 w-4 ${g.severity === "high" ? "text-rose-400" : "text-amber-500"}`} />
                <span className="font-mono text-xs text-subtle">{g.gap_key}</span>
                <span className="font-medium">{g.title}</span>
                <Badge>{g.gap_type.replaceAll("_", " ")}</Badge>
                <Badge tone={g.severity}>{g.severity}</Badge>
                <span className="flex-1" />
                {g.status === "open" ? (
                  <>
                    <Button variant="secondary" onClick={() => setStatus.mutate({ id: g.id, status: "resolved" })}>
                      Resolved
                    </Button>
                    <Button variant="ghost" onClick={() => setStatus.mutate({ id: g.id, status: "dismissed" })}>
                      Dismiss
                    </Button>
                  </>
                ) : (
                  <Badge tone={g.status}>{g.status}</Badge>
                )}
              </div>
              <p className="mt-2 text-sm font-medium text-fg">{g.question}</p>
              <p className="mt-1 text-sm text-muted">{g.evidence}</p>
              {g.related_requirement_keys.length > 0 && (
                <p className="mt-1 font-mono text-xs text-subtle">Related: {g.related_requirement_keys.join(", ")}</p>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <Empty>No gaps recorded. Run gap analysis from the Documents tab.</Empty>
      )}
    </Card>
  );
}
