"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Search, X } from "lucide-react";
import { useParams } from "next/navigation";
import { useMemo, useState } from "react";
import { JobTracker } from "@/components/JobTracker";
import { ReviewPanel } from "@/components/ReviewPanel";
import { StoryScreens } from "@/components/StoryScreens";
import { Badge, Button, Card, Empty, ErrorNote, ScorePill, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import type { Story } from "@/lib/types";

type SortOrder = "newest" | "oldest" | "id";

// US-043 -> 43, so "US-100" sorts after "US-99".
const keyNumber = (s: Story) => Number(/(\d+)$/.exec(s.story_key)?.[1] ?? 0);
const created = (s: Story) => new Date(s.created_at).getTime() || 0;

// Stories from one generation run share a timestamp; within a run the higher story number is newer.
const SORTERS: Record<SortOrder, (a: Story, b: Story) => number> = {
  newest: (a, b) => created(b) - created(a) || keyNumber(b) - keyNumber(a),
  oldest: (a, b) => created(a) - created(b) || keyNumber(a) - keyNumber(b),
  id: (a, b) => keyNumber(a) - keyNumber(b),
};

export default function StoriesPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const stories = useQuery({ queryKey: ["stories", projectId], queryFn: () => api.stories.list(projectId) });
  const [jobs, setJobs] = useState<string[]>([]);
  const addJob = (r: { job_id: string }) => setJobs((j) => [r.job_id, ...j]);

  const review = useMutation({ mutationFn: () => api.stories.review(projectId), onSuccess: addJob });
  const tests = useMutation({ mutationFn: () => api.testCases.generate(projectId), onSuccess: addJob });

  // Requirements are used to label each story and to filter by the requirement it was generated from.
  const reqs = useQuery({ queryKey: ["requirements", projectId], queryFn: () => api.requirements.list(projectId) });
  const reqById = useMemo(() => new Map((reqs.data ?? []).map((r) => [r.id, r])), [reqs.data]);
  const [q, setQ] = useState("");
  const [reqFilter, setReqFilter] = useState(""); // "" = all, "none" = no linked requirement, else requirement id
  const [sort, setSort] = useState<SortOrder>("newest");

  // Test cases are generated only for approved stories (the API enforces the same rule).
  const all = stories.data ?? [];
  const approved = all.filter((s) => s.status === "approved" || s.status === "exported").length;
  const drafts = all.filter((s) => s.status === "draft" || s.status === "ready").length;

  // Dropdown lists only requirements that actually have stories, with their story count.
  const reqOptions = useMemo(() => {
    const counts = new Map<string, number>();
    for (const s of all) if (s.requirement_id) counts.set(s.requirement_id, (counts.get(s.requirement_id) ?? 0) + 1);
    return [...counts.entries()]
      .map(([id, count]) => ({ id, count, req: reqById.get(id) }))
      .sort((a, b) => (a.req?.req_key ?? "").localeCompare(b.req?.req_key ?? "", undefined, { numeric: true }));
  }, [all, reqById]);
  const unlinked = all.filter((s) => !s.requirement_id).length;

  const visible = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return all.filter((s) => {
      if (reqFilter === "none" ? s.requirement_id : reqFilter && s.requirement_id !== reqFilter) return false;
      if (!needle) return true;
      const req = s.requirement_id ? reqById.get(s.requirement_id) : undefined;
      const haystack = [
        s.story_key, s.title, s.persona, s.goal, s.benefit, s.description, s.status,
        req?.req_key, req?.title,
        ...s.criteria.map((c) => `${c.ac_key} ${c.given} ${c.when} ${c.then}`),
      ].join(" ").toLowerCase();
      return haystack.includes(needle);
    });
  }, [all, q, reqFilter, reqById]);
  const ordered = useMemo(() => [...visible].sort(SORTERS[sort]), [visible, sort]);
  const filtered = q.trim() !== "" || reqFilter !== "";

  return (
    <Card
      title={filtered ? `User stories (${visible.length} of ${all.length})` : `User stories (${all.length})`}
      actions={
        <>
          <Button variant="secondary" onClick={() => review.mutate()} loading={review.isPending}>
            AI review (INVEST)
          </Button>
          <Button
            onClick={() => tests.mutate()}
            loading={tests.isPending}
            disabled={approved === 0}
            title={approved === 0 ? "Approve at least one story first" : `Generate test cases for ${approved} approved stories`}
          >
            {approved ? `Generate test cases (${approved} approved)` : "Generate test cases"}
          </Button>
        </>
      }
    >
      {all.length > 0 && (
        <p className="mb-3 text-sm text-muted">
          Test cases are generated only for <span className="font-semibold text-emerald-400">approved</span> stories.{" "}
          {approved} approved · {drafts} draft
          {approved === 0 && " - open a story and click Approve to enable test generation."}
        </p>
      )}
      {all.length > 0 && (
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <div className="relative min-w-[220px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-subtle" />
            <input
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Search stories, acceptance criteria, persona…"
              aria-label="Search stories"
              className="w-full rounded-lg border border-line-strong py-1.5 pl-9 pr-3 text-sm outline-none focus:border-accent"
            />
          </div>
          <select
            value={reqFilter}
            onChange={(e) => setReqFilter(e.target.value)}
            aria-label="Filter by requirement"
            className="max-w-[340px] rounded-lg border border-line-strong px-2 py-1.5 text-sm"
          >
            <option value="">All requirements ({all.length})</option>
            {reqOptions.map(({ id, count, req }) => (
              <option key={id} value={id}>
                {req ? `${req.req_key} · ${req.title}` : "Unknown requirement"} ({count})
              </option>
            ))}
            {unlinked > 0 && <option value="none">No linked requirement ({unlinked})</option>}
          </select>
          <select
            value={sort}
            onChange={(e) => setSort(e.target.value as SortOrder)}
            aria-label="Sort stories"
            className="rounded-lg border border-line-strong px-2 py-1.5 text-sm"
          >
            <option value="newest">Newest first</option>
            <option value="oldest">Oldest first</option>
            <option value="id">Story ID</option>
          </select>
          {filtered && (
            <Button variant="ghost" onClick={() => { setQ(""); setReqFilter(""); }}>
              <X className="h-4 w-4" /> Clear
            </Button>
          )}
        </div>
      )}
      <div className="mb-3 space-y-2">
        <ErrorNote error={review.error ?? tests.error} />
        {jobs.map((id) => (
          <JobTracker key={id} projectId={projectId} jobId={id} invalidate={[["stories", projectId], ["tests", projectId], ["stats", projectId], ["reviews"], ["screens", projectId], ["documents", projectId]]} />
        ))}
      </div>
      {stories.isLoading ? (
        <Spinner />
      ) : ordered.length ? (
        <div className="space-y-3">
          {ordered.map((s) => (
            <StoryCard
              key={s.id}
              projectId={projectId}
              story={s}
              requirementKey={s.requirement_id ? reqById.get(s.requirement_id)?.req_key : undefined}
              onRequirementClick={s.requirement_id ? () => setReqFilter(s.requirement_id!) : undefined}
              onJob={addJob}
            />
          ))}
        </div>
      ) : all.length ? (
        <Empty>No stories match the current search or filter.</Empty>
      ) : (
        <Empty>No stories yet. Select requirements and click “Generate stories”.</Empty>
      )}
    </Card>
  );
}

function StoryCard({
  projectId,
  story,
  requirementKey,
  onRequirementClick,
  onJob,
}: {
  projectId: string;
  story: Story;
  requirementKey?: string;
  onRequirementClick?: () => void;
  onJob?: (r: { job_id: string }) => void;
}) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const reviews = useQuery({
    queryKey: ["reviews", story.id],
    queryFn: () => api.stories.reviews(projectId, story.id),
    enabled: open && story.review_score != null,
  });
  const setStatus = useMutation({
    mutationFn: (status: string) => api.stories.update(projectId, story.id, { status }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["stories", projectId] }),
  });
  const latest = reviews.data?.[0];
  // Review just this story; the page-level job tracker refreshes the review when the job finishes.
  const rerun = useMutation({ mutationFn: () => api.stories.review(projectId, [story.id]), onSuccess: onJob });
  // Apply recommendations, then re-review: progress is shown inline, next to the panel the user is looking at.
  const [refineJob, setRefineJob] = useState<string | null>(null);
  const refine = useMutation({
    mutationFn: ({ recs, instruction }: { recs: string[]; instruction: string }) =>
      api.stories.refine(projectId, story.id, recs, instruction),
    onSuccess: (r) => setRefineJob(r.job_id),
  });

  return (
    <div className="rounded-md border border-line">
      <div className="flex w-full items-center gap-3 px-3 py-2 hover:bg-panel-2">
        <button onClick={() => setOpen(!open)} className="flex min-w-0 flex-1 items-center gap-3 text-left" aria-expanded={open}>
          {open ? <ChevronDown className="h-4 w-4 shrink-0" /> : <ChevronRight className="h-4 w-4 shrink-0" />}
          <span className="font-mono text-xs text-muted">{story.story_key}</span>
          <span className="min-w-0 flex-1 truncate font-medium">{story.title}</span>
        </button>
        {requirementKey && (
          <button
            type="button"
            onClick={onRequirementClick}
            title={`Show only stories from ${requirementKey}`}
            className="rounded-full border border-line-strong px-2 py-0.5 font-mono text-[11px] text-muted hover:border-accent hover:text-accent"
          >
            {requirementKey}
          </button>
        )}
        <Badge>{story.priority}</Badge>
        <span className="rounded bg-panel-2 px-1.5 text-xs">{story.story_points} pts</span>
        <ScorePill score={story.review_score} />
        <Badge tone={story.status}>{story.status}</Badge>
      </div>
      {open && (
        <div className="grid gap-4 border-t border-line p-4 md:grid-cols-3">
          <div className="space-y-3 md:col-span-2">
            <p className="whitespace-pre-line rounded bg-accent/10 p-3 text-sm">
              <span className="gherkin-kw">As a</span> {story.persona},{"\n"}
              <span className="gherkin-kw">I want</span> {story.goal},{"\n"}
              <span className="gherkin-kw">So that</span> {story.benefit}.
            </p>
            {story.description && <p className="text-sm text-muted">{story.description}</p>}
            <StoryScreens projectId={projectId} storyId={story.id} onJob={onJob} />
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase text-muted">Acceptance criteria</h4>
              <ul className="space-y-2">
                {story.criteria.map((c) => (
                  <li key={c.id} className="rounded border border-line p-2 text-sm">
                    <div className="mb-1 flex items-center gap-2">
                      <span className="font-mono text-xs text-subtle">{c.ac_key}</span>
                      <Badge>{c.category}</Badge>
                    </div>
                    <div><span className="gherkin-kw">Given</span> {c.given}</div>
                    <div><span className="gherkin-kw">When</span> {c.when}</div>
                    <div><span className="gherkin-kw">Then</span> {c.then}</div>
                  </li>
                ))}
              </ul>
            </div>
          </div>
          <div className="space-y-4 text-sm">
            <div>
              <h4 className="mb-1 text-xs font-semibold uppercase text-muted">Business value</h4>
              <p className="text-muted">{story.business_value}</p>
            </div>
            <div>
              <h4 className="mb-1 text-xs font-semibold uppercase text-muted">Definition of done</h4>
              <ul className="list-disc pl-4 text-muted">
                {story.definition_of_done.map((d) => (
                  <li key={d}>{d}</li>
                ))}
              </ul>
            </div>
            {latest ? (
              <ReviewPanel
                review={latest}
                storyKey={story.story_key}
                storyTitle={story.title}
                onRerun={() => rerun.mutate()}
                rerunning={rerun.isPending}
                onApply={(recs, instruction) => refine.mutate({ recs, instruction })}
                applying={refine.isPending}
                applied={
                  <>
                    <ErrorNote error={refine.error} />
                    {refineJob && (
                      <JobTracker
                        key={refineJob}
                        projectId={projectId}
                        jobId={refineJob}
                        invalidate={[["stories", projectId], ["reviews", story.id], ["tests", projectId], ["stats", projectId], ["rtm", projectId]]}
                      />
                    )}
                  </>
                }
              />
            ) : (
              story.status !== "rejected" && (
                <Button variant="outline" onClick={() => rerun.mutate()} loading={rerun.isPending}>
                  Run AI review
                </Button>
              )
            )}
            <ErrorNote error={rerun.error} />
            <div className="flex gap-2">
              <Button variant="secondary" onClick={() => setStatus.mutate("approved")} loading={setStatus.isPending}>
                Approve
              </Button>
              <Button variant="ghost" onClick={() => setStatus.mutate("rejected")}>
                Reject
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
