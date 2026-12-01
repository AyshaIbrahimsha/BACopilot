import { getAccessToken } from "./auth";
import type {
  DocumentInfo,
  Gap,
  Job,
  Project,
  ProjectStats,
  Requirement,
  Rtm,
  Section,
  Story,
  StoryReview,
  StoryScreens,
  TestCase,
} from "./types";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

export class ApiError extends Error {
  constructor(public status: number, message: string, public requestId?: string | null) {
    super(message);
  }
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const token = await getAccessToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const res = await fetch(`${API_URL}${path}`, { ...init, headers });
  if (!res.ok) {
    let message = res.statusText;
    try {
      const body = await res.json();
      const detail = body.detail;
      if (typeof detail === "string") message = detail;
      else if (Array.isArray(detail)) {
        // FastAPI 422: [{loc: ["body","key"], msg: "..."}] -> "key: ..."
        message = detail
          .map((d: { loc?: unknown[]; msg?: string }) => `${String(d.loc?.[d.loc.length - 1] ?? "field")}: ${d.msg ?? "invalid"}`)
          .join("; ");
      } else message = detail?.message ?? JSON.stringify(detail);
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, message, res.headers.get("x-request-id"));
  }
  return res;
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await request(path, init);
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

async function download(path: string, fallbackName: string): Promise<void> {
  const res = await request(path);
  const blob = await res.blob();
  const disposition = res.headers.get("content-disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

const p = (projectId: string) => `/projects/${projectId}`;
const body = (data: unknown) => JSON.stringify(data);

export const api = {
  projects: {
    list: () => json<Project[]>("/projects"),
    get: (id: string) => json<Project>(p(id)),
    stats: (id: string) => json<ProjectStats>(`${p(id)}/stats`),
    create: (data: Pick<Project, "key" | "name" | "description" | "domain" | "default_persona">) =>
      json<Project>("/projects", { method: "POST", body: body(data) }),
    /** Permanently erases the project and everything in it. `confirmKey` must be the project key. */
    remove: (id: string, confirmKey: string) =>
      json<{ key: string; deleted: Record<string, number>; files: number }>(
        `${p(id)}?${new URLSearchParams({ confirm: confirmKey })}`,
        { method: "DELETE" },
      ),
  },
  documents: {
    list: (pid: string) => json<DocumentInfo[]>(`${p(pid)}/documents`),
    sections: (pid: string, docId: string) => json<Section[]>(`${p(pid)}/documents/${docId}/sections`),
    upload: (pid: string, file: File, docType: string, autoExtract = true) => {
      const form = new FormData();
      form.append("file", file);
      form.append("doc_type", docType);
      form.append("auto_extract", String(autoExtract));
      return json<{ document: DocumentInfo; job_id: string }>(`${p(pid)}/documents`, { method: "POST", body: form });
    },
    importUrl: (pid: string, url: string, docType: string, autoExtract = true) =>
      json<{ document: DocumentInfo; job_id: string }>(`${p(pid)}/documents/import-url`, {
        method: "POST",
        body: body({ url, doc_type: docType, auto_extract: autoExtract }),
      }),
    extract: (pid: string, docId: string) =>
      json<{ job_id: string }>(`${p(pid)}/documents/${docId}/extract`, { method: "POST" }),
    analyzeGaps: (pid: string, docId: string) =>
      json<{ job_id: string }>(`${p(pid)}/documents/${docId}/gaps`, { method: "POST" }),
    remove: (pid: string, docId: string) => json<void>(`${p(pid)}/documents/${docId}`, { method: "DELETE" }),
    extractImages: (pid: string, docId: string) =>
      json<{ job_id: string }>(`${p(pid)}/documents/${docId}/images`, { method: "POST" }),
  },
  images: {
    /** Fetches a stored document image with the user's token and returns a local object URL for <img src>. */
    objectUrl: async (pid: string, imageId: string) => {
      const res = await request(`${p(pid)}/images/${imageId}`);
      return URL.createObjectURL(await res.blob());
    },
  },
  jobs: {
    get: (pid: string, jobId: string) => json<Job>(`${p(pid)}/jobs/${jobId}`),
    list: (pid: string) => json<Job[]>(`${p(pid)}/jobs`),
  },
  requirements: {
    list: (pid: string, params: Record<string, string> = {}) =>
      json<Requirement[]>(`${p(pid)}/requirements?${new URLSearchParams(params)}`),
    update: (pid: string, id: string, data: Partial<Requirement>) =>
      json<Requirement>(`${p(pid)}/requirements/${id}`, { method: "PATCH", body: body(data) }),
  },
  stories: {
    list: (pid: string) => json<Story[]>(`${p(pid)}/stories`),
    generate: (pid: string, data: { requirement_ids?: string[]; include_non_functional?: boolean; regenerate?: boolean }) =>
      json<{ job_id: string }>(`${p(pid)}/stories/generate`, { method: "POST", body: body(data) }),
    update: (pid: string, id: string, data: Partial<Story>) =>
      json<Story>(`${p(pid)}/stories/${id}`, { method: "PATCH", body: body(data) }),
    review: (pid: string, storyIds?: string[]) =>
      json<{ job_id: string }>(`${p(pid)}/stories/review`, { method: "POST", body: body({ story_ids: storyIds ?? null }) }),
    reviews: (pid: string, id: string) => json<StoryReview[]>(`${p(pid)}/stories/${id}/reviews`),
    screens: (pid: string, id: string) => json<StoryScreens>(`${p(pid)}/stories/${id}/screens`),
    /** Build review recommendations into the story with AI, then re-run the review (one background job). */
    refine: (pid: string, id: string, recommendations: string[], instruction = "") =>
      json<{ job_id: string }>(`${p(pid)}/stories/${id}/refine`, {
        method: "POST",
        body: body({ recommendations, instruction }),
      }),
  },
  testCases: {
    list: (pid: string) => json<TestCase[]>(`${p(pid)}/test-cases`),
    generate: (pid: string, data: { story_ids?: string[]; regenerate?: boolean } = {}) =>
      json<{ job_id: string }>(`${p(pid)}/test-cases/generate`, { method: "POST", body: body(data) }),
    setStatus: (pid: string, id: string, status: TestCase["status"]) =>
      json<TestCase>(`${p(pid)}/test-cases/${id}`, { method: "PATCH", body: body({ status }) }),
  },
  gaps: {
    list: (pid: string) => json<Gap[]>(`${p(pid)}/gaps`),
    setStatus: (pid: string, id: string, status: Gap["status"]) =>
      json<Gap>(`${p(pid)}/gaps/${id}`, { method: "PATCH", body: body({ status }) }),
  },
  exports: {
    rtm: (pid: string) => json<Rtm>(`${p(pid)}/rtm`),
    rtmXlsx: (pid: string) => download(`${p(pid)}/rtm/export`, "RTM.xlsx"),
    testCases: (pid: string, format: "csv" | "xlsx", testType?: string) =>
      download(
        `${p(pid)}/test-cases/export?${new URLSearchParams({ format, ...(testType ? { test_type: testType } : {}) })}`,
        `test-cases.${format}`,
      ),
    jiraCsv: (pid: string, opts: Record<string, boolean>) =>
      download(
        `${p(pid)}/jira/export?${new URLSearchParams(Object.entries(opts).map(([k, v]) => [k, String(v)]))}`,
        "jira-import.csv",
      ),
    /** ZIP: the Jira CSV + each story's screens (screens/<story key>/) + README with import steps. */
    jiraBundle: (pid: string, opts: Record<string, boolean>) =>
      download(
        `${p(pid)}/jira/export-bundle?${new URLSearchParams(Object.entries(opts).map(([k, v]) => [k, String(v)]))}`,
        "jira-import-with-screens.zip",
      ),
    diagram: (pid: string, kind: string) => json<{ kind: string; mermaid: string }>(`${p(pid)}/diagrams/${kind}`),
  },
};
