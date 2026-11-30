"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Trash2, X } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Button, ErrorNote, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import type { Project } from "@/lib/types";

/** Confirmation dialog for permanently deleting a project: the user must type the project key. */
export function DeleteProjectDialog({
  project,
  onClose,
  onDeleted,
}: {
  project: Project;
  onClose: () => void;
  onDeleted?: () => void;
}) {
  const qc = useQueryClient();
  const [typed, setTyped] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const stats = useQuery({ queryKey: ["stats", project.id], queryFn: () => api.projects.stats(project.id) });
  const remove = useMutation({
    mutationFn: () => api.projects.remove(project.id, typed),
    onSuccess: () => {
      qc.removeQueries({ predicate: (q) => q.queryKey.includes(project.id) });
      qc.invalidateQueries({ queryKey: ["projects"] });
      onDeleted?.();
      onClose();
    },
  });
  const matches = typed.trim().toUpperCase() === project.key;

  useEffect(() => {
    inputRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !remove.isPending) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, remove.isPending]);

  const s = stats.data;
  const requirements = s ? Object.values(s.requirements).reduce((a, b) => a + b, 0) : 0;
  const items: [string, number | undefined][] = [
    ["documents and their stored files", s?.documents],
    ["requirements", s ? requirements : undefined],
    ["user stories", s?.stories],
    ["acceptance criteria", s?.acceptance_criteria],
    ["test cases", s?.test_cases],
  ];

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (matches) remove.mutate();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onMouseDown={(e) => e.target === e.currentTarget && !remove.isPending && onClose()}
    >
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-project-title"
        onSubmit={submit}
        className="w-full max-w-md rounded-2xl border border-line-strong bg-panel p-6 shadow-2xl"
      >
        <div className="mb-4 flex items-start gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-rose-500/15 text-rose-300">
            <AlertTriangle className="h-5 w-5" />
          </span>
          <div className="min-w-0 flex-1">
            <h2 id="delete-project-title" className="font-display text-lg font-extrabold">
              Delete project?
            </h2>
            <p className="truncate text-sm text-muted">
              <span className="font-mono">{project.key}</span> · {project.name}
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="text-subtle hover:text-fg" disabled={remove.isPending}>
            <X className="h-5 w-5" />
          </button>
        </div>

        <p className="text-sm text-muted">This permanently erases everything in the project. It cannot be undone:</p>
        {stats.isLoading ? (
          <div className="my-3">
            <Spinner />
          </div>
        ) : (
          <ul className="my-3 space-y-1 rounded-lg bg-panel-2 p-3 text-sm">
            {items.map(([label, n]) => (
              <li key={label} className="flex justify-between gap-3">
                <span className="text-muted">{label}</span>
                <span className="font-mono font-semibold">{n ?? "–"}</span>
              </li>
            ))}
            <li className="pt-1 text-xs text-subtle">Plus gap analysis, AI reviews, job history and the project&apos;s activity log.</li>
          </ul>
        )}

        <label className="block text-sm text-muted">
          Type <span className="font-mono font-semibold text-fg">{project.key}</span> to confirm
          <input
            ref={inputRef}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoComplete="off"
            spellCheck={false}
            aria-label={`Type ${project.key} to confirm`}
            className="mt-1.5 w-full rounded-lg border border-line-strong px-3 py-2 font-mono uppercase tracking-wider outline-none focus:border-rose-500"
            placeholder={project.key}
          />
        </label>

        <div className="mt-4 space-y-3">
          <ErrorNote error={remove.error} />
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={onClose} disabled={remove.isPending}>
              Cancel
            </Button>
            <Button type="submit" variant="danger" disabled={!matches} loading={remove.isPending}>
              <Trash2 className="h-4 w-4" /> Delete permanently
            </Button>
          </div>
        </div>
      </form>
    </div>
  );
}
