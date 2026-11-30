"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronLeft, ChevronRight, ImageOff, Images, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Button, ErrorNote, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import type { Screen } from "@/lib/types";

/** A stored document image, fetched with the user's token (an <img src> cannot send one). */
function ScreenImage({ projectId, screen, className }: { projectId: string; screen: Screen; className?: string }) {
  const url = useQuery({
    queryKey: ["image", projectId, screen.id],
    queryFn: () => api.images.objectUrl(projectId, screen.id),
    staleTime: Infinity,
    gcTime: 30 * 60_000,
  });
  if (url.isError) {
    return (
      <span className={`flex items-center justify-center bg-panel-2 text-subtle ${className ?? ""}`}>
        <ImageOff className="h-5 w-5" />
      </span>
    );
  }
  if (!url.data) return <span className={`block animate-pulse bg-panel-2 ${className ?? ""}`} style={{ aspectRatio: `${screen.width} / ${screen.height}` }} />;
  // eslint-disable-next-line @next/next/no-img-element -- object URL from an authenticated fetch
  return <img src={url.data} alt={screen.alt_text || "Screen from the source document"} title={screen.alt_text || undefined} className={className} />;
}

function Lightbox({
  projectId,
  screens,
  index,
  caption,
  onIndex,
  onClose,
}: {
  projectId: string;
  screens: Screen[];
  index: number;
  caption: string;
  onIndex: (i: number) => void;
  onClose: () => void;
}) {
  const go = useCallback((d: number) => onIndex((index + d + screens.length) % screens.length), [index, onIndex, screens.length]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowRight") go(1);
      else if (e.key === "ArrowLeft") go(-1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, onClose]);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Screen preview"
      className="fixed inset-0 z-50 flex flex-col items-center justify-center bg-black/85 p-4"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <button type="button" onClick={onClose} aria-label="Close" className="absolute right-4 top-4 rounded-full p-2 text-white/80 hover:bg-white/10">
        <X className="h-6 w-6" />
      </button>
      <div className="flex max-w-full items-center gap-3">
        {screens.length > 1 && (
          <button type="button" onClick={() => go(-1)} aria-label="Previous screen" className="rounded-full p-2 text-white/80 hover:bg-white/10">
            <ChevronLeft className="h-8 w-8" />
          </button>
        )}
        <ScreenImage projectId={projectId} screen={screens[index]} className="max-h-[82vh] max-w-[80vw] rounded-lg bg-white object-contain shadow-2xl" />
        {screens.length > 1 && (
          <button type="button" onClick={() => go(1)} aria-label="Next screen" className="rounded-full p-2 text-white/80 hover:bg-white/10">
            <ChevronRight className="h-8 w-8" />
          </button>
        )}
      </div>
      <p className="mt-3 text-sm text-white/80">
        Screen {index + 1} of {screens.length} · {caption}
      </p>
    </div>
  );
}

function Strip({ projectId, screens, onOpen }: { projectId: string; screens: Screen[]; onOpen: (i: number) => void }) {
  return (
    <div className="flex gap-3 overflow-x-auto pb-2">
      {screens.map((s, i) => (
        <button
          key={s.id}
          type="button"
          onClick={() => onOpen(i)}
          title="Open full size"
          className="shrink-0 overflow-hidden rounded-lg border border-line bg-panel-2 transition hover:border-accent focus-visible:border-accent"
        >
          <ScreenImage projectId={projectId} screen={s} className="block h-56 w-auto max-w-[260px] object-contain" />
        </button>
      ))}
    </div>
  );
}

/** Screens (e.g. Figma mock-ups) embedded in the source document section this story was generated from. */
export function StoryScreens({
  projectId,
  storyId,
  onJob,
}: {
  projectId: string;
  storyId: string;
  onJob?: (r: { job_id: string }) => void;
}) {
  const screens = useQuery({ queryKey: ["screens", projectId, storyId], queryFn: () => api.stories.screens(projectId, storyId) });
  const [showOther, setShowOther] = useState(false);
  const [open, setOpen] = useState<{ list: Screen[]; index: number } | null>(null);
  const extract = useMutation({
    mutationFn: () => api.documents.extractImages(projectId, screens.data!.document_id!),
    onSuccess: onJob,
  });

  const data = screens.data;
  if (screens.isLoading) return <Spinner />;
  if (!data || !data.section_title) return null;
  const total = data.primary.length + data.other.length;
  if (!total && !data.pending) return null;
  const caption = data.section_title;

  return (
    <div>
      <h4 className="mb-2 flex flex-wrap items-center gap-x-2 text-xs font-semibold uppercase text-muted">
        <Images className="h-3.5 w-3.5" /> Screens{data.primary.length ? ` (${data.primary.length})` : ""}
        <span className="font-normal normal-case text-subtle">
          · {caption}
          {data.document_name ? ` · ${data.document_name}` : ""}
        </span>
      </h4>

      {data.pending ? (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-dashed border-line-strong p-3 text-sm text-muted">
          <span>Screens from this document haven&apos;t been extracted yet.</span>
          <Button variant="outline" onClick={() => extract.mutate()} loading={extract.isPending} disabled={extract.isSuccess}>
            {extract.isSuccess ? "Extracting…" : "Extract screens"}
          </Button>
          <ErrorNote error={extract.error} />
        </div>
      ) : (
        <>
          {data.primary.length > 0 && <Strip projectId={projectId} screens={data.primary} onOpen={(i) => setOpen({ list: data.primary, index: i })} />}
          {data.other.length > 0 && (
            <div className="mt-1">
              <button
                type="button"
                onClick={() => setShowOther(!showOther)}
                aria-expanded={showOther}
                className="flex items-center gap-1 text-xs text-subtle hover:text-accent"
              >
                {showOther ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                {data.primary.length ? "Other screens in this section" : "Screens in this section"} ({data.other.length})
              </button>
              {showOther && (
                <div className="mt-2">
                  <Strip projectId={projectId} screens={data.other} onOpen={(i) => setOpen({ list: data.other, index: i })} />
                </div>
              )}
            </div>
          )}
        </>
      )}

      {open && (
        <Lightbox
          projectId={projectId}
          screens={open.list}
          index={open.index}
          caption={caption}
          onIndex={(index) => setOpen({ ...open, index })}
          onClose={() => setOpen(null)}
        />
      )}
    </div>
  );
}
