"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Download, FileArchive } from "lucide-react";
import { useParams } from "next/navigation";
import { useState } from "react";
import type { RtmRow } from "@/lib/types";

type RtmFilter = "all" | "tested" | "needs" | "awaiting" | "failed";
const RTM_FILTERS: [RtmFilter, string][] = [
  ["all", "All rows"],
  ["tested", "With test cases"],
  ["needs", "Not covered (approved)"],
  ["awaiting", "Story not approved"],
  ["failed", "Failed tests"],
];
const RTM_MATCH: Record<RtmFilter, (r: RtmRow) => boolean> = {
  all: () => true,
  tested: (r) => !!r.test_case,
  needs: (r) => r.status === "Not covered",
  awaiting: (r) => r.status === "Story not approved",
  failed: (r) => r.status === "Failed",
};
import { Mermaid } from "@/components/Mermaid";
import { Badge, Button, Card, Empty, ErrorNote, Spinner } from "@/components/ui";
import { api } from "@/lib/api";

const DIAGRAMS = [
  ["requirement-hierarchy", "Requirement hierarchy"],
  ["traceability", "Traceability graph"],
  ["story-breakdown", "Story breakdown"],
] as const;

export default function TraceabilityPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const rtm = useQuery({ queryKey: ["rtm", projectId], queryFn: () => api.exports.rtm(projectId) });
  const [kind, setKind] = useState<string>("requirement-hierarchy");
  const diagram = useQuery({ queryKey: ["diagram", projectId, kind], queryFn: () => api.exports.diagram(projectId, kind) });
  const [jiraOpts, setJiraOpts] = useState({ include_test_cases: true, include_bugs: true });

  const xlsx = useMutation({ mutationFn: () => api.exports.rtmXlsx(projectId) });
  const jira = useMutation({ mutationFn: () => api.exports.jiraCsv(projectId, jiraOpts) });
  const jiraBundle = useMutation({ mutationFn: () => api.exports.jiraBundle(projectId, jiraOpts) });
  const s = rtm.data?.summary;
  const [rtmFilter, setRtmFilter] = useState<RtmFilter>("all");
  const rtmRows = (rtm.data?.rows ?? []).filter(RTM_MATCH[rtmFilter]);

  return (
    <div className="space-y-6">
      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Coverage">
          {s ? (
            <div className="grid grid-cols-2 gap-3 text-sm">
              <Metric label={`Coverage of approved stories (${s.approved_criteria} AC)`} value={`${s.approved_coverage_pct}%`} />
              <Metric label="Covered by tests" value={`${s.covered_criteria} / ${s.acceptance_criteria}`} />
              <Metric label="AC awaiting story approval" value={s.criteria_awaiting_approval} />
              <Metric label="Reqs without story" value={s.requirements_without_story} />
            </div>
          ) : (
            <Spinner />
          )}
        </Card>
        <Card title="Export RTM">
          <p className="mb-3 text-sm text-muted">Business requirement → functional requirement → story → AC → test case, with status.</p>
          <Button onClick={() => xlsx.mutate()} loading={xlsx.isPending}>
            <Download className="h-4 w-4" /> Download Excel
          </Button>
          <ErrorNote error={xlsx.error} />
        </Card>
        <Card title="Jira import CSV">
          <p className="mb-2 text-xs text-subtle">
            Jira fields: Issue Type, Summary, Description, Epic Name, Epic Link, Priority, Labels. Acceptance criteria, story
            points and DoD go in the description.
          </p>
          <div className="mb-3 space-y-1 text-sm">
            {(
              [
                ["include_test_cases", "List test cases in story description"],
                ["include_bugs", "Failed tests as Bugs"],
              ] as const
            ).map(([k, label]) => (
              <label key={k} className="flex items-center gap-2">
                <input type="checkbox" checked={jiraOpts[k]} onChange={(e) => setJiraOpts({ ...jiraOpts, [k]: e.target.checked })} />
                {label}
              </label>
            ))}
          </div>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => jira.mutate()} loading={jira.isPending}>
              <Download className="h-4 w-4" /> Download CSV
            </Button>
            <Button
              variant="secondary"
              onClick={() => jiraBundle.mutate()}
              loading={jiraBundle.isPending}
              title="ZIP with the same CSV, each story's screens in a folder named after the story, and import steps"
            >
              <FileArchive className="h-4 w-4" /> CSV + screens (ZIP)
            </Button>
          </div>
          <p className="mt-2 text-xs text-subtle">
            Jira&apos;s CSV import cannot carry pictures. The ZIP adds each story&apos;s screens in{" "}
            <span className="font-mono">screens/US-…/</span> to attach after importing; the README explains how.
          </p>
          <ErrorNote error={jira.error ?? jiraBundle.error} />
        </Card>
      </div>

      <Card
        title="Diagrams"
        actions={
          <select value={kind} onChange={(e) => setKind(e.target.value)} className="rounded-md border border-line-strong px-2 py-1 text-sm">
            {DIAGRAMS.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        }
      >
        {diagram.isLoading ? <Spinner /> : diagram.data ? <Mermaid chart={diagram.data.mermaid} /> : <ErrorNote error={diagram.error} />}
        {diagram.data && (
          <details className="mt-3 text-xs text-muted">
            <summary className="cursor-pointer">Mermaid source</summary>
            <pre className="mt-2 overflow-auto rounded bg-panel-2 p-2">{diagram.data.mermaid}</pre>
          </details>
        )}
      </Card>

      <Card
        title={`Requirement traceability matrix (${rtmRows.length})`}
        actions={
          <select
            value={rtmFilter}
            onChange={(e) => setRtmFilter(e.target.value as RtmFilter)}
            aria-label="Filter traceability rows"
            className="rounded-md border border-line-strong px-2 py-1.5 text-sm"
          >
            {RTM_FILTERS.map(([value, label]) => (
              <option key={value} value={value}>
                {label} ({(rtm.data?.rows ?? []).filter(RTM_MATCH[value]).length})
              </option>
            ))}
          </select>
        }
      >
        <p className="mb-3 text-xs text-muted">
          Test cases are generated only for approved stories, so criteria on draft stories show{" "}
          <Badge tone="Story not approved">Story not approved</Badge> until the story is approved and test cases are
          generated. <Badge tone="Not covered">Not covered</Badge> means an approved story still needs tests.
        </p>
        {rtm.isLoading ? (
          <Spinner />
        ) : rtmRows.length ? (
          <div className="max-h-[600px] overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-panel text-left text-xs uppercase text-muted">
                <tr>
                  <th className="py-2">Business req.</th>
                  <th>Functional req.</th>
                  <th>User story</th>
                  <th>AC</th>
                  <th>Test case</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {rtmRows.map((r, i) => (
                  <tr key={i} className="align-top">
                    <td className="max-w-[220px] py-1.5 pr-3 text-xs">{r.business_requirement}</td>
                    <td className="max-w-[220px] pr-3 text-xs">{r.functional_requirement}</td>
                    <td className="max-w-[220px] pr-3 text-xs">{r.user_story}</td>
                    <td className="pr-3 font-mono text-xs">
                      {r.acceptance_criterion} {r.ac_category && <Badge>{r.ac_category}</Badge>}
                    </td>
                    <td className="pr-3 text-xs">
                      {r.test_case ? (
                        <>
                          <span className="font-mono">{r.test_case}</span>{" "}
                          <span className="text-subtle">{r.test_type}</span>
                        </>
                      ) : (
                        <span className="text-subtle">—</span>
                      )}
                    </td>
                    <td>
                      <Badge tone={r.status}>{r.status}</Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty>{rtm.data?.rows.length ? "No rows match this filter." : "Nothing to trace yet."}</Empty>
        )}
      </Card>
    </div>
  );
}

function Metric({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="rounded bg-panel-2 p-3">
      <div className="text-xl font-semibold">{value}</div>
      <div className="text-xs text-muted">{label}</div>
    </div>
  );
}
