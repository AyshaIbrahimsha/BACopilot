"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  FileUp,
  FlaskConical,
  FolderKanban,
  GitBranch,
  ListChecks,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { useEffect, useRef, type ReactNode } from "react";
import { Band, SideHeader, SideItem, SideSection, Workspace } from "@/components/Shell";
import { Badge } from "@/components/ui";
import { api } from "@/lib/api";
import type { ProjectStats } from "@/lib/types";

type Module = {
  href: string;
  title: string;
  subtitle: string;
  icon: LucideIcon;
  count?: (s: ProjectStats) => number;
};

const MODULES: Module[] = [
  { href: "", title: "Documents", subtitle: "Upload & structure", icon: FileUp, count: (s) => s.documents },
  {
    href: "/requirements",
    title: "Requirements",
    subtitle: "Extraction & approval",
    icon: ListChecks,
    count: (s) => Object.values(s.requirements).reduce((a, b) => a + b, 0),
  },
  { href: "/stories", title: "User Stories", subtitle: "Stories & Gherkin AC", icon: BookOpen, count: (s) => s.stories },
  { href: "/tests", title: "Test Cases", subtitle: "Functional → UAT", icon: FlaskConical, count: (s) => s.test_cases },
  { href: "/gaps", title: "Gap Analysis", subtitle: "Missing & ambiguous", icon: AlertTriangle, count: (s) => s.open_gaps },
  { href: "/traceability", title: "Traceability & Jira", subtitle: "RTM, exports, diagrams", icon: GitBranch },
];

export default function ProjectLayout({ children }: { children: ReactNode }) {
  const { projectId } = useParams<{ projectId: string }>();
  const pathname = usePathname();
  const project = useQuery({ queryKey: ["project", projectId], queryFn: () => api.projects.get(projectId) });
  const stats = useQuery({ queryKey: ["stats", projectId], queryFn: () => api.projects.stats(projectId) });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects.list });

  // Watch this project's jobs from the layout (mounted on every tab), so counts and lists refresh when a
  // job finishes even if the user left the page that started it. Polls fast only while something runs.
  const qc = useQueryClient();
  const jobs = useQuery({
    queryKey: ["jobs", projectId],
    queryFn: () => api.jobs.list(projectId),
    refetchInterval: (q) => (q.state.data?.some((j) => j.status === "queued" || j.status === "running") ? 2000 : 10000),
  });
  const jobSignature = (jobs.data ?? []).map((j) => `${j.id}:${j.status}`).join("|");
  const lastSignature = useRef<string | null>(null);
  useEffect(() => {
    if (!jobs.data) return;
    if (lastSignature.current !== null && lastSignature.current !== jobSignature) {
      for (const key of ["stats", "stories", "tests", "requirements", "gaps", "rtm", "documents", "diagram"]) {
        qc.invalidateQueries({ queryKey: [key, projectId] });
      }
      qc.invalidateQueries({ queryKey: ["sections"] });
      qc.invalidateQueries({ queryKey: ["reviews"] }); // keyed by story id
    }
    lastSignature.current = jobSignature;
  }, [jobSignature, jobs.data, projectId, qc]);
  const base = `/projects/${projectId}`;
  const s = stats.data;
  const reqTotal = s ? Object.values(s.requirements).reduce((a, b) => a + b, 0) : 0;
  const others = (projects.data ?? []).filter((p) => p.id !== projectId).slice(0, 6);

  return (
    <div>
      <Band pill={project.data ? `${project.data.key} · ${project.data.name}` : "…"}>
        {project.data && (
          <>
            <span className="whitespace-nowrap text-muted">≋ {project.data.domain.replaceAll("_", " ")}</span>
            <span className="hidden whitespace-nowrap text-muted md:inline">👤 {project.data.default_persona}</span>
          </>
        )}
      </Band>

      <Workspace
        sidebar={
          <>
            <SideHeader title="Workspace" caption="Requirements → Agile" />
            <SideSection>
              {MODULES.map((m) => {
                const href = base + m.href;
                return (
                  <SideItem
                    key={m.title}
                    icon={m.icon}
                    title={m.title}
                    subtitle={m.subtitle}
                    href={href}
                    active={m.href === "" ? pathname === base : pathname.startsWith(href)}
                    count={s && m.count ? m.count(s) : undefined}
                  />
                );
              })}
            </SideSection>
            {others.length > 0 && (
              <SideSection label="Switch project">
                {others.map((p) => (
                  <SideItem key={p.id} icon={FolderKanban} title={p.name} subtitle={p.key} href={`/projects/${p.id}`} />
                ))}
              </SideSection>
            )}
          </>
        }
      >
        <div className="mb-6">
          <Link
            href="/"
            className="inline-flex items-center gap-2 rounded-xl border border-line-strong px-4 py-2.5 text-[16px] font-bold text-accent hover:border-accent"
          >
            <ArrowLeft className="h-4 w-4" /> All projects
          </Link>
        </div>
        <div className="mb-6">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="font-display text-[34px] font-black leading-tight">{project.data?.name ?? "…"}</h1>
            {project.data && <Badge tone="domain">{project.data.domain.replaceAll("_", " ")}</Badge>}
          </div>
          {s && (
            <p className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[15px] text-muted">
              <Badge tone="failed">BA Copilot</Badge>
              <span>
                {s.documents} documents · {reqTotal} requirements · {s.stories} stories · {s.acceptance_criteria} acceptance
                criteria · {s.test_cases} test cases · {s.open_gaps} open gaps
                {s.average_review_score != null && (
                  <>
                    {" "}· review <span className="font-semibold text-emerald-400">{Math.round(s.average_review_score)}/100</span>
                  </>
                )}
              </span>
            </p>
          )}
        </div>
        {children}
      </Workspace>
    </div>
  );
}
