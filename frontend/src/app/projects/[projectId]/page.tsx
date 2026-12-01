"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { FileText, Globe, Link2, Upload } from "lucide-react";
import { useParams } from "next/navigation";
import { useRef, useState, type DragEvent, type FormEvent } from "react";
import { JobTracker } from "@/components/JobTracker";
import { Badge, Button, Card, Empty, ErrorNote, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import type { DocumentInfo, Section } from "@/lib/types";

const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.txt,.md";
const DOC_TYPES = [
  ["brd", "BRD"],
  ["frd", "FRD"],
  ["srs", "SRS"],
  ["process", "Process document"],
  ["manual", "User manual"],
  ["spec", "Requirement specification"],
  ["change_request", "Change request"],
] as const;

export default function DocumentsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const docs = useQuery({
    queryKey: ["documents", projectId],
    queryFn: () => api.documents.list(projectId),
    refetchInterval: (q) => (q.state.data?.some((d) => ["parsing", "extracting", "uploaded"].includes(d.status)) ? 3000 : false),
  });
  const [docType, setDocType] = useState("brd");
  const [jobs, setJobs] = useState<string[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // Read the selected document from the live list so status, errors and screen counts stay current.
  const selected: DocumentInfo | null = docs.data?.find((d) => d.id === selectedId) ?? null;
  const setSelected = (d: DocumentInfo) => setSelectedId(d.id);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const upload = useMutation({
    mutationFn: (file: File) => api.documents.upload(projectId, file, docType),
    onSuccess: (res) => {
      setJobs((j) => [res.job_id, ...j]);
      docs.refetch();
    },
  });
  const gapJob = useMutation({
    mutationFn: (docId: string) => api.documents.analyzeGaps(projectId, docId),
    onSuccess: (res) => setJobs((j) => [res.job_id, ...j]),
  });
  const reExtract = useMutation({
    mutationFn: (docId: string) => api.documents.extract(projectId, docId),
    onSuccess: (res) => setJobs((j) => [res.job_id, ...j]),
  });

  const extractImages = useMutation({
    mutationFn: (docId: string) => api.documents.extractImages(projectId, docId),
    onSuccess: (res) => setJobs((j) => [res.job_id, ...j]),
  });

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const file = e.dataTransfer.files[0];
    if (file) upload.mutate(file);
  };

  const invalidate = [["documents", projectId], ["requirements", projectId], ["stats", projectId], ["gaps", projectId]];

  return (
    <div className="grid gap-6 lg:grid-cols-5">
      <div className="space-y-4 lg:col-span-2">
        <Card title="Upload requirement document">
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
            onClick={() => input.current?.click()}
            className={clsx(
              "flex cursor-pointer flex-col items-center gap-2 rounded-md border-2 border-dashed p-8 text-center text-sm transition",
              dragging ? "border-accent bg-accent/10" : "border-line-strong hover:border-accent",
            )}
          >
            <Upload className="h-6 w-6 text-subtle" />
            <span className="font-medium">Drop a file or click to browse</span>
            <span className="text-xs text-muted">PDF, DOCX, PPTX, XLSX, TXT · tables and headings preserved</span>
            <input
              ref={input}
              type="file"
              accept={ACCEPT}
              hidden
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) upload.mutate(f);
                e.target.value = "";
              }}
            />
          </div>
          <div className="mt-3 flex items-center gap-2 text-sm">
            <span className="text-muted">Document type</span>
            <select value={docType} onChange={(e) => setDocType(e.target.value)} className="rounded-md border border-line-strong px-2 py-1">
              {DOC_TYPES.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
            {upload.isPending && <Spinner />}
          </div>
          <div className="mt-3 space-y-2">
            <ErrorNote error={upload.error} />
            {jobs.map((id) => (
              <JobTracker key={id} projectId={projectId} jobId={id} invalidate={invalidate} />
            ))}
          </div>
        </Card>

        <Card title="Documents">
          {docs.isLoading ? (
            <Spinner />
          ) : docs.data?.length ? (
            <ul className="divide-y divide-line">
              {docs.data.map((d) => (
                <li key={d.id} className={clsx("flex items-center gap-3 py-2", selected?.id === d.id && "bg-accent/10")}>
                  {d.source_url ? (
                    <Link2 className="h-4 w-4 shrink-0 text-accent" aria-label="Imported from a link" />
                  ) : (
                    <FileText className="h-4 w-4 shrink-0 text-subtle" />
                  )}
                  <button className="min-w-0 flex-1 text-left" onClick={() => setSelected(d)}>
                    <div className="truncate text-sm font-medium">{d.filename}</div>
                    <div className="truncate text-xs text-muted">
                      {d.doc_type.toUpperCase()} · {(d.size_bytes / 1024).toFixed(0)} KB{d.page_count ? ` · ${d.page_count} pages` : ""}
                      {d.image_count ? ` · ${d.image_count} ${d.image_count === 1 ? "screen/image" : "screens/images"}` : ""}
                      {d.source_url && ` · from ${hostOf(d.source_url)}`}
                    </div>
                  </button>
                  <Badge tone={d.status}>{d.status}</Badge>
                </li>
              ))}
            </ul>
          ) : (
            <Empty>No documents uploaded.</Empty>
          )}
        </Card>
      </div>

      <div className="space-y-4 lg:col-span-3">
        <ImportFromLink
          projectId={projectId}
          onQueued={(jobId) => {
            setJobs((j) => [jobId, ...j]);
            docs.refetch();
          }}
        />
        {selected ? (
          <Card
            title={<span className="normal-case tracking-normal text-fg">{selected.filename}</span>}
            actions={
              <>
                <Button variant="secondary" onClick={() => reExtract.mutate(selected.id)} loading={reExtract.isPending}>
                  Re-extract requirements
                </Button>
                <Button variant="secondary" onClick={() => gapJob.mutate(selected.id)} loading={gapJob.isPending}>
                  Run gap analysis
                </Button>
                {/* Not extracted yet, or a web page imported before linked images were downloaded. */}
                {(selected.image_count == null || (selected.image_count === 0 && !!selected.source_url)) &&
                  ["parsed", "extracted"].includes(selected.status) && (
                  <Button
                    variant="secondary"
                    onClick={() => extractImages.mutate(selected.id)}
                    loading={extractImages.isPending}
                    title="Pull the embedded screens/images out of this document so they show on its user stories"
                  >
                    Extract screens
                  </Button>
                )}
              </>
            }
          >
            {selected.error && <ErrorNote error={selected.error} />}
            {selected.source_url && (
              <p className="mb-3 flex items-center gap-1.5 text-xs text-muted">
                <Link2 className="h-3.5 w-3.5 shrink-0" />
                Imported from{" "}
                <a href={selected.source_url} target="_blank" rel="noopener noreferrer" className="truncate text-accent hover:underline">
                  {selected.source_url}
                </a>
              </p>
            )}
            <SectionTree projectId={projectId} documentId={selected.id} />
          </Card>
        ) : (
          <Empty>Select a document to see its detected structure.</Empty>
        )}
      </div>
    </div>
  );
}

function hostOf(url: string): string {
  try {
    return new URL(url).hostname;
  } catch {
    return "link";
  }
}

/** Right-column card: import a public web page or a direct link to a document file. */
function ImportFromLink({ projectId, onQueued }: { projectId: string; onQueued: (jobId: string) => void }) {
  const [url, setUrl] = useState("");
  const [docType, setDocType] = useState("brd");
  const [autoExtract, setAutoExtract] = useState(true);
  const valid = /^https?:\/\/[^\s/$.?#].[^\s]*$/i.test(url.trim());
  const importUrl = useMutation({
    mutationFn: () => api.documents.importUrl(projectId, url.trim(), docType, autoExtract),
    onSuccess: (res) => {
      onQueued(res.job_id);
      setUrl("");
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (valid) importUrl.mutate();
  };
  return (
    <Card title="Import from a link">
      <form onSubmit={submit} className="space-y-3">
        <div className="flex flex-col gap-2 sm:flex-row">
          <div className="relative min-w-0 flex-1">
            <Globe className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-subtle" />
            <input
              type="url"
              inputMode="url"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://… web page, or a link to a PDF / Word / PowerPoint / Excel file"
              aria-label="Link to import"
              className="w-full rounded-lg border border-line-strong py-2 pl-9 pr-3 text-sm outline-none focus:border-accent"
            />
          </div>
          <Button type="submit" loading={importUrl.isPending} disabled={!valid} className="justify-center">
            <Link2 className="h-4 w-4" /> Import
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
          <label className="flex items-center gap-2 text-muted">
            Document type
            <select value={docType} onChange={(e) => setDocType(e.target.value)} className="rounded-md border border-line-strong px-2 py-1 text-fg">
              {DOC_TYPES.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 text-muted">
            <input type="checkbox" checked={autoExtract} onChange={(e) => setAutoExtract(e.target.checked)} className="h-4 w-4 accent-[var(--color-accent)]" />
            Extract requirements automatically
          </label>
        </div>
        <p className="text-xs text-subtle">
          Public pages only: headings, lists and tables are kept. Pages behind sign-in (Confluence, SharePoint) need the
          Phase 5 connectors; for now export them to PDF or Word and upload. Internal network addresses are blocked.
        </p>
        <ErrorNote error={importUrl.error} />
      </form>
    </Card>
  );
}

function SectionTree({ projectId, documentId }: { projectId: string; documentId: string }) {
  const sections = useQuery({ queryKey: ["sections", documentId], queryFn: () => api.documents.sections(projectId, documentId) });
  const [open, setOpen] = useState<string | null>(null);
  if (sections.isLoading) return <Spinner />;
  if (!sections.data?.length) return <Empty>No sections yet - parsing may still be running.</Empty>;
  return (
    <ul className="space-y-1">
      {sections.data.map((s: Section) => (
        <li key={s.id} style={{ paddingLeft: `${(s.level - 1) * 16}px` }}>
          <button onClick={() => setOpen(open === s.id ? null : s.id)} className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-panel-2">
            <span className="font-mono text-xs text-subtle">{s.number ?? "•"}</span>
            <span className="flex-1 font-medium">{s.title}</span>
            {s.table_count > 0 && <Badge tone="validation">{s.table_count} table{s.table_count > 1 ? "s" : ""}</Badge>}
            <Badge>{s.section_type.replaceAll("_", " ")}</Badge>
          </button>
          {open === s.id && (
            <pre className="mt-1 max-h-80 overflow-auto whitespace-pre-wrap rounded bg-panel-2 p-3 text-xs text-fg">{s.content || "(no body text)"}</pre>
          )}
        </li>
      ))}
    </ul>
  );
}
