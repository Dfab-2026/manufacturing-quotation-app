import type {
  AnalysisResponse,
  AIExtraction,
  BomItem,
  BatchQuoteItem,
  BatchQuoteMode,
  BomReport,
  CostRow,
  DatasetStats,
  DfmReport,
  DrawingDetails,
  QuoteRecord,
  QuoteSummary,
  RateCatalog,
  RateItem,
  RevisionRecord,
  Settings,
  PremiumEstimate
} from "./types";

import { HistoryRefresh } from "./historyRefresh";
import { resolveApplicationApiRouting } from "./apiRouting";

function routing() {
  return resolveApplicationApiRouting(
    typeof window !== "undefined" ? window.location.hostname : "",
    process.env.NEXT_PUBLIC_API_BASE_URL || "",
    process.env.NEXT_PUBLIC_FASTAPI_URL || "",
    process.env.NEXT_PUBLIC_PRIVATE_GATEWAY === "true",
    process.env.NODE_ENV === "production"
  );
}

export class ApiRequestError extends Error {
  readonly status:number;
  readonly retryAfterMs:number;
  constructor(message:string,status:number,retryAfterMs:number) {super(message);this.status=status;this.retryAfterMs=retryAfterMs;}
}

async function parseErrorResponse(response: Response): Promise<Error> {
  let message = `Request failed (${response.status})`;
  const raw = await response.text();
  if (raw.trim()) {
    try {
      const body = JSON.parse(raw);
      message = body?.detail || body?.message || message;
    } catch {
      message = raw;
    }
  }
  return new ApiRequestError(message, response.status, Math.max(0, Number(response.headers.get("Retry-After")) || 0) * 1000);
}

async function postAnalyzeTo(base: string, file: File, forceAI: boolean, timeoutMs = 300000, category = "", quantity = 0): Promise<AnalysisResponse> {
  const controller = new AbortController();
  const timer = globalThis.setTimeout(() => controller.abort(), timeoutMs);
  const form = new FormData();
  form.append("file", file);

  try {
    const response = await fetch(`${base}/api/analyze?force_ai=${forceAI ? "true" : "false"}${category ? `&category=${encodeURIComponent(category)}&order_quantity=${encodeURIComponent(String(quantity))}` : ""}`, {
      method: "POST",
      body: form,
      signal: controller.signal
    });
    if (!response.ok) throw await parseErrorResponse(response);
    return response.json();
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError") {
      throw new Error("Analyze timed out while waiting for FastAPI.");
    }
    throw error;
  } finally {
    globalThis.clearTimeout(timer);
  }
}

async function request(url: string, init?: RequestInit, timeoutMs = 45000): Promise<Response> {
  const controller = new AbortController();
  const timer = globalThis.setTimeout(() => controller.abort(), timeoutMs);

  try {
    const response = await fetch(routing().primary + url, {
      ...init,
      signal: init?.signal || controller.signal
    });

    if (!response.ok) throw await parseErrorResponse(response);

    return response;
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError") {
      throw new Error("Backend request timed out. Check the FastAPI service and retry.");
    }
    if (error instanceof TypeError) {
      throw new Error(`Cannot reach the FastAPI extraction service through ${routing().primary}. Make sure FastAPI is running and the configured API URL is correct.`);
    }
    throw error;
  } finally {
    globalThis.clearTimeout(timer);
  }
}


async function j<T>(url: string, init?: RequestInit, timeoutMs = 45000): Promise<T> {
  const response = await request(url, init, timeoutMs);
  return response.json();
}

async function postJsonResilient<T>(
  path: string,
  payload: unknown,
  timeoutMs: number
): Promise<T> {
  const targets = routing().targets;

  let lastError: unknown = null;

  for (const target of targets) {
    const controller = new AbortController();
    const timer = globalThis.setTimeout(() => controller.abort(), timeoutMs);

    try {
      const response = await fetch(`${target}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: controller.signal
      });

      if (!response.ok) throw await parseErrorResponse(response);
      return response.json() as Promise<T>;
    } catch (error) {
      lastError = error instanceof Error && error.name === "AbortError"
        ? new Error(`Request timed out while waiting for FastAPI (${path}).`)
        : error;
    } finally {
      globalThis.clearTimeout(timer);
    }
  }

  throw lastError instanceof Error
    ? lastError
    : new Error(`FastAPI did not return a valid response for ${path}.`);
}

export async function analyzeFallback(
  file: File,
  reason: string
) {
  const extension = file.name.split(".").pop()?.toUpperCase() || "FILE";

  return postJsonResilient<AnalysisResponse>("/api/analyze-fallback", {
    filename: file.name,
    source_format: extension,
    reason
  }, 12000);
}

export async function analyzeCad(payload: {
  filename: string;
  file_hash: string;
  format: string;
  parser_status: string;
  root_name: string;
  part_count: number;
  mesh_count: number;
  triangle_count: number;
  dimensions_mm: { x: number; y: number; z: number };
  surface_area_mm2: number;
  volume_mm3: number;
  component_names: string[];
  shape_hint?: string;
  step_metadata?: {
    schema?: string;
    product_names?: string[];
    material_text?: string;
    entity_counts?: Record<string, number>;
    cylindrical_diameters_mm?: number[];
    thread_labels?: string[];
  };
}, category = "", quantity = 0) {
  // CAD analysis must use the same direct-to-FastAPI production path as PDF
  // analysis. Routing only through the Next.js/Vercel rewrite makes STEP/STP
  // and other model formats fail whenever FASTAPI_INTERNAL_URL is unavailable
  // in the frontend deployment.
  return postJsonResilient<AnalysisResponse>(`/api/analyze-cad${category ? `?category=${encodeURIComponent(category)}&order_quantity=${encodeURIComponent(String(quantity))}` : ""}`, payload, 30000);
}

export async function analyzeCadFile(file: File, browserSummary: unknown, category = "", quantity = 0) {
  const targets = routing().targets;
  let lastError: unknown = null;

  for (const target of targets) {
    const controller = new AbortController();
    const timer = globalThis.setTimeout(() => controller.abort(), 120000);
    const form = new FormData();
    form.append("file", file);
    form.append("browser_summary", JSON.stringify(browserSummary || {}));

    try {
      const response = await fetch(`${target}/api/analyze-cad-file${category ? `?category=${encodeURIComponent(category)}&order_quantity=${encodeURIComponent(String(quantity))}` : ""}`, {
        method: "POST",
        body: form,
        signal: controller.signal
      });
      if (!response.ok) throw await parseErrorResponse(response);
      return response.json() as Promise<AnalysisResponse>;
    } catch (error) {
      lastError = error instanceof Error && error.name === "AbortError"
        ? new Error("STEP B-Rep analysis timed out while waiting for FastAPI.")
        : error;
    } finally {
      globalThis.clearTimeout(timer);
    }
  }

  throw lastError instanceof Error
    ? lastError
    : new Error("FastAPI STEP B-Rep analyzer did not return a valid response.");
}

export async function analyzeDrawing(file: File, forceAI = false, category = "", quantity = 0) {
  // Use the same backend as rates, history and review. Local requests never
  // fall through to the shared production database.
  const targets = routing().targets;

  let lastError: unknown = null;
  for (const target of targets) {
    // A Render instance can restart between health and analysis. Retry genuine
    // connection failures, but never re-send an invalid file or other HTTP 4xx.
    for (let attempt = 0; attempt < 3; attempt += 1) {
      try {
        if (/^https?:\/\//i.test(target)) {
          const warmController = new AbortController();
          const warmTimer = globalThis.setTimeout(() => warmController.abort(), 8000);
          try {
            await fetch(`${target}/api/health`, {
              method: "GET", cache: "no-store", signal: warmController.signal
            });
          } catch {
            // The analyze request below is authoritative.
          } finally {
            globalThis.clearTimeout(warmTimer);
          }
        }
        return await postAnalyzeTo(target, file, forceAI, 240000, category, quantity);
      } catch (error) {
        lastError = error;
        const transient = error instanceof TypeError ||
          (error instanceof Error && /failed to fetch|networkerror|load failed|\b(502|503|504)\b/i.test(error.message));
        if (!transient || attempt === 2) break;
        await new Promise<void>((resolve) => globalThis.setTimeout(resolve, (attempt + 1) * 1500));
      }
    }
  }

  throw lastError instanceof Error
    ? lastError
    : new Error("Analyze failed. FastAPI did not return a valid response.");
}

export async function saveReview(payload: unknown) {
  return j("/api/review", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
}

export async function saveWorkingReview(payload: unknown) {
  return j<{ status: string; reviewed_samples?: number; warning?: string }>("/api/review/current", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
}

export async function calculateQuote(
  rows: CostRow[],
  commercial?: {
    material_wastage_pct?: number;
    overhead_pct?: number;
    markup_pct?: number;
    material_wastage_override?: number | null;
    overhead_override?: number | null;
    markup_override?: number | null;
    selling_price_override?: number | null;
  }
) {
  return j<QuoteSummary>("/api/calculate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rows, ...(commercial || {}) })
  });
}

export async function getSettings(onSource?:(source:string)=>void) { const response=await request("/api/settings");onSource?.(response.headers.get("X-Settings-Source")||"live");return response.json() as Promise<Settings>; }
export async function saveSettings(value: Settings) {
  return j<Settings>("/api/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(value)
  });
}

export async function getRates(onSource?:(source:string)=>void) { const response=await request("/api/rates");onSource?.(response.headers.get("X-Rate-Master-Source")||"live");return response.json() as Promise<RateItem[]>; }
export async function restoreDefaultRates() {
  return j<RateItem[]>("/api/rates/restore-defaults", {
    method: "POST"
  });
}
export async function applyWorkbookRates() { return j<RateItem[]>("/api/rates/apply-workbook", { method: "POST" }); }
export async function getRateCatalog() { return j<RateCatalog>("/api/rate-catalog"); }
let rateWriteQueue: Promise<unknown> = Promise.resolve();
function queueRateWrite<T>(write: () => Promise<T>): Promise<T> {
  const next = rateWriteQueue.then(write, write);
  rateWriteQueue = next.catch(() => undefined);
  return next;
}
export async function addRate(value: RateItem) {
  return queueRateWrite(() => j<RateItem>("/api/rates", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(value)
  }));
}
export async function updateRate(value: RateItem) {
  return queueRateWrite(() => j<RateItem>(`/api/rates/${encodeURIComponent(value.id)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(value)
  }));
}
export async function patchRate(id: string, patch: Partial<RateItem>) {
  return queueRateWrite(() => j<RateItem>(`/api/rates/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch)
  }));
}
export async function deleteRate(id: string) {
  return queueRateWrite(() => j(`/api/rates/${encodeURIComponent(id)}`, { method: "DELETE" }));
}
export async function applySavedRates(rows: CostRow[]) {
  return j<CostRow[]>("/api/rates/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rows })
  });
}


export async function syncCostRowRate(
  row: CostRow,
  material?: {
    family?: string;
    grade?: string;
    specification?: string;
  }
) {
  return queueRateWrite(() => j<{ row: CostRow; rate: RateItem }>("/api/rates/sync-row", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      row,
      material_family: material?.family || "",
      material_grade: material?.grade || "",
      material_specification: material?.specification || ""
    })
  }));
}

export async function generateDfm(payload: {
  fileHash: string;
  filename: string;
  drawing: DrawingDetails;
  rows: CostRow[];
  aiRaw?: unknown;
}) {
  return j<DfmReport>("/api/dfm/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      file_hash: payload.fileHash,
      filename: payload.filename,
      drawing: payload.drawing,
      rows: payload.rows,
      ai_raw: payload.aiRaw || {}
    })
  });
}

export async function generateBom(payload: {
  fileHash: string;
  filename: string;
  drawing: DrawingDetails;
  rows: CostRow[];
  aiRaw?: unknown;
}) {
  return j<BomReport>("/api/bom/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      file_hash: payload.fileHash,
      filename: payload.filename,
      drawing: payload.drawing,
      rows: payload.rows,
      ai_raw: payload.aiRaw || {}
    })
  });
}

export async function exportDfm(report: DfmReport) {
  await dl(await request("/api/dfm/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(report)
  }), "dfm-report.pdf");
}

export async function exportBomPdf(report: BomReport) {
  await dl(await request("/api/bom/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(report)
  }), "bom.pdf");
}

export async function getDatasetStats() { return j<DatasetStats>("/api/dataset/stats"); }
export async function captureDrawingCandidate(file: File, analysis: {file_hash:string; extraction_id:string; ai_raw?:unknown}, drawing: DrawingDetails) {
  const form = new FormData();
  form.append("file",file);
  form.append("file_hash",analysis.file_hash);
  form.append("extraction_id",analysis.extraction_id);
  form.append("drawing_json",JSON.stringify(drawing));
  form.append("ai_raw_json",JSON.stringify(analysis.ai_raw || {}));
  return j<{status:string}>("/api/dataset/candidates",{method:"POST",body:form},120000);
}
export async function exportDrawingCandidates() {
  await dl(await request("/api/dataset/candidates/export",undefined,120000),"drawing_candidates.zip");
}

export async function sendTrainingSample(payload: {
  file: File;
  extractionId: string;
  fileHash: string;
  customer: string;
  drawing: DrawingDetails;
  rows: CostRow[];
  summary: QuoteSummary;
  aiRaw?: unknown;
}) {
  const form = new FormData();
  form.append("file", payload.file);
  form.append("extraction_id", payload.extractionId || "");
  form.append("file_hash", payload.fileHash || "");
  form.append("customer", payload.customer || "");
  form.append("drawing_json", JSON.stringify(payload.drawing));
  form.append("rows_json", JSON.stringify(payload.rows));
  form.append("summary_json", JSON.stringify(payload.summary));
  form.append("ai_raw_json", JSON.stringify(payload.aiRaw || {}));

  return j<{
    status: string;
    id: string;
    drawing_no: string;
    training_samples: number;
  }>("/api/dataset/training", {
    method: "POST",
    body: form
  });
}
const historyRefresh = new HistoryRefresh<QuoteRecord[]>();
export function getQuotes() { return historyRefresh.run(loadQuotes); }
async function loadQuotes() {
  const targets = routing().targets;

  let lastError: unknown = null;
  for (const target of targets) {
    const controller = new AbortController();
    const timer = globalThis.setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch(`${target}/api/quotations`, {
        method: "GET",
        cache: "no-store",
        signal: controller.signal
      });
      if (!response.ok) throw await parseErrorResponse(response);
      return await response.json() as QuoteRecord[];
    } catch (error) {
      if (error instanceof ApiRequestError && (error.status === 429 || error.status === 503)) throw error;
      lastError = error;
    } finally {
      globalThis.clearTimeout(timer);
    }
  }

  throw lastError instanceof Error ? lastError : new Error("Unable to load quotation history.");
}
export async function saveQuote(payload: unknown) {
  return j<QuoteRecord>("/api/quotations", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
}
export async function renameQuote(id: string, name: string) {
  return j<QuoteRecord>(`/api/quotations/${encodeURIComponent(id)}/rename`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name })
  });
}

export async function deleteQuote(id: string) {
  return j<{ status: string; id: string }>(
    `/api/quotations/${encodeURIComponent(id)}`,
    { method: "DELETE" }
  );
}
export async function deleteQuotes(ids: string[]) {
  return j<{ status: string; ids: string[] }>("/api/quotations/delete-batch", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids })
  }, 45000);
}
export async function getRevisions(drawingNo: string) {
  return j<RevisionRecord[]>(`/api/revisions/${encodeURIComponent(drawingNo)}`);
}
export async function saveRevision(payload: unknown) {
  return j<RevisionRecord>("/api/revisions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
}

export async function compareCurrentRevision(payload: unknown) {
  return j<import("./types").RevisionComparison>("/api/revisions/compare-current", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
}

async function dl(response: Response, fallback: string) {
  if (!response.ok) throw new Error("Export failed");
  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") || "";
  const match = disposition.match(/filename="?([^\"]+)"?/i);
  const anchor = document.createElement("a");
  const url = URL.createObjectURL(blob);
  anchor.href = url;
  anchor.download = match?.[1] || fallback;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export async function exportExcel(drawing: DrawingDetails, rows: CostRow[], summary: QuoteSummary, customer = "", engineering: AIExtraction | null = null, bom: BomItem[] = []) {
  await dl(await request("/api/export/excel", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ drawing, rows, summary, customer, engineering: engineering || {}, bom })
  }), "costing.xlsx");
}

export async function recoverDrawingEvidence(file: File, data: AIExtraction | null, signal: AbortSignal, sourceHash?: string): Promise<AIExtraction> {
  const form = new FormData();
  form.append("file", file);
  const { evidence_preview, evidence_pages, drawing_locations, ...engineering } = data || {};
  form.append("engineering", JSON.stringify(engineering));
  if (sourceHash && /^[a-f0-9]{64}$/i.test(sourceHash)) form.append("expected_hash", sourceHash);
  const targets = routing().targets;
  let lastError: unknown;
  for (const target of targets) {
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    const controller = new AbortController();
    const abort = () => controller.abort();
    signal.addEventListener("abort",abort,{once:true});
    const timeout = globalThis.setTimeout(abort, 240000);
    try {
      const response = await fetch(`${target}/api/drawing/evidence`, {method:"POST",body:form,signal:controller.signal});
      if (!response.ok) throw await parseErrorResponse(response);
      return await response.json() as AIExtraction;
    } catch(error) { lastError = error; }
    finally {globalThis.clearTimeout(timeout);signal.removeEventListener("abort",abort);}
  }
  throw lastError instanceof Error ? lastError : new Error("Unable to recover drawing evidence.");
}

export async function fetchDrawingPage(file: File, page: number, signal: AbortSignal, sourceHash?: string): Promise<{page:number;image:string;page_count:number;evidence_hash:string}> {
  const form = new FormData();
  form.append("file",file); form.append("page",String(page));
  if(sourceHash && /^[a-f0-9]{64}$/i.test(sourceHash)) form.append("expected_hash",sourceHash);
  const targets = routing().targets;
  let lastError: unknown;
  for(const target of targets) {
    if(signal.aborted) throw new DOMException("Aborted","AbortError");
    const controller=new AbortController(), abort=()=>controller.abort();
    signal.addEventListener("abort",abort,{once:true});
    const timer=globalThis.setTimeout(abort,60000);
    try {
      const response=await fetch(`${target}/api/drawing/page`,{method:"POST",body:form,signal:controller.signal});
      if(!response.ok) throw await parseErrorResponse(response);
      return await response.json();
    } catch(error) {lastError=error;}
    finally {globalThis.clearTimeout(timer);signal.removeEventListener("abort",abort);}
  }
  throw lastError instanceof Error ? lastError : new Error("Unable to render page.");
}

export async function exportPdf(drawing: DrawingDetails, rows: CostRow[], summary: QuoteSummary, customer: string, engineering: AIExtraction | null = null, previewImage = "") {
  await dl(await request("/api/export/pdf", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ drawing, rows, summary, customer, engineering: engineering || {}, preview_image: previewImage })
  }), "quotation.pdf");
}

export async function exportDataset() {
  await dl(await request("/api/dataset/export", undefined, 120000), "quotation_training_dataset.zip");
}


export async function saveBatchQuote(
  customer: string,
  mode: BatchQuoteMode,
  items: BatchQuoteItem[],
  status = "Draft",
  draftIds: string[] = []
) {
  return j<{
    mode: BatchQuoteMode;
    count: number;
    id: string;
    records: QuoteRecord[];
  }>("/api/quotations/batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ customer, mode, items, status, draft_ids: draftIds })
  });
}

export async function exportBatchPdf(
  customer: string,
  mode: BatchQuoteMode,
  items: BatchQuoteItem[]
) {
  const fallback = mode === "merge"
    ? "merged_quotation.pdf"
    : "separate_quotations.zip";

  await dl(await request("/api/export/pdf-batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ customer, mode, items })
  }), fallback);
}


export async function saveWorkspaceSession(
  sessionId: string,
  name: string,
  payload: Record<string, unknown>
) {
  return j<{ status: string; id: string; updated_at: string }>(
    `/api/workspaces/${encodeURIComponent(sessionId)}`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, payload })
    }
  );
}

export type WorkspaceFileRecord = {
  id: string;
  filename: string;
  mime_type: string;
  role: string;
  size_bytes: number;
  file_hash: string;
};

export type WorkspaceSessionRecord = {
  id: string;
  name: string;
  created_at?: string;
  updated_at?: string;
  payload: Record<string, unknown>;
  files?: WorkspaceFileRecord[];
};

export async function getWorkspaceSession(sessionId: string) {
  return j<WorkspaceSessionRecord>(
    `/api/workspaces/${encodeURIComponent(sessionId)}`,
    undefined,
    20000
  );
}

export async function listWorkspaceSessions() {
  return j<WorkspaceSessionRecord[]>("/api/workspaces", undefined, 20000);
}

export async function downloadWorkspaceFile(sessionId: string, fileId: string) {
  const response = await request(
    `/api/workspaces/${encodeURIComponent(sessionId)}/files/${encodeURIComponent(fileId)}`,
    undefined,
    120000
  );
  return response.blob();
}

type WorkspaceUploadResult = {status:string;id:string;filename:string;role:string;size_bytes:number;file_hash:string};
let workspaceFileSequence=0;
const workspaceFileIdentity=new WeakMap<File,string>();
const workspaceUploads = new Map<string, Promise<WorkspaceUploadResult>>();
const workspaceUploadSuccess = new Map<string, WorkspaceUploadResult>();
const workspaceHashPromises = new WeakMap<File,Promise<string>>();
// Bound concurrent background uploads so large selections cannot monopolize
// the connection used by interactive analysis and history operations.
let activeWorkspaceUploads = 0;
const waitingWorkspaceUploads: (() => void)[] = [];
async function withWorkspaceUploadSlot<T>(job: () => Promise<T>): Promise<T> {
  if (activeWorkspaceUploads >= 2) await new Promise<void>(resolve => waitingWorkspaceUploads.push(resolve));
  else activeWorkspaceUploads++;
  try { return await job(); }
  finally {
    const next = waitingWorkspaceUploads.shift();
    if (next) next(); else activeWorkspaceUploads--;
  }
}
let workspaceUploadPauseUntil=0;
let workspaceUploadPauseError:ApiRequestError|undefined;

export async function uploadWorkspaceFile(sessionId:string,file:File,role:"drawing"|"model"="drawing") {
  // Hash the exact source, not just filename or timestamp. Share the in-flight
  // request between instant upload and autosave, including concurrent callers.
  let hash: string;
  if(globalThis.crypto?.subtle) {
    let pendingHash=workspaceHashPromises.get(file);
    if(!pendingHash){pendingHash=file.arrayBuffer().then(bytes=>crypto.subtle.digest("SHA-256",bytes)).then(digest=>Array.from(new Uint8Array(digest),x=>x.toString(16).padStart(2,"0")).join(""));workspaceHashPromises.set(file,pendingHash);}
    hash=await pendingHash;
  } else {
    // Object identity is safe for coalescing this File, never assume same metadata means same bytes.
    hash=workspaceFileIdentity.get(file)||`object-${++workspaceFileSequence}`;
    workspaceFileIdentity.set(file,hash);
  }
  const key = JSON.stringify([routing().primary,sessionId,hash,file.name,file.type,role]);
  const saved = workspaceUploadSuccess.get(key);
  if(saved) return saved;
  const pending = workspaceUploads.get(key);
  if(pending) return pending;
  if(Date.now()<workspaceUploadPauseUntil && workspaceUploadPauseError) throw new ApiRequestError(workspaceUploadPauseError.message,workspaceUploadPauseError.status,workspaceUploadPauseUntil-Date.now());
  const form = new FormData();
  form.append("role", role); form.append("file", file);
  const operation = withWorkspaceUploadSlot(() => {
    if(Date.now()<workspaceUploadPauseUntil && workspaceUploadPauseError) throw new ApiRequestError(workspaceUploadPauseError.message,workspaceUploadPauseError.status,workspaceUploadPauseUntil-Date.now());
    return j<WorkspaceUploadResult>(`/api/workspaces/${encodeURIComponent(sessionId)}/files`,{method:"POST",body:form},120000);
  })
    .then(result=>{workspaceUploadSuccess.set(key,result);if(workspaceUploadSuccess.size>256) workspaceUploadSuccess.delete(workspaceUploadSuccess.keys().next().value!);return result;})
    .catch(error=>{if(error instanceof ApiRequestError && (error.status===429||error.status===503)){workspaceUploadPauseUntil=Date.now()+Math.max(60000,error.retryAfterMs);workspaceUploadPauseError=error;}throw error;})
    .finally(()=>workspaceUploads.delete(key));
  workspaceUploads.set(key,operation);
  return operation;
}


export async function deleteWorkspaceSession(sessionId: string) {
  // Let in-flight direct upload requests finish before the intentional delete.
  await Promise.allSettled(Array.from(workspaceUploads.entries()).filter(([key])=>JSON.parse(key)[1]===sessionId).map(([,job])=>job));
  for(const key of workspaceUploadSuccess.keys()) if(JSON.parse(key)[1]===sessionId) workspaceUploadSuccess.delete(key);
  return j<{ status: string; id: string }>(
    `/api/workspaces/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
    12000
  );
}

export async function getPremiumEstimate(payload: { drawing: DrawingDetails; rows: CostRow[]; ai_raw?: Record<string, unknown> | null }) {
  return j<PremiumEstimate>("/api/premium/estimate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  }, 12000);
}

export async function saveActualCost(payload: { drawing: DrawingDetails; quoted_cost: number; actual_cost: number; quoted_hours: number; actual_hours: number; notes?: string }) {
  return j("/api/premium/actuals", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
}

export async function savePremiumApproval(payload: { quote_id?: string; drawing_no?: string; action: "approve" | "reject" | "revision"; role?: string; note?: string; items?: BatchQuoteItem[] }) {
  return j("/api/premium/approvals", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
}

export async function getPremiumKpis() {
  return j<{ quotes: number; total_value: number; won: number; win_rate: number; actual_samples: number; approval_events: number }>("/api/premium/kpis", undefined, 8000);
}

// Manufacturing knowledge and explicitly approved reference/benchmark records.
export type LearningCategory = {name:string;stock_form:string;fields:string[];operations:string[];rule:string};
export type LearningEvaluation = {fields:{field:string;expected:string|number;actual:string|number|null;status:string}[];matched:number;total:number;accuracy_percent:number|null;evaluated_at?:string;source?:string};
export type LearningSample = {file_hash:string;filename:string;category:string;purpose:"reference"|"benchmark";status:string;expected:Record<string,string|number>;allow_ai_reference:boolean;updated_at:string;evaluation?:LearningEvaluation};
export type LearningCatalog = {version:string;categories:LearningCategory[];materials:{name:string;density_kg_m3:number}[];drawing_types:string[];symbols:Record<string,string>;process_cost_basis:Record<string,string>;quality_rule:string};
export type StockResult={blank_weight_kg:number;purchasing_weight_kg:number;recoverable_scrap_kg:number;gross_material_cost:number;scrap_credit:number;net_material_cost:number;order_material_cost:number;quantity:number;status:string};
export async function getLearningCatalog(){return j<LearningCatalog>("/api/learning/catalog");}
export async function getLearningSamples(){return j<{samples:LearningSample[];limit:number;version:string}>("/api/learning/samples");}
export async function approveLearningSample(file:File,category:string,expected:Record<string,string|number>,purpose:string,allowAI:boolean,expectedHash=""){
 const body=new FormData();body.append("file",file);body.append("category",category);body.append("expected_json",JSON.stringify(expected));body.append("purpose",purpose);body.append("confirmed","true");body.append("allow_ai_reference",String(allowAI));body.append("expected_hash",expectedHash);
 return j<LearningSample>("/api/learning/samples",{method:"POST",body},120000);
}
export async function revokeLearningSample(hash:string){return j<LearningSample>(`/api/learning/samples/${encodeURIComponent(hash)}/revoke`,{method:"POST"});}
export async function evaluateLearningSample(file:File){const body=new FormData();body.append("file",file);return j<LearningEvaluation>("/api/learning/evaluate",{method:"POST",body},300000);}
export async function calculateLearningStock(payload:unknown){return j<StockResult>("/api/learning/stock-calculation",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});}

export type IntegrationProvider = 'openai'|'gemini'|'groq'|'ocr_space'|'google_cloud_vision';
export type IntegrationProbe = {provider:IntegrationProvider;status:string;detail:string;model?:string;elapsed_ms?:number;cached?:boolean};
export type FirebaseQuotaStatus={circuit:string;retry_after_seconds?:number;remote_operations?:number;blocked_operations?:number;quota_errors?:number;cache_hits?:number;stale_cache_hits?:number;disk_cache_enabled?:boolean;stale_master?:Record<string,number>};
export function integrationStatus(){return j<{storage_backend:string;database_connected:boolean;external_drawing_processing_allowed:boolean;firebase_quota?:FirebaseQuotaStatus;providers:Record<IntegrationProvider,{configured:boolean;enabled:boolean}>}>("/api/integrations/status");}
export function testIntegration(provider:IntegrationProvider){return j<IntegrationProbe>(`/api/integrations/${provider}/test`,{method:"POST"},300000);}
