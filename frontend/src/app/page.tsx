"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { BookOpen, FolderKanban, LayoutGrid, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { DeleteProjectDialog } from "@/components/DeleteProjectDialog";
import { Band, SideHeader, SideItem, SideSection, Workspace } from "@/components/Shell";
import { Badge, Button, Card, Empty, ErrorNote, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import type { Domain, Project } from "@/lib/types";

const DOMAINS: { value: Domain; label: string; persona: string }[] = [
  { value: "trade_finance", label: "Trade Finance", persona: "Trade Finance Operations User" },
  { value: "payments", label: "Payments", persona: "Payments Operator" },
  { value: "corporate_banking", label: "Corporate Banking", persona: "Corporate Banking User" },
  { value: "treasury", label: "Treasury", persona: "Treasury Dealer" },
  { value: "digital_channels", label: "Digital Channels", persona: "Digital Banking Customer" },
  { value: "retail_banking", label: "Retail Banking", persona: "Retail Customer" },
  { value: "other", label: "Other", persona: "Business User" },
];

// Must match the API rule (PROJECT_KEY_PATTERN in backend/app/api/schemas.py).
const KEY_MIN = 2;
const KEY_MAX = 8;
const KEY_PATTERN = /^[A-Z0-9]{2,8}$/;

const domainLabel =(d: string) => DOMAINS.find((x) => x.value === d)?.label ?? d.replaceAll("_", " ");

const STEPS = [
  ["Upload", "BRD, FRD, SRS, process docs or change requests (PDF, DOCX, PPTX, XLSX, TXT)"],
  ["Extract", "Business, functional, NFR, rules, dependencies, assumptions, constraints, regulatory"],
  ["Generate", "User stories, Gherkin acceptance criteria, test cases, gap analysis, INVEST review"],
  ["Export", "Traceability matrix (Excel) and Jira import CSV"],
];

export default function ProjectsPage() {
  const qc = useQueryClient();
  const router = useRouter();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects.list });
  const [open, setOpen] = useState(false);
  const [deleting, setDeleting] = useState<Project | null>(null);
  const [form, setForm] = useState({ key: "", name: "", description: "", domain: "trade_finance" as Domain });

  const create = useMutation({
    mutationFn: () =>
      api.projects.create({
        ...form,
        default_persona: DOMAINS.find((d) => d.value === form.domain)?.persona ?? "Business User",
      }),
    onSuccess: (project) => {
      qc.invalidateQueries({ queryKey: ["projects"] });
      setOpen(false);
      setForm({ key: "", name: "", description: "", domain: "trade_finance" });
      setKeyTouched(false);
      setKeyNotice(null);
      router.push(`/projects/${project.id}`); // straight into the workspace to upload the first document
    },
  });

  const [keyTouched, setKeyTouched] = useState(false);
  const [keyNotice, setKeyNotice] = useState<string | null>(null);

  // Upper-case as you type; drop spaces/symbols instead of letting the server reject them.
  const onKeyChange = (raw: string) => {
    const cleaned = raw.toUpperCase().replace(/[^A-Z0-9]/g, "");
    setKeyNotice(cleaned !== raw.toUpperCase() ? "Only letters A–Z and numbers 0–9 are allowed." : null);
    setForm((f) => ({ ...f, key: cleaned.slice(0, KEY_MAX) }));
  };
  const keyValid = KEY_PATTERN.test(form.key);
  const keyError =
    keyTouched && !keyValid
      ? form.key.length === 0
        ? "Project key is required."
        : `Project key must be ${KEY_MIN}–${KEY_MAX} characters (currently ${form.key.length}).`
      : null;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setKeyTouched(true);
    if (!keyValid) return;
    create.mutate();
  };

  const list = projects.data ?? [];
  const input = "mt-1.5 w-full rounded-lg border border-line-strong px-3 py-2 outline-none focus:border-accent";

  return (
    <div>
      <Band pill="All projects">
        <span className="whitespace-nowrap text-muted">
          ≋ {list.length} project{list.length === 1 ? "" : "s"}
        </span>
        <span className="hidden whitespace-nowrap text-muted md:inline">Requirements → Agile artifacts</span>
      </Band>

      <Workspace
        sidebar={
          <>
            <SideHeader title="Projects" caption="All workspaces" />
            <SideSection>
              <SideItem icon={LayoutGrid} title="Overview" subtitle="All projects" active={!open} onClick={() => setOpen(false)} />
              <SideItem icon={Plus} title="New project" subtitle="Start from a BRD" active={open} onClick={() => setOpen(true)} />
            </SideSection>
            {list.length > 0 && (
              <SideSection label="Your projects">
                {list.map((p) => (
                  <SideItem
                    key={p.id}
                    icon={FolderKanban}
                    title={p.name}
                    subtitle={`${p.key} · ${domainLabel(p.domain)}`}
                    href={`/projects/${p.id}`}
                  />
                ))}
              </SideSection>
            )}
          </>
        }
      >
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="font-display text-[34px] font-black leading-tight">{open ? "New project" : "Projects"}</h1>
            <p className="mt-1 text-[15px] text-muted">
              Upload BRDs, FRDs and change requests; get Jira-ready stories, acceptance criteria, tests and an RTM.
            </p>
          </div>
          {!open && (
            <Button onClick={() => setOpen(true)} className="px-5 py-2.5 text-[15px]">
              <Plus className="h-4 w-4" /> New project
            </Button>
          )}
        </div>

        {open ? (
          <Card title="Create project">
            <form onSubmit={submit} className="grid gap-4 md:grid-cols-2">
              <label className="text-sm text-muted">
                <span className="flex justify-between">
                  <span>Project key</span>
                  <span className={form.key.length === KEY_MAX ? "text-accent" : "text-subtle"}>
                    {form.key.length}/{KEY_MAX}
                  </span>
                </span>
                <input
                  required
                  minLength={KEY_MIN}
                  maxLength={KEY_MAX}
                  pattern={`[A-Za-z0-9]{${KEY_MIN},${KEY_MAX}}`}
                  title={`${KEY_MIN}–${KEY_MAX} letters and/or numbers, e.g. ONB01`}
                  autoComplete="off"
                  spellCheck={false}
                  aria-invalid={!!keyError}
                  aria-describedby="key-help"
                  value={form.key}
                  onChange={(e) => onKeyChange(e.target.value)}
                  onBlur={() => setKeyTouched(true)}
                  className={clsx(input, "font-mono uppercase tracking-wider", keyError && "border-rose-500 focus:border-rose-500")}
                  placeholder="e.g. ONB01"
                />
                <span id="key-help" className={clsx("mt-1 block text-xs", keyError || keyNotice ? "text-rose-400" : "text-subtle")}>
                  {keyError ??
                    keyNotice ??
                    `Short code for this project: ${KEY_MIN}–${KEY_MAX} letters and/or numbers (e.g. ONB01, CUST2025). Used in export file names and Jira labels.`}
                </span>
              </label>
              <label className="text-sm text-muted">
                Name
                <input
                  required
                  minLength={3}
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  className={input}
                  placeholder="e.g. Customer Onboarding BRD"
                />
              </label>
              <label className="text-sm text-muted">
                Banking domain
                <select value={form.domain} onChange={(e) => setForm({ ...form, domain: e.target.value as Domain })} className={input}>
                  {DOMAINS.map((d) => (
                    <option key={d.value} value={d.value}>
                      {d.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-sm text-muted">
                Description
                <input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} className={input} />
              </label>
              <div className="flex items-center gap-3 md:col-span-2">
                <Button type="submit" loading={create.isPending}>
                  Create and open
                </Button>
                <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
                  Cancel
                </Button>
                <ErrorNote error={create.error} />
              </div>
            </form>
          </Card>
        ) : projects.isLoading ? (
          <Spinner />
        ) : projects.error ? (
          <ErrorNote error={projects.error} />
        ) : list.length ? (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {list.map((p) => (
              <div key={p.id} className="relative">
                <Link
                  href={`/projects/${p.id}`}
                  className="group block h-full rounded-2xl border border-line bg-panel p-5 transition hover:border-accent hover:bg-panel-2"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-xs text-muted">{p.key}</span>
                    <Badge tone="domain">{domainLabel(p.domain)}</Badge>
                  </div>
                  <h3 className="mt-3 font-display text-[19px] font-extrabold group-hover:text-accent">{p.name}</h3>
                  <p className="mt-1 line-clamp-2 text-sm text-muted">{p.description || "No description"}</p>
                  <p className="mt-4 text-sm font-semibold text-accent">Open workspace →</p>
                </Link>
                <button
                  type="button"
                  onClick={() => setDeleting(p)}
                  title={`Delete ${p.key}`}
                  aria-label={`Delete project ${p.key} ${p.name}`}
                  className="absolute bottom-4 right-4 rounded-lg p-2 text-subtle transition hover:bg-rose-500/15 hover:text-rose-300"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            ))}
          </div>
        ) : (
          <Empty>No projects yet. Click “New project” to upload your first BRD.</Empty>
        )}

        {!open && (
          <Card title="How it works" className="mt-6">
            <ol className="grid gap-4 md:grid-cols-4">
              {STEPS.map(([title, text], i) => (
                <li key={title} className="rounded-xl bg-panel-2 p-4">
                  <div className="flex items-center gap-2 font-display text-[17px] font-extrabold">
                    <span className="flex h-6 w-6 items-center justify-center rounded-full bg-accent text-xs text-white">{i + 1}</span>
                    {title}
                  </div>
                  <p className="mt-2 text-sm text-muted">{text}</p>
                </li>
              ))}
            </ol>
            <p className="mt-4 flex items-center gap-2 text-xs text-subtle">
              <BookOpen className="h-3.5 w-3.5" /> Domain vocabulary built in: Trade Finance · Payments · Corporate Banking · Treasury · Digital
              Channels
            </p>
          </Card>
        )}
      </Workspace>
      {deleting && <DeleteProjectDialog project={deleting} onClose={() => setDeleting(null)} />}
    </div>
  );
}
