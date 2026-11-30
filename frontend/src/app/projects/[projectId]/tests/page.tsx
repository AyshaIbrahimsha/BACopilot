"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useMemo, useState } from "react";
import { Download } from "lucide-react";
import { Badge, Button, Card, Empty, ErrorNote, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import type { TestCase } from "@/lib/types";

const TYPES = ["", "functional", "integration", "negative", "regression", "uat"];

export default function TestsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const qc = useQueryClient();
  const [type, setType] = useState("");
  const tests = useQuery({ queryKey: ["tests", projectId], queryFn: () => api.testCases.list(projectId) });
  const stories = useQuery({ queryKey: ["stories", projectId], queryFn: () => api.stories.list(projectId) });
  const storyById = useMemo(() => new Map((stories.data ?? []).map((s) => [s.id, s])), [stories.data]);
  const rows = (tests.data ?? []).filter((t) => !type || t.test_type === type);

  const setStatus = useMutation({
    mutationFn: ({ id, status }: { id: string; status: TestCase["status"] }) => api.testCases.setStatus(projectId, id, status),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["tests", projectId] }),
  });
  // Downloads follow the type filter currently selected on screen.
  const download = useMutation({
    mutationFn: (format: "csv" | "xlsx") => api.exports.testCases(projectId, format, type || undefined),
  });

  return (
    <Card
      title={`Test cases (${rows.length})`}
      actions={
        <>
          <select value={type} onChange={(e) => setType(e.target.value)} className="rounded-md border border-line-strong px-2 py-1.5 text-sm">
            {TYPES.map((t) => (
              <option key={t} value={t}>
                {t || "All types"}
              </option>
            ))}
          </select>
          <Button
            variant="secondary"
            onClick={() => download.mutate("csv")}
            loading={download.isPending && download.variables === "csv"}
            disabled={!rows.length}
            title={`Download ${rows.length} test cases as CSV`}
          >
            <Download className="h-4 w-4" /> CSV
          </Button>
          <Button
            onClick={() => download.mutate("xlsx")}
            loading={download.isPending && download.variables === "xlsx"}
            disabled={!rows.length}
            title={`Download ${rows.length} test cases as Excel`}
          >
            <Download className="h-4 w-4" /> Excel
          </Button>
        </>
      }
    >
      <ErrorNote error={setStatus.error ?? download.error} />
      {tests.isLoading ? (
        <Spinner />
      ) : rows.length ? (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase tracking-wide text-muted [&_th]:whitespace-nowrap [&_th]:px-3 [&_th]:py-2.5">
              <tr className="border-b border-line">
                <th className="!pl-0">Test Case ID</th>
                <th>User story</th>
                <th>Scenario</th>
                <th>Precondition</th>
                <th>Steps</th>
                <th>Expected result</th>
                <th>Priority</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line align-top">
              {rows.map((t) => {
                const story = storyById.get(t.story_id);
                return (
                <tr key={t.id}>
                  <td className="py-3 pr-3">
                    <div className="whitespace-nowrap font-mono text-xs">{t.tc_key}</div>
                    <div className="mt-1">
                      <Badge>{t.test_type}</Badge>
                    </div>
                  </td>
                  <td className="w-56 px-3 py-3">
                    <div className="whitespace-nowrap font-mono text-xs text-accent">{story?.story_key ?? "—"}</div>
                    <div className="mt-0.5 text-sm font-semibold leading-snug text-fg">{story?.title ?? ""}</div>
                  </td>
                  <td className="max-w-xs px-3 py-3">
                    {t.scenario}
                    <div className="mt-1 font-mono text-[10px] text-subtle">{t.criteria_keys.join(", ")}</div>
                  </td>
                  <td className="max-w-xs py-2 pr-3 text-muted">{t.precondition}</td>
                  <td className="max-w-sm py-2 pr-3">
                    <ol className="list-decimal pl-4 text-muted">
                      {t.steps.map((s, i) => (
                        <li key={i}>{s}</li>
                      ))}
                    </ol>
                  </td>
                  <td className="max-w-xs py-2 pr-3 text-muted">{t.expected_result}</td>
                  <td className="py-2">
                    <Badge>{t.priority}</Badge>
                  </td>
                  <td className="py-2">
                    <select
                      value={t.status}
                      onChange={(e) => setStatus.mutate({ id: t.id, status: e.target.value as TestCase["status"] })}
                      className="rounded border border-line px-1 py-0.5 text-xs"
                    >
                      <option value="not_run">not run</option>
                      <option value="passed">passed</option>
                      <option value="failed">failed</option>
                      <option value="blocked">blocked</option>
                    </select>
                  </td>
                </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty>No test cases yet. Generate them from the User Stories tab.</Empty>
      )}
    </Card>
  );
}
