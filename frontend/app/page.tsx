"use client";

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { AgGridReact } from "ag-grid-react";
import SheetRateMaster from "@/components/SheetRateMaster";
import ModelViewer from "@/components/ModelViewer";
import IntegrationChecks from "@/components/IntegrationChecks";
import ManufacturingReview, {ExtractionStatus} from "@/components/ManufacturingReview";
import ManufacturingLearning, {ReviewLearningApproval} from "@/components/ManufacturingLearning";
import { cleanExtractedFeatures, costInputMissing, costInputLabel } from "@/lib/costRelevance";
import { showCostFeature, showCostThickness } from "@/lib/costSheetVisibility";
import { reviewFeatureRows, purchasedReviewItems, fillMissingStandardRates, ensureProcessCost, processReleaseIssue } from "@/lib/reviewFeatures";
import {synchronizeReviewDimensions, mergeCostSheetEngineeringEdit,preserveCostSheetMaterialRow} from "@/lib/costSheetReview";
import { ensureMaterialCost, materialReleaseIssue, applyStockPricing, normalizeSingleSolidParts, repairMissingMaterialQuantity, fillMissingMaterialRates, resolvedDrawingMaterial, reviewedMaterialRows, stockDensity, matchingRate, reviewText, reviewPositive, stockFields, stockValue, reviewNeedsThickness, simpleReviewThickness, reviewFieldStatus, reviewWeights, reviewMaterialBasis, refreshCategoryPredictions, reviewFieldValue, simpleStockFields, recoverReanalysisInputs } from "@/lib/reviewCosting";
import { categories, scopes, scopedRows, categoryOf } from "@/lib/manufacturing";
import { validQuotationCategory, categoryMismatch, categoryNeedsConfirmation } from "@/lib/quotationCategory";
import { DrawingEvidenceDisclosure } from "@/components/DrawingEvidence";
import { estimateStock } from "@/lib/stockEstimate";
import BomThumbnail from "@/components/BomThumbnail";
import { dimensionApplicability } from "@/lib/drawingApplicability";
import { canonicalMeasurementLabel, uniqueDimensionRows } from "@/lib/drawingLocator";
import {
  inspectCadFile,
  isVisualCadFormat
} from "@/lib/cad";
import {editCostLine} from "@/lib/costLineEdit";
import type { CellEditRequestEvent, ColDef } from "ag-grid-community";
import * as api from "@/lib/api";
import {WorkspaceSyncQueue, type SyncState} from "@/lib/workspaceSync";
import type {
  AIExtraction,
  AnalysisResponse,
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
} from "@/lib/types";

type View = "dashboard" | "workflow" | "quotes" | "rates" | "dfm" | "bom" | "dataset" | "settings";
type RateTab = "SHEETS" | "STOCK" | "MATERIAL" | "PROCESS" | "LABOUR" | "OTHER" | "COMMERCIAL" | "ALL";


type BatchWorkspace = {
  id: string;
  file: File;
  analysis: AnalysisResponse;
  drawing: DrawingDetails;
  rows: CostRow[];
  summary: QuoteSummary;
  finalPriceOverride?: number | null;
  commercialAmountOverrides?: CommercialAmountOverrides;
};


type BatchFailure = {
  file: File;
  error: string;
};


const BATCH_ANALYZE_CONCURRENCY = 1; // Serial analysis prevents simultaneous OCR model allocations on small Render instances.
const DFM_HISTORY_KEY = "dfab-dfm-history-v080";
const BOM_HISTORY_KEY = "dfab-bom-history-v080";
const QUOTE_HISTORY_CACHE_KEY = "dfab-quotation-history-cache-v036";
const QUOTE_HISTORY_DELETED_KEY = "dfab-quotation-history-deleted-v038";

type ArtifactJobState = "processing" | "ready" | "review" | "attention" | "failed";


const emptySummary: QuoteSummary = {
  direct_cost: 0,
  material_wastage: 0,
  overhead: 0,
  manufacturing_cost: 0,
  markup: 0,
  selling_price: 0,
  material_wastage_pct: 10,
  overhead_pct: 20,
  markup_pct: 40,
  material_wastage_critical: 0,
  overhead_critical: 0,
  markup_critical: 0
};

const money = (value: number) =>
  new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2
  }).format(value || 0);

const rateChoiceLabel = (rate: RateItem) =>
  rate.category === "MATERIAL" && rate.grade
    ? `${rate.name} — ${rate.grade}`
    : rate.name;

function criticalLabel(score: number, medium = 40, high = 70) {
  if (score >= high) return "High";
  if (score >= medium) return "Medium";
  return "Low";
}


function compactAnalysisLine(data: AIExtraction | null | undefined) {
  if (!data) return "No additional features detected.";

  const parts: string[] = [];

  if (data.dimensions?.length) parts.push(`${data.dimensions.length} dimensions`);

  const holeQty = (data.holes || []).reduce((sum, item) => {
    const value = Number(item.quantity ?? 0);
    return sum + (Number.isFinite(value) ? value : 0);
  }, 0);
  if (holeQty) parts.push(`${holeQty} holes/slots`);

  const threadQty = (data.threads || []).reduce((sum, item) => {
    const value = Number(item.quantity ?? 0);
    return sum + (Number.isFinite(value) ? value : 0);
  }, 0);
  if (threadQty) parts.push(`${threadQty} threaded features`);

  if (data.chamfers?.length) parts.push(`${data.chamfers.length} chamfer callouts`);
  if (data.bends?.length) parts.push(`${data.bends.length} bend callouts`);
  if (data.welds?.length) parts.push(`${data.welds.length} weld callouts`);
  if (data.manufacturing_processes?.length) parts.push(`${data.manufacturing_processes.length} processes`);

  const notes = (data.notes || [])
    .map((item) => String(item))
    .filter(Boolean)
    .slice(0, 2);
  parts.push(...notes);

  return parts.length ? parts.join(" • ") : "Basic drawing details extracted.";
}


type Signal = "green" | "yellow" | "red";

function signalFromConfidence(value: unknown): Signal {
  const score = Number(value ?? 0);
  if (score >= 85) return "green";
  if (score >= 60) return "yellow";
  return "red";
}

function costRowSignal(row?: CostRow): Signal {
  if (!row) return "yellow";
  if (costInputMissing(row) || row.confidence === "Assumed") return "red";
  if (row.confidence === "Estimated" || row.rateSource === "Manual Override") return "yellow";
  return "green";
}

function signalLabel(signal: Signal) {
  if (signal === "green") return "Ready";
  if (signal === "yellow") return "Review";
  return "Attention";
}

function StatusDot({ signal, label }: { signal: Signal; label?: string }) {
  const text = label || signalLabel(signal);
  return (
    <span className={`row-status ${signal}`} title={text} aria-label={text}>
      <i/>
      <span>{text}</span>
    </span>
  );
}


const REVIEW_SECTION_MAP: Array<[string[], string]> = [
  [["grade"], "sheet-summary-grade"],
  [["material"], "sheet-summary-material"],
  [["drawing type", "document type"], "sheet-summary-drawing-type"],
  [["thickness", "thick"], "sheet-summary-thickness"],
  [["weight", "mass"], "sheet-summary-weight"],
  [["quantity", "qty"], "sheet-summary-quantity"],
  [["hole", "slot", "diameter", "thru"], "sheet-holes"],
  [["thread", "tap", "tapping", "m16", "m12", "m10", "m8", "m6", "m5", "m4", "m3"], "sheet-threads"],
  [["chamfer"], "sheet-chamfers"],
  [["bend", "forming", "angle"], "sheet-bends"],
  [["stud", "fastener", "bolt"], "sheet-studs"],
  [["weld", "tack"], "sheet-welds"],
  [["surface", "finish", "polish", "passivation", "coat"], "sheet-surface-finish"],
  [["process", "machining", "machine", "laser", "cutting", "drilling", "turning"], "sheet-processes"],
  [["dimension", "length", "width", "height", "radius"], "sheet-dimensions"]
];

function reviewTargetId(text: string, data: AIExtraction | null) {
  const lower = text.toLowerCase();

  for (const [keywords, id] of REVIEW_SECTION_MAP) {
    if (keywords.some((keyword) => lower.includes(keyword))) {
      const sectionKey = id.replace("sheet-", "");

      const rowsBySection: Record<string, Record<string, unknown>[]> = {
        dimensions: (data?.dimensions || []) as Record<string, unknown>[],
        holes: (data?.holes || []) as Record<string, unknown>[],
        threads: (data?.threads || []) as Record<string, unknown>[],
        chamfers: (data?.chamfers || []) as Record<string, unknown>[],
        bends: (data?.bends || []) as Record<string, unknown>[],
        studs: (data?.studs || []) as Record<string, unknown>[],
        welds: (data?.welds || []) as Record<string, unknown>[],
        processes: (data?.manufacturing_processes || []) as Record<string, unknown>[]
      };

      const sectionRows = rowsBySection[sectionKey];

      if (sectionRows?.length) {
        const tokens = lower
          .split(/[^a-z0-9.]+/)
          .filter((token) => token.length >= 3);

        const matchIndex = sectionRows.findIndex((row) => {
          const hay = JSON.stringify(row).toLowerCase();
          return tokens.some((token) => hay.includes(token));
        });

        if (matchIndex >= 0) return `${id}-row-${matchIndex}`;

        const attentionIndex = sectionRows.findIndex(
          (row) => Number(row.confidence ?? 0) < 85
        );

        if (attentionIndex >= 0) return `${id}-row-${attentionIndex}`;
      }

      return id;
    }
  }

  return "sheet-review";
}

function scrollToSheetTarget(targetId: string) {
  const node = document.getElementById(targetId);
  if (!node) return false;

  node.scrollIntoView({
    behavior: "smooth",
    block: "center"
  });

  node.classList.add("review-focus");
  const focusable = node.querySelector<HTMLElement>("input, select, textarea, button");
  window.setTimeout(() => focusable?.focus({ preventScroll: true }), 420);
  window.setTimeout(() => node.classList.remove("review-focus"), 2200);
  return true;
}

function blankRate(): RateItem {
  return {
    id: "",
    category: "MATERIAL",
    name: "Stainless Steel",
    grade: "AISI 304",
    unit: "kg",
    price: 0,
    critical_score: 70,
    active: true,
    notes: "",
    updated_at: ""
  };
}

const ACTIVE_DRAFT_DB = "dfab-manufacturing-quotation";
const ACTIVE_DRAFT_STORE = "workflow";
const WORKSPACE_DATASET_STORE = "workspace-datasets";
const ACTIVE_DRAFT_KEY = "active-quotation-v085";
const SUSPENDED_ONGOING_KEY = "suspended-ongoing-quotation-v057";
const SUSPENDED_ONGOING_BACKUP_KEY = "dfab-suspended-ongoing-backup-v057";
const ENDED_WORKSPACE_KEY = "dfab-ended-workspace-v131";
const LOCAL_HISTORY_RECORD_PREFIX = "local-history-record-v131:";
const LAST_DRAFT_QUOTE_KEY = "dfab-last-draft-quote-id-v060";
const HISTORY_DRAFT_SNAPSHOT_PREFIX = "history-draft-snapshot:";

function createWorkspaceDatasetId() {
  return `dataset-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

type CommercialAmountOverrides = {
  material_wastage: number | null;
  overhead: number | null;
  markup: number | null;
};

type MaterialShape = "plate" | "round_bar" | "pipe" | "rect_tube" | "angle";

type MaterialCalculatorState = {
  rowId: string;
  shape: MaterialShape;
  lengthMm: number;
  widthMm: number;
  heightMm: number;
  thicknessMm: number;
  diameterMm: number;
  outerDiameterMm: number;
  innerDiameterMm: number;
  wallThicknessMm: number;
  legAMm: number;
  legBMm: number;
  quantity: number;
  densityKgM3: number;
  pricePerKg: number;
  predictedBaseWeightKg: number;
  allowanceKg: number;
  predictedTotalWeightKg: number;
  predictionBasis: string;
  purchaseStock: boolean;
  stockLengthMm: number;
  stockWidthMm: number;
  cuttingGapMm: number;
};

const EMPTY_MATERIAL_CALCULATOR: MaterialCalculatorState = {
  rowId: "",
  shape: "plate",
  lengthMm: 0,
  widthMm: 0,
  heightMm: 0,
  thicknessMm: 0,
  diameterMm: 0,
  outerDiameterMm: 0,
  innerDiameterMm: 0,
  wallThicknessMm: 0,
  legAMm: 0,
  legBMm: 0,
  quantity: 1,
  densityKgM3: 7850,
  pricePerKg: 0,
  predictedBaseWeightKg: 0,
  allowanceKg: 1,
  predictedTotalWeightKg: 0,
  predictionBasis: "",
  purchaseStock: false, stockLengthMm: 0, stockWidthMm: 0, cuttingGapMm: 3
};

function inferMaterialDensity(material: string) {
  return recognizedMaterialDensityKgM3(material);
}

function inferMaterialShape(data: AIExtraction | null | undefined): MaterialShape {
  const hint = `${data?.manufacturing_category || ""} ${data?.part_form || ""} ${data?.cad_geometry?.shape_hint || ""} ${data?.description || ""}`.toLowerCase();
  if (/rectangular|square|\brhs\b|\bshs\b/.test(hint) && /tube|pipe|rhs|shs/.test(hint)) return "rect_tube";
  if (hint.includes("piping") || hint.includes("pipe") || hint.includes("tube") || hint.includes("hollow")) return "pipe";
  if (hint.includes("round") || hint.includes("cylinder") || hint.includes("rod") || hint.includes("bar")) return "round_bar";
  if (hint.includes("angle")) return "angle";
  return "plate";
}

function materialVolumeMm3(value: MaterialCalculatorState) {
  const length = Math.max(0, Number(value.lengthMm || 0));
  if (value.shape === "plate") {
    return length * Math.max(0, value.widthMm) * Math.max(0, value.thicknessMm);
  }
  if (value.shape === "round_bar") {
    const d = Math.max(0, value.diameterMm);
    return Math.PI * d * d / 4 * length;
  }
  if (value.shape === "pipe") {
    const od = Math.max(0, value.outerDiameterMm);
    const id = Math.max(0, value.innerDiameterMm);
    return Math.PI * Math.max(0, od * od - id * id) / 4 * length;
  }
  if (value.shape === "rect_tube") {
    const width = Math.max(0, value.widthMm);
    const height = Math.max(0, value.heightMm);
    const wall = Math.max(0, value.wallThicknessMm);
    const innerWidth = Math.max(0, width - 2 * wall);
    const innerHeight = Math.max(0, height - 2 * wall);
    return Math.max(0, width * height - innerWidth * innerHeight) * length;
  }
  const legA = Math.max(0, value.legAMm);
  const legB = Math.max(0, value.legBMm);
  const thickness = Math.max(0, value.thicknessMm);
  return Math.max(0, thickness * (legA + legB - thickness)) * length;
}

function recognizedMaterialDensityKgM3(material: string) {
  const value = String(material || "").toLowerCase();
  if (!value.trim()) return 0;
  if (value.includes("aluminium") || value.includes("aluminum")) return 2700;
  if (value.includes("copper")) return 8960;
  if (value.includes("brass")) return 8500;
  if (value.includes("titanium")) return 4500;
  if (value.includes("stainless") || /\bss\s*\d/i.test(value) || value.startsWith("ss")) return 8000;
  if (value.includes("mild steel") || value.includes("carbon steel") || value.includes("structural steel") || value.includes("galvanized steel") || value === "steel" || /\bsteel\b/i.test(value) || /\bsa\s*516\b/i.test(value) || /\ba\s*36\b/i.test(value)) return 7850;
  if (value.includes("cast iron")) return 7200;
  if (value.includes("inconel")) return 8440;
  if (value.includes("nickel")) return 8900;
  if (value.includes("bronze")) return 8800;
  return 0;
}

function numericFeatureValue(row: Record<string, unknown> | undefined, key: string) {
  const value = Number(row?.[key] || 0);
  return Number.isFinite(value) && value > 0 ? value : 0;
}


function parseDrawingLengthMm(token: string, unitToken = "mm") {
  const cleaned = String(token || "").trim().replace(/\s+/g, " ");
  let numeric = Number(cleaned);
  if (!Number.isFinite(numeric)) {
    const mixed = cleaned.match(/^(\d+)\s*[- ]\s*(\d+)\/(\d+)$/);
    const fraction = cleaned.match(/^(\d+)\/(\d+)$/);
    if (mixed) numeric = Number(mixed[1]) + Number(mixed[2]) / Number(mixed[3]);
    else if (fraction) numeric = Number(fraction[1]) / Number(fraction[2]);
  }
  if (!(Number.isFinite(numeric) && numeric > 0)) return 0;
  return engineeringLengthToMm(numeric, unitToken);
}

function thicknessFromEngineeringText(data: AIExtraction) {
  const sources = [
    ...(data.notes || []),
    ...(data.evidence || []).flatMap((row) => [row.field, row.value, row.basis])
  ].map((item) => String(item || ""));

  for (const source of sources) {
    const direct = source.match(/(?:thk|thick(?:ness)?|plate\s*t|sheet\s*t|wall(?:\s*thickness)?|\bt)\s*[:=x×-]?\s*(\d+\s*[- ]\s*\d+\/\d+|\d+\/\d+|\d+(?:\.\d+)?)\s*(mm|inches|inch|in|\")?/i);
    if (direct) {
      const value = parseDrawingLengthMm(direct[1], direct[2] || "mm");
      if (value > 0) return { value, basis: direct[2] && !/^mm$/i.test(direct[2]) ? "Imperial thickness callout converted to mm" : "Thickness value found in drawing evidence/notes" };
    }

    const stock = source.match(/(?:plate|sheet|flat|strip|blank|size)\s*[:=-]?\s*(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)/i);
    if (stock) {
      const values = stock.slice(1).map(Number).filter((item) => Number.isFinite(item) && item > 0).sort((a, b) => a - b);
      if (values.length === 3) return { value: values[0], basis: "Plate/sheet stock-size callout" };
    }
  }

  return null;
}

const DEFAULT_FALLBACK_THICKNESS_MM = 100;

function predictedThickness(data: AIExtraction | null | undefined, drawing: DrawingDetails): { value: number; basis: string; isFallback?: boolean } | null {
  if (!data) return null;

  const explicit = Number(data.thickness_mm || drawing.thickness_mm || 0);
  if (explicit > 0) return { value: explicit, basis: "Drawing thickness callout" };
  // Source-filtered analyses are resolved by the backend; never turn administrative
  // notes, local feature sizes or a conflicting candidate into thickness.
  if (data.product_region_policy) return null;

  const dimensions = ((data.dimensions || []) as Record<string, unknown>[])
    .map((row) => ({
      label: String(row.label || row.type || row.description || "").toLowerCase(),
      value: normalizedDimensionMm(row)
    }))
    .filter((row) => Number.isFinite(row.value) && row.value > 0);

  const labelled = dimensions.find((row) =>
    /(^|\b)(thickness|thick|thk|plate\s*t|sheet\s*t|wall|wall\s*thickness|gauge)(\b|$)/i.test(row.label)
  );
  if (labelled?.value) return { value: labelled.value, basis: "Thickness-labelled drawing dimension" };

  if (/pipe|piping|tube|hollow/i.test(`${data.manufacturing_category || ""} ${data.part_form || ""} ${data.engineering_intelligence?.part_form || ""} ${data.description || ""}`) && !/rectangular|square|rhs|shs/i.test(`${data.part_form || ""} ${data.description || ""}`)) {
    const unique = (pattern: RegExp) => { const values = [...new Set(dimensions.filter(row=>pattern.test(row.label)).map(row=>row.value))]; return values.length===1 ? values[0] : 0; };
    const od = unique(/^(?:overall |primary )?(?:outer dia(?:meter)?|outside dia(?:meter)?|external diameter|od|o\.d\.?)$/);
    const id = unique(/^(?:overall |primary )?(?:inner dia(?:meter)?|inside dia(?:meter)?|internal diameter|id|i\.d\.?)$/);
    if (od > id && id > 0) return { value: (od - id) / 2, basis: "Wall thickness from (OD − ID) / 2" };
  }
  const textPrediction = thicknessFromEngineeringText(data);
  if (textPrediction) return textPrediction;

  const componentThicknesses = ((data.assembly_parts || []) as Record<string, unknown>[])
    .map((part) => Number(part.thickness_mm || 0))
    .filter((value) => Number.isFinite(value) && value > 0);
  if (componentThicknesses.length) {
    const unique = Array.from(new Set(componentThicknesses.map((value) => Number(value.toFixed(3)))));
    if (unique.length === 1) return { value: unique[0], basis: "Uniform assembly/component plate thickness" };
  }

  const geometry = data.cad_geometry?.dimensions_mm || {};
  const axes = [Number(geometry.x || 0), Number(geometry.y || 0), Number(geometry.z || 0)]
    .filter((value) => Number.isFinite(value) && value > 0)
    .sort((a, b) => a - b);
  const form = `${data.manufacturing_category || ""} ${data.part_form || ""} ${data.engineering_intelligence?.part_form || ""} ${data.cad_geometry?.shape_hint || ""} ${data.drawing_type || ""}`.toLowerCase();
  const plateLike = /plate|sheet|bracket|cover|panel|enclosure|flat|strip|sheet_metal/.test(form);

  if (axes.length === 3 && plateLike) {
    const [smallest, middle] = axes;
    if (smallest > 0 && middle / smallest >= 1.5) {
      return { value: smallest, basis: "Plate-like CAD geometry: smallest overall axis" };
    }
  }

  if (plateLike) {
    const values = Array.from(new Set(dimensions.filter(row => /^(overall )?(length|width|height|depth)$/.test(row.label)).map((row) => Number(row.value.toFixed(3)))))
      .filter((value) => value > 0)
      .sort((a, b) => a - b);

    if (values.length >= 3) {
      const smallest = values[0];
      const next = values[1];
      if (smallest <= 50 && next / smallest >= 1.35) {
        return { value: smallest, basis: "Plate-like drawing geometry: smallest physical dimension" };
      }
    }
  }

  return null;
}

function parsedEngineeringEnvelopeMm(data: AIExtraction) {
  if (data.product_region_policy) {
    const length = Number(data.length_mm || 0), width = Number(data.width_mm || 0);
    return length > 0 && width > 0 ? { widthMm: length, heightMm: width, basis: "Source-verified overall length × width" } : null;
  }
  const labelled: { label: string; value: number }[] = [];
  const push = (label: unknown, raw: unknown) => {
    const value = Number(raw || 0);
    if (Number.isFinite(value) && value > 0) labelled.push({ label: String(label || "").toLowerCase(), value });
  };

  for (const row of (data.dimensions || []) as Record<string, unknown>[]) {
    push(row.label || row.type || row.description, row.value_mm || row.value);
  }

  // Evidence/notes often contain an overall size even when the extractor did not
  // normalize it into a dimensions row (for example: "SIZE 450 x 300").
  const textSources = [
    ...(data.notes || []),
    ...(data.evidence || []).flatMap((row) => [row.field, row.value, row.basis])
  ].map((item) => String(item || ""));

  for (const source of textSources) {
    const pair = source.match(/(?:overall|size|blank|plate|sheet|width|height|w\s*[x×]\s*h)?[^0-9]{0,12}(\d+(?:\.\d+)?)\s*(?:mm)?\s*[x×]\s*(\d+(?:\.\d+)?)\s*(?:mm)?/i);
    if (pair) {
      push("overall width", pair[1]);
      push("overall height", pair[2]);
    }
  }

  const width = labelled.find((row) => /(^|\b)(width|overall\s*width|w)(\b|$)/i.test(row.label))?.value || 0;
  const height = labelled.find((row) => /(^|\b)(height|overall\s*height|h)(\b|$)/i.test(row.label))?.value || 0;
  const length = labelled.find((row) => /(^|\b)(length|overall|oal|long)(\b|$)/i.test(row.label))?.value || 0;

  const physical = labelled
    .filter((row) => !/diam|radius|hole|thread|chamfer|angle|pitch|thick|thk|wall|gauge/i.test(row.label))
    .map((row) => row.value)
    .filter((value) => value > 0)
    .sort((a, b) => b - a);

  const cad = data.cad_geometry?.dimensions_mm || {};
  const cadAxes = [Number(cad.x || 0), Number(cad.y || 0), Number(cad.z || 0)]
    .filter((value) => Number.isFinite(value) && value > 0)
    .sort((a, b) => b - a);

  const first = width || length || physical[0] || cadAxes[0] || 0;
  const second = height || (physical.find((value) => Math.abs(value - first) > 0.001) || 0) || cadAxes[1] || 0;

  if (!(first > 0 && second > 0)) return null;
  return {
    widthMm: Math.max(first, second),
    heightMm: Math.min(first, second),
    basis: width > 0 && height > 0
      ? "Drawing overall width × height"
      : cadAxes.length >= 2 && !(physical.length >= 2)
        ? "CAD overall width × height"
        : "Two largest usable drawing dimensions interpreted as width × height"
  };
}


function engineeringMetricOrDash(value: unknown, digits: number, unit: string) {
  const numeric = Number(value || 0);
  return Number.isFinite(numeric) && numeric > 0 ? `${numeric.toFixed(digits)} ${unit}` : "—";
}

function engineeringLengthToMm(value: unknown, unit: unknown = "mm") {
  const numeric = Number(value || 0);
  if (!(Number.isFinite(numeric) && numeric > 0)) return 0;
  const normalized = String(unit || "mm").trim().toLowerCase().replace(/\s+/g, "");
  if (["in", "inch", "inches", '"'].includes(normalized)) return numeric * 25.4;
  if (["ft", "foot", "feet", "'"].includes(normalized)) return numeric * 304.8;
  if (["cm", "centimeter", "centimeters", "centimetre", "centimetres"].includes(normalized)) return numeric * 10;
  if (["m", "meter", "meters", "metre", "metres"].includes(normalized)) return numeric * 1000;
  return numeric;
}

function normalizedDimensionMm(row: any) {
  const originalUnit = row?.original_unit || row?.unit || row?.units || "mm";
  const originalValue = row?.original_value ?? row?.value ?? row?.value_mm;
  // New extraction stores value_mm already normalized. When original_value/unit are
  // present, recompute deterministically so inch/foot callouts never enter costing as mm.
  if (row?.original_value != null || (row?.unit && String(row.unit).toLowerCase() !== "mm")) {
    return engineeringLengthToMm(originalValue, originalUnit);
  }
  const normalizedValue = Number(row?.value_mm ?? row?.value ?? 0);
  return Number.isFinite(normalizedValue) && normalizedValue > 0 ? normalizedValue : 0;
}

function predictedPartWeight(data: AIExtraction | null | undefined, drawing: DrawingDetails) {
  if (!data) return null;

  const quantity = Math.max(1, Number(data.product_quantity || drawing.quantity || 1));
  const weightMeta = data as AIExtraction & {
    drawing_stated_weight_kg?: number;
    weight_source?: string;
  };
  const statedWeightKg = Number(weightMeta.drawing_stated_weight_kg || 0);
  const hasAuthoritativeDrawingWeight = statedWeightKg > 0 && String(weightMeta.weight_source || "drawing_stated") === "drawing_stated";
  if (hasAuthoritativeDrawingWeight) {
    const base = statedWeightKg * quantity;
    return {
      baseWeightKg: base,
      totalWeightKg: base + 1,
      basis: "Drawing-stated weight × quantity; 1 kg costing allowance kept separate",
      source: "drawing_stated" as const
    };
  }

  if (data.product_region_policy) {
    const unitWeight = Number(data.weight_kg || 0);
    if (unitWeight > 0) {
      const base = unitWeight * quantity;
      return { baseWeightKg: base, totalWeightKg: base + 1, basis: "Backend engineering weight × quantity + 1 kg costing allowance", source: "geometry_prediction" as const };
    }
    return null;
  }
  const storedPrediction = data.weight_prediction;
  // Never reuse a historical geometry prediction as source truth. Older drafts
  // can contain values calculated before the current extraction rules. Only a
  // prediction explicitly tagged drawing_stated may bypass recalculation.
  if (String((storedPrediction as { source?: string } | undefined)?.source || "") === "drawing_stated"
      && Number(storedPrediction?.base_weight_kg || 0) > 0) {
    const base = Number(storedPrediction?.base_weight_kg || 0);
    return {
      baseWeightKg: base,
      totalWeightKg: base + 1,
      basis: String(storedPrediction?.basis || "Drawing-stated weight + 1 kg costing allowance"),
      source: "drawing_stated" as const
    };
  }
  const materialText = [
    data.material?.family,
    data.material?.grade,
    data.material?.specification,
    drawing.material
  ].filter(Boolean).join(" ");
  const recognizedDensity = recognizedMaterialDensityKgM3(materialText);
  const density = recognizedDensity > 0 ? recognizedDensity : 7850;
  const densityBasis = recognizedDensity > 0 ? "material density" : "default steel density 7850 kg/m³";
  // Never reinterpret raw weight_kg as a printed value once the record already
  // contains a prediction. New extraction marks true title-block weights using
  // drawing_stated_weight_kg/weight_source before this function runs.
  const explicitWeight = !data.weight_prediction && String(weightMeta.weight_source || "") === "drawing_stated"
    ? Number(data.weight_kg || 0)
    : 0;

  if (explicitWeight > 0) {
    const base = explicitWeight * quantity;
    return {
      baseWeightKg: base,
      totalWeightKg: base + 1,
      basis: "Drawing-stated weight × quantity; 1 kg costing allowance kept separate",
      source: "drawing_stated" as const
    };
  }

  const cadVolume = Number(data.cad_geometry?.volume_mm3 || 0);
  if (cadVolume > 0) {
    const base = cadVolume * density / 1_000_000_000 * quantity;
    if (base > 0) return {
      baseWeightKg: base,
      totalWeightKg: base + 1,
      basis: `CAD solid volume × ${densityBasis} × quantity + 1 kg allowance`
    };
  }

  const assemblyParts = (data.assembly_parts || []) as Record<string, unknown>[];
  if (assemblyParts.length) {
    let assemblyWeight = 0;
    let derivedParts = 0;
    for (const part of assemblyParts) {
      const partMaterial = String(part.material || materialText);
      const recognizedPartDensity = recognizedMaterialDensityKgM3(partMaterial);
      const partDensity = recognizedPartDensity > 0 ? recognizedPartDensity : density;
      const length = numericFeatureValue(part, "length_mm");
      const width = numericFeatureValue(part, "width_mm");
      const height = numericFeatureValue(part, "height_mm");
      const thickness = numericFeatureValue(part, "thickness_mm");
      const partQty = Math.max(1, Number(part.quantity || 1));
      if (!(length > 0 && width > 0)) continue;
      const third = thickness > 0 ? thickness : (height > 0 ? height : 0);
      if (!(third > 0)) continue;
      assemblyWeight += length * width * third * partDensity / 1_000_000_000 * partQty;
      derivedParts += 1;
    }
    if (assemblyWeight > 0 && derivedParts > 0) return {
      baseWeightKg: assemblyWeight,
      totalWeightKg: assemblyWeight + 1,
      basis: `${derivedParts} assembly component${derivedParts === 1 ? "" : "s"} × material density + 1 kg allowance`
    };
  }

  const dimensions = ((data.dimensions || []) as Record<string, unknown>[])
    .map((row) => ({
      label: String(row.label || row.type || "").toLowerCase(),
      value: normalizedDimensionMm(row)
    }))
    .filter((row) => Number.isFinite(row.value) && row.value > 0);
  const thickness = Number(data.thickness_mm || drawing.thickness_mm || 0);
  const form = String(data.part_form || "").toLowerCase();

  const byLabel = (keys: string[]) => dimensions.find((row) => keys.some((key) => row.label.includes(key)))?.value || 0;
  const overall = dimensions
    .filter((row) => row.value > Math.max(0, thickness * 1.01))
    .map((row) => row.value)
    .sort((a, b) => b - a);

  let volumeMm3 = 0;
  let basis = "";

  if (form.includes("shaft") || form.includes("cylind") || form.includes("round")) {
    const diameter = byLabel(["diameter", "dia", "od", "ø"]);
    const length = byLabel(["length", "overall", "oal"]) || overall[0] || 0;
    if (diameter > 0 && length > 0) {
      volumeMm3 = Math.PI * diameter * diameter / 4 * length;
      basis = `Cylindrical drawing geometry × ${densityBasis} × quantity + 1 kg allowance`;
    }
  } else if (form.includes("tube") || form.includes("pipe")) {
    const od = byLabel(["outer diameter", "od", "outside dia"]);
    const id = byLabel(["inner diameter", "id", "inside dia"]);
    const length = byLabel(["length", "overall", "oal"]) || overall[0] || 0;
    if (od > 0 && id > 0 && od > id && length > 0) {
      volumeMm3 = Math.PI * (od * od - id * id) / 4 * length;
      basis = `Pipe/tube drawing geometry × ${densityBasis} × quantity + 1 kg allowance`;
    }
  } else if (thickness > 0 && overall.length >= 2) {
    volumeMm3 = overall[0] * overall[1] * thickness;
    basis = `Plate/sheet envelope × thickness × ${densityBasis} × quantity + 1 kg allowance`;
  } else if ((form.includes("block") || form.includes("prismatic")) && overall.length >= 3) {
    volumeMm3 = overall[0] * overall[1] * overall[2];
    basis = `Prismatic envelope × ${densityBasis} × quantity + 1 kg allowance`;
  }

  if (!(volumeMm3 > 0)) {
    const geometry = data.cad_geometry?.dimensions_mm || {};
    const axes = [Number(geometry.x || 0), Number(geometry.y || 0), Number(geometry.z || 0)]
      .filter((value) => Number.isFinite(value) && value > 0)
      .sort((a, b) => b - a);
    if (axes.length >= 2 && thickness > 0) {
      volumeMm3 = axes[0] * axes[1] * thickness;
      basis = `CAD/drawing envelope × normalized thickness × ${densityBasis} × quantity + 1 kg allowance`;
    }
  }

  if (!(volumeMm3 > 0)) {
    const envelope = parsedEngineeringEnvelopeMm(data);
    const normalizedThickness = thickness > 0 ? thickness : 0;
    if (envelope && normalizedThickness > 0) {
      volumeMm3 = envelope.widthMm * envelope.heightMm * normalizedThickness;
      basis = `${envelope.basis} × ${normalizedThickness.toFixed(3)} mm thickness × ${densityBasis} × quantity + 1 kg allowance`;
    }
  }

  if (!(volumeMm3 > 0)) return null;
  const base = volumeMm3 * density / 1_000_000_000 * quantity;
  if (!(base > 0)) return null;
  return { baseWeightKg: base, totalWeightKg: base + 1, basis };
}

function enrichPartSummary(result: AnalysisResponse): AnalysisResponse {
  const raw: AIExtraction = normalizeSingleSolidParts({ ...(result.ai_raw || {}) });
  if (raw.review_saved || result.learning_source === "reviewed_memory") return {...result,ai_raw:raw};
  raw.manufacturing_category = categoryOf(raw);
  if (raw.assembly_weight_includes_purchased_parts) {
    // Backend stock costing separates tube and fittings. Never replace it with assembly mass.
    return {...result, ai_raw:raw};
  }

  // Source-truth cleanup for old drafts/reviews. A previous build wrote the
  // internal 100 mm costing fallback into the visible drawing thickness field.
  // Clear that stale value unless the drawing actually supplies thickness
  // evidence/dimension support.
  const thicknessEvidenceText = [
    ...(raw.notes || []),
    ...(raw.evidence || []).flatMap((row) => [row.field, row.value, row.basis]),
    ...((raw.dimensions || []) as Record<string, unknown>[]).flatMap((row) => [row.label, row.type, row.callout, row.source])
  ].map((value) => String(value || "")).join(" ").toLowerCase();
  const staleDefaultThickness = Number(raw.thickness_mm || result.drawing?.thickness_mm || 0) === DEFAULT_FALLBACK_THICKNESS_MM
    && (/default thickness|fallback thickness/.test(thicknessEvidenceText)
      || !/(thickness|thick|thk|wall|gauge|plate\s*t|sheet\s*t)/i.test(thicknessEvidenceText));
  if (staleDefaultThickness) {
    raw.thickness_mm = undefined;
    raw.notes = (raw.notes || []).filter((note) => !/^Default thickness:/i.test(String(note)));
  }

  const material = { ...(raw.material || {}) };
  const drawingMaterial = String(result.drawing?.material || "").trim();

  if (!String(material.family || "").trim() && drawingMaterial && drawingMaterial.toLowerCase() !== "not detected") {
    material.family = drawingMaterial;
  }

  const thicknessPrediction = predictedThickness({ ...raw, material }, result.drawing);
  if (!(Number(raw.thickness_mm || 0) > 0) && thicknessPrediction) {
    raw.thickness_mm = Number(thicknessPrediction.value.toFixed(3));
    raw.thickness_basis = thicknessPrediction.basis;
    const thicknessNote = thicknessPrediction.isFallback
      ? `Default thickness: ${Number(thicknessPrediction.value.toFixed(3))} mm (${thicknessPrediction.basis}).`
      : `Predicted thickness: ${Number(thicknessPrediction.value.toFixed(3))} mm (${thicknessPrediction.basis}).`;
    raw.notes = Array.from(new Set([
      ...(raw.notes || []).map((item) => String(item)),
      thicknessNote
    ]));
  }

  // Normalize the main overall measurements into the editable Dimensions table as well.
  // This keeps Drawing Review, Part Summary, Material Calculator and quotation views
  // on one source of truth instead of showing calculated values in only one screen.
  const normalizedDimensions = [...((raw.dimensions || []) as Record<string, unknown>[])].filter(row => !(Number(raw.thickness_mm || 0)>0 && /thickness|thk/i.test(String(row.label || "")) && !(normalizedDimensionMm(row)>0)));
  const hasDimensionLabel = (pattern: RegExp) => normalizedDimensions.some((row) =>
    pattern.test(String(row.label || row.type || row.description || "").toLowerCase())
    && normalizedDimensionMm(row) > 0
  );
  const addDerivedDimension = (label: string, value: number, basis: string) => {
    if (!(Number.isFinite(value) && value > 0)) return;
    normalizedDimensions.push({
      label,
      value_mm: Number(value.toFixed(3)),
      tolerance: "",
      quantity: 1,
      confidence: 65,
      source: basis
    });
  };

  const envelope = parsedEngineeringEnvelopeMm({ ...raw, material });
  const cadSize = raw.cad_geometry?.dimensions_mm || {};
  const cadAxes = [Number(cadSize.x || 0), Number(cadSize.y || 0), Number(cadSize.z || 0)]
    .filter((value) => Number.isFinite(value) && value > 0)
    .sort((a, b) => b - a);
  const normalizedWidth = Number(envelope?.widthMm || cadAxes[0] || 0);
  const normalizedHeight = Number(envelope?.heightMm || cadAxes[1] || 0);

  const hasCadAxisDimensions = ["overall x", "overall y", "overall z"].some((axisLabel) =>
    normalizedDimensions.some((row) =>
      String(row.label || row.type || row.description || "").trim().toLowerCase() === axisLabel
      && normalizedDimensionMm(row) > 0
    )
  );

  // CAD/STEP already has an authoritative X/Y/Z envelope. Do not add the same
  // measurements again as Width/Height/Length — that creates duplicate quotation
  // inputs such as Overall Y=1318.5 and Overall Width=1318.5.
  if (!hasCadAxisDimensions && !raw.product_region_policy) {
    if (!hasDimensionLabel(/(^|\b)(width|overall\s*width|w)(\b|$)/i)) {
      addDerivedDimension("Overall Width", normalizedWidth, envelope?.basis || "CAD/drawing envelope");
    }
    if (!hasDimensionLabel(/(^|\b)(height|overall\s*height|h)(\b|$)/i)) {
      addDerivedDimension("Overall Height", normalizedHeight, envelope?.basis || "CAD/drawing envelope");
    }
  }
  if (!hasDimensionLabel(/thickness|thick|thk|plate\s*t|sheet\s*t|wall|gauge/i) && Number(raw.thickness_mm || 0) > 0) {
    addDerivedDimension("Thickness", Number(raw.thickness_mm), raw.thickness_basis || thicknessPrediction?.basis || "Normalized product thickness");
  }

  // Match aliases within each axis, never remove a distinct dimension just
  // because another axis happens to have the same numerical value.
  raw.dimensions = uniqueDimensionRows(normalizedDimensions);

  const weightMeta = raw as AIExtraction & {
    drawing_stated_weight_kg?: number;
    weight_source?: string;
  };
  // Authoritative drawing weight must be explicitly tagged by the backend.
  // Never promote an untagged AI/calculated number into a printed drawing value.

  const prediction = predictedPartWeight({ ...raw, material }, result.drawing);
  if (prediction) {
    const authoritative = String((prediction as { source?: string }).source || "") === "drawing_stated";
    // Keep Drawing Review / Part Summary on the true engineering weight.
    // Allowance belongs only to costing and must not contaminate the drawing value.
    // The visible drawing weight is always PER PIECE. The prediction base is
    // the total required weight across product quantity and is used only by
    // costing/allowance. This prevents quantity from being applied twice.
    const productQty = Math.max(1, Number(raw.product_quantity || result.drawing?.quantity || 1));
    const backendUnitWeight = Number(raw.weight_kg || 0);
    raw.weight_kg = authoritative && Number(weightMeta.drawing_stated_weight_kg || 0) > 0
      ? Number(Number(weightMeta.drawing_stated_weight_kg).toFixed(3))
      : Number((backendUnitWeight > 0 ? backendUnitWeight : prediction.baseWeightKg / productQty).toFixed(3));
    raw.weight_prediction = {
      base_weight_kg: Number(prediction.baseWeightKg.toFixed(3)),
      allowance_kg: 1,
      total_weight_kg: Number(prediction.totalWeightKg.toFixed(3)),
      basis: raw.weight_source==="historical_prediction"&&raw.historical_weight?raw.historical_weight.basis:prediction.basis,
      source: raw.weight_source==="historical_prediction"?"historical_prediction":authoritative ? "drawing_stated" : "geometry_prediction"
    } as typeof raw.weight_prediction;
  }

  const hasMaterial = Boolean(String(material.family || material.grade || material.specification || drawingMaterial || "").trim());
  const hasThickness = Number(raw.thickness_mm || 0) > 0;
  const hasWeight = Number(raw.weight_kg || 0) > 0;
  const missing = (raw.missing_or_uncertain || []).map((item) => String(item));
  raw.missing_or_uncertain = missing.filter((item) => {
    const lower = item.toLowerCase();
    if ((hasThickness || !dimensionApplicability(raw, "Thickness")) && /thick|thk|sheet gauge/.test(lower) && !/conflict|verify|confirm/.test(lower)) return false;
    if (hasWeight && /weight|mass|kg/.test(lower)) return false;
    if (hasMaterial && /material/.test(lower)) return false;
    return true;
  });

  if (!hasMaterial) raw.missing_or_uncertain.push("Material family/grade is required to calculate product weight accurately.");
  if (!hasThickness && dimensionApplicability(raw, "Thickness")) raw.missing_or_uncertain.push("Thickness could not be derived from the drawing; confirm the section/stock thickness.");
  if (!hasWeight) raw.missing_or_uncertain.push("Weight could not be calculated until usable geometry, thickness and material density are available.");
  raw.missing_or_uncertain = Array.from(new Set(raw.missing_or_uncertain));

  raw.confidence = {
    ...(raw.confidence || {}),
    thickness: hasThickness ? Math.max(Number(raw.confidence?.thickness || 0), thicknessPrediction?.isFallback ? 45 : thicknessPrediction ? 70 : 0) : Number(raw.confidence?.thickness || 0),
    weight: hasWeight ? Math.max(Number(raw.confidence?.weight || 0), prediction ? 75 : 0) : Number(raw.confidence?.weight || 0)
  };

  if (raw.engineering_intelligence?.completeness) {
    const reviewRequired = (raw.engineering_intelligence.completeness.review_required || []).filter((item) => {
      const lower = String(item).toLowerCase();
      if ((hasThickness || !dimensionApplicability(raw, "Thickness")) && /thick|thk|sheet gauge/.test(lower) && !/conflict|verify|confirm/.test(lower)) return false;
      if (hasWeight && /weight|mass|kg/.test(lower)) return false;
      if (hasMaterial && /material/.test(lower)) return false;
      return true;
    });
    raw.engineering_intelligence = {
      ...raw.engineering_intelligence,
      completeness: {
        ...raw.engineering_intelligence.completeness,
        review_required: reviewRequired
      }
    };
  }

  const quantityConfidence = Number(raw.confidence?.quantity || 0);
  if (quantityConfidence <= 0 && Number(raw.product_quantity || 0) === 1) {
    raw.product_quantity = undefined;
  }

  const unverifiedPdf = Boolean(raw.product_region_policy);
  const cited = (key:string) => (raw.evidence || []).some(e => String(e.field || '').toLowerCase() === key && String(e.value || '').trim());
  const reviewDrawingNo = unverifiedPdf && Number(raw.confidence?.drawing_no || 0) < 60 && !cited('drawing_no') ? '' : reviewText(result.drawing.drawing_no);
  const reviewRevision = unverifiedPdf && Number(raw.confidence?.revision || 0) < 60 && !cited('revision') ? '' : reviewText(result.drawing.revision);
  const reviewDescription = unverifiedPdf && raw.description_source === 'filename_review_required' && !cited('description') ? '' : reviewText(result.drawing.description);
  const reviewMaterial = unverifiedPdf && raw.material_source === 'filename_review_required' && !cited('material') ? '' : resolvedDrawingMaterial(material, result.drawing.material);
  const nextDrawing = {
    ...result.drawing,
    drawing_no: reviewDrawingNo,
    revision: reviewRevision,
    description: reviewDescription,
    material: reviewMaterial,
    thickness_mm: raw.thickness_mm == null ? (staleDefaultThickness ? 0 : result.drawing.thickness_mm) : Number(raw.thickness_mm),
    weight_kg: Number(reviewPositive(raw.weight_kg)) || Number(reviewPositive(result.drawing.weight_kg)) || 0
  };

  const costingWeightKg = (raw.assembly_parts?.length || result.rows.filter(row=>row.category==="MATERIAL").length>1 || raw.weight_source==="historical_prediction" || ["Sheet Metal","Plate Fabrication"].includes(categoryOf(raw))) ? 0 : Number(raw.weight_prediction?.total_weight_kg || 0);
  const drawingWeightSource = String((raw.weight_prediction as { source?: string } | undefined)?.source || "") === "drawing_stated";
  let materialApplied = false;
  let nextRows = result.rows.map((row) => {
    if (materialApplied || String(row.category || "").toUpperCase() !== "MATERIAL" || !(costingWeightKg > 0)) return row;
    if (row.manualQuantity || row.stockUnitWeightKg) {materialApplied=true;return row;}
    materialApplied = true;
    const costingQty = Number(costingWeightKg.toFixed(4));
    const rate = Number(row.rate || 0);
    return {
      ...row,
      item: String(row.item || "").trim() || nextDrawing.material || "Material",
      drawingQty: raw.weight_prediction
        ? `${drawingWeightSource ? "Drawing weight" : "Predicted"}: ${Number(raw.weight_prediction.base_weight_kg || 0).toFixed(3)} kg + 1 kg allowance`
        : row.drawingQty,
      costingQty,
      unit: "kg",
      cost: costingQty * rate,
      rateSource: rate > 0 ? `${row.rateSource || "Rate Master"} · ${drawingWeightSource ? "Drawing-stated weight" : "Predicted weight"}` : row.rateSource
    };
  });

  if (!materialApplied && costingWeightKg > 0 && !["Welding only", "Customer-supplied raw material", "Customer-supplied components"].includes(raw.quotation_scope || "") && raw.manufacturing_category !== "Standard Components") {
    nextRows = [{
      id: `auto-material-${result.file_hash || Date.now()}`,
      category: "MATERIAL",
      item: nextDrawing.material || "Material",
      drawingQty: raw.weight_prediction
        ? `${drawingWeightSource ? "Drawing weight" : "Predicted"}: ${Number(raw.weight_prediction.base_weight_kg || 0).toFixed(3)} kg + 1 kg allowance`
        : `${Number(raw.weight_kg).toFixed(3)} kg`,
      costingQty: Number(costingWeightKg.toFixed(4)),
      unit: "kg",
      rate: 0,
      cost: 0,
      confidence: drawingWeightSource ? "Exact" : "Estimated",
      rateId: null,
      rateSource: drawingWeightSource ? "Drawing-stated weight · rate required" : "Drawing prediction · rate required",
      criticalScore: 100
    }, ...nextRows];
  }

  return { ...result, ai_raw: { ...raw, material }, drawing: nextDrawing, rows: nextRows, summary: undefined };
}

function materialCalculatorErrors(value: MaterialCalculatorState) {
  const errors: string[] = [];
  // A trusted drawing-stated/predicted base weight can be costed directly.
  // Do not force fake geometry/thickness just to satisfy the calculator UI.
  if (value.predictedBaseWeightKg > 0 || value.predictedTotalWeightKg > 0) {
    if (!(value.quantity > 0)) errors.push("Quantity");
    if (!(value.densityKgM3 > 0)) errors.push("Material density");
    if (!(value.pricePerKg > 0)) errors.push("Price per kg");
    return errors;
  }
  if (!(value.quantity > 0)) errors.push("Product quantity");
  if (!(value.densityKgM3 > 0)) errors.push("Material density");
  if (!(value.pricePerKg > 0)) errors.push("Material price per kg");
  if (!Number.isFinite(value.allowanceKg) || value.allowanceKg < 0) errors.push("Valid allowance");
  if (value.predictedBaseWeightKg > 0 || value.predictedTotalWeightKg > 0) return errors;
  if (!(value.lengthMm > 0)) errors.push("Length");

  if (value.shape === "plate") {
    if (!(value.widthMm > 0)) errors.push("Width");
    if (!(value.thicknessMm > 0)) errors.push("Thickness");
  } else if (value.shape === "round_bar") {
    if (!(value.diameterMm > 0)) errors.push("Diameter");
  } else if (value.shape === "pipe") {
    if (!(value.outerDiameterMm > 0)) errors.push("Outer diameter");
    if (!(value.innerDiameterMm > 0) || value.innerDiameterMm >= value.outerDiameterMm) errors.push("Valid inner diameter");
  } else if (value.shape === "rect_tube") {
    if (!(value.widthMm > 0)) errors.push("Width");
    if (!(value.heightMm > 0)) errors.push("Height");
    if (!(value.wallThicknessMm > 0) || value.wallThicknessMm * 2 >= Math.min(value.widthMm || 0, value.heightMm || 0)) errors.push("Valid wall thickness");
  } else {
    if (!(value.legAMm > 0)) errors.push("Leg A");
    if (!(value.legBMm > 0)) errors.push("Leg B");
    if (!(value.thicknessMm > 0) || value.thicknessMm >= Math.min(value.legAMm || 0, value.legBMm || 0)) errors.push("Valid thickness");
  }

  return errors;
}

type PersistedWorkflowDraft = {
  view: View;
  step: number;
  quotationCategory?: string;
  file: File | null;
  files: File[];
  batchItems: BatchWorkspace[];
  activeBatchId: string;
  quoteMode: BatchQuoteMode;
  analysis: AnalysisResponse | null;
  drawing: DrawingDetails | null;
  rows: CostRow[];
  summary: QuoteSummary;
  finalPriceOverride: number | null;
  commercialAmountOverrides: CommercialAmountOverrides;
  customer: string;
  modelFile?: File | null;
  sourceFiles?: File[];
  activeSourceKey?: string;
  // The Drawing Review preview has its own selection so DFM/BOM browsing cannot
  // silently replace the drawing shown when the user returns to the workflow.
  previewSourceKey?: string;
  remoteFiles?: Array<{
    id: string;
    filename: string;
    mime_type: string;
    role: string;
    size_bytes: number;
    file_hash: string;
    lastModified?: number;
    sourceKey?: string;
  }>;
  remoteQuoteIds?: string[];
  archived?: boolean;
  datasetId: string;
  datasetName: string;
  batchFailures?: BatchFailure[];
  dfmReports?: DfmReport[];
  bomReports?: BomReport[];
  selectedDfmId?: string;
  selectedBomId?: string;
  savedAt: string;
};

type WorkspaceDatasetSummary = {
  datasetId: string;
  datasetName: string;
  savedAt: string;
  step: number;
  view: View;
  drawingNo: string;
  fileCount: number;
  hasDfm: boolean;
  hasBom: boolean;
};

function ensureDraftDatabaseStores(db: IDBDatabase) {
  if (!db.objectStoreNames.contains(ACTIVE_DRAFT_STORE)) {
    db.createObjectStore(ACTIVE_DRAFT_STORE);
  }
  if (!db.objectStoreNames.contains(WORKSPACE_DATASET_STORE)) {
    db.createObjectStore(WORKSPACE_DATASET_STORE);
  }
}

function openDraftDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    // Open the current database version first. Supplying a hard-coded lower
    // version here throws VersionError when a browser already has a newer
    // schema (for example v3 from an earlier release).
    const request = indexedDB.open(ACTIVE_DRAFT_DB);

    request.onupgradeneeded = () => {
      ensureDraftDatabaseStores(request.result);
    };

    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("Draft database open was blocked by another tab."));

    request.onsuccess = () => {
      const db = request.result;
      const hasActiveDraftStore = db.objectStoreNames.contains(ACTIVE_DRAFT_STORE);
      const hasWorkspaceStore = db.objectStoreNames.contains(WORKSPACE_DATASET_STORE);

      if (hasActiveDraftStore && hasWorkspaceStore) {
        db.onversionchange = () => db.close();
        resolve(db);
        return;
      }

      // A store is missing. Upgrade only forward from the browser's current
      // version; never request an older fixed version and never delete data.
      const nextVersion = Math.max(db.version + 1, 2);
      db.close();

      const upgradeRequest = indexedDB.open(ACTIVE_DRAFT_DB, nextVersion);
      upgradeRequest.onupgradeneeded = () => {
        ensureDraftDatabaseStores(upgradeRequest.result);
      };
      upgradeRequest.onerror = () => reject(upgradeRequest.error);
      upgradeRequest.onblocked = () => reject(new Error("Draft database upgrade was blocked by another tab."));
      upgradeRequest.onsuccess = () => {
        const upgradedDb = upgradeRequest.result;
        upgradedDb.onversionchange = () => upgradedDb.close();
        resolve(upgradedDb);
      };
    };
  });
}

async function saveWorkflowDraft(value: PersistedWorkflowDraft) {
  const db = await openDraftDatabase();

  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(ACTIVE_DRAFT_STORE, "readwrite");
    tx.objectStore(ACTIVE_DRAFT_STORE).put(value, ACTIVE_DRAFT_KEY);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });

  db.close();
}

// Serialize local workspace writes so a pending autosave cannot resurrect an ended process.
let localWorkspaceWrites: Promise<unknown> = Promise.resolve();
function persistLocalWorkspace(value: PersistedWorkflowDraft, archiveRecords: QuoteRecord[] = []) {
  const run = async () => {
    const db = await openDraftDatabase();
    try {
      await new Promise<void>((resolve, reject) => {
        const tx = db.transaction([ACTIVE_DRAFT_STORE, WORKSPACE_DATASET_STORE], "readwrite");
        const active = tx.objectStore(ACTIVE_DRAFT_STORE);
        const datasets = tx.objectStore(WORKSPACE_DATASET_STORE);
        const safe = makeOngoingCacheSafe(value);
        if (value.archived) {
          active.delete(ACTIVE_DRAFT_KEY);
          active.delete(SUSPENDED_ONGOING_KEY);
          for (const record of archiveRecords) {
            active.put(safe, `${HISTORY_DRAFT_SNAPSHOT_PREFIX}${record.id}`);
            active.put(record, `${LOCAL_HISTORY_RECORD_PREFIX}${record.id}`);
          }
        } else {
          active.put(safe, ACTIVE_DRAFT_KEY);
          for(const id of value.remoteQuoteIds||[]) active.put(safe,HISTORY_DRAFT_SNAPSHOT_PREFIX+id);
        }
        if (value.datasetId) datasets.put(safe, value.datasetId);
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error || new Error("Workspace write aborted"));
      });
    } finally { db.close(); }
  };
  const next = localWorkspaceWrites.catch(() => undefined).then(run);
  localWorkspaceWrites = next;
  return next;
}

async function localHistoryRecords(): Promise<QuoteRecord[]> {
  const db=await openDraftDatabase();
  try {return await new Promise<QuoteRecord[]>((resolve,reject)=>{
    const request=db.transaction(ACTIVE_DRAFT_STORE,"readonly").objectStore(ACTIVE_DRAFT_STORE).openCursor(IDBKeyRange.bound(LOCAL_HISTORY_RECORD_PREFIX,LOCAL_HISTORY_RECORD_PREFIX+"\uffff"));
    const records:QuoteRecord[]=[];
    request.onsuccess=()=>{const cursor=request.result;if(cursor){records.push(cursor.value as QuoteRecord);cursor.continue();}else resolve(records);};
    request.onerror=()=>reject(request.error);
  });} finally {db.close();}
}
async function writeLocalHistoryRecord(id:string,record?:QuoteRecord,removeSnapshot=false) {
  const db=await openDraftDatabase();
  try {await new Promise<void>((resolve,reject)=>{
    const tx=db.transaction(ACTIVE_DRAFT_STORE,"readwrite");const store=tx.objectStore(ACTIVE_DRAFT_STORE);
    if(record)store.put(record,LOCAL_HISTORY_RECORD_PREFIX+id);else store.delete(LOCAL_HISTORY_RECORD_PREFIX+id);
    if(removeSnapshot)store.delete(HISTORY_DRAFT_SNAPSHOT_PREFIX+id);
    tx.oncomplete=()=>resolve();tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||new Error("History write aborted"));
  });}finally{db.close();}
}

async function loadWorkflowDraft(): Promise<PersistedWorkflowDraft | null> {
  const db = await openDraftDatabase();

  const value = await new Promise<PersistedWorkflowDraft | null>((resolve, reject) => {
    const tx = db.transaction(ACTIVE_DRAFT_STORE, "readonly");
    const request = tx.objectStore(ACTIVE_DRAFT_STORE).get(ACTIVE_DRAFT_KEY);
    request.onsuccess = () => resolve((request.result as PersistedWorkflowDraft) || null);
    request.onerror = () => reject(request.error);
  });

  db.close();
  return value;
}


async function saveHistoryDraftSnapshot(quoteId: string, value: PersistedWorkflowDraft) {
  if (!quoteId) return;
  const db = await openDraftDatabase();
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(ACTIVE_DRAFT_STORE, "readwrite");
    tx.objectStore(ACTIVE_DRAFT_STORE).put(makeOngoingCacheSafe(value), `${HISTORY_DRAFT_SNAPSHOT_PREFIX}${quoteId}`);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error || new Error("Draft snapshot transaction aborted."));
  });
  db.close();
}

async function loadHistoryDraftSnapshot(quoteId: string): Promise<PersistedWorkflowDraft | null> {
  if (!quoteId) return null;
  const db = await openDraftDatabase();
  const value = await new Promise<PersistedWorkflowDraft | null>((resolve, reject) => {
    const tx = db.transaction(ACTIVE_DRAFT_STORE, "readonly");
    const request = tx.objectStore(ACTIVE_DRAFT_STORE).get(`${HISTORY_DRAFT_SNAPSHOT_PREFIX}${quoteId}`);
    request.onsuccess = () => resolve((request.result as PersistedWorkflowDraft) || null);
    request.onerror = () => reject(request.error);
  });
  db.close();
  return value;
}
async function clearWorkflowDraft() {
  const db = await openDraftDatabase();

  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(ACTIVE_DRAFT_STORE, "readwrite");
    tx.objectStore(ACTIVE_DRAFT_STORE).delete(ACTIVE_DRAFT_KEY);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });

  db.close();
}

function makeOngoingCacheSafe<T>(value: T): T {
  const seen = new WeakMap<object, unknown>();

  const clone = (input: unknown): unknown => {
    if (
      input === null
      || typeof input === "string"
      || typeof input === "number"
      || typeof input === "boolean"
      || typeof input === "undefined"
    ) return input;

    if (typeof input === "bigint") return Number(input);
    if (typeof input === "function" || typeof input === "symbol") return undefined;

    if (typeof File !== "undefined" && input instanceof File) return input;
    if (typeof Blob !== "undefined" && input instanceof Blob) return input;
    if (input instanceof Date) return new Date(input.getTime());

    if (typeof input === "object") {
      const objectInput = input as object;
      if (seen.has(objectInput)) return seen.get(objectInput);

      if (Array.isArray(input)) {
        const output: unknown[] = [];
        seen.set(objectInput, output);
        for (const item of input) output.push(clone(item));
        return output;
      }

      const output: Record<string, unknown> = {};
      seen.set(objectInput, output);
      for (const [key, item] of Object.entries(input as Record<string, unknown>)) {
        const cloned = clone(item);
        if (typeof cloned !== "undefined") output[key] = cloned;
      }
      return output;
    }

    return undefined;
  };

  return clone(value) as T;
}

function saveSuspendedOngoingBackup(value: PersistedWorkflowDraft): boolean {
  try {
    const json = JSON.stringify(value, (_key, item) => {
      if (typeof File !== "undefined" && item instanceof File) return null;
      if (typeof Blob !== "undefined" && item instanceof Blob) return null;
      if (typeof item === "bigint") return Number(item);
      if (typeof item === "function" || typeof item === "symbol") return undefined;
      return item;
    });
    localStorage.setItem(SUSPENDED_ONGOING_BACKUP_KEY, json);
    return true;
  } catch {
    return false;
  }
}

function loadSuspendedOngoingBackup(): PersistedWorkflowDraft | null {
  try {
    const raw = localStorage.getItem(SUSPENDED_ONGOING_BACKUP_KEY);
    if (!raw) return null;
    return JSON.parse(raw) as PersistedWorkflowDraft;
  } catch {
    return null;
  }
}

async function saveSuspendedOngoing(value: PersistedWorkflowDraft): Promise<boolean> {
  const safeValue = makeOngoingCacheSafe(value);
  const backupSaved = saveSuspendedOngoingBackup(safeValue);
  let indexedDbSaved = false;
  let db: IDBDatabase | null = null;

  try {
    db = await openDraftDatabase();
    await new Promise<void>((resolve, reject) => {
      const tx = db!.transaction(ACTIVE_DRAFT_STORE, "readwrite");
      tx.objectStore(ACTIVE_DRAFT_STORE).put(safeValue, SUSPENDED_ONGOING_KEY);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error || new Error("Ongoing cache transaction aborted."));
    });
    indexedDbSaved = true;
  } catch {
    indexedDbSaved = false;
  } finally {
    db?.close();
  }

  return indexedDbSaved || backupSaved;
}

async function loadSuspendedOngoing(): Promise<PersistedWorkflowDraft | null> {
  let db: IDBDatabase | null = null;
  try {
    db = await openDraftDatabase();
    const value = await new Promise<PersistedWorkflowDraft | null>((resolve, reject) => {
      const tx = db!.transaction(ACTIVE_DRAFT_STORE, "readonly");
      const request = tx.objectStore(ACTIVE_DRAFT_STORE).get(SUSPENDED_ONGOING_KEY);
      request.onsuccess = () => resolve((request.result as PersistedWorkflowDraft) || null);
      request.onerror = () => reject(request.error);
    });
    if (value) return value;
  } catch {
    // Fall back to the JSON cache below.
  } finally {
    db?.close();
  }

  return loadSuspendedOngoingBackup();
}

async function clearSuspendedOngoing() {
  try { localStorage.removeItem(SUSPENDED_ONGOING_BACKUP_KEY); } catch {}

  let db: IDBDatabase | null = null;
  try {
    db = await openDraftDatabase();
    await new Promise<void>((resolve, reject) => {
      const tx = db!.transaction(ACTIVE_DRAFT_STORE, "readwrite");
      tx.objectStore(ACTIVE_DRAFT_STORE).delete(SUSPENDED_ONGOING_KEY);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  } catch {
    // Cache is already cleared from the local fallback; do not block resume flow.
  } finally {
    db?.close();
  }
}


async function saveWorkspaceDataset(value: PersistedWorkflowDraft) {
  if (!value.datasetId) return;
  const db = await openDraftDatabase();

  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(WORKSPACE_DATASET_STORE, "readwrite");
    tx.objectStore(WORKSPACE_DATASET_STORE).put(value, value.datasetId);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });

  db.close();
}

async function loadWorkspaceDataset(datasetId: string): Promise<PersistedWorkflowDraft | null> {
  if (!datasetId) return null;
  const db = await openDraftDatabase();

  const value = await new Promise<PersistedWorkflowDraft | null>((resolve, reject) => {
    const tx = db.transaction(WORKSPACE_DATASET_STORE, "readonly");
    const request = tx.objectStore(WORKSPACE_DATASET_STORE).get(datasetId);
    request.onsuccess = () => resolve((request.result as PersistedWorkflowDraft) || null);
    request.onerror = () => reject(request.error);
  });

  db.close();
  return value;
}

async function loadLatestWorkspaceDataset(): Promise<PersistedWorkflowDraft | null> {
  const db = await openDraftDatabase();

  const values = await new Promise<PersistedWorkflowDraft[]>((resolve, reject) => {
    const tx = db.transaction(WORKSPACE_DATASET_STORE, "readonly");
    const request = tx.objectStore(WORKSPACE_DATASET_STORE).getAll();
    request.onsuccess = () => resolve((request.result as PersistedWorkflowDraft[]) || []);
    request.onerror = () => reject(request.error);
  });

  db.close();

  const sorted = values
    .filter((item) => item?.datasetId && !item.archived)
    .sort((a, b) => String(b.savedAt || "").localeCompare(String(a.savedAt || "")));

  return sorted.find((item) =>
    Boolean(
      item.analysis
      || item.drawing
      || item.file
      || item.files?.length
      || item.sourceFiles?.length
      || item.batchItems?.length
    )
  ) || sorted[0] || null;
}

async function listWorkspaceDatasetSummaries(): Promise<WorkspaceDatasetSummary[]> {
  const db = await openDraftDatabase();

  const values = await new Promise<PersistedWorkflowDraft[]>((resolve, reject) => {
    const tx = db.transaction(WORKSPACE_DATASET_STORE, "readonly");
    const request = tx.objectStore(WORKSPACE_DATASET_STORE).getAll();
    request.onsuccess = () => resolve((request.result as PersistedWorkflowDraft[]) || []);
    request.onerror = () => reject(request.error);
  });

  db.close();

  return values
    .filter((item) => item?.datasetId && !item.archived)
    .map((item) => ({
      datasetId: item.datasetId,
      datasetName: item.datasetName || "Quotation Dataset",
      savedAt: item.savedAt || "",
      step: item.step || 1,
      view: item.view || "workflow",
      drawingNo: item.drawing?.drawing_no || item.analysis?.drawing?.drawing_no || "",
      fileCount: item.files?.length || (item.file ? 1 : 0),
      hasDfm: Boolean(item.dfmReports?.length),
      hasBom: Boolean(item.bomReports?.length)
    }))
    .sort((a, b) => String(b.savedAt || "").localeCompare(String(a.savedAt || "")));
}

async function deleteWorkspaceDataset(datasetId: string) {
  const db = await openDraftDatabase();

  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(WORKSPACE_DATASET_STORE, "readwrite");
    tx.objectStore(WORKSPACE_DATASET_STORE).delete(datasetId);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });

  db.close();
}


export default function Page() {
  const [view, setView] = useState<View>("dashboard");
  const [sideOpen, setSideOpen] = useState(true);
  const [step, setStep] = useState(1);
  const [quotationCategory, setQuotationCategory] = useState("");
  const [pendingCategory, setPendingCategory] = useState("");
  const categoryReanalysisRef = useRef(false);
  const editedReviewHashRef = useRef<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [batchItems, setBatchItems] = useState<BatchWorkspace[]>([]);
  const batchItemsRef = useRef<BatchWorkspace[]>([]);
  // Invalidates asynchronous DFM/BOM callbacks from a quotation that has been ended.
  const artifactLifecycleRef = useRef(0);
  const categoryArtifactVersionRef = useRef<Record<string,number>>({});
  const processEndedRef = useRef(false);
  const endingProcessRef = useRef(false);
  const calculationVersionRef = useRef(0);
  const [batchFailures, setBatchFailures] = useState<BatchFailure[]>([]);
  const [activeBatchId, setActiveBatchId] = useState("");
  const [quoteMode, setQuoteMode] = useState<BatchQuoteMode>("merge");
  const [analyzeProgress, setAnalyzeProgress] = useState("");
  const [trainingPromptItems, setTrainingPromptItems] = useState<BatchWorkspace[]>([]);
  const [trainingBusy, setTrainingBusy] = useState(false);

  const quotationCadPreviewRef = useRef<{ hash: string; image: string } | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisResponse | null>(null);
  const [drawing, setDrawing] = useState<DrawingDetails | null>(null);
  const [rows, setRows] = useState<CostRow[]>([]);
  const liveRowsRef = useRef<CostRow[]>([]);
  liveRowsRef.current = rows;
  const [summary, setSummary] = useState<QuoteSummary>(emptySummary);
  const [finalPriceOverride, setFinalPriceOverride] = useState<number | null>(null);
  const [commercialAmountOverrides, setCommercialAmountOverrides] = useState<CommercialAmountOverrides>({
    material_wastage: null,
    overhead: null,
    markup: null
  });
  const [customer, setCustomer] = useState("");
  const [dfmReports, setDfmReports] = useState<DfmReport[]>([]);
  const [bomReports, setBomReports] = useState<BomReport[]>([]);
  const [dfmJobs, setDfmJobs] = useState<Record<string, ArtifactJobState>>({});
  const [bomJobs, setBomJobs] = useState<Record<string, ArtifactJobState>>({});
  const [selectedDfmId, setSelectedDfmId] = useState("");
  const [selectedBomId, setSelectedBomId] = useState("");
  const [modelFile, setModelFile] = useState<File | null>(null);
  const [sourceFiles, setSourceFiles] = useState<File[]>([]);
  const [activeSourceKey, setActiveSourceKey] = useState("");
  const [previewSourceKey, setPreviewSourceKey] = useState("");
  const [persistentPreviewFile, setPersistentPreviewFile] = useState<File | null>(null);
  const persistentPreviewFileRef = useRef<File | null>(null);
  // Quotation-lifetime source references. These survive normal step/view navigation
  // and are cleared only by explicit quotation reset/end or source deletion.
  const quotationPrimaryFileRef = useRef<File | null>(null);
  const quotationModelFileRef = useRef<File | null>(null);
  const quotationSourceFilesRef = useRef<File[]>([]);
  const [rateCloudStatus,setRateCloudStatus]=useState("unknown");
  const [workspaceSyncStates,setWorkspaceSyncStates] = useState<Record<string,{state:SyncState;message?:string}>>({});
  const [localDraftStates,setLocalDraftStates] = useState<Record<string,boolean>>({});
  const remoteWorkspaceSaveQueueRef = useRef<WorkspaceSyncQueue | null>(null);
  if (!remoteWorkspaceSaveQueueRef.current) remoteWorkspaceSaveQueueRef.current = new WorkspaceSyncQueue((id,state,message)=>setWorkspaceSyncStates(current=>({...current,[id]:{state,message}})));
  useEffect(()=>()=>remoteWorkspaceSaveQueueRef.current?.dispose(),[]);
  const activeRemoteQuoteIdsRef = useRef<string[]>([]);
  const [showDfmHistory, setShowDfmHistory] = useState(false);
  const [showBomHistory, setShowBomHistory] = useState(false);
  const [workspaceDatasetId, setWorkspaceDatasetId] = useState(() => createWorkspaceDatasetId());
  const [workspaceDatasetName, setWorkspaceDatasetName] = useState("Untitled Quotation Dataset");
  const [workspaceDatasets, setWorkspaceDatasets] = useState<WorkspaceDatasetSummary[]>([]);
  const [uploadedFileStatus, setUploadedFileStatus] = useState<Record<string, "uploading" | "uploaded" | "failed">>({});
  const [draftHydrated, setDraftHydrated] = useState(false);
  const historyReadyRef = useRef(false);
  const restoringHistoryRef = useRef(false);
  const restoringOngoingRef = useRef(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("Ready.");
  const [costSheetSaveState, setCostSheetSaveState] = useState<"idle" | "saving" | "saved" | "deferred">("idle");
  const costSheetSaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [fileUrl, setFileUrl] = useState("");
  const [fileUrlSourceFile, setFileUrlSourceFile] = useState<File | null>(null);
  const premiumVersionRef = useRef(0);
  const [premiumEstimate, setPremiumEstimate] = useState<PremiumEstimate | null>(null);
  const [premiumBusy, setPremiumBusy] = useState(false);
  const [premiumKpis, setPremiumKpis] = useState<{ quotes: number; total_value: number; won: number; win_rate: number; actual_samples: number; approval_events: number } | null>(null);
  const [actualCostDraft, setActualCostDraft] = useState({ actualCost: 0, actualHours: 0, notes: "" });
  const [estimatorQuestion, setEstimatorQuestion] = useState("");
  const [estimatorAnswer, setEstimatorAnswer] = useState("");

  // Never discard a valid source merely because a page transition temporarily
  // renders with an empty transient state. Explicit reset/remove paths clear refs.
  useEffect(() => {
    if (file) quotationPrimaryFileRef.current = file;
  }, [file]);

  useEffect(() => {
    if (modelFile) quotationModelFileRef.current = modelFile;
  }, [modelFile]);

  useEffect(() => {
    if (sourceFiles.length) quotationSourceFilesRef.current = sourceFiles;
  }, [sourceFiles]);

  // Re-normalize engineering values whenever a drawing workspace becomes active.
  // This also upgrades older saved workspaces that were analyzed before automatic
  // thickness/weight prediction was introduced.
  useEffect(() => {
    if (!analysis || !drawing || analysis.ai_raw?.review_saved || analysis.ai_raw?.review_draft_edited) return;

    const normalized = enrichPartSummary({
      ...analysis,
      drawing,
      rows
    });

    const beforeThickness = Number(analysis.ai_raw?.thickness_mm || drawing.thickness_mm || 0);
    const afterThickness = Number(normalized.ai_raw?.thickness_mm || normalized.drawing.thickness_mm || 0);
    const beforeWeight = Number(analysis.ai_raw?.weight_kg || drawing.weight_kg || 0);
    const afterWeight = Number(normalized.ai_raw?.weight_kg || normalized.drawing.weight_kg || 0);
    const currentMaterial = rows.find((row) => String(row.category || "").toUpperCase() === "MATERIAL");
    const normalizedMaterial = normalized.rows.find((row) => String(row.category || "").toUpperCase() === "MATERIAL");
    const materialChanged = Number(currentMaterial?.costingQty || 0) !== Number(normalizedMaterial?.costingQty || 0) || drawing.material !== normalized.drawing.material || currentMaterial?.item !== normalizedMaterial?.item;

    if (beforeThickness === afterThickness && beforeWeight === afterWeight && !materialChanged) return;

    setAnalysis(normalized);
    setDrawing(normalized.drawing);
    setRows(normalized.rows);
    const calculationVersion = ++calculationVersionRef.current;
    void api.calculateQuote(normalized.rows).then(value=>{if(calculationVersion===calculationVersionRef.current)setSummary(value);}).catch(() => undefined);
  }, [analysis?.file_hash, activeBatchId]);

  const [settings, setSettings] = useState<Settings | null>(null);
  const [rates, setRates] = useState<RateItem[]>([]);
  const [catalog, setCatalog] = useState<RateCatalog | null>(null);
  const [stats, setStats] = useState<DatasetStats | null>(null);
  const [quotes, setQuotes] = useState<QuoteRecord[]>([]);
  const [historyStatus, setHistoryStatus] = useState<"loading" | "live" | "deferred" | "error">("loading");
  const [deleteQuoteTarget, setDeleteQuoteTarget] = useState<QuoteRecord[]>([]);
  const [historyDeleting, setHistoryDeleting] = useState(false);
  const historyDeleteLock = useRef(false);
  const [deleteArtifactTarget, setDeleteArtifactTarget] = useState<{ kind: "workspace" | "dfm" | "bom"; id: string; label: string } | null>(null);
  const rateDrafts = useRef<Record<string, {value:RateItem; patch:Partial<RateItem>}>>({});
  const [rateDraftView,setRateDraftView] = useState<Record<string,RateItem>>({});
  const savingRateDrafts = useRef(new Set<object>());
  const commercialDrafts = useRef<Record<string,string>>({});
  const [revisionSourceQuoteId, setRevisionSourceQuoteId] = useState("");

  const [rateTab, setRateTab] = useState<RateTab>("MATERIAL");
  const [rateSearch, setRateSearch] = useState("");
  const [datasetSearch,setDatasetSearch]=useState("");
  const [showAddRate, setShowAddRate] = useState(false);
  const [draftRate, setDraftRate] = useState<RateItem>(blankRate());
  const [customGrade, setCustomGrade] = useState("");
  const [customRateField, setCustomRateField] = useState<"material" | "process" | "labour" | "other" | "unit" | null>(null);
  const [customRateValue, setCustomRateValue] = useState("");
  const [showMaterialCalculator, setShowMaterialCalculator] = useState(false);
  const [materialCalculator, setMaterialCalculator] = useState<MaterialCalculatorState>(EMPTY_MATERIAL_CALCULATOR);
  const [materialCalculatorMissing, setMaterialCalculatorMissing] = useState<string[]>([]);

  const mediumCritical = settings?.critical_medium_threshold ?? 40;
  const highCritical = settings?.critical_high_threshold ?? 70;

  const chargeTotals = useMemo(() => {
    return rows.reduce(
      (totals, row) => {
        const value = Math.max(0, Number(row.costingQty || 0)) * Math.max(0, Number(row.rate || 0));
        const category = String(row.category || "").toUpperCase();

        if (category === "MATERIAL") totals.material += value;
        else if (category === "PROCESS") totals.process += value;
        else if (category === "LABOUR") totals.labour += value;

        return totals;
      },
      { material: 0, process: 0, labour: 0 }
    );
  }, [rows]);

  const costingWeightKg = useMemo(() => rows.filter(row=>row.category.toUpperCase()==="MATERIAL" && (row.unit.toLowerCase()==="kg"||row.stockUnitWeightKg)).reduce((sum,row)=>sum+Number(row.costingQty||0)*(row.stockUnitWeightKg||1),0),[rows]);

  const missingCostRateRows = useMemo(
    () => rows.filter(costInputMissing),
    [rows]
  );

  const reviewedEngineeringData = useMemo<AIExtraction | null>(() => {
    if (!analysis?.ai_raw && !drawing) return null;

    const raw = normalizeSingleSolidParts(analysis?.ai_raw || {});
    const rawMaterial = raw.material || {};
    const reviewedMaterial = reviewText(drawing?.material);
    const materialHasStructuredValue = Boolean(
      String(rawMaterial.family || "").trim()
      || String(rawMaterial.grade || "").trim()
      || String(rawMaterial.specification || "").trim()
    );

    const processRoute = raw.engineering_intelligence?.process_route || raw.process_route || [];
    const manufacturingProcesses = (raw.manufacturing_processes || []).length
      ? raw.manufacturing_processes
      : processRoute.map((process) => ({ process, reason: "Extracted manufacturing route" }));

    return {
      ...raw,
      drawing_no: drawing ? reviewText(drawing.drawing_no) : reviewText(raw.drawing_no),
      revision: drawing ? reviewText(drawing.revision) : reviewText(raw.revision),
      description: drawing ? reviewText(drawing.description) : reviewText(raw.description),
      material: materialHasStructuredValue && (reviewedMaterial && (reviewedMaterial === analysis?.drawing?.material || [rawMaterial.family,rawMaterial.grade,rawMaterial.specification].filter(Boolean).join(" ") === reviewedMaterial))
        ? rawMaterial
        : { family: reviewedMaterial, grade: "", specification: "" },
      thickness_mm: drawing ? (Number(reviewPositive(drawing.thickness_mm)) || null) : raw.thickness_mm,
      weight_kg: drawing ? (Number(reviewPositive(drawing.weight_kg)) || null) : raw.weight_kg,
      product_quantity: Math.max(1, Number(drawing?.quantity || raw.product_quantity || 1)),
      manufacturing_processes: manufacturingProcesses
    };
  }, [analysis?.ai_raw, drawing]);

  useEffect(() => {
    if ((step !== 3 && step !== 4) || !analysis || !drawing) return;

    if (costSheetSaveTimerRef.current) {
      globalThis.clearTimeout(costSheetSaveTimerRef.current);
    }

    setCostSheetSaveState("saving");
    costSheetSaveTimerRef.current = globalThis.setTimeout(() => {
      void api.saveWorkingReview({
        extraction_id: analysis.extraction_id,
        file_hash: analysis.file_hash,
        drawing,
        rows,
        ai_raw: analysis.ai_raw || {},
        summary,
        commercial_overrides: {
          ...commercialAmountOverrides,
          selling_price: finalPriceOverride
        }
      }).then((result) => {
        setCostSheetSaveState(result.status === "saved" ? "saved" : "deferred");
      }).catch((error) => {
        console.warn("Cost Sheet autosave failed", error);
        setCostSheetSaveState("deferred");
      });
    }, 180);

    return () => {
      if (costSheetSaveTimerRef.current) {
        globalThis.clearTimeout(costSheetSaveTimerRef.current);
      }
    };
  }, [
    step,
    analysis?.extraction_id,
    analysis?.file_hash,
    analysis?.ai_raw,
    drawing,
    rows,
    summary,
    commercialAmountOverrides,
    finalPriceOverride
  ]);

  const criticalName = (score: number) => criticalLabel(score, mediumCritical, highCritical);

  const readDeletedQuoteIds = useCallback(() => {
    try {
      const stored = JSON.parse(localStorage.getItem(QUOTE_HISTORY_DELETED_KEY) || "[]") as string[];
      return new Set(Array.isArray(stored) ? stored : []);
    } catch {
      return new Set<string>();
    }
  }, []);

  const persistQuoteCache = useCallback((items: QuoteRecord[]) => {
    try { localStorage.setItem(QUOTE_HISTORY_CACHE_KEY, JSON.stringify(items)); } catch {}
  }, []);

  const refreshQuotes = useCallback(async () => {
    try {
      const latest = await api.getQuotes();
      setHistoryStatus("live");
      setQuotes((current) => {
        const deletedIds = readDeletedQuoteIds();
        const merged = new Map<string, QuoteRecord>();
        current.forEach((item) => { if (item.id.startsWith("LOCAL-") && !deletedIds.has(item.id)) merged.set(item.id, item); });
        latest.forEach((item) => { if (!deletedIds.has(item.id)) merged.set(item.id, item); });
        const next = Array.from(merged.values()).sort((a, b) => {
          const aTime = new Date(a.updated_at || a.created_at || 0).getTime();
          const bTime = new Date(b.updated_at || b.created_at || 0).getTime();
          return bTime - aTime;
        });
        persistQuoteCache(next);
        return next;
      });
      return latest;
    } catch (error) {
      if (error instanceof api.ApiRequestError && (error.status === 429 || error.status === 503)) {
        setHistoryStatus("deferred");
      } else {
        setHistoryStatus("error");
        console.warn("Quotation History refresh failed", error);
      }
      return null;
    }
  }, [persistQuoteCache, readDeletedQuoteIds]);

  const refresh = useCallback(async () => {
    // Load each resource independently. Quotation History has its own fast path
    // so opening History never waits for settings/rates/dataset endpoints.
    const results = await Promise.allSettled([
      api.getSettings(),
      api.getRates(setRateCloudStatus),
      api.getRateCatalog(),
      api.getDatasetStats()
    ]);

    if (results[0].status === "fulfilled") {
      setSettings(results[0].value);
    }
    if (results[1].status === "fulfilled") setRates(results[1].value);
    else setRateCloudStatus("unavailable");
    if (results[2].status === "fulfilled") setCatalog(results[2].value);
    if (results[3].status === "fulfilled") setStats(results[3].value);
    void refreshQuotes();
  }, [refreshQuotes]);

  useLayoutEffect(() => {
    try {
      const cached = JSON.parse(localStorage.getItem(QUOTE_HISTORY_CACHE_KEY) || "[]") as QuoteRecord[];
      const deletedIds = readDeletedQuoteIds();
      if (Array.isArray(cached) && cached.length) {
        setQuotes(cached.filter((item) => !deletedIds.has(item.id)));
      }
    } catch {}
  }, [readDeletedQuoteIds]);

  useEffect(() => {
    void localHistoryRecords().then(records=>setQuotes(current=>{const deleted=readDeletedQuoteIds();const map=new Map(current.map(q=>[q.id,q]));records.forEach(q=>{if(q.id.startsWith("LOCAL-")&&!deleted.has(q.id))map.set(q.id,q);});return Array.from(map.values());})).catch(()=>undefined);
    void refresh();
  }, [refresh,readDeletedQuoteIds]);

  useEffect(() => {
    persistQuoteCache(quotes);
  }, [persistQuoteCache, quotes]);


  // Use DFAB's website icon as both the sidebar brand source and browser tab icon.
  useEffect(() => {
    window.onbeforeunload = null;
    document.title = "DFAB AI Quotation";

    let icon = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
    if (!icon) {
      icon = document.createElement("link");
      icon.rel = "icon";
      document.head.appendChild(icon);
    }
    icon.href = "/dfab-logo.png";

    let apple = document.querySelector<HTMLLinkElement>('link[rel="apple-touch-icon"]');
    if (!apple) {
      apple = document.createElement("link");
      apple.rel = "apple-touch-icon";
      document.head.appendChild(apple);
    }
    apple.href = "/dfab-logo.png";
  }, []);

  const refreshWorkspaceDatasets = useCallback(async () => {
    try {
      setWorkspaceDatasets(await listWorkspaceDatasetSummaries());
    } catch {
      setWorkspaceDatasets([]);
    }
  }, []);

  useEffect(() => {
    void refreshWorkspaceDatasets();
  }, [refreshWorkspaceDatasets]);

  useEffect(() => {
    try {
      const savedDfm = JSON.parse(localStorage.getItem(DFM_HISTORY_KEY) || "[]") as DfmReport[];
      const savedBom = JSON.parse(localStorage.getItem(BOM_HISTORY_KEY) || "[]") as BomReport[];
      setDfmReports(savedDfm);
      setBomReports(savedBom);
      setSelectedDfmId(savedDfm.at(-1)?.id || "");
      setSelectedBomId(savedBom.at(-1)?.id || "");
    } catch {}
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      try { localStorage.setItem(DFM_HISTORY_KEY, JSON.stringify(dfmReports)); } catch {}
    }, 600);
    return () => window.clearTimeout(timer);
  }, [dfmReports]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      try { localStorage.setItem(BOM_HISTORY_KEY, JSON.stringify(bomReports)); } catch {}
    }, 600);
    return () => window.clearTimeout(timer);
  }, [bomReports]);

  const applyPersistedWorkflow = (
    saved: PersistedWorkflowDraft,
    restoreNavigation = true
  ) => {
    if (restoreNavigation) {
      setView(saved.view || "workflow");
      setStep(Math.min(4, Math.max(1, Number(saved.step || 1))));
    }

    setQuotationCategory(validQuotationCategory(saved.quotationCategory));

    // localStorage backup intentionally strips File/Blob objects.  Never let
    // those null placeholders crash Ongoing restore; IndexedDB still restores
    // the full File-backed workspace when available.
    const restoredBatchItems = (saved.batchItems || []).filter(
      (item): item is BatchWorkspace => Boolean(item && isBrowserFile((item as BatchWorkspace).file))
    );
    const restoredDrawingFiles = (saved.files?.length
      ? saved.files
      : restoredBatchItems.map((item) => item.file)
    ).filter(isBrowserFile);
    const restoredActiveWorkspace = restoredBatchItems.find((item) => item.id === saved.activeBatchId) || restoredBatchItems[0];
    const savedPrimaryFile = isBrowserFile(saved.file) ? saved.file : null;
    const restoredPrimaryFile = savedPrimaryFile || restoredActiveWorkspace?.file || restoredDrawingFiles[0] || null;

    setFile(restoredPrimaryFile);
    setFiles(restoredDrawingFiles.length ? restoredDrawingFiles : (restoredPrimaryFile ? [restoredPrimaryFile] : []));
    setBatchItems(restoredBatchItems);
    batchItemsRef.current = restoredBatchItems;
    setBatchFailures((saved.batchFailures || []).filter(
      (item): item is BatchFailure => Boolean(item && isBrowserFile((item as BatchFailure).file))
    ));
    setActiveBatchId(saved.activeBatchId || "");
    setQuoteMode(saved.quoteMode || "merge");
    setAnalysis(saved.analysis || null);
    setDrawing(saved.drawing || null);
    setRows(saved.rows || []);
    setSummary(saved.summary || emptySummary);
    setFinalPriceOverride(saved.finalPriceOverride ?? null);
    setCommercialAmountOverrides(
      saved.commercialAmountOverrides || {
        material_wastage: null,
        overhead: null,
        markup: null
      }
    );
    setCustomer(saved.customer || "");
    setModelFile(isBrowserFile(saved.modelFile) ? saved.modelFile : null);

    const cachedSourceFiles = (saved.sourceFiles || []).filter(isBrowserFile);
    const restoredSources =
      cachedSourceFiles.length
        ? cachedSourceFiles
        : [
            ...restoredDrawingFiles,
            ...(restoredPrimaryFile && !restoredDrawingFiles.some((item) => fileKey(item) === fileKey(restoredPrimaryFile)) ? [restoredPrimaryFile] : []),
            ...(isBrowserFile(saved.modelFile) ? [saved.modelFile] : [])
          ].filter(isBrowserFile);

    setSourceFiles(restoredSources);
    quotationPrimaryFileRef.current = restoredPrimaryFile;
    quotationModelFileRef.current = isBrowserFile(saved.modelFile) ? saved.modelFile : null;
    quotationSourceFilesRef.current = restoredSources;
    const restoredPreviewKey =
      saved.previewSourceKey
      || saved.activeSourceKey
      || (restoredSources[0] ? fileKey(restoredSources[0]) : "");
    const restoredPreviewFile =
      restoredSources.find((item) => fileKey(item) === restoredPreviewKey)
      || restoredPrimaryFile
      || (isBrowserFile(saved.modelFile) ? saved.modelFile : null);
    persistentPreviewFileRef.current = restoredPreviewFile;
    setPersistentPreviewFile(restoredPreviewFile);
    setPreviewSourceKey(restoredPreviewFile ? fileKey(restoredPreviewFile) : restoredPreviewKey);
    setActiveSourceKey(
      saved.activeSourceKey
      || (restoredSources[0] ? fileKey(restoredSources[0]) : "")
    );

    activeRemoteQuoteIdsRef.current = Array.isArray(saved.remoteQuoteIds) ? saved.remoteQuoteIds : [];
    setWorkspaceDatasetId(saved.datasetId || createWorkspaceDatasetId());
    setWorkspaceDatasetName(saved.datasetName || "Quotation Dataset");

    if (saved.dfmReports?.length) {
      setDfmReports(saved.dfmReports);
      setSelectedDfmId(saved.selectedDfmId || saved.dfmReports.at(-1)?.id || "");
    }
    if (saved.bomReports?.length) {
      setBomReports(saved.bomReports);
      setSelectedBomId(saved.selectedBomId || saved.bomReports.at(-1)?.id || "");
    }
  };

  // Restore the exact quotation workflow position and edited data after refresh/reopen.
  useEffect(() => {
    let cancelled = false;

    try {processEndedRef.current=localStorage.getItem(ENDED_WORKSPACE_KEY)==="1";}catch{}
    void loadWorkflowDraft()
      .then(async (saved) => saved || (processEndedRef.current ? null : await loadLatestWorkspaceDataset()))
      .then((saved) => {
        if (cancelled || !saved || saved.archived) return;

        processEndedRef.current=false;
        applyPersistedWorkflow(saved, true);

        if (saved.drawing || saved.analysis || saved.files?.length) {
          setMsg(
            `Workspace dataset restored at Step ${saved.step || 1}. Last auto-save: ${
              saved.savedAt ? new Date(saved.savedAt).toLocaleString() : "saved"
            }.`
          );
        }
      })
      .catch(() => {
        // IndexedDB can be blocked by browser privacy settings; app still works normally.
      })
      .finally(() => {
        if (!cancelled) setDraftHydrated(true);
      });

    return () => {
      cancelled = true;
    };
  }, []);

  // Auto-save the complete in-progress workflow, including the uploaded File objects.
  useEffect(() => {
    if (!draftHydrated || busy || processEndedRef.current || endingProcessRef.current) return;
    const snapshot = captureCurrentWorkflowSnapshot();
    if(!snapshot.drawing&&!snapshot.analysis&&!snapshot.file&&!snapshot.files.length&&!snapshot.sourceFiles?.length&&!snapshot.modelFile)return;
    try{localStorage.removeItem(ENDED_WORKSPACE_KEY);}catch{}
    snapshot.view = view;
    snapshot.step = Math.min(4, Math.max(1, Number(step || 1)));
    // Local durable writes start immediately on every committed edit; cloud writes remain coalesced.
    saveWorkspaceToDatabase(snapshot);
    void persistLocalWorkspace(snapshot).then(() => {
      setLocalDraftStates(current=>({...current,[snapshot.datasetId]:true}));
      void refreshWorkspaceDatasets();
    }).catch(error => {
      console.warn("Local workspace save failed", error);
      setLocalDraftStates(current=>({...current,[snapshot.datasetId]:false}));
      setMsg("Local autosave failed. Keep this tab open and retry saving before leaving.");
    });
  }, [
    draftHydrated,
    view,
    step,
    quotationCategory,
    file,
    files,
    batchItems,
    activeBatchId,
    quoteMode,
    analysis,
    drawing,
    rows,
    summary,
    finalPriceOverride,
    commercialAmountOverrides,
    customer,
    modelFile,
    sourceFiles,
    activeSourceKey,
    previewSourceKey,
    workspaceDatasetId,
    workspaceDatasetName,
    batchFailures,
    dfmReports,
    bomReports,
    selectedDfmId,
    selectedBomId,
    busy,
    refreshWorkspaceDatasets
  ]);

  // Browser Back follows normal in-app history without trapping the user.
  useEffect(() => {
    if (!draftHydrated || historyReadyRef.current) return;

    history.replaceState(
      { dfabApp: true, view, step, datasetId: workspaceDatasetId },
      "",
      window.location.href
    );
    historyReadyRef.current = true;
  }, [draftHydrated]);

  useEffect(() => {
    if (!draftHydrated || !historyReadyRef.current) return;

    if (restoringHistoryRef.current) {
      restoringHistoryRef.current = false;
      return;
    }

    history.pushState(
      { dfabApp: true, view, step, datasetId: workspaceDatasetId },
      "",
      window.location.href
    );
  }, [draftHydrated, view, step, workspaceDatasetId]);

  useEffect(() => {
    if (!draftHydrated) return;

    const onPopState = (event: PopStateEvent) => {
      const state = event.state as {
        dfabApp?: boolean;
        view?: View;
        step?: number;
        datasetId?: string;
      } | null;

      if (!state?.dfabApp) return;

      restoringHistoryRef.current = true;
      const targetView = state.view || "dashboard";
      const targetStep = Math.min(4, Math.max(1, Number(state.step || 1)));

      if (targetView === "workflow" && state.datasetId && state.datasetId !== workspaceDatasetId) {
        void loadWorkspaceDataset(state.datasetId)
          .then((saved) => {
            if (!saved || saved.archived || processEndedRef.current) {setView("quotes");return;}
            applyPersistedWorkflow(saved, false);setView(targetView);setStep(targetStep);
          }).catch(()=>setMsg("Could not restore the previous workspace."));
      } else {
        setView(targetView);
        setStep(targetStep);
      }
    };

    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [draftHydrated, workspaceDatasetId]);

  const resetOngoingQuotationState = (
    message = "Upload a drawing to begin."
  ) => {
    calculationVersionRef.current += 1;
    setView("workflow");
    setStep(1);
    setQuotationCategory("");
    setFile(null);
    setFiles([]);
    setBatchItems([]);
    batchItemsRef.current = [];
    setBatchFailures([]);
    setActiveBatchId("");
    setQuoteMode("merge");
    setAnalyzeProgress("");
    setTrainingPromptItems([]);
    setTrainingBusy(false);
    setModelFile(null);
    setSourceFiles([]);
    setActiveSourceKey("");
    setPreviewSourceKey("");
    quotationPrimaryFileRef.current = null;
    quotationModelFileRef.current = null;
    quotationSourceFilesRef.current = [];
    activeRemoteQuoteIdsRef.current = [];
    persistentPreviewFileRef.current = null;
    setPersistentPreviewFile(null);
    setUploadedFileStatus({});
    setShowDfmHistory(false);
    setShowBomHistory(false);
    setAnalysis(null);
    setDrawing(null);
    setRows([]);
    setSummary(emptySummary);
    setFinalPriceOverride(null);
    setCommercialAmountOverrides({
      material_wastage: null,
      overhead: null,
      markup: null
    });
    setWorkspaceDatasetId(createWorkspaceDatasetId());
    setWorkspaceDatasetName("Untitled Quotation Dataset");
    setRevisionSourceQuoteId("");
    setCustomer("");
    setMsg(message);
  };

  const captureCurrentWorkflowSnapshot = (): PersistedWorkflowDraft => {
    const effectiveFile = file || quotationPrimaryFileRef.current;
    const effectiveSources = sourceFiles.length ? sourceFiles : quotationSourceFilesRef.current;
    const effectiveModel = modelFile || quotationModelFileRef.current;
    const effectiveFiles = files.length
      ? files
      : effectiveSources.filter((selected) => !isVisualCadFormat(selected));
    const synchronizedAnalysis=analysis&&drawing?{...analysis,drawing,rows,summary:liveCostSummary}:analysis;
    const activeBatch = batchItemsRef.current.length
      ? batchItemsRef.current.map((item) =>
          item.id === activeBatchId && analysis && drawing
            ? { ...item, file: effectiveFile || item.file, analysis: synchronizedAnalysis || analysis, drawing, rows, summary: liveCostSummary, finalPriceOverride, commercialAmountOverrides }
            : item
        )
      : batchItems;

    return {
      view: "workflow",
      step: Math.min(4, Math.max(1, Number(step || 1))),
      quotationCategory,
      file: effectiveFile,
      files: effectiveFiles,
      batchItems: activeBatch,
      activeBatchId,
      quoteMode,
      analysis: synchronizedAnalysis,
      drawing,
      rows,
      summary: liveCostSummary,
      finalPriceOverride,
      commercialAmountOverrides,
      customer,
      modelFile: effectiveModel,
      sourceFiles: effectiveSources,
      activeSourceKey,
      previewSourceKey,
      remoteQuoteIds: activeRemoteQuoteIdsRef.current,
      datasetId: workspaceDatasetId,
      datasetName: workspaceDatasetName,
      batchFailures,
      dfmReports,
      bomReports,
      selectedDfmId,
      selectedBomId,
      savedAt: new Date().toISOString()
    };
  };

  const snapshotHasPreviewSource = (snapshot: PersistedWorkflowDraft | null | undefined) =>
    Boolean(
      snapshot
      && (
        isBrowserFile(snapshot.file)
        || isBrowserFile(snapshot.modelFile)
        || (snapshot.sourceFiles || []).some(isBrowserFile)
        || (snapshot.files || []).some(isBrowserFile)
        || (snapshot.batchItems || []).some((item) => Boolean(item && isBrowserFile(item.file)))
      )
    );

  const hydrateRemoteWorkspaceSession = async (
    session: api.WorkspaceSessionRecord
  ): Promise<PersistedWorkflowDraft | null> => {
    const payload = (session.payload || {}) as Record<string, any>;
    const refs = Array.isArray(payload.remoteFiles)
      ? payload.remoteFiles
      : (session.files || []).map((item) => ({ ...item }));
    if (!refs.length) return null;

    const restored = await Promise.all(refs.map(async (ref: Record<string, any>) => {
      try {
        const blob = await api.downloadWorkspaceFile(session.id, String(ref.id || ""));
        const file = new File([blob], String(ref.filename || "drawing.bin"), {
          type: String(ref.mime_type || blob.type || "application/octet-stream"),
          lastModified: Number(ref.lastModified || Date.now())
        });
        return { ref, file };
      } catch (error) {
        console.warn(`Could not restore workspace file ${String(ref.filename || ref.id || "")}`, error);
        return null;
      }
    }));
    const entries = restored.filter((item): item is { ref: Record<string, any>; file: File } => Boolean(item));
    if (!entries.length) return null;

    const byKey = new Map<string, File>();
    entries.forEach(({ ref, file }) => {
      const key = String(ref.sourceKey || `${file.name}::${file.size}::${file.lastModified}`);
      byKey.set(key, file);
    });
    const sourceFiles = entries.map((item) => item.file);
    const primaryKey = String(payload.primaryFileKey || "");
    const modelKey = String(payload.modelFileKey || "");
    const primaryFile = byKey.get(primaryKey) || sourceFiles.find((item) => !isVisualCadFormat(item)) || sourceFiles[0] || null;
    const modelFile = byKey.get(modelKey) || sourceFiles.find((item) => isVisualCadFormat(item)) || null;
    const rawBatch = Array.isArray(payload.batchItems) ? payload.batchItems : [];
    const batchItems = rawBatch.map((item: Record<string, any>) => {
      const batchFile = byKey.get(String(item.fileKey || "")) || primaryFile;
      return batchFile ? { ...item, file: batchFile } as BatchWorkspace : null;
    }).filter((item: BatchWorkspace | null): item is BatchWorkspace => Boolean(item));

    return {
      view: "workflow",
      step: Math.min(4, Math.max(1, Number(payload.step || 1))),
      quotationCategory: validQuotationCategory(payload.quotationCategory),
      file: primaryFile,
      files: sourceFiles.filter((item) => !isVisualCadFormat(item)),
      batchItems,
      activeBatchId: String(payload.activeBatchId || batchItems[0]?.id || ""),
      quoteMode: payload.quoteMode === "separate" ? "separate" : "merge",
      analysis: payload.analysis || batchItems[0]?.analysis || null,
      drawing: payload.drawing || batchItems[0]?.drawing || null,
      rows: Array.isArray(payload.rows) ? payload.rows : batchItems[0]?.rows || [],
      summary: payload.summary || batchItems[0]?.summary || emptySummary,
      finalPriceOverride: payload.finalPriceOverride ?? null,
      commercialAmountOverrides: payload.commercialAmountOverrides || { material_wastage: null, overhead: null, markup: null },
      customer: String(payload.customer || ""),
      modelFile,
      sourceFiles,
      activeSourceKey: String(payload.activeSourceKey || primaryKey || fileKey(primaryFile)),
      previewSourceKey: String(payload.previewSourceKey || payload.activeSourceKey || primaryKey || fileKey(primaryFile)),
      remoteFiles: refs,
      remoteQuoteIds: Array.isArray(payload.quoteIds) ? payload.quoteIds.map(String) : [],
      archived: payload.archived === true,
      datasetId: session.id,
      datasetName: String(session.name || payload.datasetName || "Quotation Dataset"),
      batchFailures: [],
      dfmReports: Array.isArray(payload.dfmReports) ? payload.dfmReports : [],
      bomReports: Array.isArray(payload.bomReports) ? payload.bomReports : [],
      selectedDfmId: String(payload.selectedDfmId || ""),
      selectedBomId: String(payload.selectedBomId || ""),
      savedAt: String(payload.savedAt || session.updated_at || new Date().toISOString())
    };
  };

  const loadRemoteWorkspaceById = async (datasetId: string) => {
    if (!datasetId) return null;
    try {
      const session = await api.getWorkspaceSession(datasetId);
      return await hydrateRemoteWorkspaceSession(session);
    } catch {
      return null;
    }
  };

  const loadRemoteWorkspaceForQuote = async (quoteId: string) => {
    if (!quoteId) return null;
    try {
      const sessions = await api.listWorkspaceSessions();
      const match = sessions.find((session) => {
        const ids = Array.isArray(session.payload?.quoteIds) ? session.payload.quoteIds.map(String) : [];
        return ids.includes(quoteId);
      });
      return match ? await hydrateRemoteWorkspaceSession(match) : null;
    } catch {
      return null;
    }
  };

  const restorePreviewSourcesFromDataset = async (
    snapshot: PersistedWorkflowDraft
  ): Promise<PersistedWorkflowDraft> => {
    if (snapshotHasPreviewSource(snapshot)) return snapshot;

    if (snapshot.datasetId) {
      const datasetSnapshot = await loadWorkspaceDataset(snapshot.datasetId).catch(() => null);
      if (snapshotHasPreviewSource(datasetSnapshot)) {
        return {
          ...snapshot,
          file: isBrowserFile(datasetSnapshot?.file) ? datasetSnapshot!.file : snapshot.file,
          files: (datasetSnapshot?.files || []).filter(isBrowserFile),
          modelFile: isBrowserFile(datasetSnapshot?.modelFile) ? datasetSnapshot!.modelFile : snapshot.modelFile,
          sourceFiles: (datasetSnapshot?.sourceFiles || []).filter(isBrowserFile),
          activeSourceKey: snapshot.activeSourceKey || datasetSnapshot?.activeSourceKey || "",
          previewSourceKey: snapshot.previewSourceKey || datasetSnapshot?.previewSourceKey || snapshot.activeSourceKey || datasetSnapshot?.activeSourceKey || "",
          batchItems: snapshot.batchItems?.length ? snapshot.batchItems : (datasetSnapshot?.batchItems || [])
        };
      }

      const remoteSnapshot = await loadRemoteWorkspaceById(snapshot.datasetId);
      if (snapshotHasPreviewSource(remoteSnapshot)) {
        return { ...remoteSnapshot!, ...snapshot, file: remoteSnapshot!.file, files: remoteSnapshot!.files,
          modelFile: remoteSnapshot!.modelFile, sourceFiles: remoteSnapshot!.sourceFiles,
          batchItems: remoteSnapshot!.batchItems, activeSourceKey: snapshot.activeSourceKey || remoteSnapshot!.activeSourceKey,
          previewSourceKey: snapshot.previewSourceKey || remoteSnapshot!.previewSourceKey || snapshot.activeSourceKey || remoteSnapshot!.activeSourceKey,
          remoteFiles: remoteSnapshot!.remoteFiles,
          remoteQuoteIds: snapshot.remoteQuoteIds?.length ? snapshot.remoteQuoteIds : remoteSnapshot!.remoteQuoteIds };
      }
    }

    return snapshot;
  };

  const deleteOngoingQuotation = async (
    message = "Process ended. Quotation moved to History.",
    saveAsDraft = true
  ) => {
    if (busy || endingProcessRef.current) return;
    if (!drawing && !analysis && !file && !files.length && !sourceFiles.length && !batchItemsRef.current.length) {
      setMsg("No active quotation to end."); return;
    }
    endingProcessRef.current = true;
    setBusy(true);
    const oldDatasetId = workspaceDatasetId;
    const previousDraftIds=activeRemoteQuoteIdsRef.current.filter(id=>!id.startsWith("LOCAL-"));
    const previousLocalIds=activeRemoteQuoteIdsRef.current.filter(id=>id.startsWith("LOCAL-"));
    const draftItems = saveAsDraft ? currentBatchPayload() : [];
    const snapshot = {...captureCurrentWorkflowSnapshot(), archived: true};
    const status = "Draft / Ended";
    const now = new Date().toISOString();
    const id = `LOCAL-END-${crypto.randomUUID()}`;
    // One history record for a merged quotation; separate quotations retain their own records.
    const merged = draftItems.length > 1 && quoteMode === "merge";
    const localDrafts: QuoteRecord[] = (merged ? draftItems.slice(0,1) : draftItems).map((item,index)=>({
      id: `${id}-${index+1}`, created_at: now, updated_at: now,
      name: merged ? `Merged ${draftItems.length} drawings` : item.drawing.drawing_no || item.drawing.description || `Draft ${index+1}`,
      customer, drawing_no: merged ? `${draftItems.length} DRAWINGS` : item.drawing.drawing_no || "",
      revision: merged ? "MULTI" : item.drawing.revision || "", description: item.drawing.description || "",
      selling_price: merged ? draftItems.reduce((sum,x)=>sum+Number(x.summary.selling_price||0),0) : Number(item.summary.selling_price||0),
      status, drawing: item.drawing, rows: item.rows, summary: item.summary
    }));
    if (saveAsDraft && !localDrafts.length) localDrafts.push({id,created_at:now,updated_at:now,name:file?.name||"Unanalyzed drawing",customer,drawing_no:"",revision:"",description:"",selling_price:0,status});
    const localIds = localDrafts.map(q=>q.id);
    snapshot.remoteQuoteIds=localIds;
    try {
      // Commit history snapshots and remove the active draft in the same transaction.
      await persistLocalWorkspace(snapshot, localDrafts);
      const cached = [...localDrafts,...quotes.filter(q=>!localIds.includes(q.id)&&!previousLocalIds.includes(q.id))];
      persistQuoteCache(cached);
      setQuotes(cached);
      for(const oldId of previousLocalIds) await writeLocalHistoryRecord(oldId,undefined,true).catch(()=>undefined);
    } catch (error) {
      setMsg(`Could not safely archive the quotation. Current work retained: ${error instanceof Error ? error.message : "storage unavailable"}`);
      endingProcessRef.current=false;setBusy(false);return;
    }
    processEndedRef.current=true;
    artifactLifecycleRef.current+=1;
    try {localStorage.setItem(ENDED_WORKSPACE_KEY,"1");localStorage.removeItem(LAST_DRAFT_QUOTE_KEY);localStorage.removeItem(SUSPENDED_ONGOING_BACKUP_KEY);}catch{}
    resetOngoingQuotationState(message);
    if(saveAsDraft)setView("quotes");
    setSelectedDfmId("");setSelectedBomId("");setDfmJobs({});setBomJobs({});
    await remoteWorkspaceSaveQueueRef.current?.cancel(oldDatasetId);
    // Keep the archived source and all engineering evidence for explicit History reopen.
    if(!saveAsDraft){
      void api.deleteWorkspaceSession(oldDatasetId).catch(()=>undefined);
      void deleteWorkspaceDataset(oldDatasetId).catch(()=>undefined);
      endingProcessRef.current=false;setBusy(false);void refreshWorkspaceDatasets();return;
    }
    saveWorkspaceToDatabase(snapshot,localIds);
    try {
      if (draftItems.length) {
        const replacementIds=previousDraftIds.length===(merged?1:draftItems.length)?previousDraftIds:[];
        const serverDrafts = draftItems.length===1 ? [await api.saveQuote({customer,drawing:draftItems[0].drawing,rows:draftItems[0].rows,summary:draftItems[0].summary,status,draft_id:replacementIds[0]||undefined})] : (await api.saveBatchQuote(customer,quoteMode,draftItems,status,replacementIds)).records;
        const serverIds=serverDrafts.map(q=>q.id);
        await Promise.all(serverIds.map(qid=>saveHistoryDraftSnapshot(qid,{...snapshot,remoteQuoteIds:serverIds})));
        saveWorkspaceToDatabase({...snapshot,remoteQuoteIds:serverIds},serverIds);
        setQuotes(current=>{const next=[...serverDrafts,...current.filter(q=>!localIds.includes(q.id)&&!serverIds.includes(q.id))];persistQuoteCache(next);return next;});
        await Promise.allSettled(localIds.map(id=>writeLocalHistoryRecord(id,undefined,true)));
        setMsg(message);
      } else setMsg("Process ended. Uploaded sources retained in local History.");
    } catch (error) {
      console.warn("End Process cloud save failed",error);
      setMsg("Process ended. Saved on this device in History; cloud save could not be confirmed.");
    } finally {
      setView("quotes");endingProcessRef.current=false;setBusy(false);void refreshWorkspaceDatasets();
    }
  };

  const forceFreshUploadPage = (message: string) => {
    // New Quotation must always land on the upload screen. Keep autosave from
    // re-applying the previous navigation while the reset is committing.
    restoringOngoingRef.current = true;
    resetOngoingQuotationState(message);
    setView("workflow");
    setStep(1);

    if (typeof window !== "undefined") {
      window.requestAnimationFrame(() => {
        setView("workflow");
        setStep(1);
        window.scrollTo({ top: 0, left: 0, behavior: "auto" });
        window.requestAnimationFrame(() => {
          restoringOngoingRef.current = false;
        });
      });
    } else {
      restoringOngoingRef.current = false;
    }
  };

  const newQuote = async () => {
    if (busy) {setMsg("Wait for the active drawing analysis to finish before starting another quotation.");return;}
    const hasWork = Boolean(
      drawing
      || analysis
      || file
      || files.length
      || sourceFiles.length
      || rows.length
      || batchItemsRef.current.length
    );

    if (!hasWork) {
      processEndedRef.current = false;
      forceFreshUploadPage("New quotation ready. Upload a drawing to begin.");
      return;
    }

    const draftSnapshot = captureCurrentWorkflowSnapshot();
    const draftItems = currentBatchPayload();
    // A Draft must retain its original source File(s) for its entire lifecycle.
    // Keep the dataset copy even after starting another quotation so Continue Draft
    // can rebuild the STEP/PDF/image preview without asking for a re-upload.
    void saveWorkspaceDataset(draftSnapshot).catch((error) => {
      console.warn("Draft workspace preview backup skipped", error);
    });

    // A quotation resumed from Ongoing/History is already a Draft. New Quotation
    // must never be blocked just because the restored snapshot has no live batch
    // payload/File objects. Refresh that existing Draft snapshot best-effort, then
    // always open a clean Step 1 upload workspace.
    if (!draftItems.length) {
      let resumedDraftId = "";
      try { resumedDraftId = localStorage.getItem(LAST_DRAFT_QUOTE_KEY) || ""; } catch {}

      if (resumedDraftId) {
        void saveHistoryDraftSnapshot(resumedDraftId, draftSnapshot).catch((error) => {
          console.warn("Resumed Draft snapshot refresh skipped", error);
        });
      }

      processEndedRef.current = false;
      forceFreshUploadPage(
        "New quotation ready. Previous Draft remains available from Ongoing / Quotation History."
      );

      void clearWorkflowDraft().finally(() => { void refreshWorkspaceDatasets(); });
      return;
    }

    const now = new Date().toISOString();
    const localDrafts: QuoteRecord[] = draftItems.map((item, index) => ({
      id: `LOCAL-DRAFT-${Date.now()}${draftItems.length > 1 ? `-${index + 1}` : ""}`,
      created_at: now,
      updated_at: now,
      name: item.drawing.description || item.drawing.drawing_no || `Draft ${index + 1}`,
      customer,
      drawing_no: item.drawing.drawing_no || "",
      revision: item.drawing.revision || "",
      description: item.drawing.description || "",
      selling_price: Number(item.summary.selling_price || 0),
      status: "Draft / Incomplete",
      drawing: item.drawing,
      rows: item.rows,
      summary: item.summary
    }));
    const localIds = localDrafts.map((quote) => quote.id);

    // Save locally FIRST. This is the source that makes New Quotation immediate
    // and guarantees the diamond/History can resume even if FastAPI is slow/offline.
    setQuotes((current) => {
      const next = [...localDrafts, ...current].sort((a, b) =>
        new Date(b.updated_at || b.created_at || 0).getTime()
        - new Date(a.updated_at || a.created_at || 0).getTime()
      );
      persistQuoteCache(next);
      return next;
    });

    const snapshotResults = await Promise.allSettled(
      localIds.map((quoteId) => saveHistoryDraftSnapshot(quoteId, draftSnapshot))
    );
    const snapshotSaved = snapshotResults.some((result) => result.status === "fulfilled");
    if (!snapshotSaved) {
      // The Draft row is already preserved in local History. Do not trap the user
      // in the current quotation if IndexedDB preview caching is unavailable.
      console.warn("Draft preview/state cache was unavailable; opening New Quotation with History Draft preserved.");
    }

    try { localStorage.setItem(LAST_DRAFT_QUOTE_KEY, localIds[localIds.length - 1]); } catch {}
    saveWorkspaceToDatabase(draftSnapshot, localIds);

    processEndedRef.current = false;
    forceFreshUploadPage(
      "New quotation ready. Previous quotation saved as Draft / Incomplete. Use the diamond to continue that last Draft."
    );

    void clearWorkflowDraft().finally(() => { void refreshWorkspaceDatasets(); });

    // Sync the already-safe local Draft to FastAPI in the background. On success
    // replace the temporary local record with the server History record and copy
    // the exact preview/source snapshot to the server draft ID.
    void (async () => {
      try {
        let serverDrafts: QuoteRecord[] = [];
        if (draftItems.length === 1) {
          const item = draftItems[0];
          serverDrafts = [await api.saveQuote({
            customer,
            drawing: item.drawing,
            rows: item.rows,
            summary: item.summary,
            status: "Draft / Incomplete"
          })];
        } else {
          const saved = await api.saveBatchQuote(customer, quoteMode, draftItems, "Draft / Incomplete");
          serverDrafts = saved.records;
        }

        const deletedLocal = readDeletedQuoteIds();
        const discardedServerIds = serverDrafts.filter((_, index) => serverDrafts.length === localIds.length
          ? deletedLocal.has(localIds[index]) : localIds.every(id => deletedLocal.has(id))).map(q => q.id);
        if (discardedServerIds.length) {
          try {
            for (let i=0;i<discardedServerIds.length;i+=100) await api.deleteQuotes(discardedServerIds.slice(i,i+100));
            serverDrafts = serverDrafts.filter(q => !discardedServerIds.includes(q.id));
          } catch (error) {
            setMsg("A draft finished syncing during deletion. Its cloud deletion failed; retry in History.");
          }
        }
        const serverIds = serverDrafts.map((quote) => quote.id).filter(Boolean);
        await Promise.allSettled(serverIds.map((quoteId) => saveHistoryDraftSnapshot(quoteId, draftSnapshot)));
        await Promise.allSettled(localIds.map(id => writeLocalHistoryRecord(id, undefined, true)));
        if (serverIds.length) saveWorkspaceToDatabase({ ...draftSnapshot, remoteQuoteIds: serverIds }, serverIds);

        setQuotes((current) => {
          const serverIdSet = new Set(serverIds);
          const next = [
            ...serverDrafts,
            ...current.filter((quote) => !localIds.includes(quote.id) && !serverIdSet.has(quote.id))
          ].sort((a, b) =>
            new Date(b.updated_at || b.created_at || 0).getTime()
            - new Date(a.updated_at || a.created_at || 0).getTime()
          );
          persistQuoteCache(next);
          return next;
        });

        if (serverIds.length) {
          try { localStorage.setItem(LAST_DRAFT_QUOTE_KEY, serverIds[serverIds.length - 1]); } catch {}
        }
      } catch (error) {
        console.warn("Draft backend sync deferred; local Draft remains available", error);
      }
    })();
  };

  const resumeWorkingQuotation = async () => {
    if (busy) return;
    if (processEndedRef.current) {setView("quotes");setMsg("Process ended. Open a quotation explicitly from History.");return;}
    try {
      const latest = await api.getQuotes().catch(() => null);
      const mergedQuotes = new Map<string, QuoteRecord>();
      quotes.forEach((quote) => { if (latest === null || quote.id.startsWith("LOCAL-")) mergedQuotes.set(quote.id, quote); });
      (latest || []).forEach((quote) => mergedQuotes.set(quote.id, quote));
      const availableQuotes = Array.from(mergedQuotes.values());
      const deleted = readDeletedQuoteIds();
      const draftQuotes = availableQuotes
        .filter((quote) => !deleted.has(quote.id) && String(quote.status || "").toLowerCase().includes("draft") && !String(quote.status || "").toLowerCase().includes("ended"))
        .sort((a, b) =>
          new Date(b.updated_at || b.created_at || 0).getTime()
          - new Date(a.updated_at || a.created_at || 0).getTime()
        );

      let preferredId = "";
      try { preferredId = localStorage.getItem(LAST_DRAFT_QUOTE_KEY) || ""; } catch {}
      const latestDraft = draftQuotes.find((quote) => quote.id === preferredId) || draftQuotes[0] || null;

      if (!latestDraft) {
        setView("workflow");
        setStep(1);
        setMsg("No Draft / Incomplete quotation is available to continue.");
        return;
      }

      const exactSnapshot = await loadHistoryDraftSnapshot(latestDraft.id).catch(() => null);
      const remoteSnapshot = exactSnapshot
        ? null
        : await loadRemoteWorkspaceForQuote(latestDraft.id);
      if (exactSnapshot || remoteSnapshot) {
        const restoredSnapshot = await restorePreviewSourcesFromDataset(exactSnapshot || remoteSnapshot!);
        const resumableSnapshot = {
          ...restoredSnapshot,
          remoteQuoteIds: Array.from(new Set([...(restoredSnapshot.remoteQuoteIds || []), latestDraft.id]))
        };
        restoringOngoingRef.current = true;
        applyPersistedWorkflow(resumableSnapshot, false);
        const resumeStep = Math.min(4, Math.max(1, Number(resumableSnapshot.step || 1)));
        setView("workflow");
        setStep(resumeStep);
        setRevisionSourceQuoteId("");
        processEndedRef.current = false;
        await saveWorkflowDraft({ ...resumableSnapshot, view: "workflow", step: resumeStep, savedAt: new Date().toISOString() }).catch(() => undefined);
        if (snapshotHasPreviewSource(resumableSnapshot)) {
          await saveHistoryDraftSnapshot(latestDraft.id, resumableSnapshot).catch(() => undefined);
        }
        saveWorkspaceToDatabase({ ...resumableSnapshot, remoteQuoteIds: [latestDraft.id] }, [latestDraft.id]);
        window.setTimeout(() => { restoringOngoingRef.current = false; }, 350);
        setMsg(`Draft ${latestDraft.id} continued from the same saved step.`);
        return;
      }

      // Older drafts may not have a local File-backed snapshot. Continue their
      // saved quotation data exactly like Quotation History does.
      await editSavedQuote(latestDraft);
    } catch (error) {
      setMsg(error instanceof Error ? `Could not continue the last Draft: ${error.message}` : "Could not continue the last Draft.");
    }
  };

  const removeUploadedSource = (selected: File) => {
    const removedKey = fileKey(selected);
    const currentWorkspaces = snapshotActiveBatch();
    const removedWorkspace = currentWorkspaces.find(
      (item) => fileKey(item.file) === removedKey
    );
    const removedHash = removedWorkspace?.analysis.file_hash || "";

    const remainingSources = allSourceFiles.filter(
      (item) => fileKey(item) !== removedKey
    );
    if (previewSourceKey === removedKey || fileKey(persistentPreviewFileRef.current) === removedKey) {
      const nextPreview = remainingSources[0] || null;
      const nextPreviewKey = nextPreview ? fileKey(nextPreview) : "";
      persistentPreviewFileRef.current = nextPreview;
      setPersistentPreviewFile(nextPreview);
      setPreviewSourceKey(nextPreviewKey);
    }
    const remainingDrawings = files.filter(
      (item) => fileKey(item) !== removedKey
    );
    const remainingWorkspaces = currentWorkspaces.filter(
      (item) => fileKey(item.file) !== removedKey
    );

    setSourceFiles(remainingSources);
    setFiles(remainingDrawings);
    replaceBatchItems(remainingWorkspaces);
    setBatchFailures((current) =>
      current.filter((item) => fileKey(item.file) !== removedKey)
    );

    setUploadedFileStatus((current) => {
      const next = { ...current };
      delete next[removedKey];
      return next;
    });

    if (removedHash) {
      setDfmReports((current) =>
        current.filter((item) => item.file_hash !== removedHash)
      );
      setBomReports((current) =>
        current.filter((item) => item.file_hash !== removedHash)
      );
    }

    const remainingModels = remainingSources.filter((item) => isModelSource(item));
    const remainingPrimary = remainingDrawings[0] || null;
    setModelFile(remainingModels.at(-1) || null);
    quotationSourceFilesRef.current = remainingSources;
    quotationPrimaryFileRef.current = remainingPrimary;
    quotationModelFileRef.current = remainingModels.at(-1) || null;

    if (activeSourceKey === removedKey || activeBatchId === removedWorkspace?.id) {
      const nextWorkspace = remainingWorkspaces[0] || null;
      const nextSource = nextWorkspace?.file || remainingSources[0] || null;

      setActiveSourceKey(nextSource ? fileKey(nextSource) : "");

      if (nextWorkspace) {
        setActiveBatchId(nextWorkspace.id);
        setFile(nextWorkspace.file);
        setAnalysis(nextWorkspace.analysis);
        setDrawing(nextWorkspace.drawing);
        setRows(nextWorkspace.rows);
        setSummary(nextWorkspace.summary);
        setFinalPriceOverride(nextWorkspace.finalPriceOverride ?? null);
        setCommercialAmountOverrides(nextWorkspace.commercialAmountOverrides || {material_wastage:null,overhead:null,markup:null});
      } else {
        setActiveBatchId("");
        setFile(remainingDrawings[0] || null);
        setAnalysis(null);
        setDrawing(null);
        setRows([]);
        setSummary(emptySummary);
        setStep(1);
      }
    } else if (file && fileKey(file) === removedKey) {
      setFile(remainingDrawings[0] || null);
    }

    if (remainingSources.length === 0) {
      void deleteOngoingQuotation(
        "Quotation ended. Upload a file to start a new quotation.",
        false
      );
      return;
    }

    setMsg(`${selected.name} removed from this quotation.`);
  };

  const replaceBatchItems = (items: BatchWorkspace[]) => {
    batchItemsRef.current = items;
    setBatchItems(items);
  };

  const snapshotActiveBatch = () => {
    if (!activeBatchId || !analysis || !drawing) {
      return batchItemsRef.current;
    }

    const next = batchItemsRef.current.map((item) =>
      item.id === activeBatchId
        ? {
            ...item,
            file: file || item.file,
            analysis,
            drawing,
            rows,
            summary: liveCostSummary, finalPriceOverride, commercialAmountOverrides
          }
        : item
    );

    replaceBatchItems(next);
    return next;
  };

  const selectBatchDrawing = (id: string) => {
    const current = snapshotActiveBatch();
    const target = current.find((item) => item.id === id);

    if (!target) return;

    calculationVersionRef.current += 1;
    setActiveBatchId(target.id);
    setActiveSourceKey(fileKey(target.file));
    setPreviewSourceKey(fileKey(target.file));
    setFile(target.file);
    setAnalysis(target.analysis);
    setDrawing(target.drawing);
    setRows(target.rows);
    setSummary(target.summary);
    setFinalPriceOverride(target.finalPriceOverride ?? null);
    setCommercialAmountOverrides(target.commercialAmountOverrides || {material_wastage:null,overhead:null,markup:null});
    setMsg(`Showing drawing ${target.drawing.drawing_no || target.file.name}.`);
  };

  const releaseDrawing = (value:DrawingDetails,raw?:AIExtraction|null):DrawingDetails => ({...value,quotation_scope:raw?.quotation_scope||scopes[0],manufacturing_category:categoryOf(raw),weight_basis:reviewWeights(raw,value,categoryOf(raw)).conflict&&!raw?.manual_review_fields?.weight_kg?"Conflicting weight — review required":reviewWeights(raw,value,categoryOf(raw)).source});

  const currentBatchPayload = (): BatchQuoteItem[] => {
    const source = batchItemsRef.current.length
      ? batchItemsRef.current
      : batchItems;

    if (source.length > 0) {
      return source.map((item) => {
        const active =
          item.id === activeBatchId &&
          analysis &&
          drawing
            ? {
                ...item,
                file: file || item.file,
                analysis,
                drawing,
                rows,
                summary: liveCostSummary
              }
            : item;

        return {
          drawing: releaseDrawing(active.drawing,active.analysis.ai_raw),
          rows: active.rows,
          summary: active.summary
        };
      });
    }

    if (drawing) {
      return [{ drawing:releaseDrawing(drawing,analysis?.ai_raw), rows, summary: liveCostSummary }];
    }

    return [];
  };

  const quotationMaterialIssue = (items=currentBatchPayload()) => {
    for(const item of items){
      const issue=materialReleaseIssue(item.drawing,item.rows,item.drawing.manufacturing_category||'Review Required',item.drawing.quotation_scope||scopes[0]);
      const processIssue=processReleaseIssue(item.rows,item.drawing.manufacturing_category||'Review Required',item.drawing.quotation_scope||scopes[0]);
      if(issue||processIssue)return `${item.drawing.drawing_no||item.drawing.description||'Drawing'}: ${issue||processIssue}`;
    }
    return '';
  };

  const isBrowserFile = (value: unknown): value is File =>
    typeof File !== "undefined" && value instanceof File;

  const fileKey = (value: File | null | undefined) =>
    value ? `${value.name}::${value.size}::${value.lastModified}` : "";

  const wait = (milliseconds: number) =>
    new Promise((resolve) => window.setTimeout(resolve, milliseconds));

  const acceptParallelArtifacts = (workspace: BatchWorkspace) => {
    const key = workspace.analysis.file_hash || workspace.id;
    const lifecycle = artifactLifecycleRef.current;
    const version = categoryArtifactVersionRef.current[key] || 0;
    const embeddedDfm = workspace.analysis.dfm;
    const embeddedBom = workspace.analysis.bom;

    if (embeddedDfm) {
      setDfmReports((current) => [
        ...current.filter((item) => item.file_hash !== embeddedDfm.file_hash),
        embeddedDfm
      ]);
      setSelectedDfmId(embeddedDfm.id);
      setDfmJobs((current) => ({
        ...current,
        [key]:
          embeddedDfm.status === "ATTENTION"
            ? "attention"
            : embeddedDfm.status === "REVIEW"
              ? "review"
              : "ready"
      }));
    } else {
      setDfmJobs((current) => ({ ...current, [key]: "processing" }));
      void api.generateDfm({
        fileHash: workspace.analysis.file_hash,
        filename: workspace.file.name,
        drawing: workspace.drawing,
        rows: workspace.rows,
        aiRaw: workspace.analysis.ai_raw || {}
      }).then((report) => {
        if (artifactLifecycleRef.current !== lifecycle || (categoryArtifactVersionRef.current[key] || 0) !== version) return;
        setDfmReports((current) => [
          ...current.filter((item) => item.file_hash !== report.file_hash),
          report
        ]);
        setSelectedDfmId(report.id);
        setDfmJobs((current) => ({ ...current, [key]: "ready" }));
      }).catch(() => {
        if (artifactLifecycleRef.current !== lifecycle || (categoryArtifactVersionRef.current[key] || 0) !== version) return;
        setDfmJobs((current) => ({ ...current, [key]: "failed" }));
      });
    }

    if (embeddedBom) {
      setBomReports((current) => [
        ...current.filter((item) => item.file_hash !== embeddedBom.file_hash),
        embeddedBom
      ]);
      setSelectedBomId(embeddedBom.id);
      setBomJobs((current) => ({ ...current, [key]: "ready" }));
    } else {
      setBomJobs((current) => ({ ...current, [key]: "processing" }));
      void api.generateBom({
        fileHash: workspace.analysis.file_hash,
        filename: workspace.file.name,
        drawing: workspace.drawing,
        rows: workspace.rows,
        aiRaw: workspace.analysis.ai_raw || {}
      }).then((report) => {
        if (artifactLifecycleRef.current !== lifecycle || (categoryArtifactVersionRef.current[key] || 0) !== version) return;
        setBomReports((current) => [
          ...current.filter((item) => item.file_hash !== report.file_hash),
          report
        ]);
        setSelectedBomId(report.id);
        setBomJobs((current) => ({ ...current, [key]: "ready" }));
      }).catch(() => {
        if (artifactLifecycleRef.current !== lifecycle || (categoryArtifactVersionRef.current[key] || 0) !== version) return;
        setBomJobs((current) => ({ ...current, [key]: "failed" }));
      });
    }
  };


  const createClientPredictedAnalysis = (selected: File, reason: string): AnalysisResponse => {
    const extension = selected.name.split(".").pop()?.toUpperCase() || "FILE";
    const stem = selected.name.replace(/\.[^.]+$/, "") || "Predicted Drawing";
    const likelyProcess = isModelSource(selected)
      ? "General Machining"
      : ["DXF", "DWG"].includes(extension)
        ? "Laser Cutting"
        : "Inspection & Handling";
    const drawing: DrawingDetails = {
      drawing_no: stem.slice(0, 120),
      revision: "",
      description: `${stem} — Predicted / Review Required`,
      material: "Predicted / Review Required",
      thickness_mm: 0,
      weight_kg: 0,
      quantity: 1,
      notes: [
        "PREDICTED / REVIEW REQUIRED: automatic extraction could not fully resolve this source.",
        "All values are editable before quotation release.",
        reason
      ]
    };
    const rows: CostRow[] = [{
      id: `predicted-review-${Date.now()}`,
      category: "PROCESS",
      item: likelyProcess,
      drawingQty: `${extension} source · engineer review required`,
      costingQty: 1,
      unit: "job",
      rate: 0,
      cost: 0,
      confidence: "Assumed",
      rateId: null,
      rateSource: "Predicted / Review Required",
      criticalScore: 90
    }];
    return {
      extraction_id: `CLIENT-FALLBACK-${Date.now()}`,
      file_hash: `client-${selected.name}-${selected.size}-${selected.lastModified}`,
      learning_source: "independent_fallback",
      extraction_warnings: [reason, "Predicted / Review Required"],
      drawing,
      rows,
      summary: { ...emptySummary },
      source_type: isModelSource(selected) ? "cad" : "drawing",
      source_format: extension,
      ai_raw: {
        drawing_no: drawing.drawing_no,
        revision: "",
        description: drawing.description,
        material: { family: "Predicted / Review Required", grade: "", specification: "" },
        thickness_mm: 0,
        weight_kg: 0,
        product_quantity: 1,
        dimensions: [],
        holes: [],
        threads: [],
        chamfers: [],
        bends: [],
        studs: [],
        welds: [],
        surface_finish: [],
        manufacturing_processes: [{ process: likelyProcess, reason: "Predicted fallback", confidence: 20 }],
        notes: drawing.notes,
        prediction_status: "predicted_review_required",
        missing_or_uncertain: ["Review all engineering and costing fields before release."]
      } as AIExtraction
    };
  };

  const analyzeSourceResilient = async (selected: File, forceAI = false): Promise<AnalysisResponse> => {
    let primaryReason = "Primary analysis did not return a usable result.";
    try {
      if (isModelSource(selected)) {
        const extension = selected.name.split(".").pop()?.toLowerCase() || "";
        if (["step", "stp", "iges", "igs"].includes(extension)) {
          const cadSummary = await inspectCadFile(selected).catch(() => null);
          try {
            return await api.analyzeCadFile(selected, cadSummary);
          } catch {
            // Preserve the already-working browser geometry route as a fallback.
            if (!cadSummary || cadSummary.parser_status !== "parsed") throw new Error("STEP geometry could not be parsed by either CAD engine.");
            return await api.analyzeCad(cadSummary);
          }
        }
        return await api.analyzeCad(await inspectCadFile(selected));
      }
      return await api.analyzeDrawing(selected, forceAI);
    } catch (error) {
      primaryReason = error instanceof Error ? error.message : primaryReason;
    }

    try {
      return await api.analyzeFallback(selected, primaryReason);
    } catch (fallbackError) {
      const fallbackReason = fallbackError instanceof Error
        ? `${primaryReason}; fallback service: ${fallbackError.message}`
        : primaryReason;
      // Network failure is not a completed drawing analysis. Do not silently
      // persist fabricated, empty engineering data as a successful extraction.
      // Existing Retry Failed action can recover once Render is reachable.
      const networkFailure = /failed to fetch|networkerror|load failed|\b(502|503|504)\b/i;
      const fallbackUnavailable = fallbackError instanceof TypeError ||
        (fallbackError instanceof Error && networkFailure.test(fallbackError.message));
      if (networkFailure.test(primaryReason) && fallbackUnavailable) {
        throw new Error("Analysis service is temporarily unreachable. Your uploaded drawing is preserved; use Retry Failed to analyze it after the service recovers.");
      }
      return createClientPredictedAnalysis(selected, fallbackReason);
    }
  };

  const validateCategoryResult = (result: AnalysisResponse): AnalysisResponse => {
    const detected = categoryOf(result.ai_raw);
    const mismatch = categoryMismatch(quotationCategory, detected);
    if (mismatch) throw new Error(mismatch);
    if (quotationCategory && !validQuotationCategory(detected)) {
      return {...result, ai_raw: {...result.ai_raw, manufacturing_category: "Review Required"}};
    }
    return result;
  };

  // Build material defaults for every newly analyzed drawing, including drawings
  // that the operator never opens individually in a multi-drawing quotation.
  const initializeQuotationMaterial = (result: AnalysisResponse): AnalysisResponse => {
    let raw=normalizeSingleSolidParts(result.ai_raw||{});
    if(!raw.review_saved&&!raw.review_draft_edited&&raw.material_source!=="filename_review_required")result={...result,drawing:{...result.drawing,material:resolvedDrawingMaterial(raw.material,result.drawing.material)}};
    const category=categoryOf(raw), scope=raw.quotation_scope||scopes[0];
    if(!raw.review_saved&&!raw.review_draft_edited){
      raw=refreshCategoryPredictions(cleanExtractedFeatures(raw),result.drawing);
      const thickness=simpleReviewThickness(raw,result.drawing,category);
      const weight=reviewWeights(raw,{...result.drawing,thickness_mm:thickness},category);
      raw={...raw,weight_kg:weight.effective||null,weight_source:weight.source==="Drawing stated"?"drawing_stated":weight.source==="Predicted / CAD"?(raw.weight_source==="cad_solid_volume"?"cad_solid_volume":"geometry_prediction"):weight.candidate?"detected_unverified":raw.weight_source};
      result={...result,ai_raw:raw,drawing:{...result.drawing,thickness_mm:thickness,weight_kg:weight.effective}};
    }
    let nextRows=repairMissingMaterialQuantity(result.rows||[],raw,result.drawing,category,scope);
    if(!raw.review_saved&&!raw.review_draft_edited&&category!=="Review Required"&&category!=="Standard Components"&&scope===scopes[0]&&(!nextRows.some(row=>row.category==="MATERIAL"&&row.costingQty>0)||Object.values(raw.stock_role_measurements||{}).some(role=>role.formula==="inverse_geometry"))) {
      nextRows=reviewedMaterialRows(nextRows,raw,result.drawing,category,scope,rates,stockDensity(result.drawing.material));
    }
    if(!raw.review_saved&&!raw.review_draft_edited) {
      if(category==="Standard Components"&&scope===scopes[0])nextRows=nextRows.filter(row=>row.id.startsWith("bom-purchase-"));
      nextRows=reviewFeatureRows(nextRows,{...raw,manufacturing_category:category},result.drawing,scope,rates);
    }
    nextRows=ensureProcessCost(ensureMaterialCost(nextRows,raw,result.drawing,category,scope,rates),category,scope,rates);
    nextRows=fillMissingStandardRates(fillMissingMaterialRates(nextRows,rates,result.drawing.material),rates,result.drawing,category);
    if(!raw.review_saved&&!raw.review_draft_edited)nextRows=applyStockPricing(nextRows,raw,result.drawing,category,scope,rates);
    const calculated=calculateSummaryLocal(nextRows,{material_wastage_pct:result.summary?.material_wastage_pct??settings?.material_wastage_pct??emptySummary.material_wastage_pct,overhead_pct:result.summary?.overhead_pct??settings?.overhead_pct??emptySummary.overhead_pct,markup_pct:result.summary?.markup_pct??settings?.markup_pct??emptySummary.markup_pct,selling_price_override:null});
    return {...result,rows:nextRows,summary:calculated};
  };

  const analyzeOneWithRetry = async (
    selected: File,
    originalIndex: number,
    total: number
  ): Promise<BatchWorkspace> => {
    let lastError = "Analyze failed";

    for (let attempt = 1; attempt <= 2; attempt += 1) {
      setAnalyzeProgress("Analyzing");
      setMsg("Analyzing…");

      try {
        const analyzedResult = await analyzeSourceResilient(selected);
        const result = initializeQuotationMaterial(validateCategoryResult(enrichPartSummary(analyzedResult)));

        const itemSummary = result.summary || emptySummary;

        const workspace: BatchWorkspace = {
          id: `${result.file_hash}-${originalIndex}`,
          file: selected,
          analysis: result,
          drawing: result.drawing,
          rows: result.rows,
          summary: itemSummary
        };

        acceptParallelArtifacts(workspace);
        return workspace;
      } catch (error) {
        lastError =
          error instanceof Error
            ? error.message
            : "Analyze failed";

        const upper = lastError.toUpperCase();
        const rateLimited =
          upper.includes("429")
          || upper.includes("RESOURCE_EXHAUSTED")
          || upper.includes("RATE LIMIT");

        const retryableServiceError =
          upper.includes("503")
          || upper.includes("UNAVAILABLE")
          || upper.includes("TIMEOUT")
          || upper.includes("DEADLINE_EXCEEDED");

        if (rateLimited || !retryableServiceError) {
          break;
        }

        if (attempt < 2) {
          await wait(600);
        }
      }
    }

    // Do not fabricate an "independent fallback" when extraction fails.
    // The normal FastAPI endpoint already contains the free local parser + OCR
    // fallback and returns structured review warnings when a field is uncertain.
    throw new Error(lastError);
  };

  const sortBatchBySelectedFiles = (items: BatchWorkspace[]) => {
    const order = new Map(
      allSourceFiles.map((selected, index) => [fileKey(selected), index])
    );

    return [...items].sort(
      (a, b) =>
        (order.get(fileKey(a.file)) ?? 9999) -
        (order.get(fileKey(b.file)) ?? 9999)
    );
  };

  const retryFailedDrawings = async () => {
    if (!batchFailures.length || busy) return;

    setBusy(true);

    const recovered: BatchWorkspace[] = [];
    const stillFailed: BatchFailure[] = [];

    try {
      for (const failure of batchFailures) {
        const originalIndex = Math.max(
          0,
          allSourceFiles.findIndex(
            (selected) => fileKey(selected) === fileKey(failure.file)
          )
        );

        try {
          recovered.push(
            await analyzeOneWithRetry(
              failure.file,
              originalIndex,
              allSourceFiles.length || batchItems.length + batchFailures.length
            )
          );
        } catch (error) {
          stillFailed.push({
            file: failure.file,
            error:
              error instanceof Error
                ? error.message
                : "Analyze failed"
          });
        }
      }

      if (recovered.length) {
        const existingKeys = new Set(
          recovered.map((item) => fileKey(item.file))
        );

        const merged = sortBatchBySelectedFiles([
          ...batchItemsRef.current.filter(
            (item) => !existingKeys.has(fileKey(item.file))
          ),
          ...recovered
        ]);

        replaceBatchItems(merged);

        if (!activeBatchId && merged.length) {
          const first = merged[0];
          setActiveBatchId(first.id);
          setActiveSourceKey(fileKey(first.file));
          setPreviewSourceKey(fileKey(first.file));
          setFile(first.file);
          setAnalysis(first.analysis);
          setDrawing(first.drawing);
          setRows(first.rows);
          setSummary(first.summary);
        }
      }

      setBatchFailures(stillFailed);

      const analyzedCount =
        batchItemsRef.current.length +
        recovered.length;

      if (!stillFailed.length) {
        setMsg(
          `All ${allSourceFiles.length || analyzedCount} source files analyzed successfully.`
        );
      } else {
        setMsg(
          `${analyzedCount} of ${allSourceFiles.length || analyzedCount + stillFailed.length} source files analyzed. ${stillFailed.length} still need retry.`
        );
      }
    } finally {
      setAnalyzeProgress("");
      setBusy(false);
    }
  };

  const openMaterialCalculator = (requestedRow?: CostRow) => {
    const materialRow = requestedRow || rows.find((row) => String(row.category || "").toUpperCase() === "MATERIAL");
    const geometry = analysis?.ai_raw?.cad_geometry?.dimensions_mm || {};
    const x = Number(geometry.x || 0);
    const y = Number(geometry.y || 0);
    const z = Number(geometry.z || 0);
    const shape = inferMaterialShape(analysis?.ai_raw);
    const ai = analysis?.ai_raw;
    const thicknessPrediction = predictedThickness(ai, drawing!);
    const weightPrediction = predictedPartWeight(ai, drawing!);
    const dimensions = ((ai?.dimensions || []) as Record<string, unknown>[]).map((row) => ({
      label: String(row.label || row.type || "").toLowerCase(),
      value: normalizedDimensionMm(row)
    })).filter((row) => Number.isFinite(row.value) && row.value > 0);
    const dimensionByLabel = (keys: string[]) => dimensions.find((row) => keys.some((key) => row.label.includes(key)))?.value || 0;
    const overallValues = dimensions.map((row) => row.value).sort((a, b) => b - a);
    const envelope = ai ? parsedEngineeringEnvelopeMm(ai) : null;
    const inferredLength = dimensionByLabel(["length", "overall length", "oal"]) || x || envelope?.widthMm || overallValues[0] || 0;
    const inferredWidth = dimensionByLabel(["width", "breadth", "overall width"]) || y || envelope?.heightMm || overallValues[1] || 0;
    const inferredHeight = dimensionByLabel(["height", "overall height"]) || z || overallValues[2] || 0;
    const inferredDiameter = dimensionByLabel(["diameter", "dia", "od", "ø"]) || y || inferredWidth || 0;
    const inferredOd = dimensionByLabel(["outer diameter", "outside dia", "od"]) || inferredDiameter;
    const hasDrawingWeight = String((ai as (AIExtraction & { weight_source?: string }) | undefined)?.weight_source || "") === "drawing_stated"
      && Number((ai as (AIExtraction & { drawing_stated_weight_kg?: number }) | undefined)?.drawing_stated_weight_kg || 0) > 0;
    const predictedThicknessMm = Number(drawing?.thickness_mm || ai?.thickness_mm || thicknessPrediction?.value || 0);
    const inferredIdRaw = dimensionByLabel(["inner diameter", "inside dia", "id"]);
    const inferredId = inferredIdRaw > 0
      ? inferredIdRaw
      : (inferredOd > predictedThicknessMm * 2 ? inferredOd - predictedThicknessMm * 2 : 0);
    const materialName = materialRow?.stockUnitWeightKg ? (drawing?.material || "") : materialRow?.item || drawing?.material || "";
    const materialRowRate = Number(materialRow?.rate ?? 0)/(materialRow?.stockUnitWeightKg || 1);
    const savedRate = materialRowRate > 0
      ? materialRowRate
      : Number(rates.find((rate) =>
          rate.active
          && rate.category === "MATERIAL"
          && rateChoiceLabel(rate) === materialName
        )?.price || 0);

    setMaterialCalculator({
      ...EMPTY_MATERIAL_CALCULATOR,
      rowId: materialRow?.id || "",
      shape,
      lengthMm: inferredLength,
      widthMm: inferredWidth,
      heightMm: inferredHeight,
      thicknessMm: predictedThicknessMm,
      diameterMm: inferredDiameter,
      outerDiameterMm: inferredOd,
      innerDiameterMm: inferredId,
      wallThicknessMm: predictedThicknessMm,
      legAMm: inferredWidth,
      legBMm: inferredHeight,
      quantity: Math.max(1, Number(ai?.product_quantity || drawing?.quantity || 1)),
      densityKgM3: inferMaterialDensity(drawing?.material || materialName) || 7850,
      pricePerKg: savedRate,
      predictedBaseWeightKg: Number(weightPrediction?.baseWeightKg || 0),
      allowanceKg: 1,
      predictedTotalWeightKg: Number(weightPrediction?.totalWeightKg || 0),
      predictionBasis: String(weightPrediction?.basis || thicknessPrediction?.basis || "")
    });
    setMaterialCalculatorMissing([]);
    setShowMaterialCalculator(true);
  };

  const applyMaterialCalculator = async () => {
    const missing = materialCalculatorErrors(materialCalculator);
    if (missing.length) {
      setMaterialCalculatorMissing(missing);
      setMsg(`Material calculation needs: ${missing.join(", ")}.`);
      return;
    }

    const volumeMm3 = materialVolumeMm3(materialCalculator);
    const unitWeightKg = volumeMm3 * materialCalculator.densityKgM3 / 1_000_000_000;
    const geometricTotalWeightKg = unitWeightKg * materialCalculator.quantity;
    const predictedBaseWeightKg = materialCalculator.predictedBaseWeightKg > 0
      ? materialCalculator.predictedBaseWeightKg
      : (materialCalculator.predictedTotalWeightKg > 0 ? Math.max(0, materialCalculator.predictedTotalWeightKg - 1) : 0);
    const stock = estimateStock({...materialCalculator,unitVolumeMm3:volumeMm3});
    if (materialCalculator.purchaseStock && !stock) { setMaterialCalculatorMissing(["Valid supplier stock size and cutting gap"]); return; }
    const totalWeightKg = materialCalculator.purchaseStock && stock ? stock.purchasedKg : predictedBaseWeightKg > 0
      ? predictedBaseWeightKg + Math.max(0, materialCalculator.allowanceKg)
      : (geometricTotalWeightKg > 0 ? geometricTotalWeightKg + Math.max(0, materialCalculator.allowanceKg) : 0);

    if (!(totalWeightKg > 0)) {
      setMaterialCalculatorMissing(["Valid product dimensions"]);
      setMsg("Material calculation could not produce a valid weight. Check the dimensions.");
      return;
    }

    const shapeLabel: Record<MaterialShape, string> = {
      plate: "Plate / Block",
      round_bar: "Round Bar",
      pipe: "Pipe / Tube",
      rect_tube: "Rectangular Tube",
      angle: "Angle"
    };

    const allowanceText = `${Math.max(0, materialCalculator.allowanceKg).toFixed(3)} kg allowance`;
    const basis = materialCalculator.purchaseStock && stock ? `${stock.units} stock unit(s) · ${stock.capacity} parts/stock · ${stock.remainingKg.toFixed(3)} kg remaining including kerf` : predictedBaseWeightKg > 0
      ? `Auto drawing prediction · ${predictedBaseWeightKg.toFixed(3)} kg + ${allowanceText}`
      : `${materialCalculator.quantity} × ${shapeLabel[materialCalculator.shape]} · ${unitWeightKg.toFixed(3)} kg/pc + ${allowanceText}`;
    const existing = rows.find((row) => row.id === materialCalculator.rowId);
    const nextMaterialRow: CostRow = {
      ...(existing || {
        id: `material-calculator-${Date.now()}`,
        category: "MATERIAL",
        item: drawing?.material || "Material",
        drawingQty: "",
        costingQty: 0,
        unit: "kg",
        rate: 0,
        cost: 0,
        confidence: "Exact",
        rateId: null,
        rateSource: "Material Calculator",
        criticalScore: 100
      }),
      id: existing?.stockUnitWeightKg ? `material-calculator-${Date.now()}` : existing?.id || `material-calculator-${Date.now()}`,
      stockUnitWeightKg: null, stockCapacity: null, stockOrderQty: null,
      manualQuantity: true,
      rateId: existing?.stockUnitWeightKg ? null : existing?.rateId,
      item: existing?.stockUnitWeightKg ? (drawing?.material || "Material") : existing?.item || drawing?.material || "Material",
      category: "MATERIAL",
      drawingQty: basis,
      costingQty: Number(totalWeightKg.toFixed(4)),
      unit: "kg",
      rate: Number(materialCalculator.pricePerKg),
      cost: Number(totalWeightKg.toFixed(4)) * Number(materialCalculator.pricePerKg),
      confidence: "Exact",
      rateSource: materialCalculator.pricePerKg > 0 ? "Material Calculator · Auto/confirmed Rate" : "Material Calculator",
      criticalScore: Math.max(70, Number(existing?.criticalScore || 100))
    };

    let appliedMaterialRow = nextMaterialRow;
    let masterSaved = false;

    // A quotation-entered material ₹/kg rate is also a reusable Rate Master value.
    // Reuse the existing sync endpoint so material family + grade/spec stay consistent
    // with manual cost-sheet edits and do not require a second admin entry.
    if (Number(materialCalculator.pricePerKg || 0) > 0) {
      try {
        const synced = await api.syncCostRowRate(
          nextMaterialRow,
          analysis?.ai_raw?.material
        );
        appliedMaterialRow = synced.row;
        masterSaved = true;
        setRates((current) => {
          const index = current.findIndex((rate) => rate.id === synced.rate.id);
          if (index < 0) return [...current, synced.rate];
          const next = [...current];
          next[index] = synced.rate;
          return next;
        });
      } catch (error) {
        // Keep quotation costing usable even if persistence temporarily fails.
        console.warn("Material Rate Master auto-sync failed", error);
      }
    }

    const nextRows = existing
      ? rows.map((row) => row.id === existing.id ? appliedMaterialRow : row)
      : [appliedMaterialRow, ...rows];

    await recalc(nextRows);
    setShowMaterialCalculator(false);
    setMaterialCalculatorMissing([]);
    setMsg(`Material calculated: ${totalWeightKg.toFixed(3)} kg × ${money(materialCalculator.pricePerKg)}/kg = ${money(totalWeightKg * materialCalculator.pricePerKg)}. ${masterSaved ? "Rate Master saved." : "Rate Master not saved; retry the rate edit."}`);
  };

  const categoryReviewBlocked = () => Boolean(
    batchFailures.length > 0 ||
    allSourceFiles.some(source => !batchItemsRef.current.some(item=>fileKey(item.file)===fileKey(source))) ||
    batchItemsRef.current.some(item => categoryOf(item.analysis.ai_raw) === "Review Required" || categoryNeedsConfirmation(quotationCategory, categoryOf(item.analysis.ai_raw))) ||
    (analysis && (categoryOf(analysis.ai_raw) === "Review Required" || categoryNeedsConfirmation(quotationCategory, categoryOf(analysis.ai_raw))))
  );

  const goWorkflowStep = (targetStep: number) => {
    if (busy && targetStep !== step) {setMsg("Wait for the active drawing analysis to finish before changing steps.");return;}
    if (targetStep > 1 && step === 1 && !drawing) {setMsg("Analyze your drawing first.");return;}
    if (targetStep === 4 && categoryReviewBlocked()) {setMsg("Resolve failed or unconfirmed drawing categories before preparing the quotation.");return;}
    if (step === 2 && targetStep >= 3) {
      void saveReview();
      return;
    }
    if (targetStep === 4 && batchFailures.length > 0) {
      setMsg(
        `${batchFailures.length} drawing(s) still failed analysis. Retry them before preparing quotation.`
      );
      return;
    }

    if (targetStep === 4) {
      const materialIssue=quotationMaterialIssue();if(materialIssue){setMsg(materialIssue);return;}
      if (missingCostRateRows.length) {setMsg("Complete missing cost quantities and rates first.");return;}
      const materialRows = rows.filter((row) => String(row.category || "").toUpperCase() === "MATERIAL");
      const incompleteMaterial = materialRows.find((row) =>
        Number(row.costingQty || 0) <= 0
        || Number(row.rate || 0) <= 0
        || !String(row.unit || "").trim()
      );

      if ((analysis?.ai_raw?.quotation_scope || scopes[0]) === scopes[0] && categoryOf(analysis?.ai_raw) !== "Standard Components" && (!materialRows.length || incompleteMaterial)) {
        setMsg("Complete material size, quantity, calculated kg and price before preparing the quotation.");
        openMaterialCalculator(incompleteMaterial);
        return;
      }
    }

    if (targetStep === 1 || drawing) {
      setStep(targetStep);
    }
  };

  const updateWeightAllowance = async (rawValue: string) => {
    if (!analysis || !drawing) return;
    const allowance = Math.max(0, Number(rawValue) || 0);
    const prediction = analysis.ai_raw?.weight_prediction;
    const baseWeight = Number(prediction?.base_weight_kg || drawing.weight_kg || 0);
    const totalWeight = baseWeight > 0 ? baseWeight + allowance : 0;
    const nextRaw: AIExtraction = {
      ...(analysis.ai_raw || {}),
      weight_prediction: {
        base_weight_kg: baseWeight,
        allowance_kg: allowance,
        total_weight_kg: totalWeight,
        basis: prediction?.basis || "Reviewed drawing weight + editable allowance"
      }
    };
    const nextRows = rows.map((row) =>
      String(row.category || "").toUpperCase() === "MATERIAL" && totalWeight > 0
        ? { ...row, costingQty: Number(totalWeight.toFixed(4)), cost: Number(totalWeight.toFixed(4)) * Number(row.rate || 0), drawingQty: `${baseWeight.toFixed(3)} kg + ${allowance.toFixed(3)} kg allowance` }
        : row
    );
    setAnalysis({ ...analysis, ai_raw: nextRaw, rows: nextRows });
    await recalc(nextRows);
  };

  const calculateSummaryLocal = useCallback((
    sourceRows: CostRow[],
    values?: {
      material_wastage_pct?: number;
      overhead_pct?: number;
      markup_pct?: number;
      material_wastage_override?: number | null;
      overhead_override?: number | null;
      markup_override?: number | null;
      selling_price_override?: number | null;
    }
  ): QuoteSummary => {
    const directCost = sourceRows.reduce(
      (total, row) => total + Math.max(0, Number(row.costingQty || 0)) * Math.max(0, Number(row.rate || 0)),
      0
    );
    const materialBase = sourceRows.reduce(
      (total, row) => String(row.category || "").toUpperCase() === "MATERIAL" && row.id !== "ai-material-stock"
        ? total + Math.max(0, Number(row.costingQty || 0)) * Math.max(0, Number(row.rate || 0))
        : total,
      0
    );

    const materialWastagePct = Math.max(0, Number(values?.material_wastage_pct ?? summary.material_wastage_pct ?? settings?.material_wastage_pct ?? 10));
    const overheadPct = Math.max(0, Number(values?.overhead_pct ?? summary.overhead_pct ?? settings?.overhead_pct ?? 20));
    const markupPct = Math.max(0, Number(values?.markup_pct ?? summary.markup_pct ?? settings?.markup_pct ?? 30));

    const materialWastage = values?.material_wastage_override != null
      ? Math.max(0, Number(values.material_wastage_override))
      : materialBase * materialWastagePct / 100;
    const overhead = values?.overhead_override != null
      ? Math.max(0, Number(values.overhead_override))
      : (directCost + materialWastage) * overheadPct / 100;
    const manufacturingCost = directCost + materialWastage + overhead;
    const markup = values?.markup_override != null
      ? Math.max(0, Number(values.markup_override))
      : manufacturingCost * markupPct / 100;
    const automaticSellingPrice = manufacturingCost + markup;
    const sellingPrice = values?.selling_price_override != null
      ? Math.max(0, Number(values.selling_price_override))
      : automaticSellingPrice;

    const round2 = (value: number) => Math.round((value + Number.EPSILON) * 100) / 100;
    return {
      direct_cost: round2(directCost),
      material_wastage: round2(materialWastage),
      overhead: round2(overhead),
      manufacturing_cost: round2(manufacturingCost),
      markup: round2(markup),
      selling_price: round2(sellingPrice),
      material_wastage_pct: round2(materialWastagePct),
      overhead_pct: round2(overheadPct),
      markup_pct: round2(markupPct),
      material_wastage_critical: summary.material_wastage_critical || 50,
      overhead_critical: summary.overhead_critical || 50,
      markup_critical: summary.markup_critical || 50
    };
  }, [settings, summary.material_wastage_pct, summary.overhead_pct, summary.markup_pct, summary.material_wastage_critical, summary.overhead_critical, summary.markup_critical]);

  const liveCostSummary = useMemo(() => calculateSummaryLocal(rows, {
    material_wastage_pct: summary.material_wastage_pct,
    overhead_pct: summary.overhead_pct,
    markup_pct: summary.markup_pct,
    material_wastage_override: commercialAmountOverrides.material_wastage,
    overhead_override: commercialAmountOverrides.overhead,
    markup_override: commercialAmountOverrides.markup,
    selling_price_override: finalPriceOverride
  }), [
    rows,
    calculateSummaryLocal,
    summary.material_wastage_pct,
    summary.overhead_pct,
    summary.markup_pct,
    commercialAmountOverrides.material_wastage,
    commercialAmountOverrides.overhead,
    commercialAmountOverrides.markup,
    finalPriceOverride
  ]);

  // Automatic capture is independent of quotation pricing and curated approval.
  const candidateQueue = useRef<WorkspaceSyncQueue | null>(null);
  const candidateFingerprints = useRef(new Map<string,string>());
  const [candidateStates,setCandidateStates] = useState<Record<string,SyncState>>({});
  const [candidateErrors,setCandidateErrors] = useState<Record<string,string>>({});
  if (!candidateQueue.current) candidateQueue.current = new WorkspaceSyncQueue((id,state,message)=>{setCandidateStates(current=>({...current,[id]:state}));setCandidateErrors(current=>({...current,[id]:message||""}));},1500,60000);
  useEffect(()=>()=>candidateQueue.current?.dispose(),[]);
  useEffect(()=>{
    if (settings?.auto_dataset_capture === false) {
      for (const key of candidateFingerprints.current.keys()) void candidateQueue.current?.cancel(key);
      candidateFingerprints.current.clear();
      return;
    }
    const candidates = batchItems.filter(item=>item.id!==activeBatchId);
    const current = file && analysis && drawing ? [{file,analysis,drawing}] : [];
    for (const item of [...candidates,...current]) {
      if (!item.file || !/^[a-f0-9]{64}$/i.test(item.analysis.file_hash)) continue;
      const key = item.analysis.file_hash;
      const signature = JSON.stringify([item.analysis.extraction_id,item.drawing,item.analysis.ai_raw]);
      if (candidateFingerprints.current.get(key)===signature) continue;
      candidateFingerprints.current.set(key,signature);
      candidateQueue.current?.enqueue(key,async()=>{const result=await api.captureDrawingCandidate(item.file,item.analysis,item.drawing); if(result.status!=="saved") throw new api.ApiRequestError(result.status === "benchmark_excluded" ? "Held-out benchmark excluded from training." : "Automatic capture disabled by backend settings.",409,0);});
    }
  },[file,analysis,drawing,batchItems,activeBatchId,settings?.auto_dataset_capture]);

  const recalc = useCallback(async (
    nextRows: CostRow[],
    overrides?: {
      material_wastage_pct?: number;
      overhead_pct?: number;
      markup_pct?: number;
      material_wastage_override?: number | null;
      overhead_override?: number | null;
      markup_override?: number | null;
      selling_price_override?: number | null;
    }
  ) => {
    const calculationVersion = ++calculationVersionRef.current;
    const updated = nextRows.map((row) => ({
      ...row,
      costingQty: Math.max(0, Number(row.costingQty || 0)),
      rate: Math.max(0, Number(row.rate || 0)),
      cost: Math.max(0, Number(row.costingQty || 0)) * Math.max(0, Number(row.rate || 0))
    }));
    liveRowsRef.current = updated;
    setRows(updated);
    const costsChanged = updated.length !== rows.length || updated.some(row=>{const previous=rows.find(old=>old.id===row.id);return !previous || previous.costingQty!==row.costingQty || previous.rate!==row.rate || previous.category!==row.category;});
    if (!overrides && costsChanged) setFinalPriceOverride(null);
    const commercialValues = overrides || {
      material_wastage_override: commercialAmountOverrides.material_wastage,
      overhead_override: commercialAmountOverrides.overhead,
      markup_override: commercialAmountOverrides.markup,
      selling_price_override: costsChanged ? null : finalPriceOverride
    };

    // Cost Sheet must never wait on the backend to show the current totals.
    // Calculate from the exact visible rows first, then let FastAPI verify/sync.
    const localSummary = calculateSummaryLocal(updated, commercialValues);
    setSummary(localSummary);
    setAnalysis(current => current ? {...current, ai_raw:normalizeSingleSolidParts(current.ai_raw||{}), rows: updated, summary: localSummary} : current);
    if (activeBatchId) {
      const next = batchItemsRef.current.map(item => item.id === activeBatchId ? {...item, rows: updated, summary: localSummary, analysis: {...item.analysis, ai_raw:normalizeSingleSolidParts(item.analysis.ai_raw||{}), rows: updated, summary: localSummary}} : item);
      batchItemsRef.current = next; setBatchItems(next);
    }

    try {
      const serverSummary = await api.calculateQuote(updated, {...commercialValues, material_wastage_pct: localSummary.material_wastage_pct, overhead_pct: localSummary.overhead_pct, markup_pct: localSummary.markup_pct});
      const serverDirect = Number(serverSummary?.direct_cost || 0);
      const localDirect = Number(localSummary.direct_cost || 0);
      const serverLooksValid = Number.isFinite(serverDirect)
        && (localDirect <= 0 || serverDirect > 0)
        && Number.isFinite(Number(serverSummary?.manufacturing_cost || 0))
        && Number.isFinite(Number(serverSummary?.selling_price || 0));

      // Never let a stale/empty backend response erase valid totals that are
      // already visible from the current Cost Sheet rows.
      if (serverLooksValid && calculationVersion === calculationVersionRef.current) {
        setSummary(serverSummary);
      }
    } catch {
      setMsg("Totals calculated locally. Backend sync will retry automatically.");
    }
  }, [
    activeBatchId,
    rows,
    calculateSummaryLocal,
    commercialAmountOverrides.material_wastage,
    commercialAmountOverrides.overhead,
    commercialAmountOverrides.markup,
    finalPriceOverride
  ]);

  const updateCommercial = async (
    field: "material_wastage" | "overhead" | "markup" | "selling_price",
    rawValue: string
  ) => {
    const parsed = rawValue.trim() === ""
      ? null
      : Math.max(0, Number(rawValue) || 0);

    if (field === "selling_price") {
      setFinalPriceOverride(parsed);

      await recalc(rows, {
        material_wastage_override: commercialAmountOverrides.material_wastage,
        overhead_override: commercialAmountOverrides.overhead,
        markup_override: commercialAmountOverrides.markup,
        selling_price_override: parsed
      });
      return;
    }

    // Editing any commercial amount releases the final-price override so the
    // final selling price follows the new amount.
    setFinalPriceOverride(null);

    const nextOverrides: CommercialAmountOverrides = {
      ...commercialAmountOverrides,
      [field]: parsed
    };

    setCommercialAmountOverrides(nextOverrides);

    await recalc(rows, {
      material_wastage_override: nextOverrides.material_wastage,
      overhead_override: nextOverrides.overhead,
      markup_override: nextOverrides.markup,
      selling_price_override: null
    });
  };


  const updateCommercialPercent = async (field: "material_wastage_pct" | "overhead_pct" | "markup_pct", rawValue: string, commit = false) => {
    const pct = Math.max(0, Number(rawValue) || 0);
    if (commit) {
      if (!rawValue.trim() || !Number.isFinite(Number(rawValue)) || Number(rawValue)<0) {setMsg("Enter a valid percentage.");return;}
      const id = {material_wastage_pct:"COMM-WASTE",overhead_pct:"COMM-OH",markup_pct:"COMM-MARKUP"}[field];
      if (commercialDrafts.current[field]===undefined) return;
      if (settings?.[field]===pct) {delete commercialDrafts.current[field];return;}
      try {
        const saved = await api.patchRate(id,{price:pct});
        setRates(current=>current.map(rate=>rate.id===id?saved:rate));
        setSettings(current=>current?{...current,[field]:pct}:current);
        if(commercialDrafts.current[field]===rawValue)delete commercialDrafts.current[field];
        setMsg("Commercial rate saved to Rate Master and Settings.");
      } catch(error) {setMsg(`Commercial rate NOT saved: ${error instanceof Error?error.message:"Retry the edit"}`);}
      return;
    }
    commercialDrafts.current[field]=rawValue;
    const nextOverrides = { ...commercialAmountOverrides };
    if (field === "material_wastage_pct") nextOverrides.material_wastage = null;
    if (field === "overhead_pct") nextOverrides.overhead = null;
    if (field === "markup_pct") nextOverrides.markup = null;
    setCommercialAmountOverrides(nextOverrides);
    setFinalPriceOverride(null);
    await recalc(rows, {
      material_wastage_pct: field === "material_wastage_pct" ? pct : summary.material_wastage_pct,
      overhead_pct: field === "overhead_pct" ? pct : summary.overhead_pct,
      markup_pct: field === "markup_pct" ? pct : summary.markup_pct,
      material_wastage_override: nextOverrides.material_wastage,
      overhead_override: nextOverrides.overhead,
      markup_override: nextOverrides.markup,
      selling_price_override: null
    });
  };


  const saveAppSettings = async () => {
    if (!settings) return;

    try {
      const saved = await api.saveSettings(settings);
      setSettings(saved);

      if (rows.length) {
        setSummary(
          await api.calculateQuote(rows, {
            material_wastage_override: commercialAmountOverrides.material_wastage,
            overhead_override: commercialAmountOverrides.overhead,
            markup_override: commercialAmountOverrides.markup,
            selling_price_override: finalPriceOverride
          })
        );
      }

      setMsg("Settings saved and applied to the current costing sheet.");
      void refresh();
    } catch (error) {
      setMsg(error instanceof Error ? error.message : "Settings save failed.");
    }
  };

  const analyze = async (forceAI = false) => {
    const selectedFiles = allSourceFiles;
    processEndedRef.current = false;

    if (!selectedFiles.length || busy) {
      if (!selectedFiles.length) setMsg("Select a drawing first.");
      return;
    }

    // Persist the input before a long AI request, even if the regular autosave
    // is suspended while Analyze is busy. Preserve the original File objects.
    const sourceSnapshot=captureCurrentWorkflowSnapshot();
    void persistLocalWorkspace(sourceSnapshot).then(()=>setLocalDraftStates(current=>({...current,[sourceSnapshot.datasetId]:true}))).catch(()=>setLocalDraftStates(current=>({...current,[sourceSnapshot.datasetId]:false})));
    // Reset only the current analysis result. Uploaded source files remain intact.
    setAnalysis(null);
    setDrawing(null);
    setRows([]);
    setSummary(emptySummary);
    setFinalPriceOverride(null);
    setCommercialAmountOverrides({
      material_wastage: null,
      overhead: null,
      markup: null
    });
    setBatchItems([]);
    batchItemsRef.current = [];
    setBatchFailures([]);
    setActiveBatchId("");
    setBusy(true);
    setAnalyzeProgress("Analyzing");
    setMsg("Analyzing drawing with FastAPI…");

    // Navigation must never depend on network/database/OCR completion.
    // Open Drawing Review immediately and render its loading state there.
    setStep(2);

    // Single-drawing production path: intentionally bypass all batch orchestration.
    // This is the critical user flow and maps one button click to one FastAPI POST.
    if (selectedFiles.length === 1) {
      const selected = selectedFiles[0];
      try {
        const rawResult = await analyzeSourceResilient(selected, forceAI);
        const result = initializeQuotationMaterial(validateCategoryResult(enrichPartSummary(rawResult)));
        const workspace: BatchWorkspace = {
          id: `${result.file_hash}-0`,
          file: selected,
          analysis: result,
          drawing: result.drawing,
          rows: result.rows || [],
          summary: result.summary || emptySummary
        };

        replaceBatchItems([workspace]);
        setActiveBatchId(workspace.id);
        setActiveSourceKey(fileKey(selected));
        setPreviewSourceKey(fileKey(selected));
        setFile(selected);
        setAnalysis(result);
        setDrawing(result.drawing);
        setRows(result.rows || []);
        setSummary(result.summary || emptySummary);
        setQuoteMode("separate");
        setMsg("Drawing analyzed successfully.");

        // Expensive secondary artifacts must not delay Step 2.
        acceptParallelArtifacts(workspace);
        void refresh();
      } catch (error) {
        const message = error instanceof Error ? error.message : "Analyze failed.";
        setBatchFailures([{ file: selected, error: message }]);
        setMsg(`Analyze failed: ${message}`);
        // Stay on Step 2: the retry/back controls are rendered there.
        setStep(2);
      } finally {
        setAnalyzeProgress("");
        setBusy(false);
      }
      return;
    }

    // Multi-file path: analyze independently with bounded concurrency. The first
    // successful source is displayed immediately; one failure never cancels others.
    const completed: BatchWorkspace[] = [];
    const failed: BatchFailure[] = [];
    let firstDisplayed = false;

    try {
      let nextIndex = 0;
      const worker = async () => {
        while (true) {
          const index = nextIndex++;
          if (index >= selectedFiles.length) return;
          const selected = selectedFiles[index];
          try {
            const workspace = await analyzeOneWithRetry(selected, index, selectedFiles.length);
            completed.push(workspace);
            if (!firstDisplayed) {
              firstDisplayed = true;
              setActiveBatchId(workspace.id);
              setActiveSourceKey(fileKey(workspace.file));
              setPreviewSourceKey(fileKey(workspace.file));
              setFile(workspace.file);
              setAnalysis(workspace.analysis);
              setDrawing(workspace.drawing);
              setRows(workspace.rows);
              setSummary(workspace.summary);
              setQuoteMode("merge");
            }
          } catch (error) {
            failed.push({
              file: selected,
              error: error instanceof Error ? error.message : "Analyze failed"
            });
          }
        }
      };

      const workerCount = Math.min(BATCH_ANALYZE_CONCURRENCY, selectedFiles.length);
      await Promise.all(Array.from({ length: workerCount }, () => worker()));

      const ordered = sortBatchBySelectedFiles(completed);
      replaceBatchItems(ordered);
      setBatchFailures(failed);

      if (!ordered.length) {
        setMsg(`Analyze failed: ${failed[0]?.error || "FastAPI did not return a valid result."}`);
        return;
      }

      const first = ordered[0];
      setActiveBatchId(first.id);
      setActiveSourceKey(fileKey(first.file));
      setPreviewSourceKey(fileKey(first.file));
      setFile(first.file);
      setAnalysis(first.analysis);
      setDrawing(first.drawing);
      setRows(first.rows);
      setSummary(first.summary);
      setQuoteMode("merge");
      setMsg(
        failed.length
          ? `${ordered.length} of ${selectedFiles.length} drawings analyzed. ${failed.length} failed — use Retry Failed.`
          : `All ${selectedFiles.length} drawings analyzed.`
      );
      void refresh();
    } finally {
      setAnalyzeProgress("");
      setBusy(false);
    }
  };

  const reanalyzeCategory = async () => {
    const target = validQuotationCategory(pendingCategory);
    if (!target || !analysis || !drawing || busy || categoryReanalysisRef.current) return;
    if (!Number.isSafeInteger(drawing.quantity) || drawing.quantity < 1) {setPendingCategory("");setMsg("Enter a valid product quantity before reanalysis.");return;}
    const workspace = batchItemsRef.current.find(item => item.id === activeBatchId);
    const selected = workspace?.file || drawingPreviewSource;
    if (!isBrowserFile(selected)) {setPendingCategory("");setMsg("Original drawing is unavailable. Restore or upload the original source before reanalysis.");return;}
    const previous = analysis;
    const lifecycle = artifactLifecycleRef.current;
    categoryReanalysisRef.current = true;
    setBusy(true);
    setAnalyzeProgress(`Reanalyzing for ${target}`);
    setMsg(`Reanalyzing original drawing for ${target}…`);
    try {
      const snapshot = captureCurrentWorkflowSnapshot();
      await persistLocalWorkspace(snapshot);
      let response: AnalysisResponse;
      if (isModelSource(selected)) {
        const extension = selected.name.split(".").pop()?.toLowerCase() || "";
        if (["step", "stp", "iges", "igs"].includes(extension)) {
          const cad = await inspectCadFile(selected).catch(() => null);
          try { response = await api.analyzeCadFile(selected, cad, target, drawing.quantity); }
          catch (error) { if (!cad || cad.parser_status !== "parsed") throw error; response = await api.analyzeCad(cad, target, drawing.quantity); }
        } else response = await api.analyzeCad(await inspectCadFile(selected), target, drawing.quantity);
      } else response = await api.analyzeDrawing(selected, true, target, drawing.quantity);
      if (artifactLifecycleRef.current !== lifecycle || processEndedRef.current) return;
      if (response.file_hash !== previous.file_hash || response.ai_raw?.category_reanalysis !== target) {
        throw new Error("Source or category mismatch. Check that frontend and backend use the same release.");
      }
      const result = response;
      const nextDrawing = {...result.drawing, quantity:drawing.quantity};
      const recovered = recoverReanalysisInputs(result.ai_raw || {}, previous.ai_raw || {}, nextDrawing, drawing, target);
      const raw: AIExtraction = refreshCategoryPredictions(cleanExtractedFeatures({...recovered, product_quantity:nextDrawing.quantity, quotation_scope: previous.ai_raw?.quotation_scope || scopes[0]}),nextDrawing);
      nextDrawing.thickness_mm = simpleReviewThickness(raw,nextDrawing,target);
      const weight = reviewWeights(raw,nextDrawing,target);
      nextDrawing.weight_kg = weight.effective;
      raw.thickness_mm = nextDrawing.thickness_mm || null;
      raw.weight_kg = nextDrawing.weight_kg || null;
      if(weight.source === "Predicted / CAD" && raw.weight_source !== "cad_solid_volume") raw.weight_source="geometry_prediction";
      if(weight.candidate && weight.source === "Detected weight — unverified") raw.weight_source="detected_unverified";
      const scope = raw.quotation_scope || scopes[0];
      const base = result.rows || [];
      // Rebuild only this drawing's costs. Source-grounded operations remain;
      // geometry-dependent material and quantity are recalculated for the selection.
      const scoped = target === "Standard Components" && scope === scopes[0] ? base.filter(row=>row.id.startsWith("bom-purchase-")) : scopedRows(base,scope);
      const nextRows = ensureProcessCost(ensureMaterialCost(reviewFeatureRows(reviewedMaterialRows(scoped,raw,nextDrawing,target,scope,rates,stockDensity(nextDrawing.material)),raw,nextDrawing,scope,rates),raw,nextDrawing,target,scope,rates),target,scope,rates);
      const nextSummary = calculateSummaryLocal(nextRows, {material_wastage_override:commercialAmountOverrides.material_wastage, overhead_override:commercialAmountOverrides.overhead, markup_override:commercialAmountOverrides.markup, selling_price_override:finalPriceOverride});
      const nextAnalysis = {...result, drawing:nextDrawing, rows:nextRows, summary:nextSummary, ai_raw:{...raw,scope_base_rows:base,scope_applied:scope,category_applied:target}, dfm:undefined, bom:undefined};
      const nextWorkspace: BatchWorkspace = {id:activeBatchId || `${result.file_hash}-0`,file:selected,analysis:nextAnalysis,drawing:nextDrawing,rows:nextRows,summary:nextSummary};
      ++calculationVersionRef.current;
      categoryArtifactVersionRef.current[result.file_hash]=(categoryArtifactVersionRef.current[result.file_hash]||0)+1;
      setPremiumEstimate(null);
      editedReviewHashRef.current = result.file_hash;
      setQuotationCategory(""); // explicit per-source selection must not filter other batch drawings
      setAnalysis(nextAnalysis);setDrawing(nextDrawing);setRows(nextRows);setSummary(nextSummary);
      setActiveBatchId(nextWorkspace.id);
      replaceBatchItems(activeBatchId ? batchItemsRef.current.map(item=>item.id===activeBatchId?nextWorkspace:item) : [nextWorkspace]);
      setDfmReports(current=>current.filter(item=>item.file_hash!==result.file_hash));
      setBomReports(current=>current.filter(item=>item.file_hash!==result.file_hash));
      acceptParallelArtifacts(nextWorkspace);
      const missing = simpleStockFields(raw,target).filter(([key])=>reviewFieldValue(raw,nextDrawing,target,key)==='').map(([,label])=>label);
      setMsg(`Reanalysis complete for ${target}. ${missing.length ? `Review required: ${missing.join(", ")}. ` : "Engineering inputs populated. "}Check predicted values before continuing.`);
    } catch (error) {
      setMsg(`Reanalysis failed. Previous review retained. ${error instanceof Error ? error.message : "Try again."}`);
    } finally {
      categoryReanalysisRef.current=false;setPendingCategory("");setAnalyzeProgress("");setBusy(false);
    }
  };

  const refreshPremiumEstimate = useCallback(async (targetDrawing = drawing, targetRows = rows, targetAnalysis = analysis) => {
    if (!targetDrawing || !targetAnalysis) return;
    const version = ++premiumVersionRef.current;
    setPremiumBusy(true);
    try {
      const result = await api.getPremiumEstimate({
        drawing: targetDrawing,
        rows: targetRows,
        ai_raw: (targetAnalysis.ai_raw || {}) as Record<string, unknown>
      });
      if (version === premiumVersionRef.current) setPremiumEstimate(result);
    } catch (error) {
      console.warn("Premium estimate unavailable", error);
    } finally {
      if (version === premiumVersionRef.current) setPremiumBusy(false);
    }
  }, [analysis, drawing, rows]);

  const applyPremiumProcessCosting = useCallback(async () => {
    if (!premiumEstimate || !drawing) return;
    const existingNames = new Set(rows.map((row) => `${row.category}:${row.item}`.toLowerCase()));
    const suggested: CostRow[] = premiumEstimate.process_route
      .filter((item) => !existingNames.has(`process:${item.process}`.toLowerCase()))
      .map((item, index) => {
        const totalHours = Math.max(0, item.setup_hours + item.run_hours_per_piece * Math.max(1, drawing.quantity || 1));
        const rate = Math.max(0, item.machine_rate + item.labour_rate);
        return {
          id: `PREMIUM-PROC-${Date.now()}-${index}`,
          category: "PROCESS",
          item: item.process,
          drawingQty: `${item.setup_hours.toFixed(2)} h setup + ${item.run_hours_per_piece.toFixed(2)} h/pc × ${Math.max(1, drawing.quantity || 1)}`,
          costingQty: Number(totalHours.toFixed(4)),
          unit: "hr",
          rate,
          cost: Number((totalHours * rate).toFixed(2)),
          confidence: item.confidence >= 85 ? "Exact" : "Estimated",
          rateId: null,
          rateSource: item.rate_source || "Premium Estimator",
          criticalScore: item.confidence >= 85 ? 35 : 60
        };
      });
    if (!suggested.length) {
      setMsg("Premium process costing is already present in the cost sheet.");
      return;
    }
    const nextRows = [...rows, ...suggested];
    await recalc(nextRows);
    setMsg(`${suggested.length} premium process cost row${suggested.length === 1 ? "" : "s"} applied.`);
  }, [premiumEstimate, drawing, rows, recalc]);

  const recordActualPerformance = useCallback(async () => {
    if (!drawing) return;
    try {
      await api.saveActualCost({
        drawing,
        quoted_cost: summary.manufacturing_cost || summary.direct_cost,
        actual_cost: Math.max(0, actualCostDraft.actualCost),
        quoted_hours: premiumEstimate?.process_route.reduce((sum, item) => sum + item.setup_hours + item.run_hours_per_piece * Math.max(1, drawing.quantity || 1), 0) || 0,
        actual_hours: Math.max(0, actualCostDraft.actualHours),
        notes: actualCostDraft.notes
      });
      setMsg("Actual job performance saved to estimator learning memory.");
      setActualCostDraft({ actualCost: 0, actualHours: 0, notes: "" });
      void refreshPremiumEstimate();
    } catch (error) {
      setMsg(error instanceof Error ? error.message : "Could not save actual job performance.");
    }
  }, [drawing, summary, actualCostDraft, premiumEstimate, refreshPremiumEstimate]);

  const askEstimator = useCallback(() => {
    const q = estimatorQuestion.trim().toLowerCase();
    if (!q || !premiumEstimate) return;
    const top = premiumEstimate.cost_drivers[0];
    let answer = `Recommended sell is ${money(premiumEstimate.margin.recommended_sell)} with an estimated ${premiumEstimate.margin.gross_margin_pct.toFixed(1)}% gross margin and ${premiumEstimate.lead_time.working_days} working-day lead time.`;
    if (q.includes("why") || q.includes("cost")) answer = top ? `${top.name} is currently the largest cost driver at ${money(top.amount)}. ${premiumEstimate.savings[0] || "Review process rates and setup/run assumptions before release."}` : answer;
    else if (q.includes("reduce") || q.includes("save")) answer = premiumEstimate.savings.join(" ") || "No obvious deterministic saving is available from the extracted data; review geometry, quantity and supplier rates.";
    else if (q.includes("lead") || q.includes("delivery")) answer = `Normal lead time is ${premiumEstimate.lead_time.working_days} working days; expedite planning is approximately ${premiumEstimate.lead_time.expedite_days} days before capacity confirmation.`;
    else if (q.includes("similar")) answer = premiumEstimate.similar_jobs[0] ? `Closest saved quotation is ${premiumEstimate.similar_jobs[0].drawing_no || premiumEstimate.similar_jobs[0].description} at ${premiumEstimate.similar_jobs[0].score}% similarity and ${money(premiumEstimate.similar_jobs[0].selling_price)} selling price.` : "No sufficiently similar saved quotation was found yet.";
    else if (q.includes("risk") || q.includes("attention")) answer = [...premiumEstimate.attention, ...premiumEstimate.dfm_warnings.map(x => x.message)].slice(0, 4).join(" ") || "No major deterministic attention item is currently detected.";
    setEstimatorAnswer(answer);
  }, [estimatorQuestion, premiumEstimate]);

  // A review edit is a draft, not an approval or a training label. Keep the
  // current drawing, engineering payload and material rows in the same transaction.
  // Apply late-arriving Rate Master values to every unresolved material row.
  // Never substitute a different grade or overwrite an operator's negotiated rate.
  useEffect(() => {
    if (!drawing || !analysis || busy) return;
    const repaired = fillMissingStandardRates(fillMissingMaterialRates(repairMissingMaterialQuantity(rows,analysis.ai_raw||{},drawing,categoryOf(analysis.ai_raw),analysis.ai_raw?.quotation_scope||scopes[0]), rates, drawing.material),rates,drawing,categoryOf(analysis.ai_raw));
    const ensured=revisionSourceQuoteId?repaired:ensureMaterialCost(repaired,analysis.ai_raw||{},drawing,categoryOf(analysis.ai_raw),analysis.ai_raw?.quotation_scope||scopes[0],rates);
    const next=revisionSourceQuoteId ? ensured : ensureProcessCost(applyStockPricing(ensured,analysis.ai_raw||{},drawing,categoryOf(analysis.ai_raw),analysis.ai_raw?.quotation_scope||scopes[0],rates),categoryOf(analysis.ai_raw),analysis.ai_raw?.quotation_scope||scopes[0],rates);
    if (next !== rows) void recalc(next);
  }, [drawing, analysis?.ai_raw, analysis?.file_hash, rates, rows, recalc, busy, revisionSourceQuoteId]);

  useEffect(() => {
    if (!batchItemsRef.current.length || busy) return;
    let changed=false;
    const updated=batchItemsRef.current.map(item=>{
      if(item.id===activeBatchId)return item;
      const repaired=fillMissingStandardRates(fillMissingMaterialRates(repairMissingMaterialQuantity(item.rows,item.analysis.ai_raw||{},item.drawing,categoryOf(item.analysis.ai_raw),item.analysis.ai_raw?.quotation_scope||scopes[0]),rates,item.drawing.material),rates,item.drawing,categoryOf(item.analysis.ai_raw));
      const ensured=revisionSourceQuoteId?repaired:ensureMaterialCost(repaired,item.analysis.ai_raw||{},item.drawing,categoryOf(item.analysis.ai_raw),item.analysis.ai_raw?.quotation_scope||scopes[0],rates);
      const next=revisionSourceQuoteId ? ensured : ensureProcessCost(applyStockPricing(ensured,item.analysis.ai_raw||{},item.drawing,categoryOf(item.analysis.ai_raw),item.analysis.ai_raw?.quotation_scope||scopes[0],rates),categoryOf(item.analysis.ai_raw),item.analysis.ai_raw?.quotation_scope||scopes[0],rates);
      if(next===item.rows)return item;
      changed=true;
      const nextSummary=calculateSummaryLocal(next,{material_wastage_pct:item.summary.material_wastage_pct,overhead_pct:item.summary.overhead_pct,markup_pct:item.summary.markup_pct,material_wastage_override:item.commercialAmountOverrides?.material_wastage,overhead_override:item.commercialAmountOverrides?.overhead,markup_override:item.commercialAmountOverrides?.markup,selling_price_override:null});
      return {...item,rows:next,summary:nextSummary,finalPriceOverride:null,analysis:{...item.analysis,ai_raw:normalizeSingleSolidParts(item.analysis.ai_raw||{}),rows:next,summary:nextSummary}};
    });
    if(changed)replaceBatchItems(updated);
  },[rates,batchItems,activeBatchId,busy,calculateSummaryLocal,revisionSourceQuoteId]);

  const applyReviewEdit = (nextDrawing: DrawingDetails, nextRaw: AIExtraction, nextCustomer = customer, preserveCostEdits = true, selectedMaterialRate?: RateItem) => {
    if (!analysis || !drawing) return;
    calculationVersionRef.current += 1;
    editedReviewHashRef.current = analysis.file_hash;
    nextRaw=refreshCategoryPredictions(normalizeSingleSolidParts(nextRaw),nextDrawing);
    const derivedThickness=simpleReviewThickness(nextRaw,nextDrawing,categoryOf(nextRaw));
    if(!nextRaw.manual_review_fields?.thickness_mm&&(!nextDrawing.thickness_mm||nextRaw.thickness_basis==="v130 derived wall")&&derivedThickness>0)nextRaw={...nextRaw,thickness_basis:"v130 derived wall"};
    nextDrawing={...nextDrawing,thickness_mm:derivedThickness};
    const selectedWeight = reviewWeights(nextRaw,nextDrawing,categoryOf(nextRaw));
    nextDrawing = {...nextDrawing, weight_kg: selectedWeight.effective};
    const raw: AIExtraction = {
      ...nextRaw, review_draft_edited: true,
      drawing_no: nextDrawing.drawing_no, revision: nextDrawing.revision,
      description: nextDrawing.description, material: nextDrawing.material === drawing.material || [nextRaw.material?.family,nextRaw.material?.grade,nextRaw.material?.specification].filter(Boolean).join(" ") === nextDrawing.material
        ? nextRaw.material : {family: nextDrawing.material, grade: "", specification: ""},
      thickness_mm: nextDrawing.thickness_mm || null, weight_kg: nextDrawing.weight_kg || null,
      drawing_stated_weight_kg: selectedWeight.printed || undefined,
      weight_source: selectedWeight.source === "Drawing stated" ? "drawing_stated" : selectedWeight.source === "Predicted / CAD" ? (nextRaw.weight_source === "cad_solid_volume" ? "cad_solid_volume" : "geometry_prediction") : selectedWeight.source === "AI-read drawing weight" ? "ai_candidate_review_required" : selectedWeight.source === "Detected weight — unverified" ? "detected_unverified" : nextRaw.weight_source,
      product_quantity: nextDrawing.quantity,
    };
    const scope = raw.quotation_scope || scopes[0];
    const category = categoryOf(raw);
    const previousScope = analysis.ai_raw?.quotation_scope || scopes[0];
    const previousCategory = categoryOf(analysis.ai_raw);
    const changedScope = scope !== previousScope;
    const changedCategory = category !== previousCategory;
    const baseRows = raw.scope_base_rows || rows;
    const selectedRows = category === "Standard Components" && scope === scopes[0]
      ? rows.filter(row => row.id.startsWith("bom-purchase-"))
      : scopedRows(changedScope || (previousCategory === "Standard Components" && changedCategory) ? baseRows : rows, scope);
    let nextRows = reviewFeatureRows(reviewedMaterialRows(selectedRows, raw, nextDrawing, category, scope, rates, stockDensity(nextDrawing.material),!selectedMaterialRate),raw,nextDrawing,scope,rates);
    if (preserveCostEdits) nextRows=preserveCostSheetMaterialRow(rows,nextRows,reviewedEngineeringData||{},raw,drawing,nextDrawing);
    if (selectedMaterialRate) nextRows = nextRows.map(row => row.id === "reviewed-raw-material" ? {...row, rate: selectedMaterialRate.price, rateId: selectedMaterialRate.id, rateSource: "Manual Override · selected kg rate", criticalScore: selectedMaterialRate.critical_score, cost: row.costingQty * selectedMaterialRate.price} : row);
    nextRows=ensureProcessCost(ensureMaterialCost(nextRows,raw,nextDrawing,category,scope,rates),category,scope,rates);
    const synchronizedRaw = {...raw, scope_applied: scope, category_applied: category,
      ...(changedScope || category === "Standard Components" ? {scope_base_rows: baseRows} : {})};
    const costsChanged = nextRows.length!==rows.length || nextRows.some(row=>{const old=rows.find(r=>r.id===row.id);return !old||old.costingQty!==row.costingQty||old.rate!==row.rate||old.category!==row.category;});
    if(costsChanged) setFinalPriceOverride(null);
    const nextSummary = calculateSummaryLocal(nextRows, {
      material_wastage_override: commercialAmountOverrides.material_wastage,
      overhead_override: commercialAmountOverrides.overhead,
      markup_override: commercialAmountOverrides.markup,
      selling_price_override: costsChanged ? null : finalPriceOverride
    });
    const nextAnalysis = {...analysis, drawing: nextDrawing, rows: nextRows, summary: nextSummary, ai_raw: synchronizeReviewDimensions(synchronizedRaw,nextDrawing), engineering_intelligence: synchronizedRaw.engineering_intelligence || analysis.engineering_intelligence};
    setCustomer(nextCustomer);
    setDrawing(nextDrawing);
    setAnalysis(nextAnalysis);
    setRows(nextRows);
    setSummary(nextSummary);
    if (activeBatchId) replaceBatchItems(batchItemsRef.current.map(item => item.id === activeBatchId
      ? {...item, analysis: nextAnalysis, drawing: nextDrawing, rows: nextRows, summary: nextSummary} : item));
    // The existing workspace autosave persists this complete state to IndexedDB
    // and Firebase. Sidebar navigation flushes that same snapshot immediately.
  };

  const changeReviewField = <K extends keyof DrawingDetails,>(key: K, value: DrawingDetails[K]) => {
    if (!drawing || !analysis) return;
    const raw = {...(reviewedEngineeringData || {}), manual_review_fields: {...analysis.ai_raw?.manual_review_fields, [key]: true}, review_confirmations: {...analysis.ai_raw?.review_confirmations, [key]: ""}};
    applyReviewEdit({...drawing, [key]: value}, key === "weight_kg" ? {...raw, weight_source: "manual", drawing_stated_weight_kg: reviewWeights(reviewedEngineeringData,drawing,categoryOf(reviewedEngineeringData)).printed || undefined} : raw);
  };

  const editQuotationMaterial = (value: string, selectedRate?: RateItem) => {
    if (!drawing || !analysis) return;
    const material = value.trim();
    selectedRate=selectedRate||matchingRate(rates,material);
    if (!material) {setMsg("Enter a material grade."); return;}
    if(rows.filter(r=>r.category==="MATERIAL").length>1){setMsg("This drawing has multiple material lines. Edit each material in its own cost row.");return;}
    if (material === drawing.material && !selectedRate) return;
    const raw = {...(reviewedEngineeringData || {}), manual_review_fields: {...analysis.ai_raw?.manual_review_fields, material: true}, review_confirmations: {...analysis.ai_raw?.review_confirmations, material: ""}};
    applyReviewEdit({...drawing, material}, raw, customer, true, selectedRate);
  };

  const applyCostSheetEngineeringEdit = (next: AIExtraction) => {
    if (!drawing || !analysis || !reviewedEngineeringData) return;
    const {drawing:updated, raw}=mergeCostSheetEngineeringEdit(reviewedEngineeringData,next,drawing);
    applyReviewEdit(updated,raw,customer,true);
  };

  const saveReview = async () => {
    if (!analysis || !drawing || busy) return;

    const reviewedDrawing = {...drawing, drawing_no:reviewText(drawing.drawing_no).trim(), revision:reviewText(drawing.revision).trim(), description:reviewText(drawing.description).trim(), material:reviewText(drawing.material).trim(), thickness_mm:Number(reviewPositive(simpleReviewThickness(reviewedEngineeringData||{},drawing,categoryOf(reviewedEngineeringData))))||0, weight_kg:reviewWeights(reviewedEngineeringData,drawing,categoryOf(reviewedEngineeringData)).effective};
    // Capture the exact reviewed values first. Step 3 must never be blocked by
    // database latency, a history write, or a temporary backend persistence fault.
    const selectedWeight = reviewWeights(reviewedEngineeringData,drawing,categoryOf(reviewedEngineeringData));
    const raw = { ...reviewedEngineeringData, drawing_no:reviewedDrawing.drawing_no, revision:reviewedDrawing.revision, description:reviewedDrawing.description, review_saved: true, thickness_basis: !drawing.thickness_mm&&reviewedDrawing.thickness_mm>0?"v130 derived wall":reviewedEngineeringData?.thickness_basis, thickness_mm: reviewedDrawing.thickness_mm || null, weight_kg: reviewedDrawing.weight_kg || null, drawing_stated_weight_kg: selectedWeight.printed || undefined, weight_source: selectedWeight.source === "Drawing stated" ? "drawing_stated" : selectedWeight.source === "Predicted / CAD" ? (reviewedEngineeringData?.weight_source === "cad_solid_volume" ? "cad_solid_volume" : "geometry_prediction") : selectedWeight.source === "AI-read drawing weight" ? "ai_candidate_review_required" : selectedWeight.source === "Detected weight — unverified" ? "detected_unverified" : reviewedEngineeringData?.weight_source };
    const scope = raw.quotation_scope || scopes[0];
    const category = categoryOf(raw);
    if (category === "Review Required") {setMsg("Select the manufacturing category before continuing.");return;}
    if (categoryNeedsConfirmation(quotationCategory, category)) {setMsg(categoryMismatch(quotationCategory, category) || "Confirm the selected manufacturing category before continuing.");return;}
    if (!Number.isInteger(drawing.quantity) || drawing.quantity < 1) {setMsg("Enter a valid product quantity.");return;}
    const scopeChanged = scope !== (raw.scope_applied || scopes[0]);
    const categoryChanged = category !== (raw.category_applied || "");
    const wasStandard = raw.category_applied === "Standard Components";
    const baseRows = raw.scope_base_rows || rows;
    const scopedReviewRows = category === "Standard Components" && scope === scopes[0]
      ? rows.filter(row => row.id.startsWith("bom-purchase-"))
      : scopeChanged || wasStandard && categoryChanged ? scopedRows(baseRows, scope) : scopedRows(rows, scope);
    let reviewRows = preserveCostSheetMaterialRow(rows,reviewFeatureRows(reviewedMaterialRows(scopedReviewRows, raw, reviewedDrawing, category, scope, rates, stockDensity(reviewedDrawing.material)),raw,reviewedDrawing,scope,rates),reviewedEngineeringData||{},raw,drawing,reviewedDrawing);
    reviewRows=ensureProcessCost(ensureMaterialCost(reviewRows,raw,reviewedDrawing,category,scope,rates),category,scope,rates);
    setDrawing(reviewedDrawing);
    const reviewRaw = { ...raw, scope_applied: scope, category_applied: category,
      ...(scopeChanged || category === "Standard Components" ? {scope_base_rows: baseRows} : {}) };
    setAnalysis({ ...analysis, drawing: reviewedDrawing, rows: reviewRows, ai_raw: reviewRaw });
    if (reviewRows !== rows) void recalc(reviewRows);
    if (activeBatchId) replaceBatchItems(batchItemsRef.current.map(item => item.id === activeBatchId ? {...item, analysis: {...analysis, ai_raw: reviewRaw, drawing: reviewedDrawing}, drawing: reviewedDrawing, rows: reviewRows, summary: calculateSummaryLocal(reviewRows,{material_wastage_override:commercialAmountOverrides.material_wastage,overhead_override:commercialAmountOverrides.overhead,markup_override:commercialAmountOverrides.markup,selling_price_override:finalPriceOverride})} : item));
    if (analysis.file_hash) {
      const lifecycle = artifactLifecycleRef.current;
      void api.generateBom({fileHash: analysis.file_hash, filename: file?.name || reviewedDrawing.drawing_no, drawing: reviewedDrawing, rows: reviewRows, aiRaw: reviewRaw}).then(report => {
        if (artifactLifecycleRef.current !== lifecycle) return;
        setBomReports(current => [...current.filter(item => item.file_hash !== report.file_hash), report]);
        setSelectedBomId(report.id);
      }).catch(() => setMsg("BOM refresh failed. Review the current BOM before quoting."));
    }

    const reviewPayload = {
      extraction_id: analysis.extraction_id,
      file_hash: analysis.file_hash,
      drawing: reviewedDrawing,
      rows: reviewRows,
      ai_raw: reviewRaw
    };

    const revisionPayload = {
      drawing: reviewedDrawing,
      summary: calculateSummaryLocal(reviewRows),
      rows: reviewRows,
      ai_raw: reviewRaw,
      note: "Reviewed extraction saved"
    };

    // Continue immediately using the captured state. Persistence runs in the
    // background and reports its result without making the button appear stuck.
    setStep(3);
    setMsg("Review captured. Engineering & Cost Sheet is ready; saving review in the background…");

    void Promise.allSettled([
      api.saveReview(reviewPayload),
      api.saveRevision(revisionPayload)
    ]).then(([reviewResult, revisionResult]) => {
      if (reviewResult.status === "fulfilled") {
        const result = reviewResult.value as { status?: string; warning?: string } | undefined;
        if (result?.status === "saved") {
          setMsg("Review saved. Continue with engineering and costing.");
        } else {
          setMsg(result?.warning || "Costing can continue. Review persistence is pending and can be retried before final release.");
        }
      } else {
        console.warn("Review persistence failed", reviewResult.reason);
        const detail = reviewResult.reason instanceof Error ? reviewResult.reason.message : "backend persistence failed";
        setMsg(`Costing can continue. Review save needs retry before final release: ${detail}`);
      }

      if (revisionResult.status === "rejected") {
        console.warn("Revision history save failed", revisionResult.reason);
      }

      void refresh();
    });
  };


  const onCostCellChanged = async (event: CellEditRequestEvent<CostRow>) => {
    if (!event.data) return;

    const field = String(event.colDef.field || "");
    const editedId = event.data.id;
    const current = rows.find(row => row.id === editedId);
    if (!current) return;
    const edited = editCostLine(current, field, event.newValue);
    if (!edited) {setMsg(field === "cost" && current.rate <= 0 ? "Enter a positive rate before editing the amount." : "Enter a valid non-negative value.");return;}
    if(current.id==="reviewed-raw-material" && ((field==="category"&&edited.category!=="MATERIAL")||(field==="unit"&&edited.unit.toLowerCase()!=="kg"))){setMsg("The reviewed raw material row uses kg. Change the drawing material or add a separate cost line instead.");return;}
    // A changed cost input invalidates a previously negotiated final total.
    const costAffectingEdit = ["cost","costingQty","rate","item","category","unit"].includes(field);
    if (costAffectingEdit) setFinalPriceOverride(null);
    const costOverrides = {material_wastage_override: commercialAmountOverrides.material_wastage, overhead_override: commercialAmountOverrides.overhead, markup_override: commercialAmountOverrides.markup, selling_price_override: costAffectingEdit ? null : finalPriceOverride};

    if(current.stockUnitWeightKg && ((field==="unit" && edited.unit!==current.unit)||(field==="category" && edited.category!=="MATERIAL"))){setMsg("Stock unit is determined by the selected stock size. Edit material geometry instead.");return;}
    if(field==="costingQty" && (edited.category==="MATERIAL"||edited.id.startsWith("review-feature-")||edited.id==="required-process-route"||edited.id.startsWith("bom-purchase-auto-")||edited.id==="reviewed-raw-material")) edited.manualQuantity=true;
    if(field==="rate"&&!edited.rateId)edited.rateSource="Manual Override";
    if(field==="rate"&&edited.stockUnitWeightKg)edited.manualStockSelection=true;
    if (field === "item") {
      const candidates = rates.filter(rate => rate.active && rate.category === current.category && rateChoiceLabel(rate) === edited.item);
      const selectedRate = candidates.length === 1 ? candidates[0] : undefined;
      if(candidates.length>1){setMsg("Multiple Rate Master entries match this item. Resolve the duplicate rates first.");return;}
      if (edited.id === "reviewed-raw-material" && selectedRate && (selectedRate.category !== "MATERIAL" || !["kg","kgs","kilogram","kilograms","inr/kg","₹/kg"].includes(selectedRate.unit.toLowerCase().trim()))) { setMsg("Select a material rate per kg for this row.");return; }

      if (current.category === "MATERIAL" && selectedRate && rows.filter(r=>r.category==="MATERIAL").length===1 && categoryOf(reviewedEngineeringData)!=="Assembly" && (analysis?.ai_raw?.quotation_scope||scopes[0])===scopes[0] && categoryOf(reviewedEngineeringData)!=="Standard Components") {
        if(!["kg","kgs","kilogram","kilograms","inr/kg","₹/kg"].includes(selectedRate.unit.toLowerCase().trim())) {setMsg("Select a material rate per kg for this row.");return;}
        editQuotationMaterial(rateChoiceLabel(selectedRate), selectedRate);
        setMsg("Material, density, weight and costing updated from Rate Master.");
        return;
      }
      if (selectedRate) {
        if(edited.id==="required-process-route")edited.manualQuantity=true;
        edited.category = selectedRate.category;
        edited.rateId = selectedRate.id;
        edited.unit = selectedRate.unit;
        edited.rate = Number(selectedRate.price || 0);
        edited.cost = Number(edited.costingQty || 0) * edited.rate;
        edited.rateSource = "Rate Master";
        edited.criticalScore = selectedRate.critical_score;

        await recalc(
          rows.map((row) => row.id === edited.id ? edited : row), costOverrides
        );
        setMsg(`${rateChoiceLabel(selectedRate)} selected from Rate Master.`);
        return;
      }
    }

    if (["item","category","unit"].includes(field) && edited[field as "item"|"category"|"unit"] !== current[field as "item"|"category"|"unit"]) {edited.rateId=null;edited.rateSource="Manual Override";}
    const nextRows = rows.map((row) => row.id === edited.id ? edited : row);

    if (field === "rate") {
      const calculating = recalc(nextRows, costOverrides);
      try {
        const synced = await api.syncCostRowRate(edited, analysis?.ai_raw?.material);
        await calculating;
        setRates(current => current.some(r => r.id === synced.rate.id) ? current.map(r => r.id === synced.rate.id ? synced.rate : r) : [...current, synced.rate]);
        const latest=liveRowsRef.current;
        if (latest.some(row=>row.id===edited.id && row.rate===edited.rate && row.item===edited.item && row.unit===edited.unit)) {
          await recalc(latest.map(row => row.id === edited.id ? {...row,rateId:synced.rate.id,rateSource:"Rate Master",criticalScore:synced.row.criticalScore,...(row.stockUnitWeightKg?{manualStockSelection:true}:{})} : row.rateId === synced.rate.id && row.unit === synced.row.unit && !row.rateSource.startsWith("Manual Override") ? {...row, rate: synced.row.rate, cost: row.costingQty * synced.row.rate, rateSource: "Rate Master"} : row), costOverrides);
        }
        setMsg("Quotation rate and Rate Master saved.");
      } catch (error) {
        setMsg(`Quotation rate changed locally; Rate Master NOT saved: ${error instanceof Error ? error.message : "retry the rate edit"}`);
      }
      return;
    }
    await recalc(nextRows, costOverrides);

    if (field === "category") {
      setMsg("Cost row updated.");
      return;
    }

    setMsg("Cost updated and quotation totals recalculated.");
  };

  const goToRateMasterForRow = (row: CostRow) => {
    const category = String(row.category || "OTHER").toUpperCase() as RateTab;
    setRateTab((["MATERIAL", "PROCESS", "LABOUR", "COMMERCIAL", "OTHER"] as RateTab[]).includes(category) ? category : "ALL");
    setRateSearch(String(row.item || "").trim());
    navigateToView("rates");
    setMsg(`Rate Master opened for ${row.item || "missing rate"}. Add or select the rate, then return to the Cost Sheet.`);
    window.setTimeout(() => {
      document.querySelector<HTMLInputElement>(".rate-toolbar .search")?.focus();
    }, 120);
  };

  const refreshCostRates = async () => {
    setBusy(true);
    try {
      const updated = await api.applySavedRates(rows);
      await recalc(updated);
      setMsg("Latest active rates from Rate Master applied to the cost sheet.");
    } catch (error) {
      setMsg(error instanceof Error ? error.message : "Could not refresh rates.");
    } finally {
      setBusy(false);
    }
  };

  const addCostRow = () => {
    const row: CostRow = {
      id: `manual-${Date.now()}`,
      category: "PROCESS",
      item: "New Cost Item",
      drawingQty: "",
      costingQty: 1,
      unit: "job",
      rate: 0,
      cost: 0,
      confidence: "Estimated",
      rateId: null,
      rateSource: "Manual Override",
      criticalScore: 100
    };

    void recalc([...rows, row]);
  };

  const removeCostRow = (rowId: string) => {
    void recalc(rows.filter((row) => row.id !== rowId));
  };

  const updateEngineeringData = (next: AIExtraction) => {
    setAnalysis((current) => current ? {
      ...current,
      ai_raw: next,
      engineering_intelligence: next.engineering_intelligence || current.engineering_intelligence
    } : current);

    setDrawing((current) => {
      if (!current) return current;

      const materialParts = [
        next.material?.family,
        next.material?.grade,
        next.material?.specification
      ].map((value) => String(value || "").trim()).filter(Boolean);

      return {
        ...current,
        drawing_no: String(next.drawing_no || current.drawing_no || ""),
        revision: String(next.revision || current.revision || ""),
        description: String(next.description || current.description || ""),
        material: materialParts.join(" ") || current.material,
        thickness_mm: next.thickness_mm == null ? 0 : Number(next.thickness_mm),
        weight_kg: next.weight_kg == null ? 0 : Number(next.weight_kg),
        quantity: Math.max(1, Number(next.product_quantity || current.quantity || 1))
      };
    });
  };

  const columns = useMemo<ColDef<CostRow>[]>(() => [
    {
      headerName: "Status",
      colId: "status",
      width: 96,
      minWidth: 96,
      maxWidth: 105,
      sortable: false,
      resizable: false,
      cellRenderer: (p: { data?: CostRow }) => <StatusDot signal={costRowSignal(p.data)}/>
    },
    {
      field: "category",
      headerName: "Category",
      editable: true,
      cellEditor: "agSelectCellEditor",
      cellEditorParams: { values: ["MATERIAL", "PROCESS", "LABOUR", "OTHER"] },
      minWidth: 115,
      maxWidth: 145
    },
    {
      field: "item",
      headerName: "Material / Process / Labour",
      editable: true,
      cellEditor: "agSelectCellEditor",
      cellEditorParams: (p: { data?: CostRow }) => {
        const category = String(p.data?.category || "PROCESS").toUpperCase();
        const values = rates
          .filter((rate) => rate.active && rate.category === category && (category!=="MATERIAL"||rate.unit.toLowerCase()==="kg"))
          .map(rateChoiceLabel);
        const current = String(p.data?.item || "");
        return { values: Array.from(new Set([current, ...values].filter(Boolean))) };
      },
      minWidth: 250,
      flex: 1.7
    },
    {
      field: "drawingQty",
      headerName: "Drawing Qty",
      editable: p => !p.data?.stockCapacity,
      minWidth: 125
    },
    {
      field: "costingQty",
      headerName: "Cost Qty",
      editable: true,
      minWidth: 118,
      valueParser: (p) => p.newValue === "" || p.newValue == null ? NaN : Number(p.newValue),
      valueFormatter: (p) => {
        const value = Number(p.value || 0);
        if (!Number.isFinite(value)||value<=0) return costInputLabel(value,"Enter quantity");
        const category = String(p.data?.category || "").toUpperCase();
        const unit = String(p.data?.unit || "");

        if (category === "MATERIAL" && unit.toLowerCase() === "kg") {
          return `${Number(value.toFixed(4))} kg`;
        }

        return String(Number(value.toFixed(4)));
      }
    },
    {
      field: "unit",
      headerName: "Unit",
      editable: true,
      cellEditor: "agSelectCellEditor",
      cellEditorParams: (p: { data?: CostRow }) => {
        const current = String(p.data?.unit || "");
        const values = Array.from(new Set([
          current,
          ...(catalog?.units || []),
          ...rates.map((rate) => rate.unit)
        ].filter(Boolean)));
        return { values };
      },
      minWidth: 80,
      maxWidth: 105
    },
    {
      field: "rate",
      headerName: "Rate",
      editable: true,
      minWidth: 115,
      valueParser: (p) => p.newValue === "" || p.newValue == null ? NaN : Number(p.newValue),
      valueFormatter: (p) =>
        Number(p.value || 0) <= 0 ? "Enter rate" : money(Number(p.value || 0))
    },
    {
      field: "rateSource",
      headerName: "Rate Source",
      editable: true,
      minWidth: 145
    },
    {
      field: "cost",
      headerName: "Amount",
      editable: true,
      minWidth: 125,
      valueParser: (p) => p.newValue === "" || p.newValue == null ? NaN : Number(p.newValue),
      valueFormatter: (p) =>
        p.data && costInputMissing(p.data) ? "Pending" : money(Number(p.value || 0))
    },
    {
      headerName: "Action",
      colId: "action",
      width: 178,
      minWidth: 178,
      maxWidth: 178,
      sortable: false,
      resizable: false,
      cellRenderer: (p: { data?: CostRow }) => (
        <div className="grid-row-actions">
          {String(p.data?.category || "").toUpperCase() === "MATERIAL" && (
            <button
              type="button"
              className="grid-calc-btn"
              onClick={() => p.data && openMaterialCalculator(p.data)}
            >
              Calculate
            </button>
          )}
          <button
            type="button"
            className="grid-delete-btn"
            onClick={() => p.data && removeCostRow(p.data.id)}
          >
            Remove
          </button>
        </div>
      )
    }
  ], [rows, rates, catalog, drawing, analysis]);

  const saveQuotation = async (status = "Draft") => {
    if (!status.toLowerCase().includes("draft") && categoryReviewBlocked()) {setMsg("Resolve failed or unconfirmed drawing categories before saving a final quotation.");return;}
    if (!drawing) return;

    const items = currentBatchPayload();
    if(!status.toLowerCase().includes("draft")){const issue=quotationMaterialIssue(items);if(issue){setMsg(issue);return;}}

    if (items.length <= 1) {
      const quote = await api.saveQuote({
        customer,
        drawing:items[0]?.drawing||releaseDrawing(drawing,analysis?.ai_raw),
        rows,
        summary: liveCostSummary,
        status,
        draft_id: activeRemoteQuoteIdsRef.current.length===1&&!activeRemoteQuoteIdsRef.current[0].startsWith("LOCAL-")?activeRemoteQuoteIdsRef.current[0]:undefined
      });
      if (String(status).toLowerCase().includes("draft")) {
        const snapshot = captureCurrentWorkflowSnapshot();
        await saveHistoryDraftSnapshot(quote.id, {...snapshot,remoteQuoteIds:[quote.id]}).catch(() => undefined);
        try { localStorage.setItem(LAST_DRAFT_QUOTE_KEY, quote.id); } catch {}
        const oldLocalIds=activeRemoteQuoteIdsRef.current.filter(id=>id.startsWith("LOCAL-"));
        await Promise.allSettled(oldLocalIds.map(id=>writeLocalHistoryRecord(id,undefined,true)));
        setQuotes(current=>{const next=current.filter(q=>!oldLocalIds.includes(q.id));persistQuoteCache(next);return next;});
        activeRemoteQuoteIdsRef.current = [quote.id];
        saveWorkspaceToDatabase({ ...snapshot, remoteQuoteIds: [quote.id] }, [quote.id]);
      }
      setQuotes(current=>{const next=[quote,...current.filter(q=>q.id!==quote.id)];persistQuoteCache(next);return next;});
      await refresh();
      setMsg(`Quotation ${quote.id} saved as ${status}.`);
      return;
    }

    const result = await api.saveBatchQuote(
      customer,
      quoteMode,
      items,
      status,
      activeRemoteQuoteIdsRef.current.length===(quoteMode==="merge"?1:items.length)&&activeRemoteQuoteIdsRef.current.every(id=>!id.startsWith("LOCAL-"))?activeRemoteQuoteIdsRef.current:[]
    );

    if (String(status).toLowerCase().includes("draft")) {
      const snapshot = captureCurrentWorkflowSnapshot();
      const ids = result.records.map((quote) => quote.id).filter(Boolean);
      await Promise.all(ids.map((quoteId) => saveHistoryDraftSnapshot(quoteId, {...snapshot,remoteQuoteIds:ids}).catch(() => undefined)));
      if (ids.length) {
        try { localStorage.setItem(LAST_DRAFT_QUOTE_KEY, ids[ids.length - 1]); } catch {}
        activeRemoteQuoteIdsRef.current = ids;
        saveWorkspaceToDatabase({ ...snapshot, remoteQuoteIds: ids }, ids);
      }
    }

    setQuotes(current=>{const ids=result.records.map(q=>q.id);const next=[...result.records,...current.filter(q=>!ids.includes(q.id))];persistQuoteCache(next);return next;});
    await refresh();

    setMsg(
      quoteMode === "merge"
        ? `Merged quotation ${result.id} saved as ${status}.`
        : `${result.count} separate quotations saved as ${status}.`
    );
  };

  const recordDownloadedQuotation = async () => {
    if (!drawing) return;

    const items = currentBatchPayload();

    try {
      if (items.length <= 1) {
        const saved = await api.saveQuote({
          customer,
          drawing:items[0]?.drawing||releaseDrawing(drawing,analysis?.ai_raw),
          rows,
          summary: liveCostSummary,
          status: revisionSourceQuoteId ? "Revised" : "Completed",
          draft_id: activeRemoteQuoteIdsRef.current.length===1&&!activeRemoteQuoteIdsRef.current[0].startsWith("LOCAL-")?activeRemoteQuoteIdsRef.current[0]:undefined
        });
        const snapshot = captureCurrentWorkflowSnapshot();
        await saveHistoryDraftSnapshot(saved.id,{...snapshot,remoteQuoteIds:[saved.id]}).catch(()=>undefined);
        activeRemoteQuoteIdsRef.current=[];
        saveWorkspaceToDatabase(snapshot,[saved.id]);
        setQuotes(current=>{const next=[...current.filter(q=>q.id!==saved.id),saved];persistQuoteCache(next);return next;});
      } else {
        const saved = await api.saveBatchQuote(
          customer,
          quoteMode,
          items,
          revisionSourceQuoteId ? "Revised" : "Completed",
          activeRemoteQuoteIdsRef.current.length===(quoteMode==="merge"?1:items.length)&&activeRemoteQuoteIdsRef.current.every(id=>!id.startsWith("LOCAL-"))?activeRemoteQuoteIdsRef.current:[]
        );
        const snapshot=captureCurrentWorkflowSnapshot();
        const ids=saved.records.map(q=>q.id);
        await Promise.allSettled(ids.map(id=>saveHistoryDraftSnapshot(id,{...snapshot,remoteQuoteIds:ids})));
        activeRemoteQuoteIdsRef.current=[];
        saveWorkspaceToDatabase(snapshot,ids);
        setQuotes(current=>{const next=[...current.filter(q=>!ids.includes(q.id)),...saved.records];persistQuoteCache(next);return next;});
      }
    } catch (error) {
      setMsg(
        error instanceof Error
          ? `Quotation downloaded, but history save failed: ${error.message}`
          : "Quotation downloaded, but history save failed."
      );
    }
  };

  const renameSavedQuote = async (quote: QuoteRecord) => {
    if (endingProcessRef.current) return;
    const currentName = quote.name || quote.description || quote.id;
    const nextName = window.prompt("Rename quotation", currentName)?.trim();

    if (!nextName || nextName === currentName) return;

    try {
      const updated = quote.id.startsWith("LOCAL-") ? {...quote,name:nextName,updated_at:new Date().toISOString()} : await api.renameQuote(quote.id, nextName);
      if(quote.id.startsWith("LOCAL-"))await writeLocalHistoryRecord(quote.id,updated);
      setQuotes(current=>{const next=current.map(item=>item.id===quote.id?updated:item);persistQuoteCache(next);return next;});
      setMsg(`Quotation renamed to "${nextName}".`);
    } catch (error) {
      setMsg(error instanceof Error ? error.message : "Rename failed.");
    }
  };

  const editSavedQuote = async (quote: QuoteRecord) => {
    const isDraft = String(quote.status || "").toLowerCase().includes("draft");

    if (busy) return;
    calculationVersionRef.current+=1;
    {
      const exactSnapshot = await loadHistoryDraftSnapshot(quote.id).catch(() => null);
      const remoteSnapshot = exactSnapshot
        ? null
        : await loadRemoteWorkspaceForQuote(quote.id);
      if (exactSnapshot || remoteSnapshot) {
        let restoredSnapshot = await restorePreviewSourcesFromDataset(exactSnapshot || remoteSnapshot!);
        if(restoredSnapshot.quoteMode==="separate"&&restoredSnapshot.batchItems.length>1&&quote.drawing){
          const index=restoredSnapshot.remoteQuoteIds?.indexOf(quote.id)??-1;
          const item=(index>=0?restoredSnapshot.batchItems[index]:undefined)||restoredSnapshot.batchItems.find(x=>x.drawing.drawing_no===quote.drawing_no&&x.drawing.revision===quote.revision);
          if(item)restoredSnapshot={...restoredSnapshot,file:item.file,files:[item.file],sourceFiles:[item.file],modelFile:isVisualCadFormat(item.file)?item.file:null,batchItems:[item],activeBatchId:item.id,activeSourceKey:fileKey(item.file),previewSourceKey:fileKey(item.file),analysis:item.analysis,drawing:item.drawing,rows:item.rows,summary:item.summary,finalPriceOverride:null,commercialAmountOverrides:{material_wastage:null,overhead:null,markup:null}};
        }
        const resumableSnapshot = {
          ...restoredSnapshot, archived: false,
          datasetId: restoredSnapshot.archived || !isDraft ? createWorkspaceDatasetId() : restoredSnapshot.datasetId,
          remoteQuoteIds: isDraft ? [quote.id] : []
        };
        restoringOngoingRef.current = true;
        applyPersistedWorkflow(resumableSnapshot, false);
        const resumeStep = Math.min(4, Math.max(1, Number(resumableSnapshot.step || 1)));
        setView("workflow");
        setStep(resumeStep);
        setRevisionSourceQuoteId(isDraft ? "" : quote.id);
        processEndedRef.current = false;
        if(isDraft) try { localStorage.setItem(LAST_DRAFT_QUOTE_KEY, quote.id); } catch {}
        try{localStorage.removeItem(ENDED_WORKSPACE_KEY);}catch{}
        await persistLocalWorkspace({ ...resumableSnapshot, view: "workflow", step: resumeStep, savedAt: new Date().toISOString() }).catch(() => undefined);
        if (isDraft && !restoredSnapshot.archived && snapshotHasPreviewSource(resumableSnapshot)) {
          await saveHistoryDraftSnapshot(quote.id, resumableSnapshot).catch(() => undefined);
        }
        saveWorkspaceToDatabase(resumableSnapshot);
        window.setTimeout(() => { restoringOngoingRef.current = false; }, 350);
        setMsg(`${isDraft ? "Draft continued" : "Quotation opened for revision"}: ${quote.id}.`);
        return;
      }
    }

    if (!quote.drawing || !quote.rows || !quote.summary) {
      setMsg("This older history record does not contain editable quotation details.");
      return;
    }

    resetOngoingQuotationState("Opening saved quotation...");
    processEndedRef.current=false;
    setQuotationCategory("");
    setDrawing(quote.drawing);
    setRows(quote.rows);
    setSummary(quote.summary);
    setCustomer(quote.customer || "");
    setFinalPriceOverride(null);
    setCommercialAmountOverrides({ material_wastage: null, overhead: null, markup: null });
    setRevisionSourceQuoteId(isDraft ? "" : quote.id);
    setView("workflow");
    setStep(3);
    if (isDraft) {
      activeRemoteQuoteIdsRef.current=[quote.id];
      try { localStorage.setItem(LAST_DRAFT_QUOTE_KEY, quote.id); } catch {}
    }
    setMsg(
      isDraft
        ? `Draft ${quote.id} continued from Quotation History. Original preview is unavailable only for older drafts saved before local source-file snapshots were introduced.`
        : `Opened ${quote.id} for revision. Saving/downloading will create a new revised quotation; the original remains in history.`
    );
  };

  const deleteSavedQuote = (quote: QuoteRecord) => {
    if (endingProcessRef.current || historyDeleteLock.current) return;
    setDeleteQuoteTarget([quote]);
  };

  const confirmDeleteSavedQuote = async () => {
    const targets = Array.from(new Map(deleteQuoteTarget.map(q => [q.id, q])).values());
    if (!targets.length || historyDeleteLock.current) return;
    historyDeleteLock.current = true;
    setHistoryDeleting(true);
    const removed = new Set<string>();
    const failed = new Set<string>();
    const cleanupFailed: string[] = [];
    let reason = "";
    try {
      const remote = targets.filter(q => !q.id.startsWith("LOCAL-")).map(q => q.id);
      const local = targets.filter(q => q.id.startsWith("LOCAL-")).map(q => q.id);
      // One atomic request per bounded chunk, rather than one network request
      // and read-before-delete transaction for every selected row.
      for (let offset = 0; offset < remote.length; offset += 100) {
        const ids = remote.slice(offset, offset + 100);
        try {
          const response = await api.deleteQuotes(ids);
          const confirmed = new Set(response.ids || []);
          for (const id of ids) (confirmed.has(id) ? removed : failed).add(id);
        } catch (error) {
          reason = error instanceof Error ? error.message : "Cloud deletion failed";
          for (const id of remote.slice(offset)) failed.add(id);
          break; // Do not hammer Firebase when a request fails or quota is exhausted.
        }
      }
      const deletedIds = readDeletedQuoteIds();
      // Publish confirmed cloud tombstones before awaiting IndexedDB cleanup.
      for (const id of removed) deletedIds.add(id);
      try { localStorage.setItem(QUOTE_HISTORY_DELETED_KEY, JSON.stringify([...deletedIds])); } catch {}
      for (const id of [...removed, ...local]) {
        try { await writeLocalHistoryRecord(id, undefined, true); removed.add(id); }
        catch (error) { if (id.startsWith("LOCAL-")) { failed.add(id); reason ||= "Local history cleanup failed"; } else cleanupFailed.push(id); }
      }
      for (const id of removed) deletedIds.add(id);
      activeRemoteQuoteIdsRef.current = activeRemoteQuoteIdsRef.current.filter(id => !removed.has(id));
      try {
        localStorage.setItem(QUOTE_HISTORY_DELETED_KEY, JSON.stringify(Array.from(deletedIds)));
        if (removed.has(localStorage.getItem(LAST_DRAFT_QUOTE_KEY) || "")) localStorage.removeItem(LAST_DRAFT_QUOTE_KEY);
      } catch { cleanupFailed.push("browser cache"); }
      setQuotes(current => { const next = current.filter(item => !removed.has(item.id)); persistQuoteCache(next); return next; });
      setDeleteQuoteTarget([]);
      setMsg(`${removed.size} of ${targets.length} quotations deleted.${failed.size ? ` Failed (retained): ${failed.size}. ${reason}` : ""}${cleanupFailed.length ? " Some local cache cleanup could not be confirmed." : ""}`);
    } finally { historyDeleteLock.current = false; setHistoryDeleting(false); }
  };

  const trainingCandidates = (): BatchWorkspace[] => {
    const current = snapshotActiveBatch();

    if (current.length) {
      return current.filter((item) => item.file && item.analysis && item.drawing);
    }

    if (file && analysis && drawing) {
      return [{
        id: activeBatchId || `${analysis.file_hash}-single`,
        file,
        analysis,
        drawing,
        rows,
        summary
      }];
    }

    return [];
  };

  const generateQuotation = async () => {
    if (!drawing) return;
    if (categoryReviewBlocked()) {setMsg("Resolve failed or unconfirmed drawing categories before generating a quotation.");return;}
    if (missingCostRateRows.length) {setMsg("Complete missing material weights and rates before generating a quotation.");return;}

    const items = currentBatchPayload();
    const materialIssue=quotationMaterialIssue(items);if(materialIssue){setMsg(materialIssue);return;}
    if(items.some(item=>!item.rows.length||item.rows.some(costInputMissing))){setMsg("Complete missing cost quantities and rates for every drawing before generating the quotation.");return;}

    if (items.length <= 1) {
      const quotationCadPreview = quotationCadPreviewRef.current;

      await api.exportPdf(
        items[0]?.drawing||releaseDrawing(drawing,analysis?.ai_raw),
        rows,
        liveCostSummary,
        customer,
        reviewedEngineeringData,
        quotationCadPreview && quotationCadPreview.hash === analysis?.file_hash
          ? quotationCadPreview.image
          : (analysis?.preview_image || "")
      );
    } else {
      await api.exportBatchPdf(
        customer,
        quoteMode,
        items
      );
    }

    // PDF/ZIP download finishes first. Then immediately ask for explicit
    // Training Dataset approval and persist this download in Quotation History.
    setTrainingPromptItems(trainingCandidates());
    void recordDownloadedQuotation();
  };

  const sendCurrentQuotationToTraining = async () => {
    if (!trainingPromptItems.length || trainingBusy) return;

    setTrainingBusy(true);

    try {
      const results = await Promise.allSettled(
        trainingPromptItems.map((item) =>
          api.sendTrainingSample({
            file: item.file,
            extractionId: item.analysis.extraction_id,
            fileHash: item.analysis.file_hash,
            customer,
            drawing: item.drawing,
            rows: item.rows,
            summary: item.summary,
            aiRaw: item.analysis.ai_raw || {}
          })
        )
      );

      const saved = results.filter((result) => result.status === "fulfilled").length;
      const failed = results.length - saved;

      setTrainingPromptItems([]);
      void refresh();

      setMsg(
        failed
          ? `${saved} drawing(s) sent to Training Dataset; ${failed} failed to save.`
          : `${saved} drawing(s) sent to Training Dataset with original drawing + final reviewed costing.`
      );
    } finally {
      setTrainingBusy(false);
    }
  };

  const openRates = () => {
    navigateToView("rates");
    setRateTab("MATERIAL");
    setRateSearch("");

    // Rate Master should open immediately from cached state. Refresh only its
    // two required resources in parallel instead of waiting for dashboard/history.
    void Promise.allSettled([api.getRates(setRateCloudStatus), api.getRateCatalog()]).then(([rateResult, catalogResult]) => {
      if (rateResult.status === "fulfilled") setRates(rateResult.value);
      else setRateCloudStatus("unavailable");
      if (catalogResult.status === "fulfilled") setCatalog(catalogResult.value);
    });
  };

  const restoreStarterRates = async () => {
    setBusy(true);
    try {
      const restored = await api.restoreDefaultRates();
      setRates(restored);
      setCatalog(await api.getRateCatalog());
      setRateSearch("");
      setMsg(`Starter Rate Master restored: ${restored.length} total rate rows available.`);
    } catch (error) {
      setMsg(error instanceof Error ? error.message : "Could not restore starter rates.");
    } finally {
      setBusy(false);
    }
  };

  const applyWorkbookRates = async () => {
    setBusy(true);
    try {
      const updated = await api.applyWorkbookRates();
      setRates(updated);
      setCatalog(await api.getRateCatalog());
      setMsg("Workbook unit rates saved to Rate Master. Unrelated custom rates retained.");
    } catch (error) {
      setMsg(error instanceof Error ? error.message : "Workbook rates could not be saved.");
    } finally { setBusy(false); }
  };

  const filteredRates = rates.filter((rate) => {
    const tabOk = rateTab === "ALL" || (rateTab === "SHEETS" ? rate.category === "MATERIAL" && rate.unit === "sheet" : rateTab === "STOCK" ? rate.category === "MATERIAL" && /^(bar|length)$/.test(rate.unit) : rateTab === "MATERIAL" ? rate.category === "MATERIAL" && !/^(sheet|bar|length)$/.test(rate.unit) : rate.category === rateTab);
    const q = rateSearch.trim().toLowerCase();
    const searchOk = !q || `${rate.name} ${rate.grade} ${rate.unit}`.toLowerCase().includes(q);
    return tabOk && searchOk;
  });

  const showRateGrade = rateTab === "MATERIAL" || rateTab === "STOCK" || (rateTab === "ALL" && filteredRates.some(rate => rate.category === "MATERIAL"));

  const commercialSettingField = (id: string) => ({"COMM-WASTE":"material_wastage_pct", "COMM-OH":"overhead_pct", "COMM-MARKUP":"markup_pct"} as const)[id as "COMM-WASTE"|"COMM-OH"|"COMM-MARKUP"];

  const updateRateLocal = (id: string, patch: Partial<RateItem>, commit = false) => {
    const previous = rateDrafts.current[id];
    const base = previous?.value || rates.find(r => r.id === id);
    if (!base) return;
    const next = {...base, ...patch};
    rateDrafts.current[id] = {value:next, patch:{...previous?.patch,...patch}};
    setRateDraftView(current => ({...current,[id]:next}));
    if (commit) void saveRateRow(next);
  };

  const saveRateRow = async (rate: RateItem) => {
    const draft = rateDrafts.current[rate.id];
    if (!draft || savingRateDrafts.current.has(draft)) return;
    const value = draft.value;
    if (!value.name.trim() || !value.unit.trim() || !Number.isFinite(value.price) || value.price < 0 || (value.category === "MATERIAL" && !value.grade.trim())) {
      setMsg("Rate not saved: enter valid name, unit, grade and non-negative price."); return;
    }
    savingRateDrafts.current.add(draft);
    setMsg("Saving rate…");
    try {
      const saved = await api.patchRate(rate.id, draft.patch);
      if (rateDrafts.current[rate.id] === draft) {
        delete rateDrafts.current[rate.id];
        setRateDraftView(current=>{const next={...current};delete next[rate.id];return next;});
      }
      setRates(current => current.map(item => item.id === saved.id ? saved : item));
      const settingField = commercialSettingField(saved.id);
      if (settingField) {
        setSettings(current => current ? {...current, [settingField]:saved.price} : current);
        if(liveRowsRef.current.length) await recalc(liveRowsRef.current, {[settingField]:saved.price, material_wastage_override:commercialAmountOverrides.material_wastage, overhead_override:commercialAmountOverrides.overhead, markup_override:commercialAmountOverrides.markup, selling_price_override:null});
      } else await reflectRateMasterInSheet(undefined,saved);
      setMsg(`${saved.name} saved to database.`);
    } catch (error) {
      setMsg(`Rate NOT saved: ${error instanceof Error ? error.message : "Retry Save"}`);
    } finally { savingRateDrafts.current.delete(draft); }
  };

  const removeRate = async (id: string) => {
    try {
      await api.deleteRate(id);
      setRates((current) => current.filter((rate) => rate.id !== id));
      setMsg("Rate removed.");
    } catch (error) {
      setMsg(error instanceof Error ? error.message : "Delete failed.");
    }
  };

  const materialNames = Object.keys(catalog?.materials || {});

  const processOptions = Array.from(new Set([
    ...(catalog?.processes || []),
    ...rates.filter((rate) => rate.category === "PROCESS").map((rate) => rate.name)
  ].filter(Boolean)));

  const labourOptions = Array.from(new Set([
    ...(catalog?.labour || []),
    ...rates.filter((rate) => rate.category === "LABOUR").map((rate) => rate.name)
  ].filter(Boolean)));

  const otherOptions = Array.from(new Set(
    rates
      .filter((rate) => rate.category === "OTHER")
      .map((rate) => rate.name)
      .filter(Boolean)
  ));

  const materialUnitOptions = Array.from(new Set([
    draftRate.category === "MATERIAL" ? draftRate.unit : "",
    "kg", "g", "ton", "sheet", "bar", "length", "piece"
  ].filter(Boolean)));

  const processUnitOptions = Array.from(new Set([
    draftRate.category === "PROCESS" ? draftRate.unit : "",
    "sec", "min", "hr", "job", "bend", "operation", "kg", "m·mm", "inch", "m", "hole", "stud"
  ].filter(Boolean)));

  const labourUnitOptions = Array.from(new Set([
    draftRate.category === "LABOUR" ? draftRate.unit : "",
    "sec", "min", "hr", "day", "shift", "part-time", "overtime"
  ].filter(Boolean)));

  const otherUnitOptions = Array.from(new Set([
    draftRate.category === "OTHER" ? draftRate.unit : "",
    "job", "each", "piece"
  ].filter(Boolean)));

  const unitOptions =
    draftRate.category === "MATERIAL"
      ? materialUnitOptions
      : draftRate.category === "PROCESS"
        ? processUnitOptions
        : draftRate.category === "LABOUR"
          ? labourUnitOptions
          : draftRate.category === "COMMERCIAL"
            ? ["%"]
            : otherUnitOptions;

  const rateRowUnitOptions = (rate: RateItem) =>
    Array.from(new Set([
      rate.unit,
      ...(rate.category === "MATERIAL"
        ? ["kg", "g", "ton", "sheet", "bar", "length", "piece"]
        : rate.category === "PROCESS"
          ? ["sec", "min", "hr", "job", "bend", "operation", "kg", "m·mm", "inch", "m", "hole", "stud"]
          : rate.category === "LABOUR"
            ? ["sec", "min", "hr", "day", "shift", "part-time", "overtime"]
            : rate.category === "COMMERCIAL"
              ? ["%"]
              : ["job", "each", "piece"])
    ].filter(Boolean)));

  const gradeOptions = draftRate.category === "MATERIAL"
    ? Array.from(new Set([
        ...(catalog?.materials[draftRate.name] || []),
        draftRate.grade !== "__CUSTOM__" ? draftRate.grade : ""
      ].filter(Boolean)))
    : [];

  const startCustomRateOption = (
    field: "material" | "process" | "labour" | "other" | "unit"
  ) => {
    setCustomRateField(field);
    setCustomRateValue("");
  };

  const confirmCustomRateOption = () => {
    const value = customRateValue.trim();
    if (!value || !customRateField) return;

    if (customRateField === "unit") {
      setDraftRate((current) => ({ ...current, unit: value }));
    } else if (customRateField === "material") {
      setDraftRate((current) => ({
        ...current,
        name: value,
        grade: "__CUSTOM__"
      }));
      setCustomGrade("");
    } else {
      setDraftRate((current) => ({ ...current, name: value }));
    }

    setCustomRateField(null);
    setCustomRateValue("");
  };

  const reflectRateMasterInSheet = async (_nextRates?: RateItem[], savedRate?:RateItem) => {
    try {
      const currentRows = liveRowsRef.current;
      if (currentRows.length) {
        const targetRows=savedRate?currentRows.filter(row=>row.rateId===savedRate.id&&!row.rateSource.startsWith("Manual Override")):currentRows;
        if(targetRows.length){
          const linked=await api.applySavedRates(targetRows);
          const byId=new Map(linked.map(row=>[row.id,row]));
          if(liveRowsRef.current===currentRows)await recalc(currentRows.map(row=>byId.get(row.id)||row));
        }
      }

      const nextCatalog = await api.getRateCatalog();
      setCatalog(nextCatalog);


    } catch (error) {
      setMsg(
        error instanceof Error
          ? `Rate saved, but sheet refresh failed: ${error.message}`
          : "Rate saved, but sheet refresh failed."
      );
    }
  };

  const addRate = async () => {
    const grade = draftRate.grade === "__CUSTOM__" ? customGrade.trim() : draftRate.grade;
    const payload: RateItem = { ...draftRate, grade };
    if (!payload.name.trim()) return setMsg("Enter/select an item name.");
    if (payload.category === "MATERIAL" && !payload.grade.trim()) return setMsg("Select or enter a material grade.");
    if (!payload.unit.trim()) return setMsg("Enter a unit.");
    try {
      const saved = await api.addRate(payload);
      setRates(current=>[...current,saved]);
      await reflectRateMasterInSheet(undefined,saved);
      setDraftRate(blankRate());
      setCustomGrade("");
      setCustomRateField(null);
      setCustomRateValue("");
      setShowAddRate(false);
      setRateTab(saved.category);
      setMsg("New rate added. It is now available to automatic costing and sheet dropdowns.");
    } catch (error) {
      setMsg(error instanceof Error ? error.message : "Could not add rate.");
    }
  };

  const hasActiveDrawing =
    Boolean(file)
    || files.length > 0
    || Boolean(analysis)
    || batchItems.length > 0;

  const engineeringArtifactStage: "red" | "yellow" | "green" =
    !hasActiveDrawing
      ? "red"
      : step >= 3 && rows.length > 0
        ? "green"
        : "yellow";

  const saveCurrentWorkspaceNow = async (navigationView: View = view) => {
    // Navigation must save the durable quotation-lifetime preview sources.
    // Never replace a valid STEP/PDF/image File with a transient empty state.
    const snapshot = captureCurrentWorkflowSnapshot();
    snapshot.view = navigationView;
    snapshot.step = Math.min(4, Math.max(1, Number(step || 1)));
    snapshot.savedAt = new Date().toISOString();

    saveWorkspaceToDatabase(snapshot);
    await persistLocalWorkspace(snapshot);
  };

  const navigateToView = (target: View) => {
    if (endingProcessRef.current) return;
    if (hasActiveDrawing) {
      void saveCurrentWorkspaceNow(target).catch((error) => {
        console.warn(`Could not persist quotation before opening ${target}.`, error);
      });
    }
    setView(target);
  };

  const openEngineeringArtifact = (target: "dfm" | "bom") => {
    const activeWorkspace = batchItemsRef.current.find(
      (item) => item.id === activeBatchId
    );

    if (activeWorkspace) {
      if (target === "dfm") {
        const matching = dfmReports.find(
          (report) =>
            report.file_hash === activeWorkspace.analysis.file_hash
        );

        if (matching) setSelectedDfmId(matching.id);
      } else {
        const matching = bomReports.find(
          (report) =>
            report.file_hash === activeWorkspace.analysis.file_hash
        );

        if (matching) setSelectedBomId(matching.id);
      }
    }

    // Save exact source/review/cost state before leaving the workflow.
    void saveCurrentWorkspaceNow(view === "workflow" ? "workflow" : view)
      .catch(() => undefined)
      .finally(() => setView(target));
  };

  const restoreWorkspaceDataset = async (datasetId: string) => {
    const saved = await loadWorkspaceDataset(datasetId);
    if (!saved) return;
    if(saved.archived){setView("quotes");setMsg("This process has ended. Reopen it from Quotation History.");return;}
    processEndedRef.current=false;
    applyPersistedWorkflow(saved, true);
    setMsg(
      `${saved.datasetName || "Workspace dataset"} restored. Last saved ${
        saved.savedAt ? new Date(saved.savedAt).toLocaleString() : ""
      }.`
    );
    await saveWorkflowDraft(saved);
  };

  const removeWorkspaceDataset = async (datasetId: string) => {
    const item = workspaceDatasets.find((dataset) => dataset.datasetId === datasetId);
    setDeleteArtifactTarget({ kind: "workspace", id: datasetId, label: item?.datasetName || "saved workspace dataset" });
  };

  const saveWorkspaceToDatabase = (snapshot: PersistedWorkflowDraft, quoteIds: string[] = []) => {
    const datasetId = snapshot.datasetId;
    if (!datasetId) return;

    // Empty navigation/category-selection screens do not need cloud documents.
    if(!snapshot.drawing && !snapshot.analysis && !snapshot.file && !snapshot.modelFile && !snapshot.files?.length && !snapshot.sourceFiles?.length && !snapshot.batchItems?.length && !quoteIds.length && !snapshot.remoteQuoteIds?.length) return;
    const capturedQuoteIds = [...(snapshot.remoteQuoteIds || []), ...quoteIds];
    remoteWorkspaceSaveQueueRef.current?.enqueue(datasetId,async () => {
      const candidates = [
        ...(snapshot.sourceFiles || []),
        ...(snapshot.files || []),
        ...(snapshot.file ? [snapshot.file] : []),
        ...(snapshot.modelFile ? [snapshot.modelFile] : []),
        ...(snapshot.batchItems || []).map((item) => item?.file)
      ].filter(isBrowserFile);
      const uniqueFiles = Array.from(new Map(candidates.map((item) => [fileKey(item), item])).values());

      const uploadedRefs = await Promise.all(uniqueFiles.map(async (selected) => {
        const sourceKey = fileKey(selected);
        const uploaded = await api.uploadWorkspaceFile(datasetId,selected,isVisualCadFormat(selected) ? "model" : "drawing");
        const ref = { ...uploaded, mime_type: selected.type || "application/octet-stream", lastModified: selected.lastModified, sourceKey };
        const key = `${selected.name}-${selected.size}-${selected.lastModified}`;
        setUploadedFileStatus(current=>({...current,[key]:"uploaded"}));
        return ref;
      }));

      const savedQuoteIds = Array.from(new Set([
        ...capturedQuoteIds
      ].filter(Boolean)));
      const remoteFiles = [
        ...(snapshot.remoteFiles || []),
        ...uploadedRefs
      ].filter((item, index, values) => values.findIndex((other) => other.id === item.id) === index);

      const payload: Record<string, unknown> = {
        view: snapshot.view,
        step: snapshot.step,
        quotationCategory: snapshot.quotationCategory || "",
        activeBatchId: snapshot.activeBatchId,
        quoteMode: snapshot.quoteMode,
        analysis: snapshot.analysis,
        drawing: snapshot.drawing,
        rows: snapshot.rows,
        summary: snapshot.summary,
        finalPriceOverride: snapshot.finalPriceOverride,
        commercialAmountOverrides: snapshot.commercialAmountOverrides,
        customer: snapshot.customer,
        datasetId: snapshot.datasetId,
        datasetName: snapshot.datasetName,
        dfmReports: snapshot.dfmReports,
        bomReports: snapshot.bomReports,
        selectedDfmId: snapshot.selectedDfmId,
        selectedBomId: snapshot.selectedBomId,
        savedAt: snapshot.savedAt,
        primaryFileKey: snapshot.file ? fileKey(snapshot.file) : (snapshot.sourceFiles?.[0] ? fileKey(snapshot.sourceFiles[0]) : ""),
        modelFileKey: snapshot.modelFile ? fileKey(snapshot.modelFile) : "",
        activeSourceKey: snapshot.activeSourceKey || "",
        previewSourceKey: snapshot.previewSourceKey || "",
        quoteIds: savedQuoteIds,
        archived: snapshot.archived === true,
        remoteFiles,
        sourceFiles: uniqueFiles.map((item) => ({
          sourceKey: fileKey(item), name: item.name, size: item.size, type: item.type, lastModified: item.lastModified
        })),
        files: (snapshot.files || []).filter(isBrowserFile).map((item) => ({
          sourceKey: fileKey(item), name: item.name, size: item.size, type: item.type, lastModified: item.lastModified
        })),
        batchItems: (snapshot.batchItems || []).map((item) => ({
          id: item.id, fileKey: fileKey(item.file), analysis: item.analysis, drawing: item.drawing, rows: item.rows, summary: item.summary, finalPriceOverride: item.finalPriceOverride, commercialAmountOverrides: item.commercialAmountOverrides
        }))
      };

      await api.saveWorkspaceSession(datasetId,snapshot.datasetName,payload);
    });
  };

  const modelSourceExtensions = useMemo(
    () => new Set([
      "step", "stp", "glb", "gltf", "stl", "obj",
      "iges", "igs", "x_t", "x_b"
    ]),
    []
  );

  const isModelSource = (selected: File) =>
    isVisualCadFormat(selected);

  const allSourceFiles = (() => {
    const candidates = sourceFiles.length
      ? sourceFiles
      : quotationSourceFilesRef.current.length
        ? quotationSourceFilesRef.current
        : [
            ...files,
            ...(file ? [file] : quotationPrimaryFileRef.current ? [quotationPrimaryFileRef.current] : []),
            ...(modelFile ? [modelFile] : quotationModelFileRef.current ? [quotationModelFileRef.current] : [])
          ];
    const unique = new Map<string, File>();
    candidates.filter(isBrowserFile).forEach((selected) => unique.set(fileKey(selected), selected));
    return Array.from(unique.values());
  })();

  const activeSource =
    allSourceFiles.find((selected) => fileKey(selected) === activeSourceKey)
    || allSourceFiles[0]
    || quotationPrimaryFileRef.current
    || quotationModelFileRef.current
    || null;

  // Drawing Review owns a stable preview selection. DFM/BOM selectors continue
  // using activeSourceKey for their own report context without changing this key.
  const keyedPreviewSource = previewSourceKey
    ? allSourceFiles.find((selected) => fileKey(selected) === previewSourceKey) || null
    : null;
  const drawingPreviewSource =
    keyedPreviewSource
    || (previewSourceKey && fileKey(persistentPreviewFile) === previewSourceKey ? persistentPreviewFile : null)
    || (previewSourceKey && fileKey(persistentPreviewFileRef.current) === previewSourceKey ? persistentPreviewFileRef.current : null)
    || (!previewSourceKey ? (persistentPreviewFile || persistentPreviewFileRef.current || activeSource) : null)
    || quotationPrimaryFileRef.current
    || quotationModelFileRef.current
    || null;

  // Keep one concrete source File for the entire quotation lifecycle. Step/view
  // navigation and DFM/BOM report selection cannot replace the Drawing Snapshot.
  useEffect(() => {
    if (!isBrowserFile(drawingPreviewSource)) return;
    persistentPreviewFileRef.current = drawingPreviewSource;
    setPersistentPreviewFile((current) => fileKey(current) === fileKey(drawingPreviewSource) ? current : drawingPreviewSource);
    setPreviewSourceKey((current) => current || fileKey(drawingPreviewSource));
  }, [drawingPreviewSource]);

  // Preview URL follows the quotation-lifetime source rather than transient page
  // state, so Back/Next and Draft continuation cannot blank PDF/image previews.
  useEffect(() => {
    const previewFile = drawingPreviewSource && !isVisualCadFormat(drawingPreviewSource)
      ? drawingPreviewSource
      : null;
    if (!previewFile) {
      setFileUrl("");
      setFileUrlSourceFile(null);
      return;
    }
    const url = URL.createObjectURL(previewFile);
    setFileUrl(url);
    setFileUrlSourceFile(previewFile);
    return () => URL.revokeObjectURL(url);
  }, [drawingPreviewSource]);

  const currentPreviewUrl =
    drawingPreviewSource && fileUrlSourceFile === drawingPreviewSource
      ? fileUrl
      : "";
  const previewExtension = drawingPreviewSource?.name.split(".").pop()?.toLowerCase() || "";
  const isPdfPreview = drawingPreviewSource?.type === "application/pdf" || previewExtension === "pdf";
  const isImagePreview = Boolean(
    drawingPreviewSource
    && ((drawingPreviewSource.type || "").startsWith("image/")
      || ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"].includes(previewExtension))
  );

  const applyRecoveredEvidence = (evidence: AIExtraction) => {
                  if(!analysis || !drawing || (evidence.evidence_hash && /^[a-f0-9]{64}$/i.test(analysis.file_hash) && evidence.evidence_hash.toLowerCase()!==analysis.file_hash.toLowerCase())) return;
                  const {evidence_preview,evidence_pages,evidence_page_count,drawing_locations,geometry_locations,evidence_version,evidence_hash}=evidence;
                  const nextRaw:AIExtraction={...analysis.ai_raw,evidence_preview,evidence_pages,evidence_page_count,drawing_locations,geometry_locations,evidence_version,evidence_hash};
                  const recoveredThickness=Number(evidence.thickness_mm||0);
                  if(recoveredThickness>0 && !(Number(drawing.thickness_mm||0)>0) && !analysis.ai_raw?.review_draft_edited && editedReviewHashRef.current !== analysis.file_hash) {
                    nextRaw.thickness_mm=recoveredThickness;nextRaw.thickness_basis=evidence.thickness_basis;
                    nextRaw.dimensions=uniqueDimensionRows([...(nextRaw.dimensions||[]),...(evidence.dimensions||[])]);
                    const normalized=enrichPartSummary({...analysis,preview_image:evidence_preview||analysis.preview_image,drawing:{...drawing,thickness_mm:recoveredThickness},rows,ai_raw:nextRaw});
                    setAnalysis(normalized);setDrawing(normalized.drawing);setRows(normalized.rows);const version=++calculationVersionRef.current;void api.calculateQuote(normalized.rows).then(value=>{if(version===calculationVersionRef.current)setSummary(value);}).catch(()=>undefined);
                  } else {setAnalysis(current=>current?.file_hash===analysis.file_hash?{...current,preview_image:evidence_preview||current.preview_image,ai_raw:{...current.ai_raw,evidence_preview,evidence_pages,evidence_page_count,drawing_locations,geometry_locations,evidence_version,evidence_hash}}:current);}
                
  };

  const selectedDfm = dfmReports.find((item) => item.id === selectedDfmId) || dfmReports.at(-1) || null;
  const selectedBom = bomReports.find((item) => item.id === selectedBomId) || bomReports.at(-1) || null;

  const selectedDfmWorkspace = selectedDfm
    ? batchItems.find(
        (item) =>
          item.analysis.file_hash === selectedDfm.file_hash
      )
    : null;

  const selectedBomWorkspace = selectedBom ? batchItems.find(item=>item.analysis.file_hash===selectedBom.file_hash) : null;
  const dfmEvidenceAnalysis = selectedDfmWorkspace?.analysis || (analysis?.file_hash===selectedDfm?.file_hash ? analysis : null);
  const bomEvidenceAnalysis = selectedBomWorkspace?.analysis || (analysis?.file_hash===selectedBom?.file_hash ? analysis : null);
  const selectedDfmSourceFile = selectedDfmWorkspace?.file || null;
  const selectedDfmHas3D =
    Boolean(selectedDfmSourceFile && isModelSource(selectedDfmSourceFile));

  const dfmProcessingCount = Object.values(dfmJobs).filter((value) => value === "processing").length;
  const bomProcessingCount = Object.values(bomJobs).filter((value) => value === "processing").length;

  const selectedDfmPassCount = selectedDfm?.checks.filter((item) => item.result === "PASS").length || 0;
  const selectedDfmReviewCount = selectedDfm?.checks.filter((item) => item.result === "REVIEW").length || 0;
  const selectedDfmFailCount = selectedDfm?.checks.filter((item) => item.result === "FAIL").length || 0;
  const selectedDfmAttentionCount = selectedDfmReviewCount + selectedDfmFailCount;

  const selectedBomMaterialCount = selectedBom?.items.filter((item) =>
    item.category === "Raw Material" || item.category === "Manufactured Part"
  ).length || 0;

  const selectedBomStandardCount = selectedBom?.items.filter((item) =>
    item.category === "Standard Part" || item.category === "Purchased Part"
  ).length || 0;

  const selectedBomMissingCount = selectedBom?.items.filter((item) =>
    !String(item.description || "").trim()
    || !String(item.unit || "").trim()
    || Number(item.quantity || 0) <= 0
    || (
      item.category === "Raw Material"
      && !String(item.material || "").trim()
    )
  ).length || 0;

  const selectedBomTotalCost = selectedBom?.items.reduce(
    (sum, item) => sum + Number(item.total_cost || 0),
    0
  ) || 0;

  const updateDfm = (next: DfmReport) => {
    setDfmReports((current) => current.map((item) => item.id === next.id ? next : item));
  };

  const updateBom = (next: BomReport) => {
    setBomReports((current) => current.map((item) => item.id === next.id ? next : item));
  };

  const applyBomPurchaseCosts = (report: BomReport) => {
    if (!analysis || report.file_hash !== analysis.file_hash) return;
    const scope = analysis.ai_raw?.quotation_scope || scopes[0];
    if (![scopes[0], scopes[1]].includes(scope)) { setMsg("Purchased components are excluded by the current quotation scope."); return; }
    const purchases: CostRow[] = report.items.filter(item => ["Standard Part", "Purchased Part"].includes(item.category)).map((item, index) => ({
      id: `bom-purchase-${index}`, category: "OTHER", item: item.description, drawingQty: String(item.quantity), costingQty: Math.max(0, Number(item.quantity || 0)), unit: item.unit, rate: Math.max(0, Number(item.unit_cost || 0)), cost: Math.max(0, Number(item.quantity || 0)) * Math.max(0, Number(item.unit_cost || 0)), confidence: "Estimated", rateSource: "BOM supplier rate", criticalScore: Number(item.unit_cost) > 0 ? 50 : 100
    }));
    void recalc([...rows.filter(row => !row.id.startsWith("bom-purchase-")), ...purchases]);
    setMsg("BOM purchase costs applied to the active quotation. Review any missing supplier rates.");
  };

  const renameDfm = (report: DfmReport) => {
    const name = window.prompt("Rename DFM report", report.name)?.trim();
    if (name) updateDfm({ ...report, name });
  };

  const renameBom = (report: BomReport) => {
    const name = window.prompt("Rename BOM", report.name)?.trim();
    if (name) updateBom({ ...report, name });
  };

  const deleteDfm = (report: DfmReport) => {
    setDeleteArtifactTarget({ kind: "dfm", id: report.id, label: report.name || "DFM report" });
  };

  const deleteBom = (report: BomReport) => {
    setDeleteArtifactTarget({ kind: "bom", id: report.id, label: report.name || "BOM report" });
  };

  const confirmDeleteArtifact = async () => {
    const target = deleteArtifactTarget;
    if (!target) return;
    setDeleteArtifactTarget(null);

    if (target.kind === "workspace") {
      try {
        await remoteWorkspaceSaveQueueRef.current?.cancel(target.id);
        await deleteWorkspaceDataset(target.id);
        await refreshWorkspaceDatasets();
        setMsg(`${target.label} deleted.`);
      } catch (error) {
        setMsg(error instanceof Error ? error.message : "Delete failed.");
      }
      return;
    }

    if (target.kind === "dfm") {
      setDfmReports((current) => current.filter((item) => item.id !== target.id));
      if (selectedDfmId === target.id) setSelectedDfmId("");
      setMsg(`${target.label} deleted.`);
      return;
    }

    setBomReports((current) => current.filter((item) => item.id !== target.id));
    if (selectedBomId === target.id) setSelectedBomId("");
    setMsg(`${target.label} deleted.`);
  };

  useEffect(() => {
    if ((step !== 3 && step !== 4) || view !== "workflow" || !drawing || !analysis) return;
    setPremiumEstimate(null);
    const timer = window.setTimeout(() => { void refreshPremiumEstimate(); }, 180);
    return () => {window.clearTimeout(timer);premiumVersionRef.current += 1;};
  }, [step, view, drawing?.drawing_no, drawing?.revision, rows.length, analysis?.extraction_id, refreshPremiumEstimate]);

  useEffect(() => {
    let active = true;
    api.getPremiumKpis().then((value) => { if (active) setPremiumKpis(value); }).catch(() => {});
    return () => { active = false; };
  }, [quotes.length]);

  const materialCalcVolume = materialVolumeMm3(materialCalculator);
  const materialCalcUnitWeight = materialCalcVolume * Math.max(0, materialCalculator.densityKgM3) / 1_000_000_000;
  const materialCalcGeometricWeight = materialCalcUnitWeight * Math.max(0, materialCalculator.quantity);
  const materialCalcPredictedBaseWeight = materialCalculator.predictedBaseWeightKg > 0
    ? materialCalculator.predictedBaseWeightKg
    : (materialCalculator.predictedTotalWeightKg > 0 ? Math.max(0, materialCalculator.predictedTotalWeightKg - 1) : 0);
  const stockEstimate = estimateStock({...materialCalculator,unitVolumeMm3:materialCalcVolume});
  const materialCalcTotalWeight = materialCalculator.purchaseStock ? (stockEstimate?.purchasedKg || 0) : materialCalcPredictedBaseWeight > 0
    ? materialCalcPredictedBaseWeight + Math.max(0, materialCalculator.allowanceKg)
    : (materialCalcGeometricWeight > 0 ? materialCalcGeometricWeight + Math.max(0, materialCalculator.allowanceKg) : 0);
  const materialCalcAmount = materialCalcTotalWeight * Math.max(0, materialCalculator.pricePerKg);

  return (
    <main className={`app ${sideOpen ? "" : "sidebar-collapsed"}`}>
      <aside className={`side ${sideOpen ? "" : "closed"}`}>
        <div className="sidebar-brand-row">
          <div className="brand">
            <span className="dfab-logo-placeholder" aria-label="DFAB logo placeholder">
              <img
                src="/dfab-logo.png"
                alt="DFAB Logo"
                onError={(e) => {
                  e.currentTarget.style.display = "none";
                }}
              />
              <em>DFAB</em>
            </span>
            <div><b>AI Quotation</b><small>Manufacturing Costing</small></div>
          </div>
          <button
            className="sidebar-toggle sidebar-toggle-inline"
            type="button"
            onClick={() => setSideOpen(false)}
            title="Close menu"
            aria-label="Close menu"
          >
            ‹
          </button>
        </div>
        <nav>
          <button type="button" className={view === "dashboard" ? "active" : ""} onClick={() => navigateToView("dashboard")}>Dashboard</button>
          <div className="new-quotation-nav-row">
            <button type="button" className="new-quotation-nav-main" onClick={() => void newQuote()}>New Quotation</button>
            <button
              type="button"
              className="resume-quotation-diamond"
              onClick={() => void resumeWorkingQuotation()}
              title="Continue ongoing quotation"
              aria-label="Continue ongoing quotation"
            >
              <span>◆</span>
            </button>
          </div>
          <button
            type="button"
            className={view === "quotes" ? "active" : ""}
            onClick={() => {
              navigateToView("quotes");
              void refreshQuotes();
            }}
          >
            Quotation History
          </button>
          <button type="button" className={view === "rates" ? "active" : ""} onClick={openRates}>Rate Master</button>
          <button type="button" className={view === "dfm" ? "active" : ""} onClick={() => openEngineeringArtifact("dfm")}>
            <span>DFM Report</span>
            <span className="artifact-nav-meta">
              <i className={`artifact-nav-light ${engineeringArtifactStage}`}/>
              <em>{dfmReports.length}</em>
            </span>
          </button>
          <button type="button" className={view === "bom" ? "active" : ""} onClick={() => openEngineeringArtifact("bom")}>
            <span>BOM</span>
            <span className="artifact-nav-meta">
              <i className={`artifact-nav-light ${engineeringArtifactStage}`}/>
              <em>{bomReports.length}</em>
            </span>
          </button>
          <button type="button" className={view === "dataset" ? "active" : ""} onClick={() => { navigateToView("dataset"); void refresh(); void refreshWorkspaceDatasets(); }}>Dataset Learning</button>
          <button
            type="button"
            className={`settings-nav-button ${view === "settings" ? "active" : ""}`}
            onClick={() => navigateToView("settings")}
          >
            Settings
          </button>
        </nav>
        <div className="learn">
          <b>Continuous Dataset</b>
          <small>{stats?.extractions ?? 0} extracted · {stats?.reviewed_samples ?? 0} reviewed</small>
        </div>
      </aside>

      <section className={`content ${view === "workflow" && step === 1 ? "upload-page-fixed" : ""}`}>
        {!sideOpen && (
          <button className="sidebar-open-btn" type="button" onClick={() => setSideOpen(true)} title="Open menu" aria-label="Open menu">☰</button>
        )}
        <header>
          <div>
            <p className="eyebrow">ENGINEERING AUTOMATION</p>
            <h1>{settings?.company_name || "AI Manufacturing Quotation"}</h1>
          </div>
          <div className="header-quotation-actions">
            <button
              type="button"
              className="end-process-btn header-end-process-btn"
              disabled={busy}
              onClick={() => void deleteOngoingQuotation()}
            >
              End Process
            </button>
            <button className="btn primary" onClick={newQuote}>+ New Quotation</button>
          </div>
        </header>

        <div className="message" aria-live="polite">{msg}{workspaceSyncStates[workspaceDatasetId]?.state === "deferred" && <small role="status"> — Cloud sync pending. {localDraftStates[workspaceDatasetId] === true ? "Draft saved on this device." : localDraftStates[workspaceDatasetId] === false ? "Local draft storage failed; keep this tab open." : "Keep this tab open until the local draft is saved."} Automatic retry is scheduled.</small>}{workspaceSyncStates[workspaceDatasetId]?.state === "failed" && <small role="status"> — Cloud sync rejected. Check permissions or the draft data and reopen the local draft to retry.</small>}{(rateCloudStatus === "cached" || rateCloudStatus === "unavailable") && (view === "rates" || view === "workflow") && <small role="status"> — {rateCloudStatus === "cached" ? "Rate Master uses its last confirmed cached values." : "Cloud Rate Master is unavailable; displayed rates may be estimates."} Verify rates before releasing a quotation.</small>}</div>

        {view === "dashboard" && (
          <section>
            <div className="cards four premium-dashboard-cards">
              <article><small>Total Quotations</small><b>{premiumKpis?.quotes ?? quotes.length}</b><span>{premiumKpis ? money(premiumKpis.total_value) : "Saved records"}</span></article>
              <article><small>Win Rate</small><b>{(premiumKpis?.win_rate ?? 0).toFixed(1)}%</b><span>{premiumKpis?.won ?? 0} won / accepted</span></article>
              <article><small>Estimator Learning</small><b>{premiumKpis?.actual_samples ?? stats?.training_samples ?? 0}</b><span>Actual-vs-quoted samples</span></article>
              <article><small>Rate Coverage</small><b>{rates.filter(r => r.active).length}</b><span>Active material/process/labour rates</span></article>
            </div>
            <div className="panel">
              <div className="heading row">
                <div><p className="eyebrow">START</p><h2>Drawing → Costing → Quotation</h2><p>Cost rows pull rates and criticality directly from the Rate Master.</p></div>
                <button className="btn primary" onClick={newQuote}>Upload New Drawing</button>
              </div>
              <Recent
                quotes={quotes}
                onRename={renameSavedQuote}
                onEdit={editSavedQuote}
                onDelete={deleteSavedQuote}
              />
            </div>
          </section>
        )}

        {view === "workflow" && (
          <>
            <div className="steps">
              {["Upload", "Drawing Review", "Cost Sheet", "Quotation"].map((label, i) => (
                <button
                  key={label}
                  className={`step ${step === i + 1 ? "current" : ""} ${step > i + 1 ? "done" : ""}`}
                  onClick={() => goWorkflowStep(i + 1)}
                >
                  <span>{step > i + 1 ? "✓" : i + 1}</span>{label}
                </button>
              ))}
            </div>

            {allSourceFiles.length > 0 && step >= 2 && (
              <div className="drawing-selector-box source-overview-box">
                <div className="drawing-selector-title">
                  <div>
                    <span>SOURCE OVERVIEW</span>
                    <b>
                      {batchItems.length}/{allSourceFiles.length} source file{
                        allSourceFiles.length === 1 ? "" : "s"
                      } analyzed · {allSourceFiles.length} total source file{
                        allSourceFiles.length === 1 ? "" : "s"
                      }
                    </b>
                  </div>

                  <div className="batch-selector-actions">

                    {batchFailures.length > 0 && (
                      <button
                        type="button"
                        className="retry-failed-btn"
                        disabled={busy}
                        onClick={retryFailedDrawings}
                      >
                        {busy
                          ? "Retrying..."
                          : `Retry Failed (${batchFailures.length})`}
                      </button>
                    )}

                    <button
                      type="button"
                      className="end-process-btn"
                      disabled={busy}
                      onClick={() => void deleteOngoingQuotation()}
                    >
                      End Process
                    </button>
                  </div>
                </div>

                <div className="drawing-selector-list source-selector-list">
                  {allSourceFiles.map((selected, index) => {
                    const sourceKey = fileKey(selected);
                    const model = isModelSource(selected);

                    const batchItem = batchItems.find(
                      (item) => fileKey(item.file) === sourceKey
                    );

                    const failure = batchFailures.find(
                      (item) => fileKey(item.file) === sourceKey
                    );

                    const extension =
                      selected.name.split(".").pop()?.toUpperCase() || "FILE";
                    const sourceIntelligence =
                      batchItem?.analysis.engineering_intelligence
                      || batchItem?.analysis.ai_raw?.engineering_intelligence;
                    const sourceClass = sourceIntelligence?.document_type
                      ? sourceIntelligence.document_type.replace(" Drawing", "")
                      : "";
                    const sourceRoute = sourceIntelligence?.primary_manufacturing_type || "";

                    return (
                      <div key={sourceKey} className="source-selector-item">
                        <button
                          type="button"
                          className={`${sourceKey === activeSourceKey ? "active" : ""} ${model ? "source-model" : ""}`}
                          onClick={() => {
                            setActiveSourceKey(sourceKey);
                            setPreviewSourceKey(sourceKey);

                            if (batchItem) {
                              selectBatchDrawing(batchItem.id);
                            }
                          }}
                        >
                          <small>{index + 1}/{allSourceFiles.length}</small>

                          <b>
                            {batchItem?.drawing.drawing_no
                              || selected.name.replace(/\.[^.]+$/, "")}
                          </b>

                          <span>
                            {failure
                              ? `${extension} · Failed`
                              : batchItem
                                ? batchItem.analysis.learning_source === "independent_fallback"
                                  ? `${extension} · Review Required`
                                  : sourceClass || sourceRoute
                                    ? `${sourceClass || "Part"} · ${sourceRoute || "Analyzed"} · T ${engineeringMetricOrDash(batchItem.drawing.thickness_mm, 1, "mm")} · W ${engineeringMetricOrDash(batchItem.drawing.weight_kg, 2, "kg")}`
                                    : model
                                      ? `${extension} · CAD Analyzed · T ${engineeringMetricOrDash(batchItem.drawing.thickness_mm, 1, "mm")} · W ${engineeringMetricOrDash(batchItem.drawing.weight_kg, 2, "kg")}`
                                      : `${extension} · Analyzed · T ${engineeringMetricOrDash(batchItem.drawing.thickness_mm, 1, "mm")} · W ${engineeringMetricOrDash(batchItem.drawing.weight_kg, 2, "kg")}`
                                : `${extension} · Ready`}
                          </span>
                        </button>
                        <span
                          className="source-remove-x"
                          role="button"
                          tabIndex={0}
                          title={`Remove ${selected.name}`}
                          aria-label={`Remove ${selected.name}`}
                          onClick={(event) => {
                            event.stopPropagation();
                            removeUploadedSource(selected);
                          }}
                          onKeyDown={(event) => {
                            if (event.key === "Enter" || event.key === " ") {
                              event.preventDefault();
                              event.stopPropagation();
                              removeUploadedSource(selected);
                            }
                          }}
                        >
                          ×
                        </span>
                      </div>
                    );
                  })}
                </div>

                {activeSource && isModelSource(activeSource) && (
                  <div className="source-cad-overview">
                    <span>3D/CAD SOURCE</span>

                    <div>
                      <b>{activeSource.name}</b>
                      <small>
                        {(activeSource.name.split(".").pop() || "CAD").toUpperCase()}
                        {" · "}
                        {(activeSource.size / 1024 / 1024).toFixed(2)} MB
                        {" · "}
                        Independent CAD source
                      </small>
                    </div>

                    <i>✓ Independent</i>
                  </div>
                )}

                {batchFailures.length > 0 && (
                  <div className="failed-drawing-strip">
                    {batchFailures.map((failure, index) => (
                      <div key={`${failure.file.name}-${index}`}>
                        <span>!</span>
                        <b>{failure.file.name}</b>
                        <small title={failure.error}>
                          {failure.error}
                        </small>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {step === 1 && (
              <section className="panel upload-workspace-panel">
                <div className="heading upload-workspace-heading"><p className="eyebrow">STEP 1</p><h2>Upload Engineering Drawing</h2><p>Add drawings on the left and review the selected source queue on the right.</p>{quotationCategory && !drawing && !batchItems.length && <button type="button" className="btn secondary quotation-category-change" disabled={busy} onClick={() => {setQuotationCategory("");setBatchFailures([]);setMsg("Automatic category detection enabled. Your uploaded files are preserved.");}}>Clear saved category filter</button>}</div>
                <div className="upload-workspace-grid">
                <label className="upload upload-workspace-drop">
                  <input
                    type="file"
                    multiple
                    accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff,.dxf,.dwg,.step,.stp,.glb,.gltf,.stl,.obj,.iges,.igs,.x_t,.x_b"
                    onChange={(e) => {
                      processEndedRef.current = false;
                      const selectedInputs = Array.from(e.target.files || []);

                      const modelExtensions = new Set([
                        "step", "stp", "glb", "gltf", "stl", "obj",
                        "iges", "igs", "x_t", "x_b"
                      ]);

                      const selectedModels = selectedInputs.filter((selected) => {
                        const ext = selected.name.split(".").pop()?.toLowerCase() || "";
                        return modelExtensions.has(ext);
                      });

                      const selectedDrawings = selectedInputs.filter((selected) => {
                        const ext = selected.name.split(".").pop()?.toLowerCase() || "";
                        return !modelExtensions.has(ext);
                      });

                      // Preserve ALL mixed files across repeated chooser actions.
                      // STEP first + PDF later => both remain visible in this session.
                      const sourceMap = new Map(
                        sourceFiles.map((existing) => [
                          `${existing.name}-${existing.size}-${existing.lastModified}`,
                          existing
                        ])
                      );

                      selectedInputs.forEach((selected) => {
                        sourceMap.set(
                          `${selected.name}-${selected.size}-${selected.lastModified}`,
                          selected
                        );
                      });

                      const nextSourceFiles = Array.from(sourceMap.values());

                      // Only PDF/Image/DXF/DWG-style files go through drawing analysis.
                      // CAD/STEP sources are separately stored and linked to DFM.
                      const drawingMap = new Map(
                        files.map((existing) => [
                          `${existing.name}-${existing.size}-${existing.lastModified}`,
                          existing
                        ])
                      );

                      selectedDrawings.forEach((selected) => {
                        drawingMap.set(
                          `${selected.name}-${selected.size}-${selected.lastModified}`,
                          selected
                        );
                      });

                      const nextDrawingFiles = Array.from(drawingMap.values());
                      const nextModel = selectedModels.at(-1) || modelFile || null;
                      const nextFile = nextDrawingFiles[0] || null;

                      setSourceFiles(nextSourceFiles);
                      setFiles(nextDrawingFiles);
                      setFile(nextFile);
                      setModelFile(nextModel);
                      quotationSourceFilesRef.current = nextSourceFiles;
                      quotationPrimaryFileRef.current = nextFile;
                      quotationModelFileRef.current = nextModel;

                      if (!activeSourceKey && nextSourceFiles[0]) {
                        setActiveSourceKey(fileKey(nextSourceFiles[0]));
                      }
                      if (!previewSourceKey && nextSourceFiles[0]) {
                        setPreviewSourceKey(fileKey(nextSourceFiles[0]));
                      }

                      // Instant UI response: file is accepted immediately.
                      // Original file database storage runs in background and does
                      // not keep Analyze Drawing disabled.
                      selectedInputs.forEach((selected) => {
                        const ext = selected.name.split(".").pop()?.toLowerCase() || "";
                        const role = modelExtensions.has(ext) ? "model" : "drawing";
                        const key = `${selected.name}-${selected.size}-${selected.lastModified}`;

                        setUploadedFileStatus((current) => ({
                          ...current,
                          [key]: "uploading"
                        }));

                        // Persist original files without blocking selection/analyze.
                        // Reflect the real database state instead of marking success
                        // before the request has completed.
                        window.setTimeout(() => {
                          void api
                            .uploadWorkspaceFile(
                              workspaceDatasetId,
                              selected,
                              role
                            )
                            .then(() => {
                              setUploadedFileStatus((current) => ({
                                ...current,
                                [key]: "uploaded"
                              }));
                            })
                            .catch((error) => {
                              setUploadedFileStatus((current) => ({
                                ...current,
                                [key]: "failed"
                              }));
                              setMsg(error instanceof Error
                                ? `File selected and ready to analyze, but database sync failed: ${error.message}`
                                : "File selected and ready to analyze, but database sync failed.");
                            });
                        }, 0);
                      });

                      if (selectedDrawings.length > 0) {
                        const sourceName = selectedDrawings[0].name.replace(/\.[^.]+$/, "");

                        if (!file && !files.length) {
                          setWorkspaceDatasetName(`Dataset - ${sourceName}`);
                        }

                        // New 2D drawing requires a new analysis pass, but CAD files
                        // already uploaded to this same session are preserved.
                        setBatchItems([]);
                        batchItemsRef.current = [];
                        setBatchFailures([]);
                        setActiveBatchId("");
                        setAnalysis(null);
                        setDrawing(null);
                        setRows([]);
                        setSummary(emptySummary);
                      }

                      setMsg(
                        selectedInputs.length
                          ? `${nextSourceFiles.length} source file${
                              nextSourceFiles.length === 1 ? "" : "s"
                            } selected · ${nextDrawingFiles.length} drawing file${
                              nextDrawingFiles.length === 1 ? "" : "s"
                            } drawing file${
                              nextDrawingFiles.length === 1 ? "" : "s"
                            } · all ${nextSourceFiles.length} source file${
                              nextSourceFiles.length === 1 ? "" : "s"
                            } will be analyzed independently.`
                          : "Upload a drawing to begin."
                      );

                      e.target.value = "";
                    }}
                  />
                  <span>↑</span>
                  <b>
                    {allSourceFiles.length
                      ? `${allSourceFiles.length} source file${
                          allSourceFiles.length === 1 ? "" : "s"
                        } selected`
                      : "Choose drawing(s)"}
                  </b>
                  <small>
                    PDF / Image / DXF / DWG / STEP / STP / GLB / GLTF / STL / OBJ / IGES / Parasolid
                  </small>
                </label>

                <div className="upload-queue-panel">
                  <div className="upload-queue-head">
                    <div><span>UPLOADED SOURCES</span><b>{allSourceFiles.length} file{allSourceFiles.length === 1 ? "" : "s"}</b></div>
                    <small>Scroll only this list</small>
                  </div>
                  {allSourceFiles.length > 0 ? (
                  <div className="uploaded-source-list upload-source-scroll">
                    {allSourceFiles.map((selected, index) => {
                      const key = `${selected.name}-${selected.size}-${selected.lastModified}`;
                      const status = uploadedFileStatus[key] || "uploaded";
                      const model = isModelSource(selected);

                      return (
                        <div
                          className={`uploaded-source-card ${model ? "model" : ""} ${status}`}
                          key={key}
                        >
                          <span className="uploaded-source-check">
                            {status === "failed" ? "!" : "✓"}
                          </span>

                          <div>
                            <b>{selected.name}</b>
                            <small>
                              Source {index + 1}/{allSourceFiles.length} · {(selected.name.split(".").pop() || "FILE").toUpperCase()}
                              {model ? " · 3D/CAD · independent quotation source" : " · drawing · independent quotation source"}
                              {" · "}
                              {(selected.size / 1024 / 1024).toFixed(2)} MB
                            </small>
                          </div>

                          <div className="uploaded-source-actions">
                            <em>
                              {status === "failed" ? "DB sync failed" : status === "uploading" ? "Saving…" : "Uploaded"}
                            </em>
                            <button
                              type="button"
                              className="uploaded-source-remove"
                              onClick={(event) => {
                                event.preventDefault();
                                event.stopPropagation();
                                removeUploadedSource(selected);
                              }}
                              title={`Remove ${selected.name}`}
                              aria-label={`Remove ${selected.name}`}
                            >
                              ×
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                  ) : (
                    <div className="upload-queue-empty"><b>No source selected</b><span>Uploaded drawings will appear here.</span></div>
                  )}
                </div>
                </div>

                {busy && (
                  <div className="drawing-analyze-loader" role="status" aria-live="polite">
                    <div className="loader-gear" aria-hidden="true">
                      <span/><span/><span/>
                    </div>
                    <div>
                      <b>Analyzing…</b>
                      <span>Reading engineering data and preparing output</span>
                    </div>
                    <div className="loader-track"><i/></div>
                  </div>
                )}

                <div className="actions">
                  <button
                    className="btn primary"
                    disabled={allSourceFiles.length === 0 || busy}
                    onClick={() => void analyze()}
                  >
                    {busy
                      ? "Analyzing…"
                      : allSourceFiles.length > 1
                        ? `Analyze ${allSourceFiles.length} Sources`
                        : allSourceFiles.length === 1
                          ? "Analyze Source"
                          : "Add Source to Analyze"}
                  </button>
                </div>
              </section>
            )}

            {step === 2 && busy && !drawing && (
              <section className="panel">
                <div className="heading">
                  <p className="eyebrow">STEP 2</p>
                  <h2>Analyzing Drawing…</h2>
                  <p>FastAPI is extracting drawing details. This page will fill automatically when the first result is ready.</p>
                </div>
                <div className="drawing-analyze-loader" role="status" aria-live="polite">
                  <div className="loader-gear" aria-hidden="true"><span/><span/><span/></div>
                  <div>
                    <b>Analyzing…</b>
                    <span>{analyzeProgress || "Reading engineering data"}</span>
                  </div>
                  <div className="loader-track"><i/></div>
                </div>
              </section>
            )}

            {step === 2 && !busy && !drawing && (
              <section className="panel">
                <div className="heading">
                  <p className="eyebrow">STEP 2</p>
                  <h2>Drawing analysis needs retry</h2>
                  <p>{msg || "FastAPI did not return a valid drawing result."}</p>
                </div>
                <div className="actions">
                  <button className="btn primary" onClick={() => void analyze()}>Retry Analyze</button>
                  <button className="btn secondary" onClick={() => setStep(1)}>Back to Upload</button>
                </div>
              </section>
            )}

            {drawing && (
              <section
                className="panel v114-review"
                style={{ display: step === 2 ? undefined : "none" }}
                aria-hidden={step === 2 ? undefined : true}
              >
                <div className="heading row">
                  <div><p className="eyebrow">STEP 2</p><h2>Drawing Review{quotationCategory ? ` · ${quotationCategory}` : ""}</h2><p>Confirm the material and stock inputs required for an accurate quotation.</p></div>
                  <div className="actions compact"><button className="btn secondary" disabled={busy || allSourceFiles.length !== 1} title={allSourceFiles.length !== 1 ? "Return to Upload to reanalyze multiple sources" : "Reanalyze this source and replace the current analysis"} onClick={() => { if (window.confirm("Reanalyze this drawing? Unsaved review edits will be replaced.")) void analyze(true); }}>Reanalyze</button></div>
                </div>
                {analysis?.file_hash && settings?.auto_dataset_capture !== false && candidateStates[analysis.file_hash] && <p className="muted" role="status">Dataset capture: {candidateStates[analysis.file_hash] === "synced" ? "saved as unverified candidate" : candidateStates[analysis.file_hash]}{candidateErrors[analysis.file_hash] ? ` — ${candidateErrors[analysis.file_hash]}` : ""}</p>}
                {analysis?.learning_source === "reviewed_memory" && <div className="mi-status" role="status">Previously reviewed exact drawing found. Verify saved values; material rates are recalculated on Save Review.</div>}
                <div className="review aligned-drawing-review">
                  <div className="paperbox">
                    <div className="drawing-snapshot">
                      {drawingPreviewSource && isVisualCadFormat(drawingPreviewSource)
                        ? (
                          <ModelViewer
                            key={fileKey(drawingPreviewSource)}
                            file={drawingPreviewSource}
                            issueCount={(analysis?.extraction_warnings || []).length}
                            onSnapshot={(image) => {
                              if (analysis?.file_hash) quotationCadPreviewRef.current = { hash: analysis.file_hash, image };
                            }}
                          />
                        )
                        : drawingPreviewSource && isPdfPreview
                        ? currentPreviewUrl
                          ? (
                            <iframe
                              key={fileKey(drawingPreviewSource)}
                              src={`${currentPreviewUrl}#toolbar=0&navpanes=0&view=FitH`}
                              title={`Uploaded engineering drawing: ${drawingPreviewSource.name}`}
                            />
                          )
                          : <div className="drawing-preview-loading">Loading {drawingPreviewSource.name}…</div>
                        : drawingPreviewSource && isImagePreview
                          ? currentPreviewUrl
                            ? <img key={fileKey(drawingPreviewSource)} src={currentPreviewUrl} alt={`Uploaded drawing: ${drawingPreviewSource.name}`}/>
                            : <div className="drawing-preview-loading">Loading {drawingPreviewSource.name}…</div>
                          : analysis?.preview_image
                            ? <img src={analysis.preview_image} alt="Drawing snapshot"/>
                            : (
                              <div className="drawing-outline" aria-label="Drawing outline preview">
                                <div className="outline-title">DRAWING PREVIEW</div>
                                <div className="outline-main">
                                  <i/><i/><i/><i/>
                                </div>
                                <div className="outline-titleblock">
                                  <span>{drawing.drawing_no || "Drawing No."}</span>
                                  <span>{drawing.revision || "Rev"}</span>
                                </div>
                              </div>
                            )}
                    </div>
                    <div className="snapshot-caption">
                      <b>Drawing Snapshot</b>
                      <span>{drawingPreviewSource?.name || drawing.description}</span>
                    </div>
                  </div>

                  <div className="v129-review-cards">
                    <section className="basic-review-form v115-simple-form v129-review-card" aria-label="Drawing information">
                    <h3>01 · Drawing information</h3>
                    {quotationCategory && categoryNeedsConfirmation(quotationCategory, categoryOf(analysis?.ai_raw)) && <p className="quotation-category-warning" role="alert">Drawing type differs from the saved quotation category ({quotationCategory}). Verify the drawing before continuing. <button type="button" className="btn secondary" onClick={()=>setQuotationCategory("")}>Clear saved category filter</button></p>}
                    <label><span>Drawing type{reviewFieldStatus(reviewedEngineeringData,"manufacturing_category",categoryOf(analysis?.ai_raw)) && <small className="review-field-source">{reviewFieldStatus(reviewedEngineeringData,"manufacturing_category",categoryOf(analysis?.ai_raw))}</small>}</span><select aria-label="Drawing type / manufacturing category" value={categoryOf(analysis?.ai_raw)} disabled={busy} onChange={(e) => {if(validQuotationCategory(e.target.value) && e.target.value!==categoryOf(analysis?.ai_raw))setPendingCategory(e.target.value);}}>{categories.map(item => <option key={item} value={item} disabled={item === "Review Required"}>{item === "Review Required" ? "--- · Select drawing type" : item}</option>)}</select></label>
                    {reviewedEngineeringData?.category_reanalysis && reviewedEngineeringData.category_detected_before_reanalysis && reviewedEngineeringData.category_detected_before_reanalysis !== reviewedEngineeringData.category_reanalysis && reviewedEngineeringData.category_detected_before_reanalysis !== "Review Required" && <p className="v129-basis-note" role="status">Source classification: {reviewedEngineeringData.category_detected_before_reanalysis}. Verify the selected category and stock geometry before quoting.</p>}
                    <label><span>Quotation scope</span><select value={analysis?.ai_raw?.quotation_scope || scopes[0]} onChange={(e) => applyReviewEdit(drawing, {...(reviewedEngineeringData || {}), quotation_scope: e.target.value})}>{scopes.map(item => <option key={item}>{item}</option>)}</select></label>
                    <label><span>Customer / Project Name</span><input value={customer} placeholder="Not available — enter value" onChange={(e)=>applyReviewEdit(drawing, reviewedEngineeringData || {}, e.target.value)}/></label>
                    <label><span>Drawing No.{reviewFieldStatus(reviewedEngineeringData,"drawing_no",reviewText(drawing.drawing_no)) && <small className="review-field-source">{reviewFieldStatus(reviewedEngineeringData,"drawing_no",reviewText(drawing.drawing_no))}</small>}</span><input value={reviewText(drawing.drawing_no)} placeholder="Not available — enter value" onChange={(e) => changeReviewField("drawing_no", e.target.value)}/></label>
                    <label><span>Revision{reviewFieldStatus(reviewedEngineeringData,"revision",reviewText(drawing.revision)) && <small className="review-field-source">{reviewFieldStatus(reviewedEngineeringData,"revision",reviewText(drawing.revision))}</small>}</span><input value={reviewText(drawing.revision)} placeholder="Not available — enter value" onChange={(e) => changeReviewField("revision", e.target.value)}/></label>
                    </section>
                    <section className="basic-review-form v115-simple-form v129-review-card" aria-label="Material and costing inputs">
                    <h3>02 · Material &amp; costing inputs</h3>
                    <label><span>Material{reviewFieldStatus(reviewedEngineeringData,"material",reviewText(drawing.material)) && <small className="review-field-source">{reviewFieldStatus(reviewedEngineeringData,"material",reviewText(drawing.material))}</small>}</span><input value={reviewText(drawing.material)} placeholder="Not available — enter value" onChange={(e) => changeReviewField("material", e.target.value)}/></label>
                    {reviewNeedsThickness(categoryOf(analysis?.ai_raw), analysis?.ai_raw?.quotation_scope || scopes[0]) && <label><span>Thickness{reviewFieldStatus(reviewedEngineeringData,"thickness_mm",reviewPositive(simpleReviewThickness(reviewedEngineeringData||{},drawing,categoryOf(reviewedEngineeringData)))) && <small className="review-field-source" title={reviewedEngineeringData?.stock_role_measurements?.thickness_mm?.basis}>{reviewFieldStatus(reviewedEngineeringData,"thickness_mm",reviewPositive(simpleReviewThickness(reviewedEngineeringData||{},drawing,categoryOf(reviewedEngineeringData))))}</small>}</span><div className="value-with-unit"><input type="number" step="any" min="0" placeholder="Not available — enter value" value={reviewPositive(simpleReviewThickness(reviewedEngineeringData||{},drawing,categoryOf(reviewedEngineeringData)))} onChange={(e) => {if(e.currentTarget.validity.valid)changeReviewField("thickness_mm", Number(reviewPositive(e.currentTarget.value)) || 0);}}/><em>mm</em></div></label>}
                    <label><span>Product Qty{reviewFieldStatus(reviewedEngineeringData,"quantity",drawing.quantity) && <small className="review-field-source">{reviewFieldStatus(reviewedEngineeringData,"quantity",drawing.quantity)}</small>}</span><input type="number" min="1" placeholder="Not available — enter value" value={drawing.quantity || ""} onChange={(e) => {if(e.currentTarget.validity.valid && Number.isSafeInteger(+e.target.value) && +e.target.value>0)changeReviewField("quantity", +e.target.value);}}/></label>
                    {(() => {
                      const raw=reviewedEngineeringData||{};
                      const category=categoryOf(raw);
                      const weight=reviewWeights(raw,drawing,category);
                      const fmt=(n:number)=>n>0?String(Number(n.toPrecision(7))):'---';
                      return <>
                        {weight.source==='Manual'&&(weight.printed||weight.visual)>0&&<label><span>Drawing-stated weight (kg/pc)</span><output className="v129-review-value">{fmt(weight.printed || weight.visual)}</output></label>}
                        <label><span>Weight (kg/pc)<small className="review-field-source">{weight.source}</small></span><input type="number" min="0" step="any" placeholder="Not available — enter value" value={weight.effective||''} onChange={e=>{if(e.currentTarget.validity.valid)changeReviewField("weight_kg",Number(reviewPositive(e.currentTarget.value))||0);}}/></label>
                        {weight.conflict&&<p className="v129-basis-note" role="alert">Weight sources disagree. Verify the drawing before quotation approval.</p>}
                        {!weight.printed&&!weight.visual&&weight.predictionBasis&&<p className="v129-basis-note">{weight.predictionBasis}.</p>}
                      </>;
                    })()}
                    {step === 2 && <ManufacturingReview key={`manufacturing-review-${analysis?.file_hash ?? "pending"}`} data={reviewedEngineeringData} drawing={drawing} multipleMaterials={rows.filter(r=>r.category==='MATERIAL').length>1} onChange={next => applyReviewEdit(drawing, next)}/>}
                    </section>
                  </div>
                </div>
                <div className="review-bottom-actions"><button className="btn primary" disabled={busy} onClick={saveReview}>Save Review & Continue</button></div>
              </section>
            )}

            {step === 3 && drawing && (
              <section className="panel">
                <div className="heading row">
                  <div><p className="eyebrow">STEP 3</p><h2>Engineering & Cost Sheet</h2><p>Edit each extracted table directly. Tables are arranged one-by-one in a single vertical sheet.</p></div>
                  <div className="actions compact">
                    {costSheetSaveState === "saved" && <span className="cost-sheet-save-state saved" role="status">✓ Saved</span>}
                    {costSheetSaveState === "deferred" && <span className="cost-sheet-save-state" role="status">Save not confirmed · retrying on next edit</span>}
                    <button className="btn secondary" onClick={() => void api.exportExcel(drawing, rows, liveCostSummary, customer, reviewedEngineeringData, bomReports.find(report=>report.file_hash===analysis?.file_hash)?.items || []).catch(error=>setMsg(error instanceof Error ? error.message : "Excel export failed"))}>Export Excel</button>
                    <button
                      className="btn primary"
                      disabled={batchFailures.length > 0 || missingCostRateRows.length > 0}
                      onClick={() => {
                        if (!analysis || !drawing) return;
                        setCostSheetSaveState("saving");
                        void api.saveWorkingReview({
                          extraction_id: analysis.extraction_id,
                          file_hash: analysis.file_hash,
                          drawing,
                          rows,
                          ai_raw: analysis.ai_raw || {},
                          summary: liveCostSummary,
                          commercial_overrides: {
                            ...commercialAmountOverrides,
                            selling_price: finalPriceOverride
                          }
                        }).then((result) => {
                          setCostSheetSaveState(result.status === "saved" ? "saved" : "deferred");
                          if (result.status !== "saved") {
                            setMsg(result.warning || "Cost Sheet is ready, but database save needs retry.");
                          }
                        }).catch((error) => {
                          setCostSheetSaveState("deferred");
                          setMsg(error instanceof Error ? `Cost Sheet save warning: ${error.message}` : "Cost Sheet save needs retry.");
                        });
                        goWorkflowStep(4);
                      }}
                      title={
                        batchFailures.length > 0
                          ? "Retry failed drawings before preparing quotation"
                          : missingCostRateRows.length > 0 ? "Complete unresolved cost inputs before preparing quotation" : "Prepare quotation"
                      }
                    >
                      Continue
                    </button>
                  </div>
                </div>
                <div className="sheet-details-header compact-sheet-head">
                  <div>
                    <p className="eyebrow">EXTRACTED DRAWING DATA</p>
                    <h3>Reviewed Engineering Inputs</h3>
                    <p>Values below come from the drawing extraction and your Step 2 review. Edit only where engineering correction is needed.</p>
                  </div>
                </div>

                <div className="cost-input-overview" aria-label="Reviewed costing inputs">
                  <div><span>Drawing No.</span><b>{drawing.drawing_no || "—"}</b></div>
                  <div><span>Material</span><b>{drawing.material || "—"}</b></div>
                  {["Sheet Metal","Plate Fabrication","Piping","Pressure Vessel & Tank","Structural Fabrication"].includes(categoryOf(reviewedEngineeringData)) && <div><span>Thickness</span><b>{Number(drawing.thickness_mm || 0) > 0 ? `${Number(drawing.thickness_mm).toFixed(3)} mm` : "Confirm thickness"}</b></div>}
                  <div><span>Weight / Piece</span><b>{Number(drawing.weight_kg || 0) > 0 ? `${Number(drawing.weight_kg).toFixed(3)} kg` : "—"}</b></div>
                  {!rows.some(row=>row.id==="reviewed-raw-material"||row.stockUnitWeightKg) && <div className="cost-input-edit"><span>Weight Allowance (kg)</span><input type="number" min="0" step="0.1" value={analysis?.ai_raw?.weight_prediction?.allowance_kg ?? 1} onChange={(e) => void updateWeightAllowance(e.target.value)}/></div>}
                  <div><span>Costing weight (total)</span><b>{costingWeightKg > 0 ? `${costingWeightKg.toFixed(3)} kg` : "—"}</b></div>
                  <div><span>Product Qty</span><b>{drawing.quantity || 1}</b></div>
                  <div><span>Primary Process</span><b>{categoryOf(reviewedEngineeringData)}</b></div>
                </div>

                {rows.filter(row=>row.stockCapacity&&row.stockOrderQty).map(row=>{const capacity=row.stockCapacity!, order=row.stockOrderQty!, units=Math.ceil(order/capacity);return <div key={row.id} className="cost-input-overview" aria-label="Stock material allocation"><div><span>Stock material</span><b>{row.item}</b></div><div><span>Pieces / stock</span><b>{capacity}</b></div><div><span>Stock rate</span><b>{money(row.rate)} / {row.unit}</b></div><div><span>Allocated material cost</span><b>{money(row.cost)}</b></div><div><span>Stock to purchase</span><b>{units} · {money(units*row.rate)}</b></div><div><span>Basis</span><b>{row.rateSource.includes("reviewed weight × sheet price") || (row.unit === "sheet" && row.drawingQty.includes("kg/pc")) ? "Reviewed weight × sheet price / sheet weight · 3 mm fit gap" : "3 mm gap · reusable offcuts assumed"}</b></div></div>;})}
                <EngineeringDetails data={reviewedEngineeringData} drawing={drawing} onChange={applyCostSheetEngineeringEdit}/>

                <div className="charge-cards clean-charge-cards">
                  <div><span>Material</span><b>{money(chargeTotals.material)}</b></div>
                  <div><span>Processing</span><b>{money(chargeTotals.process)}</b></div>
                  <div><span>Labour</span><b>{money(chargeTotals.labour)}</b></div>
                  <div className="charge-total"><span>Direct Cost</span><b>{money(liveCostSummary.direct_cost)}</b></div>
                </div>

                {missingCostRateRows.length > 0 && (
                  <div className="cost-attention-panel" role="status">
                    <div className="cost-attention-title">
                      <div><span>ATTENTION</span><b>{missingCostRateRows.length} unresolved cost input{missingCostRateRows.length === 1 ? "" : "s"}</b></div>
                      <small>Complete missing material weight, operation quantities and supplier/process rates in the editable cost table.</small>
                    </div>
                  </div>
                )}

                <div className="cost-grid-shell" aria-label="Raw material, manufacturing and purchased component costs">
                  <div className="cost-grid-title">
                    <div><span>COSTING</span><b>Rate Master Cost Rows</b></div>
                    <div className="cost-grid-actions">
                      <small>All input fields are editable</small>
                      <button type="button" className="material-calc-open-btn" onClick={() => openMaterialCalculator()}>Material Weight & Cost</button>
                      <button type="button" className="table-add-btn" onClick={addCostRow}>+ Add Cost Row</button>
                    </div>
                  </div>
                  <div className="ag-theme-quartz grid neat-grid">
                  <AgGridReact<CostRow>
                    rowData={rows}
                    columnDefs={columns}
                    readOnlyEdit={true} onCellEditRequest={onCostCellChanged} stopEditingWhenCellsLoseFocus={true}
                    getRowId={(p) => p.data.id}
                    defaultColDef={{ sortable: true, resizable: true }}
                  />
                </div></div>
                <SummaryView
                  weightPerPiece={drawing.weight_kg}
                  summary={liveCostSummary}
                  commercialAmountOverrides={commercialAmountOverrides}
                  finalPriceOverride={finalPriceOverride}
                  onChange={updateCommercial}
                  onPercentChange={updateCommercialPercent}
                />


                {showMaterialCalculator && (
                  <div className="material-modal-backdrop" role="presentation" onMouseDown={(event) => {
                    if (event.currentTarget === event.target) setShowMaterialCalculator(false);
                  }}>
                    <div className="material-modal" role="dialog" aria-modal="true" aria-labelledby="material-calculator-title">
                      <div className="material-modal-head">
                        <div>
                          <p className="eyebrow">MATERIAL COST</p>
                          <h3 id="material-calculator-title">Product Size → Weight → Cost</h3>
                          <p>The system reads the drawing first, predicts thickness and material weight, then applies the editable material allowance and ₹/kg rate to the quotation. Edit any value if engineering review requires it.</p>
                        </div>
                        <button type="button" className="material-modal-close" aria-label="Close material calculator" onClick={() => setShowMaterialCalculator(false)}>×</button>
                      </div>

                      {(materialCalculator.predictedBaseWeightKg > 0 || materialCalculator.predictedTotalWeightKg > 0) && (
                        <div className="material-auto-prediction-box">
                          <div><span>Drawing thickness</span><b>{materialCalculator.thicknessMm > 0 ? `${materialCalculator.thicknessMm.toFixed(3)} mm` : "Not stated / not required for stated weight"}</b></div>
                          <div><span>Drawing material weight</span><b>{materialCalcPredictedBaseWeight.toFixed(3)} kg</b></div>
                          <div><span>+ Allowance</span><b>{Math.max(0, materialCalculator.allowanceKg).toFixed(3)} kg</b></div>
                          <div><span>Costing weight</span><b>{materialCalcTotalWeight.toFixed(3)} kg</b></div>
                          <small>{materialCalculator.predictionBasis}</small>
                        </div>
                      )}

                      {materialCalculatorMissing.length > 0 && (
                        <div className="material-missing-box" role="alert">
                          <b>Complete these fields before continuing:</b>
                          <span>{materialCalculatorMissing.join(" · ")}</span>
                        </div>
                      )}

                      <div className="material-shape-row">
                        <label>
                          <span>Shape</span>
                          <select value={materialCalculator.shape} onChange={(e) => {
                            setMaterialCalculator((current) => ({ ...current, shape: e.target.value as MaterialShape }));
                            setMaterialCalculatorMissing([]);
                          }}>
                            <option value="plate">Plate / Block</option>
                            <option value="round_bar">Round Bar / Rod</option>
                            <option value="pipe">Pipe / Circular Tube</option>
                            <option value="rect_tube">Square / Rectangular Tube</option>
                            <option value="angle">Angle</option>
                          </select>
                        </label>
                        <label>
                          <span>Product Quantity</span>
                          <input type="number" min="1" step="1" value={materialCalculator.quantity || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, quantity: Number(e.target.value) }))}/>
                        </label>
                        <label>
                          <span>Density</span>
                          <div className="material-input-unit"><input type="number" min="1" step="1" value={materialCalculator.densityKgM3 || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, densityKgM3: Number(e.target.value) }))}/><em>kg/m³</em></div>
                        </label>
                        <label>
                          <span>Material Price</span>
                          <div className="material-input-unit"><input type="number" min="0" step="0.01" value={materialCalculator.pricePerKg || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, pricePerKg: Number(e.target.value) }))}/><em>₹/kg</em></div>
                        </label>
                        <label>
                          <span>Material Allowance</span>
                          <div className="material-input-unit"><input type="number" min="0" step="0.1" value={materialCalculator.allowanceKg} onChange={(e) => {
                            const next = Number(e.target.value);
                            const normalized = Number.isFinite(next) ? Math.max(0, next) : 0;
                            setMaterialCalculator((current) => ({ ...current, allowanceKg: normalized }));
                            setMaterialCalculatorMissing([]);
                            void updateWeightAllowance(String(normalized));
                          }}/><em>kg</em></div>
                        </label>
                      </div>

                      <div className="material-dimension-card">
                        <div className="material-section-title"><b>Dimensions</b><span>All dimensions in mm</span></div>
                        <div className="material-dimension-grid">
                          <label><span>Length</span><input type="number" min="0" step="0.01" value={materialCalculator.lengthMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, lengthMm: Number(e.target.value) }))}/></label>

                          {materialCalculator.shape === "plate" && (
                            <>
                              <label><span>Width</span><input type="number" min="0" step="0.01" value={materialCalculator.widthMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, widthMm: Number(e.target.value) }))}/></label>
                              <label><span>Thickness</span><input type="number" min="0" step="0.01" value={materialCalculator.thicknessMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, thicknessMm: Number(e.target.value) }))}/></label>
                            </>
                          )}

                          {materialCalculator.shape === "round_bar" && (
                            <label><span>Diameter</span><input type="number" min="0" step="0.01" value={materialCalculator.diameterMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, diameterMm: Number(e.target.value) }))}/></label>
                          )}

                          {materialCalculator.shape === "pipe" && (
                            <>
                              <label><span>Outer Diameter</span><input type="number" min="0" step="0.01" value={materialCalculator.outerDiameterMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, outerDiameterMm: Number(e.target.value) }))}/></label>
                              <label><span>Inner Diameter</span><input type="number" min="0" step="0.01" value={materialCalculator.innerDiameterMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, innerDiameterMm: Number(e.target.value) }))}/></label>
                            </>
                          )}

                          {materialCalculator.shape === "rect_tube" && (
                            <>
                              <label><span>Outside Width</span><input type="number" min="0" step="0.01" value={materialCalculator.widthMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, widthMm: Number(e.target.value) }))}/></label>
                              <label><span>Outside Height</span><input type="number" min="0" step="0.01" value={materialCalculator.heightMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, heightMm: Number(e.target.value) }))}/></label>
                              <label><span>Wall Thickness</span><input type="number" min="0" step="0.01" value={materialCalculator.wallThicknessMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, wallThicknessMm: Number(e.target.value) }))}/></label>
                            </>
                          )}

                          {materialCalculator.shape === "angle" && (
                            <>
                              <label><span>Leg A</span><input type="number" min="0" step="0.01" value={materialCalculator.legAMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, legAMm: Number(e.target.value) }))}/></label>
                              <label><span>Leg B</span><input type="number" min="0" step="0.01" value={materialCalculator.legBMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, legBMm: Number(e.target.value) }))}/></label>
                              <label><span>Thickness</span><input type="number" min="0" step="0.01" value={materialCalculator.thicknessMm || ""} onChange={(e) => setMaterialCalculator((current) => ({ ...current, thicknessMm: Number(e.target.value) }))}/></label>
                            </>
                          )}
                        </div>
                      </div>

                      <div className="sheet-section" style={{marginTop:12}}>
                        <h3>Supplier stock & cutting plan</h3>
                        <label><input type="checkbox" checked={materialCalculator.purchaseStock} onChange={e=>setMaterialCalculator(v=>({...v,purchaseStock:e.target.checked}))}/> Cost full purchased stock instead of weight allowance</label>
                        {materialCalculator.purchaseStock && <><div className="material-result-grid">
                          <label>Stock / cut-piece length (mm)<input type="number" min="0" list="rfq-stock-length" value={materialCalculator.stockLengthMm || ""} onChange={e=>setMaterialCalculator(v=>({...v,stockLengthMm:Number(e.target.value)}))}/></label>
                          {materialCalculator.shape==='plate' && <label>Stock / cut-piece width (mm)<input type="number" min="0" list="rfq-stock-width" value={materialCalculator.stockWidthMm || ""} onChange={e=>setMaterialCalculator(v=>({...v,stockWidthMm:Number(e.target.value)}))}/></label>}
                          <label>Cutting gap / kerf (mm)<input type="number" min="0" value={materialCalculator.cuttingGapMm} onChange={e=>setMaterialCalculator(v=>({...v,cuttingGapMm:Number(e.target.value)}))}/></label>
                        </div>{stockEstimate ? <div className="material-result-grid"><div>Parts / stock <b>{stockEstimate.capacity}</b></div><div>Stock units <b>{stockEstimate.units}</b></div><div>Purchased <b>{stockEstimate.purchasedKg.toFixed(3)} kg</b></div><div>Remaining incl. kerf <b>{stockEstimate.remainingKg.toFixed(3)} kg</b></div><div>Blank utilization <b>{stockEstimate.utilization.toFixed(1)}%</b></div></div> : <p>Enter supplier-confirmed stock dimensions that fit the blank.</p>}<datalist id="rfq-stock-length">{[2000,2440,2500,3000,6000].map(n=><option key={n} value={n}/>)}</datalist><datalist id="rfq-stock-width">{[1000,1220,1250,1500].map(n=><option key={n} value={n}/>)}</datalist><small>Stock-size suggestions are examples, not confirmed supplier availability. Rectangular grid or linear cut estimate. Confirm developed blank dimensions, supplier availability and reusable offcuts; no extra weight allowance is added in stock mode.</small></>}
                      </div>
                      <div className="material-result-grid">
                        <div><span>Volume / piece</span><b>{materialCalcVolume > 0 ? `${(materialCalcVolume / 1_000_000).toFixed(3)} cm³` : "—"}</b></div>
                        <div><span>Weight / piece</span><b>{materialCalcUnitWeight > 0 ? `${materialCalcUnitWeight.toFixed(3)} kg` : "—"}</b></div>
                        <div className="material-result-primary"><span>{materialCalculator.purchaseStock ? "Purchased stock weight" : `Costing Weight (+${Math.max(0, materialCalculator.allowanceKg).toFixed(1)} kg)`}</span><b>{materialCalcTotalWeight > 0 ? `${materialCalcTotalWeight.toFixed(3)} kg` : "—"}</b></div>
                        <div className="material-result-cost"><span>Material Amount</span><b>{materialCalcAmount > 0 ? money(materialCalcAmount) : "—"}</b></div>
                      </div>

                      <div className="material-modal-foot">
                        <p>Drawing-derived weight is used when available. Material allowance is editable here and is added once per product. The existing quotation wastage control remains unchanged.</p>
                        <div>
                          <button type="button" className="btn secondary" onClick={() => setShowMaterialCalculator(false)}>Cancel</button>
                          <button type="button" className="btn primary" onClick={() => void applyMaterialCalculator()}>Apply Material to Cost Sheet</button>
                        </div>
                      </div>
                    </div>
                  </div>
                )}
              </section>
            )}

            {step === 4 && drawing && (
              <section className="panel">
                <div className="heading row">
                  <div>
                    <p className="eyebrow">STEP 4</p>
                    <h2>Quotation Preview</h2>
                    <p>
                      {batchItems.length > 1
                        ? "Choose whether these drawings should be quoted separately or combined into one quotation."
                        : "Customer-facing quotation preview."}
                    </p>
                  </div>

                  <div className="actions compact">
                    <button className="btn secondary" onClick={() => setStep(3)}>
                      Back to Edit
                    </button>
                    <button className="btn secondary" onClick={() => void saveQuotation("Draft").catch(e=>setMsg(e instanceof Error?e.message:"Save failed"))}>
                      Save Draft
                    </button>
                    <button className="btn primary" onClick={() => void generateQuotation().catch(e=>setMsg(e instanceof Error?e.message:"Quotation generation failed"))}>
                      {batchItems.length > 1
                        ? quoteMode === "merge"
                          ? "Generate Merged PDF"
                          : "Download Separate PDFs"
                        : "Generate PDF"}
                    </button>
                  </div>
                </div>


                {premiumEstimate && (
                  <div className="premium-release-bar">
                    <div><span>COMMERCIAL RELEASE</span><b>{premiumEstimate.margin.approval_role} approval · {premiumEstimate.lead_time.working_days} working days</b><small>{premiumEstimate.margin.approval_reason}</small></div>
                    <div className="premium-release-metrics"><span>Recommended {money(premiumEstimate.margin.recommended_sell)}</span><span>Margin {premiumEstimate.margin.gross_margin_pct.toFixed(1)}%</span></div>
                    <div className="premium-release-actions">
                      <button type="button" className="mini save" onClick={() => {const issue=quotationMaterialIssue();if(issue){setMsg(issue);return;}void api.savePremiumApproval({ drawing_no: drawing.drawing_no, action: "approve", role: premiumEstimate.margin.approval_role, note: "Approved from quotation preview",items:currentBatchPayload() }).then(() => setMsg("Quotation approval recorded.")).catch(e=>setMsg(e instanceof Error?e.message:"Approval failed"));}}>Approve</button>
                      <button type="button" className="mini" onClick={() => void api.savePremiumApproval({ drawing_no: drawing.drawing_no, action: "revision", role: premiumEstimate.margin.approval_role, note: "Revision requested from quotation preview" }).then(() => setMsg("Quotation revision request recorded."))}>Revision</button>
                      <button type="button" className="mini delete" onClick={() => void api.savePremiumApproval({ drawing_no: drawing.drawing_no, action: "reject", role: premiumEstimate.margin.approval_role, note: "Rejected from quotation preview" }).then(() => setMsg("Quotation rejection recorded."))}>Reject</button>
                    </div>
                  </div>
                )}

                {batchItems.length > 1 ? (
                  <>
                    <div className="quote-mode-box">
                      <div className="quote-mode-title">
                        <span>QUOTATION TYPE</span>
                        <b>How should the {batchItems.length} drawings be quoted?</b>
                      </div>

                      <div className="quote-mode-options">
                        <button
                          type="button"
                          className={quoteMode === "separate" ? "active" : ""}
                          onClick={() => setQuoteMode("separate")}
                        >
                          <b>Separate</b>
                          <span>One quotation PDF for each drawing</span>
                        </button>

                        <button
                          type="button"
                          className={quoteMode === "merge" ? "active" : ""}
                          onClick={() => setQuoteMode("merge")}
                        >
                          <b>Merge</b>
                          <span>One quotation with one line per drawing</span>
                        </button>
                      </div>
                    </div>

                    <div className="batch-quote">
                      <div className="batch-quote-head">
                        <div>
                          <p className="eyebrow">
                            {quoteMode === "merge" ? "MERGED QUOTATION" : "SEPARATE QUOTATIONS"}
                          </p>
                          <h3>
                            {quoteMode === "merge"
                              ? `${batchItems.length} Drawing Quotation`
                              : `${batchItems.length} Individual Quotations`}
                          </h3>
                        </div>

                        <label>
                          Customer
                          <input
                            value={customer}
                            onChange={(e) => setCustomer(e.target.value)}
                          />
                        </label>
                      </div>

                      <div className="batch-quote-table-wrap">
                        <table className="batch-quote-table">
                          <thead>
                            <tr>
                              <th>Sl.</th>
                              <th>Drawing No.</th>
                              <th>Rev</th>
                              <th>Description</th>
                              <th>Material</th>
                              <th>Thickness</th>
                              <th>Weight / pc</th>
                              <th>Total net weight</th>
                              <th>Qty</th>
                              <th>Unit Price</th>
                              <th>Total</th>
                            </tr>
                          </thead>

                          <tbody>
                            {currentBatchPayload().map((item, index) => {
                              const qty = Math.max(1, Number(item.drawing.quantity || 1));
                              const total = Number(item.summary.selling_price || 0);
                              const unitPrice = total / qty;

                              return (
                                <tr
                                  key={`${item.drawing.drawing_no}-${index}`}
                                  className={
                                    item.drawing.drawing_no === drawing.drawing_no
                                      ? "current-drawing-line"
                                      : ""
                                  }
                                >
                                  <td>{index + 1}</td>
                                  <td><button type="button" className="mini" onClick={() => {const target=batchItemsRef.current[index];if(target && target.id !== activeBatchId)selectBatchDrawing(target.id);}} title="Select drawing to edit its cost rows">{item.drawing.drawing_no}</button></td>
                                  <td>{item.drawing.revision}</td>
                                  <td>{item.drawing.description}</td>
                                  <td>{item.drawing.material || "Review required"}</td>
                                  <td>{Number(item.drawing.thickness_mm || 0) > 0 ? `${Number(item.drawing.thickness_mm).toFixed(3)} mm` : "—"}</td>
                                  <td title={item.drawing.weight_basis}>{Number(item.drawing.weight_kg || 0) > 0 ? `${Number(item.drawing.weight_kg).toFixed(3)} kg` : "—"}{item.drawing.weight_basis?.startsWith("Historical")&&<small className="review-field-source">Estimated</small>}</td>
                                  <td>{Number(item.drawing.weight_kg)>0?`${(Number(item.drawing.weight_kg)*qty).toFixed(3)} kg`:"Input required"}</td>
                                  <td>{qty}</td>
                                  <td>{money(unitPrice)}</td>
                                  <td><b>{money(total)}</b></td>
                                </tr>
                              );
                            })}
                          </tbody>

                          <tfoot>
                            <tr>
                              <td colSpan={7}>
                                {quoteMode === "merge" ? "Grand Total" : "Combined Reference Total"}
                              </td>
                              <td><b>{currentBatchPayload().every(item=>item.drawing.weight_kg>0)?`${currentBatchPayload().reduce((sum,item)=>sum+item.drawing.weight_kg*Math.max(1,item.drawing.quantity),0).toFixed(3)} kg`:"Incomplete"}</b></td><td colSpan={2}></td>
                              <td>
                                <b>
                                  {money(
                                    currentBatchPayload().reduce(
                                      (sum, item) => sum + Number(item.summary.selling_price || 0),
                                      0
                                    )
                                  )}
                                </b>
                              </td>
                            </tr>
                          </tfoot>
                        </table>
                      </div>

                      <div className="quote-info"><label>Drawing weight / piece (kg){analysis?.ai_raw?.weight_source==="historical_prediction"&&<small className="review-field-source">Historical estimate</small>}<input type="number" min="0" step="any" value={drawing.weight_kg||""} placeholder="Enter weight" onChange={e=>{if(e.currentTarget.validity.valid)changeReviewField("weight_kg",Number(e.target.value)||0);}}/></label><div><small>Total net weight</small><b>{drawing.weight_kg>0?`${(drawing.weight_kg*drawing.quantity).toFixed(3)} kg`:"Input required"}</b></div><label>Material<input key={`${activeBatchId}:${drawing.material}`} defaultValue={drawing.material} disabled={rows.filter(r=>r.category==="MATERIAL").length>1} list="quotation-material-grades" placeholder="Enter material grade" onBlur={e=>{const value=e.currentTarget.value.trim();if(value && value!==drawing.material)editQuotationMaterial(value);else if(!value)e.currentTarget.value=drawing.material;}} onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur();}}/><datalist id="quotation-material-grades">{rates.filter(r=>r.active&&r.category==="MATERIAL"&&r.unit.toLowerCase()==="kg").map(r=><option key={r.id} value={rateChoiceLabel(r)}/>)}</datalist></label></div>
                      <div className="cost-grid-shell quotation-cost-editor">
                      <div className="cost-grid-title"><div><span>COST INPUTS · {drawing.drawing_no}</span><b>Editable Cost Rows</b></div><small>Select a drawing above. Edit Amount only when needed; the existing rate determines Cost Qty.</small></div>
                      <div className="ag-theme-quartz grid neat-grid">
                        <AgGridReact<CostRow> rowData={rows} columnDefs={columns} readOnlyEdit={true} onCellEditRequest={onCostCellChanged} stopEditingWhenCellsLoseFocus={true} getRowId={(p) => p.data.id} defaultColDef={{ sortable: true, resizable: true }} />
                      </div>
                    </div>
                    <SummaryView weightPerPiece={drawing.weight_kg} summary={liveCostSummary} commercialAmountOverrides={commercialAmountOverrides} finalPriceOverride={finalPriceOverride} onChange={updateCommercial} onPercentChange={updateCommercialPercent} />
                    {quoteMode === "separate" && (
                        <p className="quote-mode-note">
                          Download creates one ZIP containing one quotation PDF for each drawing.
                        </p>
                      )}
                    </div>
                  </>
                ) : (
                  <div className="quote">
                    <div className="quote-head">
                      <div>
                        <p className="eyebrow">QUOTATION</p>
                        <h3>{drawing.description}</h3>
                      </div>
                      <div>
                        <small>Drawing</small>
                        <b>{drawing.drawing_no}</b>
                        <small>Rev {drawing.revision}</small>
                      </div>
                    </div>

                    <div className="quote-info">
                      <label>
                        Customer
                        <input
                          value={customer}
                          onChange={(e) => setCustomer(e.target.value)}
                        />
                      </label>
                      <label>Material<input key={`${activeBatchId}:${drawing.material}`} defaultValue={drawing.material} disabled={rows.filter(r=>r.category==="MATERIAL").length>1} list="quotation-material-grades" placeholder="Enter material grade" onBlur={e=>{const value=e.currentTarget.value.trim();if(value && value!==drawing.material)editQuotationMaterial(value);else if(!value)e.currentTarget.value=drawing.material;}} onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur();}}/><datalist id="quotation-material-grades">{rates.filter(r=>r.active&&r.category==="MATERIAL"&&r.unit.toLowerCase()==="kg").map(r=><option key={r.id} value={rateChoiceLabel(r)}/>)}</datalist></label>
                      <div><small>Thickness</small><b>{Number(drawing.thickness_mm || 0) > 0 ? `${Number(drawing.thickness_mm).toFixed(3)} mm` : "—"}</b></div>
                      <label>Drawing weight / piece (kg)<input type="number" min="0" step="any" value={drawing.weight_kg||""} placeholder="Enter weight" onChange={e=>{if(e.currentTarget.validity.valid)changeReviewField("weight_kg",Number(e.target.value)||0);}}/></label>
                      <div><small>Total net weight</small><b>{drawing.weight_kg>0?`${(drawing.weight_kg*drawing.quantity).toFixed(3)} kg`:"Input required"}</b></div>
                      <div><small>Costing weight (total)</small><b>{costingWeightKg > 0 ? `${costingWeightKg.toFixed(3)} kg` : "—"}</b></div>
                      <div><small>Quantity</small><b>{drawing.quantity}</b></div>
                    </div>

                    <div className="cost-grid-shell quotation-cost-editor">
                      <div className="cost-grid-title"><div><span>COST INPUTS</span><b>Editable Cost Rows</b></div><small>Edit Amount to calculate Cost Qty using the existing rate. kg rows calculate costing weight.</small></div>
                      <div className="ag-theme-quartz grid neat-grid">
                        <AgGridReact<CostRow> rowData={rows} columnDefs={columns} readOnlyEdit={true} onCellEditRequest={onCostCellChanged} stopEditingWhenCellsLoseFocus={true} getRowId={(p) => p.data.id} defaultColDef={{ sortable: true, resizable: true }} />
                      </div>
                    </div>
                    <SummaryView
                      weightPerPiece={drawing.weight_kg}
                      summary={liveCostSummary}
                      commercialAmountOverrides={commercialAmountOverrides}
                      finalPriceOverride={finalPriceOverride}
                      onChange={updateCommercial}
                      onPercentChange={updateCommercialPercent}
                    />
                  </div>
                )}
              </section>
            )}
          </>
        )}

        {view === "quotes" && (
          <section className="panel">
            <div className="heading">
              <p className="eyebrow">HISTORY</p>
              <h2>Quotation History</h2>
              <p>Saved, ended and downloaded quotations with date/time, continue, rename and delete controls.</p>
            </div>
            {historyStatus !== "live" && <div className="message" role="status">
              {historyStatus === "loading" ? "Loading cloud quotation history…" : historyStatus === "deferred" ? "Cloud history is temporarily unavailable. Showing locally available records only; this is not a complete cloud history." : "Could not refresh cloud history. Showing locally available records only."}
              {historyStatus !== "loading" && <button type="button" className="btn secondary" onClick={() => void refreshQuotes()}>Retry refresh</button>}
            </div>}
            <Recent
              quotes={quotes}
              onRename={renameSavedQuote}
              onEdit={editSavedQuote}
              onDelete={deleteSavedQuote}
              onBulkDelete={items => { if (!historyDeleteLock.current && !endingProcessRef.current) setDeleteQuoteTarget(items); }}
              deleting={historyDeleting}
            />
          </section>
        )}

        {view === "rates" && (
          <section className="panel rate-panel">
            <div className="heading row">
              <div><p className="eyebrow">ADMIN · COST CONTROL</p><h2>Rate Master</h2><p>Edit any rate field directly. Choices save immediately; text and numbers save on Enter or when you leave the field.</p></div>
              <div className="rate-heading-actions">
                <button className="btn secondary" disabled={busy} onClick={() => void applyWorkbookRates()} title="Replace only workbook-mapped rates with the supplied Excel values">Apply Excel Rates</button>
                <button className="btn secondary" disabled={busy} onClick={() => void restoreStarterRates()}>
                  Restore Starter Defaults
                </button>
                <button className="btn primary" hidden={rateTab === "SHEETS"} onClick={() => { setDraftRate(blankRate()); setCustomGrade(""); setCustomRateField(null); setCustomRateValue(""); setShowAddRate(true); }}>+ Add Rate</button>
              </div>
            </div>

            <div className="rate-stats">
              <div><span>Materials</span><b>{rates.filter(r => r.category === "MATERIAL").length}</b></div>
              <div><span>Processes</span><b>{rates.filter(r => r.category === "PROCESS").length}</b></div>
              <div><span>Labour</span><b>{rates.filter(r => r.category === "LABOUR").length}</b></div>
              <div><span>Commercial</span><b>{rates.filter(r => r.category === "COMMERCIAL").length}</b></div>
              <div><span>High Critical</span><b>{rates.filter(r => r.critical_score >= highCritical && r.active).length}</b></div>
            </div>

            <div className="rate-toolbar">
              <div className="tabs">
                {(["MATERIAL", "SHEETS", "STOCK", "PROCESS", "LABOUR", "COMMERCIAL", "OTHER", "ALL"] as RateTab[]).map((tab) => (
                  <button key={tab} className={rateTab === tab ? "active" : ""} onClick={() => setRateTab(tab)}>{tab === "SHEETS" ? "Sheets" : tab === "STOCK" ? "Bar & Tube Stock" : tab === "MATERIAL" ? "Materials" : tab === "PROCESS" ? "Processes" : tab === "LABOUR" ? "Labour" : tab === "COMMERCIAL" ? "Commercial" : tab === "OTHER" ? "Other" : "All"}</button>
                ))}
              </div>
              <input className="search" type="search" aria-label="Search rate masters" placeholder="Search material, grade or process..." value={rateSearch} onChange={(e) => setRateSearch(e.target.value)}/>
              <span className="rate-result-count" role="status">{filteredRates.length} of {rates.length} rates</span>
            </div>

            <div className="critical-legend rate-legend">
              <span><i className="dot low"/>0–{mediumCritical - 1} Low</span><span><i className="dot medium"/>{mediumCritical}–{highCritical - 1} Medium</span><span><i className="dot high"/>{highCritical}–100 High</span>
              <b>Higher score = rate is more important/volatile and should be checked more carefully before quotation release.</b>
            </div>

            {showAddRate && rateTab !== "SHEETS" && (
              <div className="add-rate-card">
                <div className="add-rate-title">
                  <div>
                    <b>Add New Rate</b>
                    <span>Choose from dropdowns. Use + only when you need a new material, process, labour type or unit.</span>
                  </div>
                  <button className="icon-btn" onClick={() => setShowAddRate(false)}>×</button>
                </div>

                <div className="add-rate-grid">
                  <label>
                    Category
                    <select value={draftRate.category} onChange={(e) => {
                      const category = e.target.value as RateItem["category"];
                      setCustomRateField(null);
                      setCustomRateValue("");

                      if (category === "MATERIAL") {
                        const name = materialNames[0] || "Stainless Steel";
                        setDraftRate({
                          ...draftRate,
                          category,
                          name,
                          grade: catalog?.materials[name]?.[0] || "",
                          unit: "kg"
                        });
                      } else if (category === "PROCESS") {
                        setDraftRate({
                          ...draftRate,
                          category,
                          name: processOptions[0] || "Laser Cutting",
                          grade: "",
                          unit: "hr"
                        });
                      } else if (category === "LABOUR") {
                        setDraftRate({
                          ...draftRate,
                          category,
                          name: labourOptions[0] || "Fabricator",
                          grade: "",
                          unit: "hr"
                        });
                      } else if (category === "COMMERCIAL") {
                        setDraftRate({
                          ...draftRate,
                          category,
                          name: catalog?.commercial[0] || "Material Wastage",
                          grade: "",
                          unit: "%"
                        });
                      } else {
                        setDraftRate({
                          ...draftRate,
                          category,
                          name: otherOptions[0] || "Packing",
                          grade: "",
                          unit: "job"
                        });
                      }
                    }}>
                      <option value="MATERIAL">Material</option>
                      <option value="PROCESS">Process</option>
                      <option value="LABOUR">Labour</option>
                      <option value="COMMERCIAL">Commercial</option>
                      <option value="OTHER">Other</option>
                    </select>
                  </label>

                  {draftRate.category === "MATERIAL" ? (
                    <>
                      <label>
                        Material Name
                        <div className="select-plus">
                          <select
                            value={draftRate.name}
                            onChange={(e) => {
                              const name = e.target.value;
                              setDraftRate({
                                ...draftRate,
                                name,
                                grade: catalog?.materials[name]?.[0] || "__CUSTOM__"
                              });
                            }}
                          >
                            {Array.from(new Set([draftRate.name, ...materialNames].filter(Boolean))).map((name) => (
                              <option key={name} value={name}>{name}</option>
                            ))}
                          </select>
                          <button type="button" className="option-plus" title="Add material" onClick={() => startCustomRateOption("material")}>+</button>
                        </div>
                      </label>

                      <label>
                        Grade
                        <select value={draftRate.grade} onChange={(e) => setDraftRate({ ...draftRate, grade: e.target.value })}>
                          {gradeOptions.map((grade) => <option key={grade} value={grade}>{grade}</option>)}
                          <option value="__CUSTOM__">+ New Grade</option>
                        </select>
                      </label>

                      {draftRate.grade === "__CUSTOM__" && (
                        <label>
                          New Grade
                          <input value={customGrade} onChange={(e) => setCustomGrade(e.target.value)} placeholder="e.g. EN 1.4404"/>
                        </label>
                      )}
                    </>
                  ) : draftRate.category === "PROCESS" ? (
                    <label>
                      Process
                      <div className="select-plus">
                        <select value={draftRate.name} onChange={(e) => setDraftRate({ ...draftRate, name: e.target.value })}>
                          {Array.from(new Set([draftRate.name, ...processOptions].filter(Boolean))).map((name) => (
                            <option key={name} value={name}>{name}</option>
                          ))}
                        </select>
                        <button type="button" className="option-plus" title="Add process" onClick={() => startCustomRateOption("process")}>+</button>
                      </div>
                    </label>
                  ) : draftRate.category === "LABOUR" ? (
                    <label>
                      Labour Type
                      <div className="select-plus">
                        <select value={draftRate.name} onChange={(e) => setDraftRate({ ...draftRate, name: e.target.value })}>
                          {Array.from(new Set([draftRate.name, ...labourOptions].filter(Boolean))).map((name) => (
                            <option key={name} value={name}>{name}</option>
                          ))}
                        </select>
                        <button type="button" className="option-plus" title="Add labour type" onClick={() => startCustomRateOption("labour")}>+</button>
                      </div>
                    </label>
                  ) : draftRate.category === "COMMERCIAL" ? (
                    <label>
                      Commercial Cost
                      <select
                        value={draftRate.name}
                        onChange={(e) => setDraftRate({ ...draftRate, name: e.target.value, unit: "%" })}
                      >
                        {catalog?.commercial.map((name) => <option key={name}>{name}</option>)}
                      </select>
                    </label>
                  ) : (
                    <label>
                      Other Cost
                      <div className="select-plus">
                        <select value={draftRate.name} onChange={(e) => setDraftRate({ ...draftRate, name: e.target.value })}>
                          {Array.from(new Set([draftRate.name, ...otherOptions].filter(Boolean))).map((name) => (
                            <option key={name} value={name}>{name}</option>
                          ))}
                        </select>
                        <button type="button" className="option-plus" title="Add other cost type" onClick={() => startCustomRateOption("other")}>+</button>
                      </div>
                    </label>
                  )}

                  <label>
                    Unit
                    <div className="select-plus">
                      <select value={draftRate.unit} onChange={(e) => setDraftRate({ ...draftRate, unit: e.target.value })}>
                        {Array.from(new Set([draftRate.unit, ...unitOptions].filter(Boolean))).map((unit) => (
                          <option key={unit} value={unit}>{unit}</option>
                        ))}
                      </select>
                      <button type="button" className="option-plus" title="Add unit" onClick={() => startCustomRateOption("unit")}>+</button>
                    </div>
                  </label>

                  <label>
                    Rate / Price
                    <input type="number" min="0" step="0.01" value={draftRate.price} onChange={(e) => setDraftRate({ ...draftRate, price: +e.target.value })}/>
                  </label>

                  <label>
                    Critical Score (0–100)
                    <input type="number" min="0" max="100" value={draftRate.critical_score} onChange={(e) => setDraftRate({ ...draftRate, critical_score: Math.max(0, Math.min(100, +e.target.value)) })}/>
                  </label>

                  <label className="wide">
                    Notes
                    <input value={draftRate.notes} onChange={(e) => setDraftRate({ ...draftRate, notes: e.target.value })} placeholder="Supplier/source/validity note"/>
                  </label>
                </div>

                {customRateField && customRateField !== "material" && (
                  <div className="custom-option-row">
                    <label>
                      {customRateField === "process"
                        ? "New Process"
                        : customRateField === "labour"
                          ? "New Labour Type"
                          : customRateField === "unit"
                            ? "New Unit"
                            : "New Other Cost"}
                      <input
                        autoFocus
                        value={customRateValue}
                        onChange={(e) => setCustomRateValue(e.target.value)}
                        placeholder={
                          customRateField === "unit"
                            ? "e.g. cycle"
                            : "Enter new option"
                        }
                      />
                    </label>
                    <button type="button" className="btn secondary compact" onClick={() => { setCustomRateField(null); setCustomRateValue(""); }}>Cancel</button>
                    <button type="button" className="btn primary compact" onClick={confirmCustomRateOption}>Add Option</button>
                  </div>
                )}

                {customRateField === "material" && (
                  <div className="custom-option-row">
                    <label>
                      New Material
                      <input
                        autoFocus
                        value={customRateValue}
                        onChange={(e) => setCustomRateValue(e.target.value)}
                        placeholder="e.g. Tool Steel"
                      />
                    </label>
                    <button type="button" className="btn secondary compact" onClick={() => { setCustomRateField(null); setCustomRateValue(""); }}>Cancel</button>
                    <button type="button" className="btn primary compact" onClick={confirmCustomRateOption}>Add Option</button>
                  </div>
                )}

                <div className="rate-source-note">
                  <b>Rate Master = costing source.</b>
                  <span>Edits save when you leave a field or select an option. Save retries a failed write. Linked costing rows receive the saved rate.</span>
                </div>

                <div className="actions">
                  <button className="btn secondary" onClick={() => setShowAddRate(false)}>Cancel</button>
                  <button className="btn primary" onClick={addRate}>Add to Rate Master</button>
                </div>
              </div>
            )}

            {rateTab === "SHEETS" ? <SheetRateMaster rates={filteredRates} onSaved={async saved=>{setRates(current=>current.some(r=>r.id===saved.id)?current.map(r=>r.id===saved.id?saved:r):[...current,saved]);await reflectRateMasterInSheet(undefined,saved);}} onDeleted={id=>setRates(current=>current.filter(r=>r.id!==id))}/> : (
            <div className="rate-table-wrap">
              <table className="rate-table">
                <thead>
                  <tr>
                    <th>Category</th>
                    <th>Material / Process / Labour</th>
                    {showRateGrade && <th>Grade</th>}
                    <th>Unit</th>
                    <th>Rate</th>
                    <th>Critical Score</th>
                    <th>Active</th>
                    <th>Notes</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredRates.map((originalRate) => {
                    const rate = rateDraftView[originalRate.id] || originalRate;
                    const rowNameOptions =
                      rate.category === "MATERIAL"
                        ? Array.from(new Set([rate.name, ...materialNames].filter(Boolean)))
                        : rate.category === "PROCESS"
                          ? Array.from(new Set([rate.name, ...processOptions].filter(Boolean)))
                          : rate.category === "LABOUR"
                            ? Array.from(new Set([rate.name, ...labourOptions].filter(Boolean)))
                            : rate.category === "COMMERCIAL"
                              ? Array.from(new Set([rate.name, ...(catalog?.commercial || [])].filter(Boolean)))
                              : Array.from(new Set([rate.name, ...otherOptions].filter(Boolean)));

                    const rowGradeOptions =
                      rate.category === "MATERIAL"
                        ? Array.from(new Set([
                            rate.grade,
                            ...(catalog?.materials[rate.name] || [])
                          ].filter(Boolean)))
                        : [];

                    const rowUnitOptions = rateRowUnitOptions(rate);

                    return (
                      <tr key={rate.id}>
                        <td><span className={`category-pill ${rate.category.toLowerCase()}`}>{rate.category}</span></td>

                        <td>
                          <select
                            className="rate-select"
                            value={rate.name}
                            disabled={Boolean(commercialSettingField(rate.id)) || originalRate.unit === "sheet"}
                            title={commercialSettingField(rate.id) ? "Fixed commercial formula" : undefined}
                            onChange={(e) => {
                              const nextName = e.target.value;
                              const patch: Partial<RateItem> = { name: nextName };

                              if (rate.category === "MATERIAL") {
                                const grades = catalog?.materials[nextName] || [];
                                if (grades.length && !grades.includes(rate.grade)) {
                                  patch.grade = grades[0];
                                }
                              }

                              updateRateLocal(rate.id, patch, true);
                            }}
                          >
                            {rowNameOptions.map((name) => (
                              <option key={name} value={name}>{name}</option>
                            ))}
                          </select>
                        </td>

                        {showRateGrade && <td>
                          {rate.category === "MATERIAL" ? (
                            <select
                              className="rate-select"
                              value={rate.grade}
                              onChange={(e) => updateRateLocal(rate.id, { grade: e.target.value }, true)}
                            >
                              {rowGradeOptions.map((grade) => (
                                <option key={grade} value={grade}>{grade}</option>
                              ))}
                            </select>
                          ) : (
                            <span className="rate-na">—</span>
                          )}
                        </td>}

                        <td>
                          <select
                            className="rate-select unit-select"
                            value={rate.unit}
                            disabled={Boolean(commercialSettingField(rate.id)) || originalRate.unit === "sheet"}
                            title={commercialSettingField(rate.id) ? "Fixed commercial formula" : undefined}
                            onChange={(e) => updateRateLocal(rate.id, { unit: e.target.value }, true)}
                          >
                            {rowUnitOptions.map((unit) => (
                              <option key={unit} value={unit}>{unit}</option>
                            ))}
                          </select>
                        </td>

                        <td>
                          <input
                            className="price-input"
                            type="number"
                            min="0"
                            step="0.01"
                            value={Number.isFinite(rate.price)?rate.price:""}
                            onChange={(e) => updateRateLocal(rate.id, { price: e.target.value === "" ? NaN : +e.target.value })}
                            onBlur={() => {if(rateDrafts.current[rate.id]) void saveRateRow(rate);}} onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur();}}
                          />
                        </td>

                        <td>
                          <div className="score-edit">
                            <input
                              type="number"
                              min="0"
                              max="100"
                              value={rate.critical_score}
                              onChange={(e) => updateRateLocal(rate.id, {
                                critical_score: Math.max(0, Math.min(100, Math.round(+e.target.value)))
                              })}
                              onBlur={() => {if(rateDrafts.current[rate.id]) void saveRateRow(rate);}} onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur();}}
                            />
                            <span className={`score-badge ${criticalName(rate.critical_score).toLowerCase()}`}>
                              {criticalName(rate.critical_score)}
                            </span>
                          </div>
                        </td>

                        <td>
                          <label className="switch">
                            <input
                              type="checkbox"
                              checked={rate.active}
                              onChange={(e) => updateRateLocal(rate.id, { active: e.target.checked }, true)}
                            />
                            <span/>
                          </label>
                        </td>

                        <td>
                          <input value={rate.notes} onChange={(e) => updateRateLocal(rate.id, { notes: e.target.value })} onBlur={() => {if(rateDrafts.current[rate.id]) void saveRateRow(rate);}} onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur();}}/>
                        </td>

                        <td>
                          <div className="row-actions">
                            <button className="mini save" disabled={!rateDraftView[rate.id]} onClick={() => saveRateRow(rate)}>Save</button>
                            <button className="mini delete" onClick={() => removeRate(rate.id)}>Delete</button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                  {!filteredRates.length && (
                    <tr><td colSpan={showRateGrade ? 9 : 8} className="empty-cell">No matching rates.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
            )}
            <p className="rate-footnote">Starter prices are placeholders for configuration. Replace them with your approved company/supplier rates before using quotations commercially.</p>
          </section>
        )}

        {view === "dfm" && (
          <section className="artifact-page">
            <div className="panel artifact-header-panel">
              <div className="heading row">
                <div>
                  <p className="eyebrow">DESIGN FOR MANUFACTURING</p>
                  <h2>DFM Report</h2>
                  <p>Generated in the background for every analyzed drawing. Fully editable before PDF download.</p>
                </div>
                <div className="artifact-header-actions">
                  <div className="artifact-live-state">
                    <i className={dfmProcessingCount ? "processing" : selectedDfm?.status === "ATTENTION" ? "attention" : selectedDfm?.status === "REVIEW" ? "review" : "ready"}/>
                    <b>{dfmProcessingCount ? `${dfmProcessingCount} processing` : "DFM ready"}</b>
                  </div>
                  <button className="artifact-history-button" onClick={() => setShowDfmHistory(true)}>
                    <span>History</span>
                    <b>{dfmReports.length}</b>
                  </button>
                </div>
              </div>

              <div className="artifact-source-switcher">
                <div className="artifact-source-switcher-head">
                  <span>DFM</span>
                  <b>{allSourceFiles.length}</b>
                </div>

                <div className="artifact-source-switcher-list">
                  {allSourceFiles.map((selected, index) => {
                    const sourceKey = fileKey(selected);
                    const workspace = batchItems.find(
                      (item) => fileKey(item.file) === sourceKey
                    );
                    const report = workspace
                      ? dfmReports.find(
                          (item) => item.file_hash === workspace.analysis.file_hash
                        )
                      : null;
                    const extension =
                      selected.name.split(".").pop()?.toUpperCase() || "FILE";
                    const artifactIntel =
                      workspace?.analysis.engineering_intelligence
                      || workspace?.analysis.ai_raw?.engineering_intelligence;
                    const artifactClass = artifactIntel?.document_type
                      ? artifactIntel.document_type.replace(" Drawing", "")
                      : extension;

                    return (
                      <button
                        type="button"
                        key={`dfm-${sourceKey}`}
                        className={
                          report && selectedDfm?.id === report.id ? "active" : ""
                        }
                        disabled={!report}
                        onClick={() => {
                          if (!report || !workspace) return;
                          setSelectedDfmId(report.id);
                          setActiveSourceKey(sourceKey);
                          setActiveBatchId(workspace.id);
                        }}
                      >
                        <small>{index + 1}/{allSourceFiles.length}</small>
                        <b>
                          {workspace?.drawing.drawing_no
                            || selected.name.replace(/\.[^.]+$/, "")}
                        </b>
                        <span>
                          {report
                            ? `${artifactClass} · ${report.status}`
                            : `${artifactClass} · Processing`}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="artifact-editor artifact-editor-full">
                  {selectedDfm ? (
                    <>
                      <div className="artifact-toolbar">
                        <input value={selectedDfm.name} onChange={(e) => updateDfm({ ...selectedDfm, name: e.target.value })}/>
                        <button className="btn secondary" onClick={() => renameDfm(selectedDfm)}>Rename</button>
                        <button className="btn secondary" onClick={() => void api.exportDfm(selectedDfm)}>Download PDF</button>
                        <button className="btn danger" onClick={() => deleteDfm(selectedDfm)}>Delete</button>
                      </div>

                      {dfmEvidenceAnalysis && <DrawingEvidenceDisclosure key={dfmEvidenceAnalysis.file_hash} data={dfmEvidenceAnalysis.ai_raw || null} source={selectedDfmWorkspace?.file || (analysis?.file_hash===dfmEvidenceAnalysis.file_hash ? drawingPreviewSource : null)} fallbackImage={dfmEvidenceAnalysis.preview_image} sourceHash={dfmEvidenceAnalysis.file_hash}/>}

                      <div className="artifact-kpi-grid dfm-kpis">
                        <div className={selectedDfm.drawing_no ? "" : "needs-attention"}>
                          <span>Drawing</span>
                          <b>{selectedDfm.drawing_no || "Unknown"}</b>
                          <small>{selectedDfm.filename || "Source drawing"}</small>
                        </div>

                        <label className={selectedDfm.classification.includes("review") ? "needs-attention" : ""}>
                          <span>Manufacturing Type</span>
                          <select value={selectedDfm.classification} onChange={(e) => updateDfm({ ...selectedDfm, classification: e.target.value })}>
                            <option>Fabrication</option>
                            <option>Machining</option>
                            <option>Fabrication + Machining</option>
                            <option>Manufacturing route requires engineer review</option>
                          </select>
                          <small>Auto-classified from process/features</small>
                        </label>

                        <label className={selectedDfm.status === "READY" ? "kpi-good" : "needs-attention"}>
                          <span>DFM Status</span>
                          <select value={selectedDfm.status} onChange={(e) => updateDfm({ ...selectedDfm, status: e.target.value })}>
                            <option>READY</option>
                            <option>REVIEW</option>
                            <option>ATTENTION</option>
                          </select>
                          <small>{selectedDfm.status === "READY" ? "No blocking flag" : "Engineer attention required"}</small>
                        </label>

                        <div className="kpi-good">
                          <span>Passed Checks</span>
                          <b>{selectedDfmPassCount}</b>
                          <small>Manufacturing checks passed</small>
                        </div>

                        <div className={selectedDfmReviewCount ? "needs-attention" : "kpi-good"}>
                          <span>Review</span>
                          <b>{selectedDfmReviewCount}</b>
                          <small>{selectedDfmReviewCount ? "Needs engineer review" : "No review flags"}</small>
                        </div>

                        <div className={selectedDfmFailCount ? "needs-attention strong" : "kpi-good"}>
                          <span>Failed / Blocking</span>
                          <b>{selectedDfmFailCount}</b>
                          <small>{selectedDfmFailCount ? "Resolve before release" : "No failed checks"}</small>
                        </div>
                      </div>

                      {selectedDfmAttentionCount > 0 && (
                        <div className="artifact-attention-banner">
                          <i/>
                          <div>
                            <b>{selectedDfmAttentionCount} DFM item{selectedDfmAttentionCount === 1 ? "" : "s"} need attention</b>
                            <span>Red-highlighted rows contain unknown, review or failed manufacturing conditions.</span>
                          </div>
                        </div>
                      )}

                      <div className={`dfm-reference-layout ${selectedDfmHas3D ? "with-cad" : "without-cad"}`}>
                        {selectedDfmHas3D && selectedDfmSourceFile && (
                          <div className="dfm-cad-review-card">
                            <div className="artifact-subhead">
                              <div>
                                <b>3D Model Review</b>
                                <span>
                                  {selectedDfmSourceFile.name}
                                </span>
                              </div>
                            </div>

                            <div className="dfm-cad-square">
                              <ModelViewer
                                key={fileKey(selectedDfmSourceFile)}
                                file={selectedDfmSourceFile}
                                issueCount={selectedDfm.checks.filter(
                                  (item) => item.result !== "PASS"
                                ).length}
                              />
                            </div>
                          </div>
                        )}

                        <div className="dfm-reference-card">
                          <div className="artifact-subhead">
                            <div>
                              <b>International DFM Reference Matrix</b>
                              <span>
                                Applicable engineering references
                              </span>
                            </div>
                          </div>

                          <div className="artifact-table-wrap">
                            <table className="artifact-table reference-table">
                              <thead>
                                <tr>
                                  <th>International Reference</th>
                                  <th>DFM Check Basis / Scope</th>
                                </tr>
                              </thead>
                              <tbody>
                                {selectedDfm.standards.map((item, index) => (
                                  <tr key={`${item.standard}-${index}`}>
                                    <td>
                                      <input
                                        value={item.standard}
                                        onChange={(e) => {
                                          const standards = [...selectedDfm.standards];
                                          standards[index] = {
                                            ...standards[index],
                                            standard: e.target.value
                                          };
                                          updateDfm({ ...selectedDfm, standards });
                                        }}
                                      />
                                    </td>
                                    <td>
                                      <textarea
                                        value={item.scope}
                                        onChange={(e) => {
                                          const standards = [...selectedDfm.standards];
                                          standards[index] = {
                                            ...standards[index],
                                            scope: e.target.value
                                          };
                                          updateDfm({ ...selectedDfm, standards });
                                        }}
                                      />
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      </div>

                      <div className="artifact-section">
                        <div className="artifact-subhead"><div><b>Manufacturing Feasibility</b><span>PASS / REVIEW / FAIL with recommendations</span></div></div>
                        <div className="artifact-table-wrap">
                          <table className="artifact-table dfm-check-table">
                            <thead><tr><th>Area</th><th>Result</th><th>Finding</th><th>Recommendation</th><th>Reference</th></tr></thead>
                            <tbody>
                              {selectedDfm.checks.map((item, index) => (
                                <tr
                                  key={`${item.area}-${index}`}
                                  className={
                                    item.result === "FAIL"
                                      ? "artifact-row-fail"
                                      : item.result === "REVIEW"
                                        ? "artifact-row-review"
                                        : ""
                                  }
                                >
                                  <td><input value={item.area} onChange={(e) => {
                                    const checks = [...selectedDfm.checks]; checks[index] = { ...checks[index], area: e.target.value }; updateDfm({ ...selectedDfm, checks });
                                  }}/></td>
                                  <td><select value={item.result} onChange={(e) => {
                                    const checks = [...selectedDfm.checks]; checks[index] = { ...checks[index], result: e.target.value }; updateDfm({ ...selectedDfm, checks });
                                  }}><option>PASS</option><option>REVIEW</option><option>FAIL</option></select></td>
                                  <td><textarea value={item.finding} onChange={(e) => {
                                    const checks = [...selectedDfm.checks]; checks[index] = { ...checks[index], finding: e.target.value }; updateDfm({ ...selectedDfm, checks });
                                  }}/></td>
                                  <td><textarea value={item.recommendation} onChange={(e) => {
                                    const checks = [...selectedDfm.checks]; checks[index] = { ...checks[index], recommendation: e.target.value }; updateDfm({ ...selectedDfm, checks });
                                  }}/></td>
                                  <td><input value={item.standard} onChange={(e) => {
                                    const checks = [...selectedDfm.checks]; checks[index] = { ...checks[index], standard: e.target.value }; updateDfm({ ...selectedDfm, checks });
                                  }}/></td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>

                      <div className="artifact-section">
                        <div className="artifact-subhead"><div><b>Manufacturing Process Plan</b><span>Editable process / tooling / feasibility / inspection</span></div></div>
                        <div className="artifact-table-wrap">
                          <table className="artifact-table">
                            <thead><tr><th>Seq</th><th>Process</th><th>Tooling / Method</th><th>Feasibility</th><th>Inspection</th></tr></thead>
                            <tbody>
                              {selectedDfm.process_plan.map((item, index) => (
                                <tr key={`${item.sequence}-${index}`}>
                                  <td><input type="number" value={item.sequence} onChange={(e) => {
                                    const process_plan = [...selectedDfm.process_plan]; process_plan[index] = { ...process_plan[index], sequence: +e.target.value }; updateDfm({ ...selectedDfm, process_plan });
                                  }}/></td>
                                  <td><input value={item.process} onChange={(e) => {
                                    const process_plan = [...selectedDfm.process_plan]; process_plan[index] = { ...process_plan[index], process: e.target.value }; updateDfm({ ...selectedDfm, process_plan });
                                  }}/></td>
                                  <td><textarea value={item.tooling} onChange={(e) => {
                                    const process_plan = [...selectedDfm.process_plan]; process_plan[index] = { ...process_plan[index], tooling: e.target.value }; updateDfm({ ...selectedDfm, process_plan });
                                  }}/></td>
                                  <td><input value={item.feasibility} onChange={(e) => {
                                    const process_plan = [...selectedDfm.process_plan]; process_plan[index] = { ...process_plan[index], feasibility: e.target.value }; updateDfm({ ...selectedDfm, process_plan });
                                  }}/></td>
                                  <td><textarea value={item.inspection} onChange={(e) => {
                                    const process_plan = [...selectedDfm.process_plan]; process_plan[index] = { ...process_plan[index], inspection: e.target.value }; updateDfm({ ...selectedDfm, process_plan });
                                  }}/></td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    </>
                  ) : <div className="artifact-empty large">No DFM report yet. Analyze one or more drawings.</div>}
              </div>

              {showDfmHistory && (
                <div className="artifact-history-modal-backdrop" onMouseDown={() => setShowDfmHistory(false)}>
                  <div className="artifact-history-modal" onMouseDown={(e) => e.stopPropagation()}>
                    <div className="artifact-history-modal-head">
                      <div>
                        <p className="eyebrow">DFM REPORTS</p>
                        <h3>DFM History</h3>
                        <span>{dfmReports.length} saved report{dfmReports.length === 1 ? "" : "s"}</span>
                      </div>
                      <button className="icon-btn" onClick={() => setShowDfmHistory(false)}>×</button>
                    </div>

                    <div className="artifact-history-list-full">
                      {dfmReports.slice().reverse().map((report) => (
                        <div
                          key={report.id}
                          className={selectedDfm?.id === report.id ? "active" : ""}
                        >
                          <button
                            className="artifact-history-select"
                            onClick={() => {
                              setSelectedDfmId(report.id);
                              setShowDfmHistory(false);
                            }}
                          >
                            <i className={`artifact-dot ${report.status === "READY" ? "ready" : report.status === "ATTENTION" ? "attention" : "review"}`}/>
                            <span>
                              <b>{report.name}</b>
                              <small>{report.drawing_no || report.filename} · Rev {report.revision || "—"}</small>
                            </span>
                            <em>{new Date(report.created_at).toLocaleString()}</em>
                          </button>
                          <div className="artifact-history-row-actions">
                            <button className="mini save" onClick={() => renameDfm(report)}>Rename</button>
                            <button className="mini delete" onClick={() => deleteDfm(report)}>Delete</button>
                          </div>
                        </div>
                      ))}

                      {!dfmReports.length && (
                        <div className="artifact-empty large">
                          No DFM history yet. Analyze a drawing to create the first report.
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>
          </section>
        )}

        {view === "bom" && (
          <section className="artifact-page">
            <div className="panel artifact-header-panel">
              <div className="heading row">
                <div>
                  <p className="eyebrow">BILL OF MATERIALS</p>
                  <h2>BOM</h2>
                  <p>Generated in parallel from drawing data and current costing. Fully editable before Word download.</p>
                </div>
                <div className="artifact-header-actions">
                  <div className="artifact-live-state">
                    <i className={bomProcessingCount ? "processing" : "ready"}/>
                    <b>{bomProcessingCount ? `${bomProcessingCount} processing` : "BOM ready"}</b>
                  </div>
                  <button className="artifact-history-button" onClick={() => setShowBomHistory(true)}>
                    <span>History</span>
                    <b>{bomReports.length}</b>
                  </button>
                </div>
              </div>

              <div className="artifact-source-switcher">
                <div className="artifact-source-switcher-head">
                  <span>BOM</span>
                  <b>{allSourceFiles.length}</b>
                </div>

                <div className="artifact-source-switcher-list">
                  {allSourceFiles.map((selected, index) => {
                    const sourceKey = fileKey(selected);
                    const workspace = batchItems.find(
                      (item) => fileKey(item.file) === sourceKey
                    );
                    const report = workspace
                      ? bomReports.find(
                          (item) => item.file_hash === workspace.analysis.file_hash
                        )
                      : null;
                    const extension =
                      selected.name.split(".").pop()?.toUpperCase() || "FILE";
                    const artifactIntel =
                      workspace?.analysis.engineering_intelligence
                      || workspace?.analysis.ai_raw?.engineering_intelligence;
                    const artifactClass = artifactIntel?.document_type
                      ? artifactIntel.document_type.replace(" Drawing", "")
                      : extension;

                    return (
                      <button
                        type="button"
                        key={`bom-${sourceKey}`}
                        className={
                          report && selectedBom?.id === report.id ? "active" : ""
                        }
                        disabled={!report}
                        onClick={() => {
                          if (!report || !workspace) return;
                          setSelectedBomId(report.id);
                          setActiveSourceKey(sourceKey);
                          setActiveBatchId(workspace.id);
                        }}
                      >
                        <small>{index + 1}/{allSourceFiles.length}</small>
                        <b>
                          {workspace?.drawing.drawing_no
                            || selected.name.replace(/\.[^.]+$/, "")}
                        </b>
                        <span>
                          {report ? `${artifactClass} · Ready` : `${artifactClass} · Processing`}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="artifact-editor artifact-editor-full">
                  {selectedBom ? (
                    <>
                      <div className="artifact-toolbar">
                        <input value={selectedBom.name} onChange={(e) => updateBom({ ...selectedBom, name: e.target.value })}/>
                        <button className="btn secondary" onClick={() => renameBom(selectedBom)}>Rename</button>
                        <button className="btn secondary" onClick={() => void api.exportBomPdf(selectedBom)}>Download PDF</button>
                        <button className="btn danger" onClick={() => deleteBom(selectedBom)}>Delete</button>
                      </div>

                      {bomEvidenceAnalysis && <DrawingEvidenceDisclosure key={bomEvidenceAnalysis.file_hash} data={bomEvidenceAnalysis.ai_raw || null} source={selectedBomWorkspace?.file || (analysis?.file_hash===bomEvidenceAnalysis.file_hash ? drawingPreviewSource : null)} fallbackImage={bomEvidenceAnalysis.preview_image} sourceHash={bomEvidenceAnalysis.file_hash}/>}

                      <div className="artifact-kpi-grid bom-kpis">
                        <div className={selectedBom.drawing_no ? "" : "needs-attention"}>
                          <span>Drawing</span>
                          <b>{selectedBom.drawing_no || "Unknown"}</b>
                          <small>Revision {selectedBom.revision || "—"}</small>
                        </div>

                        <div>
                          <span>Total Items</span>
                          <b>{selectedBom.items.length}</b>
                          <small>All BOM lines</small>
                        </div>

                        <div>
                          <span>Material Lines</span>
                          <b>{selectedBomMaterialCount}</b>
                          <small>Raw / manufactured material</small>
                        </div>

                        <div>
                          <span>Standard / Purchased</span>
                          <b>{selectedBomStandardCount}</b>
                          <small>Bolt, nut, stud, purchased parts</small>
                        </div>

                        <div className={selectedBomMissingCount ? "needs-attention strong" : "kpi-good"}>
                          <span>Missing / Review</span>
                          <b>{selectedBomMissingCount}</b>
                          <small>{selectedBomMissingCount ? "Complete red-marked rows" : "Required fields complete"}</small>
                        </div>

                        <div className="kpi-money">
                          <span>Total BOM Cost</span>
                          <b>{money(selectedBomTotalCost)}</b>
                          <small>Editable item-cost total</small>
                        </div>
                      </div>

                      {selectedBomMissingCount > 0 && (
                        <div className="artifact-attention-banner">
                          <i/>
                          <div>
                            <b>{selectedBomMissingCount} BOM row{selectedBomMissingCount === 1 ? "" : "s"} need review</b>
                            <span>Missing description, material, quantity or unit is highlighted in red.</span>
                          </div>
                        </div>
                      )}

                      <div className="artifact-section">
                        <div className="artifact-subhead">
                          <div><b>Editable BOM Table</b><span>Raw material + detected standard/purchased parts</span></div>
                          <button className="btn secondary" disabled={selectedBom.file_hash !== analysis?.file_hash} onClick={() => applyBomPurchaseCosts(selectedBom)}>Apply Purchase Costs to Quotation</button>
                          <button className="btn secondary" onClick={() => updateBom({
                            ...selectedBom,
                            items: [...selectedBom.items, {
                              item_no: selectedBom.items.length + 1,
                              category: "Standard Part",
                              description: "",
                              material: "",
                              specification: "",
                              dimensions: "",
                              quantity: 1,
                              unit: "each",
                              weight_kg: 0,
                              unit_cost: 0,
                              total_cost: 0,
                              source: "Manual",
                              remarks: ""
                            }]
                          })}>+ Add BOM Item</button>
                        </div>

                        <div className="artifact-table-wrap">
                          <table className="artifact-table bom-table">
                            <thead>
                              <tr><th>Item</th><th>Category</th><th>Description</th><th>Material</th><th>Specification</th><th>Dimensions / Size</th><th>Qty</th><th>Unit</th><th>Weight kg</th><th>Unit Cost</th><th>Total</th><th>Remarks</th><th/></tr>
                            </thead>
                            <tbody>
                              {selectedBom.items.map((item, index) => (
                                <tr
                                  key={`${item.item_no}-${index}`}
                                  className={
                                    !String(item.description || "").trim()
                                    || !String(item.unit || "").trim()
                                    || Number(item.quantity || 0) <= 0
                                    || (item.category === "Raw Material" && !String(item.material || "").trim())
                                      ? "artifact-row-fail"
                                      : ""
                                  }
                                >
                                  <td><input type="number" value={item.item_no} onChange={(e) => {
                                    const items = [...selectedBom.items]; items[index] = { ...items[index], item_no: +e.target.value }; updateBom({ ...selectedBom, items });
                                  }}/></td>
                                  <td><select value={item.category} onChange={(e) => {
                                    const items = [...selectedBom.items]; items[index] = { ...items[index], category: e.target.value }; updateBom({ ...selectedBom, items });
                                  }}><option>Raw Material</option><option>Standard Part</option><option>Manufactured Part</option><option>Manufactured Component</option><option>Purchased Part</option><option>Customer Supplied</option></select></td>
                                  <td><div style={{display:"flex",alignItems:"center",gap:8}}><BomThumbnail description={item.description} category={item.category}/><input value={item.description} onChange={(e) => {
                                    const items = [...selectedBom.items]; items[index] = { ...items[index], description: e.target.value }; updateBom({ ...selectedBom, items });
                                  }}/></div></td>
                                  <td><input value={item.material} onChange={(e) => {
                                    const items = [...selectedBom.items]; items[index] = { ...items[index], material: e.target.value }; updateBom({ ...selectedBom, items });
                                  }}/></td>
                                  <td><input value={item.specification} onChange={(e) => {
                                    const items = [...selectedBom.items]; items[index] = { ...items[index], specification: e.target.value }; updateBom({ ...selectedBom, items });
                                  }}/></td>
                                  <td><input value={item.dimensions} onChange={(e) => {
                                    const items = [...selectedBom.items]; items[index] = { ...items[index], dimensions: e.target.value }; updateBom({ ...selectedBom, items });
                                  }}/></td>
                                  <td><input type="number" value={item.quantity} onChange={(e) => {
                                    const items = [...selectedBom.items];
                                    const quantity = +e.target.value || 0;
                                    items[index] = { ...items[index], quantity, total_cost: quantity * Number(items[index].unit_cost || 0) };
                                    updateBom({ ...selectedBom, items });
                                  }}/></td>
                                  <td><select value={item.unit} onChange={(e) => {
                                    const items = [...selectedBom.items]; items[index] = { ...items[index], unit: e.target.value }; updateBom({ ...selectedBom, items });
                                  }}><option>each</option><option>kg</option><option>g</option><option>m</option><option>mm</option><option>set</option></select></td>
                                  <td><input type="number" value={item.weight_kg} onChange={(e) => {
                                    const items = [...selectedBom.items]; items[index] = { ...items[index], weight_kg: +e.target.value || 0 }; updateBom({ ...selectedBom, items });
                                  }}/></td>
                                  <td><input type="number" value={item.unit_cost} onChange={(e) => {
                                    const items = [...selectedBom.items];
                                    const unit_cost = +e.target.value || 0;
                                    items[index] = { ...items[index], unit_cost, total_cost: Number(items[index].quantity || 0) * unit_cost };
                                    updateBom({ ...selectedBom, items });
                                  }}/></td>
                                  <td><b>{money(item.total_cost)}</b></td>
                                  <td><input value={item.remarks} onChange={(e) => {
                                    const items = [...selectedBom.items]; items[index] = { ...items[index], remarks: e.target.value }; updateBom({ ...selectedBom, items });
                                  }}/></td>
                                  <td><button className="mini delete" onClick={() => updateBom({ ...selectedBom, items: selectedBom.items.filter((_, itemIndex) => itemIndex !== index) })}>Delete</button></td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    </>
                  ) : <div className="artifact-empty large">No BOM yet. Analyze one or more drawings.</div>}
              </div>

              {showBomHistory && (
                <div className="artifact-history-modal-backdrop" onMouseDown={() => setShowBomHistory(false)}>
                  <div className="artifact-history-modal" onMouseDown={(e) => e.stopPropagation()}>
                    <div className="artifact-history-modal-head">
                      <div>
                        <p className="eyebrow">BILL OF MATERIALS</p>
                        <h3>BOM History</h3>
                        <span>{bomReports.length} saved BOM{bomReports.length === 1 ? "" : "s"}</span>
                      </div>
                      <button className="icon-btn" onClick={() => setShowBomHistory(false)}>×</button>
                    </div>

                    <div className="artifact-history-list-full">
                      {bomReports.slice().reverse().map((report) => (
                        <div
                          key={report.id}
                          className={selectedBom?.id === report.id ? "active" : ""}
                        >
                          <button
                            className="artifact-history-select"
                            onClick={() => {
                              setSelectedBomId(report.id);
                              setShowBomHistory(false);
                            }}
                          >
                            <i className="artifact-dot ready"/>
                            <span>
                              <b>{report.name}</b>
                              <small>{report.drawing_no || report.filename} · Rev {report.revision || "—"}</small>
                            </span>
                            <em>{new Date(report.created_at).toLocaleString()}</em>
                          </button>
                          <div className="artifact-history-row-actions">
                            <button className="mini save" onClick={() => renameBom(report)}>Rename</button>
                            <button className="mini delete" onClick={() => deleteBom(report)}>Delete</button>
                          </div>
                        </div>
                      ))}

                      {!bomReports.length && (
                        <div className="artifact-empty large">
                          No BOM history yet. Analyze a drawing to create the first BOM.
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>
          </section>
        )}

        {view === "dataset" && (
          <section className="panel">
            <div className="heading row">
              <div>
                <p className="eyebrow">CURATED LEARNING</p>
                <h2>Training Dataset</h2>
                <p>Analyzed drawings and subsequent review edits are automatically collected as unverified candidates. Only explicitly approved samples enter the curated training export.</p>
              </div>
              <div><button className="btn secondary" onClick={() => void api.exportDrawingCandidates().catch(error=>setMsg(error instanceof Error?error.message:"Candidate export failed."))}>Export Automatic Candidates ZIP</button> <button className="btn secondary" onClick={() => api.exportDataset()}>Export Training Dataset ZIP</button></div>
            </div>
            <div className="cards four">
              <article><small>Workspace Datasets</small><b>{workspaceDatasets.length}</b><span>Auto-saved quotation folders</span></article>
              <article><small>Extractions</small><b>{stats?.extractions ?? 0}</b><span>Processing history</span></article>
              <article><small>Training Samples</small><b>{stats?.training_samples ?? 0}</b><span>Approved drawings only</span></article>
              <article><small>Dataset Version</small><b>v{stats?.dataset_version ?? 1}</b><span>Curated training set</span></article>
            </div>

            <div className="notice" role="status">Automatic capture: {settings?.auto_dataset_capture===false?"Disabled":`${Object.values(candidateStates).filter(s=>s==="synced").length} synchronized in this session · ${Object.values(candidateStates).filter(s=>s==="pending"||s==="syncing"||s==="deferred").length} pending · ${Object.values(candidateStates).filter(s=>s==="failed").length} failed`}.</div>
            <ManufacturingLearning/>
            {drawing && reviewedEngineeringData && file && <section className="mi-review"><details><summary>Confirm current reviewed drawing for learning</summary><div className="mi-fields">{Object.entries({drawing_no:drawing.drawing_no,revision:drawing.revision,description:drawing.description,material:drawing.material,quantity:drawing.quantity,thickness_mm:drawing.thickness_mm,weight_kg:drawing.weight_kg,...Object.fromEntries((stockFields[categoryOf(reviewedEngineeringData)]||[]).map(([key])=>[key,stockValue(reviewedEngineeringData,key)])),raw_weight_kg:stockValue(reviewedEngineeringData,'raw_weight_kg')}).filter(([,v])=>String(v??'').trim()&&Number(v)!==0).map(([key,value])=><label className="mi-check" key={key}><input type="checkbox" checked={reviewedEngineeringData.review_confirmations?.[key]===String(value)} onChange={e=>setAnalysis(current=>current?{...current,ai_raw:{...current.ai_raw,manufacturing_review_fields:{...current.ai_raw?.manufacturing_review_fields,...((stockFields[categoryOf(reviewedEngineeringData)]||[]).some(([k])=>k===key)||key==='raw_weight_kg'?{[key]:String(value)}:{})},review_confirmations:{...current.ai_raw?.review_confirmations,[key]:e.target.checked?String(value):''}}}:current)}/>{key.replace(/_/g,' ')}: {String(value)}</label>)}</div><ReviewLearningApproval key={`learning-approval-${analysis?.file_hash ?? "pending"}`} data={reviewedEngineeringData} drawing={drawing} file={file} sourceHash={analysis?.file_hash}/></details></section>}


            <div className="workspace-dataset-panel">
              <div className="heading row workspace-dataset-heading">
                <div>
                  <p className="eyebrow">AUTO-SAVED WORK</p>
                  <h3>Workspace Dataset Folders</h3>
                  <p>Every drawing, reviewed sheet, costing state, DFM, BOM and linked 3D model is stored with the active workspace dataset in this browser.</p>
                </div>
                <button className="btn secondary" onClick={() => void refreshWorkspaceDatasets()}>Refresh Folders</button>
              </div>

              <div className="page-list-filter"><label>Find workspace<input type="search" value={datasetSearch} onChange={e=>setDatasetSearch(e.target.value)} placeholder="Dataset or drawing number"/></label><span role="status">{workspaceDatasets.filter(item=>`${item.datasetName} ${item.drawingNo || ""}`.toLowerCase().includes(datasetSearch.trim().toLowerCase())).length} of {workspaceDatasets.length} workspaces</span></div>
              <div className="workspace-dataset-list">
                {workspaceDatasets.filter(item=>`${item.datasetName} ${item.drawingNo || ""}`.toLowerCase().includes(datasetSearch.trim().toLowerCase())).map((item) => (
                  <article key={item.datasetId}>
                    <div className="workspace-dataset-icon">DATA</div>
                    <div className="workspace-dataset-main">
                      <b>{item.datasetName}</b>
                      <span>
                        {item.drawingNo || "Drawing not yet identified"} · Step {item.step} · {item.fileCount} file{item.fileCount === 1 ? "" : "s"}
                      </span>
                      <small>
                        Last saved {item.savedAt ? new Date(item.savedAt).toLocaleString() : "—"}
                        {item.hasDfm ? " · DFM" : ""}
                        {item.hasBom ? " · BOM" : ""}
                      </small>
                    </div>
                    <div className="workspace-dataset-actions">
                      <button className="mini save" onClick={() => void restoreWorkspaceDataset(item.datasetId)}>Open</button>
                      <button className="mini delete" onClick={() => void removeWorkspaceDataset(item.datasetId)}>Delete</button>
                    </div>
                  </article>
                ))}

                {!workspaceDatasets.some(item=>`${item.datasetName} ${item.drawingNo || ""}`.toLowerCase().includes(datasetSearch.trim().toLowerCase())) && (
                  <div className="empty">
                    {workspaceDatasets.length ? "No matching workspace folders." : "No workspace dataset folder yet. Upload a drawing and the first folder will be created automatically."}
                  </div>
                )}
              </div>
            </div>
            <div className="notice">
              <b>{stats?.batch_ready ? "Training batch is ready." : "Collecting approved training samples."}</b>
              <span>Approved since current version: {stats?.new_training_since_version ?? 0} / {stats?.training_batch_threshold ?? 25}</span>
              <span>Automatic candidates are separate from approved training targets. Confirm engineering values before promoting examples; predictions are not ground truth. Reopen a locally saved workspace to retry capture after restarting the app.</span>
            </div>
          </section>
        )}

        {view === "settings" && !settings && <section className="panel"><div className="heading"><h2>Settings</h2><p>Settings are not loaded. Check the backend connection and retry.</p></div><button className="btn secondary" onClick={()=>void refresh()}>Retry loading settings</button></section>}
        {view === "settings" && settings && (
          <SettingsEditor
            value={settings}
            setValue={setSettings}
            save={() => void saveAppSettings()}
          />
        )}
        {view === "settings" && <><IntegrationChecks/>{analysis && <ExtractionStatus analysis={analysis}/>}</>}
      </section>

      {pendingCategory && (
        <div className="training-modal-backdrop" role="presentation" onMouseDown={() => {if(!busy)setPendingCategory("");}}>
          <div className="training-modal" role="dialog" aria-modal="true" aria-labelledby="category-reanalysis-title" onMouseDown={event=>event.stopPropagation()} onKeyDown={event=>{if(event.key==="Escape"&&!busy)setPendingCategory("");if(event.key==="Tab"){const buttons=Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>("button:not(:disabled)"));if(!buttons.length){event.preventDefault();return;}if(event.shiftKey&&document.activeElement===buttons[0]){event.preventDefault();buttons[buttons.length-1].focus();}else if(!event.shiftKey&&document.activeElement===buttons[buttons.length-1]){event.preventDefault();buttons[0].focus();}}}}>
            <div className="training-modal-icon">↻</div>
            <div><p className="eyebrow">DRAWING REVIEW</p><h3 id="category-reanalysis-title">Reanalyze as {pendingCategory}?</h3>
            <p>Change from {categoryOf(analysis?.ai_raw)} to {pendingCategory}. The original drawing will be analyzed again for this type. Engineering edits and costing rows for this drawing will be replaced on success. Customer, order quantity and quotation scope are retained. Missing dimensions will be calculated only when supported by other data.</p>
            {busy && <p role="status" aria-live="polite">Reanalyzing original source…</p>}</div>
            <div className="training-modal-actions"><button autoFocus type="button" className="btn secondary" disabled={busy} onClick={()=>setPendingCategory("")}>Cancel</button><button type="button" className="btn primary" disabled={busy} onClick={()=>void reanalyzeCategory()}>{busy?"Reanalyzing…":"OK, reanalyze"}</button></div>
          </div>
        </div>
      )}

      {deleteArtifactTarget && (
        <div className="training-modal-backdrop" role="presentation" onMouseDown={() => setDeleteArtifactTarget(null)}>
          <div className="training-modal" role="dialog" aria-modal="true" aria-labelledby="delete-artifact-title" onMouseDown={(event) => event.stopPropagation()}>
            <div className="training-modal-icon">!</div>
            <div>
              <p className="eyebrow">DELETE</p>
              <h3 id="delete-artifact-title">Delete item?</h3>
              <p>Delete <b>{deleteArtifactTarget.label}</b>? This action cannot be undone.</p>
            </div>
            <div className="training-modal-actions">
              <button className="btn secondary" onClick={() => setDeleteArtifactTarget(null)}>Cancel</button>
              <button className="btn danger" onClick={() => void confirmDeleteArtifact()}>Delete</button>
            </div>
          </div>
        </div>
      )}

      {deleteQuoteTarget.length > 0 && (
        <div className="training-modal-backdrop" role="presentation" onMouseDown={() => { if (!historyDeleting) setDeleteQuoteTarget([]); }}>
          <div className="training-modal" role="dialog" aria-modal="true" aria-labelledby="delete-quotation-title" onMouseDown={(event) => event.stopPropagation()}>
            <div className="training-modal-icon">!</div>
            <div>
              <p className="eyebrow">QUOTATION HISTORY</p>
              <h3 id="delete-quotation-title">Delete quotation?</h3>
              <p>
                Delete <b>{deleteQuoteTarget.length === 1 ? (deleteQuoteTarget[0].name || deleteQuoteTarget[0].description || deleteQuoteTarget[0].id) : `${deleteQuoteTarget.length} selected quotations`}</b> from Quotation History?
                This action cannot be undone.
              </p>
            </div>
            <div className="training-modal-actions">
              <button type="button" className="btn secondary" disabled={historyDeleting} onClick={() => setDeleteQuoteTarget([])}>Cancel</button>
              <button type="button" className="btn danger" disabled={historyDeleting} onClick={() => void confirmDeleteSavedQuote()}>{historyDeleting ? "Deleting…" : "Delete"}</button>
            </div>
          </div>
        </div>
      )}

      {trainingPromptItems.length > 0 && (
        <div className="training-modal-backdrop" role="presentation">
          <div className="training-modal" role="dialog" aria-modal="true" aria-labelledby="training-modal-title">
            <div className="training-modal-icon">AI</div>
            <div>
              <p className="eyebrow">QUOTATION DOWNLOADED</p>
              <h3 id="training-modal-title">Send to Training?</h3>
              <p>
                Add {trainingPromptItems.length === 1
                  ? "this drawing"
                  : `${trainingPromptItems.length} drawings`} to the curated Training Dataset.
              </p>
              <div className="training-includes">
                <span>✓ Original drawing file</span>
                <span>✓ AI extracted features</span>
                <span>✓ Your final reviewed values</span>
                <span>✓ Final costing & quotation summary</span>
              </div>
            </div>
            <div className="training-modal-actions">
              <button
                className="btn secondary"
                disabled={trainingBusy}
                onClick={() => setTrainingPromptItems([])}
              >
                Not Now
              </button>
              <button
                className="btn primary"
                disabled={trainingBusy}
                onClick={() => void sendCurrentQuotationToTraining()}
              >
                {trainingBusy ? "Sending…" : "Send to Training"}
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  );
}


type EditableColumn = {
  key: string;
  label: string;
  kind?: "text" | "number" | "boolean";
  placeholder?: string;
};

function emptyFeatureRow(columns: EditableColumn[]) {
  const row: Record<string, unknown> = { confidence: 70 };
  columns.forEach((column) => {
    row[column.key] = column.kind === "boolean" ? false : column.kind === "number" ? null : "";
  });
  return row;
}

function EditableFeatureTable({
  sectionKey,
  title,
  items = [],
  columns,
  onChange
}: {
  sectionKey: string;
  title: string;
  items?: Record<string, unknown>[];
  columns: EditableColumn[];
  onChange: (items: Record<string, unknown>[]) => void;
}) {
  const changeCell = (rowIndex: number, column: EditableColumn, raw: string | boolean) => {
    const next = items.map((item) => ({ ...item }));
    const current = next[rowIndex] || {};

    if (column.kind === "boolean") {
      current[column.key] = Boolean(raw);
    } else if (column.kind === "number") {
      const text = String(raw);
      current[column.key] = text.trim() === "" ? null : Number(text);
      if (column.key === "value_mm") { current.original_value = current[column.key]; current.original_unit = "mm"; }
    } else {
      current[column.key] = String(raw);
    }

    // A manually edited AI row should be visually marked as reviewed rather than red.
    current.confidence = Math.max(70, Number(current.confidence || 0));
    next[rowIndex] = current;
    onChange(next);
  };

  const addRow = () => {
    onChange([...items, emptyFeatureRow(columns)]);
  };

  const removeRow = (rowIndex: number) => {
    onChange(items.filter((_, index) => index !== rowIndex));
  };

  return (
    <div className="editable-sheet-table" id={`sheet-${sectionKey}`}>
      <div className="editable-table-head">
        <div>
          <h4>{title}</h4>
          <small>{items.length} row{items.length === 1 ? "" : "s"} · click any cell to edit</small>
        </div>
        <button className="table-add-btn" type="button" onClick={addRow}>+ Add Row</button>
      </div>

      <div className="editable-table-scroll">
        <table>
          <thead>
            <tr>
              <th className="status-col">Status</th>
              {columns.map((column) => <th key={column.key}>{column.label}</th>)}
              <th className="action-col">Action</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, rowIndex) => {
              const signal = signalFromConfidence(item.confidence);
              return (
                <tr key={rowIndex} id={`sheet-${sectionKey}-row-${rowIndex}`}>
                  <td className="status-col"><StatusDot signal={signal}/></td>

                  {columns.map((column) => {
                    const value = sectionKey === "dimensions" && column.key === "label" ? canonicalMeasurementLabel(String(item[column.key] || "")) : item[column.key];

                    if (column.kind === "boolean") {
                      return (
                        <td key={column.key}>
                          <label className="table-check">
                            <input
                              type="checkbox"
                              checked={Boolean(value)}
                              onChange={(event) => changeCell(rowIndex, column, event.target.checked)}
                            />
                            <span>{Boolean(value) ? "Yes" : "No"}</span>
                          </label>
                        </td>
                      );
                    }

                    return (
                      <td key={column.key}>
                        <input
                          className="sheet-cell-input"
                          type={column.kind === "number" ? "number" : "text"}
                          step={column.kind === "number" ? "any" : undefined}
                          value={value == null || column.kind === "number" && Number(value)===0 ? "" : String(value)}
                          placeholder={column.placeholder || (column.kind === "number" ? "Enter value" : "—")}
                          onChange={(event) => changeCell(rowIndex, column, event.target.value)}
                        />
                      </td>
                    );
                  })}

                  <td className="action-col">
                    <button className="table-delete-btn" type="button" onClick={() => removeRow(rowIndex)}>Remove</button>
                  </td>
                </tr>
              );
            })}

            {!items.length && (
              <tr>
                <td colSpan={columns.length + 2} className="empty-edit-row">
                  No rows extracted. Use <b>+ Add Row</b> if this drawing contains this feature.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function EditableTextList({
  title,
  items,
  status,
  onChange
}: {
  title: string;
  items: string[];
  status: Signal;
  onChange: (items: string[]) => void;
}) {
  const setItem = (index: number, value: string) => {
    const next = [...items];
    next[index] = value;
    onChange(next);
  };

  return (
    <div className="editable-sheet-table text-list-table">
      <div className="editable-table-head">
        <div><h4>{title}</h4><small>{items.length} row{items.length === 1 ? "" : "s"}</small></div>
        <button className="table-add-btn" type="button" onClick={() => onChange([...items, ""])}>+ Add Row</button>
      </div>
      <div className="editable-table-scroll">
        <table>
          <thead><tr><th className="status-col">Status</th><th>Details</th><th className="action-col">Action</th></tr></thead>
          <tbody>
            {items.map((item, index) => (
              <tr key={index}>
                <td className="status-col"><StatusDot signal={status}/></td>
                <td><input className="sheet-cell-input" value={item} onChange={(event) => setItem(index, event.target.value)}/></td>
                <td className="action-col"><button className="table-delete-btn" type="button" onClick={() => onChange(items.filter((_, i) => i !== index))}>Remove</button></td>
              </tr>
            ))}
            {!items.length && <tr><td colSpan={3} className="empty-edit-row">No rows. Add one if required.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}


function ReviewItems({
  items,
  data,
  onChange
}: {
  items: string[];
  data: AIExtraction;
  onChange: (items: string[]) => void;
}) {
  const setItem = (index: number, value: string) => {
    const next = [...items];
    next[index] = value;
    onChange(next);
  };

  const goTo = (item: string) => {
    scrollToSheetTarget(reviewTargetId(item, data));
  };

  return (
    <div className="editable-sheet-table review-navigator">
      <div className="editable-table-head">
        <div>
          <h4>Needs Review</h4>
          <small>Click Go to jump to the related sheet row</small>
        </div>
        <button
          className="table-add-btn"
          type="button"
          onClick={() => onChange([...items, ""])}
        >
          + Add Row
        </button>
      </div>

      <div className="editable-table-scroll">
        <table>
          <thead>
            <tr>
              <th className="status-col">Status</th>
              <th>Details</th>
              <th className="review-go-col">Go</th>
              <th className="action-col">Action</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => (
              <tr
                key={index}
                className="review-click-row"
                onClick={() => goTo(item)}
                title="Click to jump to the related sheet row"
              >
                <td className="status-col"><StatusDot signal="red"/></td>
                <td>
                  <input
                    className="sheet-cell-input"
                    value={item}
                    onClick={(event) => event.stopPropagation()}
                    onChange={(event) => setItem(index, event.target.value)}
                  />
                </td>
                <td className="review-go-col">
                  <button
                    type="button"
                    className="review-go-btn"
                    onClick={(event) => {
                      event.stopPropagation();
                      goTo(item);
                    }}
                  >
                    Go
                  </button>
                </td>
                <td className="action-col">
                  <button
                    className="table-delete-btn"
                    type="button"
                    onClick={(event) => {
                      event.stopPropagation();
                      onChange(items.filter((_, i) => i !== index));
                    }}
                  >
                    Remove
                  </button>
                </td>
              </tr>
            ))}

            {!items.length && (
              <tr>
                <td colSpan={4} className="empty-edit-row">
                  No review items.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function EngineeringDetails({
  data,
  drawing,
  onChange
}: {
  data: AIExtraction | null;
  drawing: DrawingDetails;
  onChange: (data: AIExtraction) => void;
}) {
  const [openedFeature,setOpenedFeature]=useState<string>("");
  useEffect(()=>{setOpenedFeature("");},[drawing.drawing_no,drawing.description, data?.manufacturing_category]);
  if (!data) {
    return (
      <div className="engineering-empty">
        <b>No engineering detail object received.</b>
        <span>Analyze the drawing again before continuing to costing.</span>
      </div>
    );
  }

  const setFeature = (key: keyof AIExtraction, value: unknown) => {
    const next = { ...data, [key]: value } as AIExtraction;
    if (key === "dimensions" && data.product_region_policy && Array.isArray(value)) {
      // Only resolved, explicitly named axes can update the overall scalars.
      // A manually resolved value must not be silently replaced by a local feature.
      const fields = [["length_mm", "length"], ["width_mm", "width"], ["height_mm", "height"], ["thickness_mm", "thickness"]] as const;
      for (const [field, label] of fields) {
        const matches = value.filter(row => String(row?.label || "").toLowerCase().replace(/^overall /, "").replace(/ \(review required\)$/, "") === label);
        const candidates = Array.from(new Set(matches.map(row => Number(row.value_mm)).filter(n => Number.isFinite(n) && n > 0)));
        if (matches.length) next[field] = candidates.length === 1 ? candidates[0] : null;
      }
    }
    onChange(next);
  };

  const setMaterial = (key: "family" | "grade" | "specification", value: string) => {
    onChange({
      ...data,
      material: {
        ...(data.material || {}),
        [key]: value
      }
    });
  };

  const intelligence = data.engineering_intelligence;
  const category = categoryOf(data);
  const show = (key: keyof AIExtraction) => openedFeature===key || (key==="purchased_callouts"&&purchasedReviewItems(data,drawing,category).length>0) || showCostFeature(data,category,key);
  const featureChoices: [keyof AIExtraction,string][]=[["assembly_parts","Assembly components"],["purchased_callouts","Purchased / standard components"],["dimensions","Dimensions & tolerances"],["holes","Holes / slots"],["threads","Threads / tapping"],["chamfers","Chamfers"],["bends","Bends"],["studs","Studs / fasteners"],["welds","Welds"],["manufacturing_processes","Manufacturing processes"],["surface_finish","Surface finish"]];

  const setIntelligence = (key: string, value: unknown) => {
    const current = data.engineering_intelligence || {
      document_type: data.document_type || "Part Drawing",
      primary_manufacturing_type: data.primary_manufacturing_type || "",
      manufacturing_types: data.manufacturing_types || [],
      part_form: data.part_form || "Unknown",
      classification_confidence: data.classification_confidence || 0,
      process_route: data.process_route || [],
      evidence: data.evidence || [],
      completeness: {
        engineering_data: 0,
        cost_confidence: 0,
        classification_confidence: data.classification_confidence || 0,
        rate_coverage: 0,
        release_state: "REVIEW",
        review_required: []
      }
    };

    const nextIntelligence = { ...current, [key]: value };
    const next: AIExtraction = {
      ...data,
      engineering_intelligence: nextIntelligence,
      document_type: key === "document_type" ? String(value) : nextIntelligence.document_type,
      primary_manufacturing_type: key === "primary_manufacturing_type" ? String(value) : nextIntelligence.primary_manufacturing_type,
      part_form: key === "part_form" ? String(value) : nextIntelligence.part_form
    };

    if (key === "primary_manufacturing_type") {
      next.manufacturing_types = Array.from(new Set([
        String(value),
        ...(nextIntelligence.manufacturing_types || [])
      ].filter(Boolean)));
      const nextRoute = Array.from(new Set([
        String(value),
        ...(nextIntelligence.process_route || []).filter((item) => item !== String(value))
      ].filter(Boolean)));
      next.process_route = nextRoute;
      next.engineering_intelligence = {
        ...nextIntelligence,
        manufacturing_types: next.manufacturing_types,
        process_route: nextRoute
      };
    }

    onChange(next);
  };

  const setSummaryNumber = (
    key: "thickness_mm" | "weight_kg" | "product_quantity",
    value: string
  ) => {
    const nextValue = value.trim() === "" ? null : Number(value);

    const applicability = { ...data.field_applicability };
    if (Number(nextValue || 0) > 0 && key === "thickness_mm") delete applicability.thickness;
    if (Number(nextValue || 0) > 0 && key === "weight_kg") delete applicability.weight;
    onChange({
      ...data,
      field_applicability: applicability,
      [key]: key === "product_quantity"
        ? (nextValue == null ? undefined : Math.max(1, Number(nextValue)))
        : nextValue
    });
  };

  const setSummaryText = (key: "drawing_no" | "revision" | "description" | "drawing_type", value: string) => {
    onChange({ ...data, [key]: value });
  };

  const dimensionsColumns: EditableColumn[] = [
    { key: "label", label: "Label" },
    { key: "value_mm", label: "Value (mm)", kind: "number" },
    { key: "tolerance", label: "Tolerance" },
    { key: "quantity", label: "Qty", kind: "number" },
    { key: "callout", label: "Drawing Callout" }
  ];

  const holesColumns: EditableColumn[] = [
    { key: "diameter_mm", label: "Diameter / Width (mm)", kind: "number" },
    { key: "slot_length_mm", label: "Slot Length (mm)", kind: "number" },
    { key: "quantity", label: "Qty", kind: "number" },
    { key: "type", label: "Type" },
    { key: "through", label: "Through", kind: "boolean" },
    { key: "depth_mm", label: "Depth (mm)", kind: "number" },
    { key: "callout", label: "Drawing Callout" }
  ];

  const threadsColumns: EditableColumn[] = [
    { key: "designation", label: "Designation" },
    { key: "quantity", label: "Qty", kind: "number" },
    { key: "through", label: "Through", kind: "boolean" },
    { key: "depth_mm", label: "Depth (mm)", kind: "number" },
    { key: "callout", label: "Drawing Callout" }
  ];

  const chamferColumns: EditableColumn[] = [
    { key: "size_mm", label: "Size (mm)", kind: "number" },
    { key: "angle_deg", label: "Angle (°)", kind: "number" },
    { key: "quantity", label: "Qty", kind: "number" },
    { key: "callout", label: "Drawing Callout" }
  ];

  const bendsColumns: EditableColumn[] = [
    { key: "angle_deg", label: "Angle (°)", kind: "number" },
    { key: "radius_mm", label: "Radius (mm)", kind: "number" },
    { key: "quantity", label: "Qty", kind: "number" },
    { key: "callout", label: "Drawing Callout" }
  ];

  const studsColumns: EditableColumn[] = [
    { key: "size", label: "Size" },
    { key: "length_mm", label: "Length (mm)", kind: "number" },
    { key: "quantity", label: "Qty", kind: "number" },
    { key: "material", label: "Material" },
    { key: "callout", label: "Drawing Callout" }
  ];

  const weldsColumns: EditableColumn[] = [
    { key: "type", label: "Weld Type" },
    { key: "size_mm", label: "Size (mm)", kind: "number" },
    { key: "length_mm", label: "Length (mm)", kind: "number" },
    { key: "location", label: "Location" },
    { key: "quantity", label: "Qty", kind: "number" },
    { key: "callout", label: "Drawing Callout" }
  ];

  const assemblyColumns: EditableColumn[] = [
    { key: "item_no", label: "Item" },
    { key: "part_name", label: "Part / Plate" },
    { key: "drawing_no", label: "Drawing No." },
    { key: "quantity", label: "Qty", kind: "number" },
    { key: "material", label: "Material" },
    { key: "length_mm", label: "Length (mm)", kind: "number" },
    { key: "width_mm", label: "Width (mm)", kind: "number" },
    { key: "height_mm", label: "Height (mm)", kind: "number" },
    { key: "thickness_mm", label: "Thickness (mm)", kind: "number" },
    { key: "description", label: "Description" }
  ];

  const processColumns: EditableColumn[] = [
    { key: "process", label: "Process" },
    { key: "reason", label: "Reason / Drawing Basis" }
  ];

  const finishColumns: EditableColumn[] = [
    { key: "type", label: "Finish Type" },
    { key: "value", label: "Value" },
    { key: "unit", label: "Unit" },
    { key: "location", label: "Location / Callout" }
  ];

  const finishes = (data.surface_finish || []).map((item) => {
    if (item && typeof item === "object" && !Array.isArray(item)) return item as Record<string, unknown>;
    return { type: "Finish", value: String(item || ""), unit: "", location: "", confidence: 80 };
  });


  return (
    <div className="engineering-details vertical-edit-sheet">
      <section className="sheet-section engineering-intelligence-section">
        <div className="sheet-section-title">
          <div><span>01</span><div><b>Engineering Classification</b><small>Document type and manufacturing route</small></div></div>
        </div>

        <div className="engineering-intelligence-grid">
          <label>
            <span>Document Type</span>
            <select
              value={intelligence?.document_type || data.document_type || "Part Drawing"}
              onChange={(e) => setIntelligence("document_type", e.target.value)}
            >
              {["Part Drawing", "Assembly Drawing", "General Arrangement", "Weldment / Fabrication Drawing", "Detail Drawing"].map((item) => <option key={item}>{item}</option>)}
            </select>
          </label>
          <label>
            <span>Primary Manufacturing</span>
            <select
              value={intelligence?.primary_manufacturing_type || data.primary_manufacturing_type || "Inspection & Handling"}
              onChange={(e) => setIntelligence("primary_manufacturing_type", e.target.value)}
            >
              {["CNC Milling", "CNC Turning", "General Machining", "Laser Cutting", "Sheet-Metal Fabrication", "Welding / Fabrication", "Drilling / Boring", "Threading / Tapping", "Grinding / Finishing", "Casting", "Forging", "Extrusion", "Tube / Pipe Fabrication", "Additive Manufacturing", "Purchased / Standard Part", "Assembly / Integration", "Inspection & Handling"].map((item) => <option key={item}>{item}</option>)}
            </select>
          </label>
          <label>
            <span>Part Form</span>
            <select
              value={intelligence?.part_form || data.part_form || "Unknown"}
              onChange={(e) => setIntelligence("part_form", e.target.value)}
            >
              {["Plate", "Sheet", "Block / Prismatic", "Shaft / Cylindrical", "Flange", "Bracket", "Frame", "Tube / Pipe", "Enclosure / Cover", "Gear", "Casting", "Assembly", "Standard Part", "Unknown"].map((item) => <option key={item}>{item}</option>)}
            </select>
          </label>
        </div>

        {(intelligence?.process_route || data.process_route || []).length > 0 && (
          <div className="process-route-card">
            <span>PROCESS ROUTE</span>
            <div>
              {(intelligence?.process_route || data.process_route || []).map((process, index) => (
                <span key={`${process}-${index}`}>
                  <b>{index + 1}</b>{process}
                </span>
              ))}
            </div>
          </div>
        )}
      </section>

      <section className="sheet-section">
        <div className="sheet-section-title">
          <div><span>02</span><div><b>Part Summary</b><small>Editable key engineering information</small></div></div>
        </div>

        <div className="editable-summary-table">
          <table>
            <thead><tr><th>Field</th><th>Value</th></tr></thead>
            <tbody>
              <tr id="sheet-summary-drawing-no"><td>Drawing No.</td><td><input className="sheet-cell-input" value={data.drawing_no || ""} placeholder="Enter drawing number" onChange={(e) => setSummaryText("drawing_no", e.target.value)}/></td></tr>
              <tr id="sheet-summary-revision"><td>Revision</td><td><input className="sheet-cell-input" value={data.revision || ""} placeholder="Enter revision" onChange={(e) => setSummaryText("revision", e.target.value)}/></td></tr>
              <tr id="sheet-summary-drawing-type">
                <td>Drawing Type</td>
                <td><input className="sheet-cell-input" value={categoryOf(data)} readOnly title="Change drawing type in Drawing Review to reanalyze the source"/></td>
              </tr>
              <tr id="sheet-summary-material"><td>Material Family</td><td><input className="sheet-cell-input" value={data.material?.family || ""} placeholder="Enter material" onChange={(e) => setMaterial("family", e.target.value)}/></td></tr>
              <tr id="sheet-summary-grade"><td>Grade</td><td><input className="sheet-cell-input" value={data.material?.grade || ""} placeholder="Enter grade" onChange={(e) => setMaterial("grade", e.target.value)}/></td></tr>
              {showCostThickness(data,category) && <tr id="sheet-summary-thickness"><td>Thickness (mm)</td><td><input className="sheet-cell-input" type="number" step="any" value={Number(data.thickness_mm ?? 0) > 0 ? Number(data.thickness_mm ?? 0) : ""} placeholder={dimensionApplicability(data,"Thickness") ? "Enter thickness" : "N/A"} min="0" onChange={(e) => {if(e.currentTarget.validity.valid)setSummaryNumber("thickness_mm", e.target.value);}}/><small className="summary-derived-note">{reviewFieldStatus(data,"thickness_mm",data.thickness_mm)} {data.manual_review_fields?.thickness_mm?"":data.stock_role_measurements?.thickness_mm?.basis||""}</small></td></tr>}
              <tr id="sheet-summary-weight">
                <td>Weight (kg)</td>
                <td>
                  <input className="sheet-cell-input" type="number" step="any" value={Number(data.weight_kg || 0) > 0 ? Number(data.weight_kg) : ""} placeholder={dimensionApplicability(data,"Weight") ? "Enter weight" : "N/A"} min="0" onChange={(e) => {if(e.currentTarget.validity.valid)setSummaryNumber("weight_kg", e.target.value);}}/>
                  {data.assembly_weight_includes_purchased_parts && <small className="summary-derived-note">Assembly weight includes purchased fittings; material cost uses tube-only weight.</small>}
                  {data.weight_prediction && (
                    <small className="summary-derived-note" title={data.weight_prediction.basis}>
                      Predicted {Number(data.weight_prediction.base_weight_kg || 0).toFixed(3)} kg{Number(data.weight_prediction.allowance_kg||0)>0?` + ${Number(data.weight_prediction.allowance_kg).toFixed(3)} kg allowance`:""}
                    </small>
                  )}
                </td>
              </tr>
              {[...simpleStockFields(data, categoryOf(data)), ...(stockFields[category]||[]).filter(([key]) => !simpleStockFields(data, categoryOf(data)).some(([shown])=>shown===key) && key!=="weight_kg" && (["casting_yield_pct","feedstock_yield_pct","volume_mm3","blank_area_mm2"].includes(key) || stockValue(data,key)!==""))].map(([key,label]) => {
                const value=reviewFieldValue(data,drawing,categoryOf(data),key);
                return <tr key={key}><td>{label}</td><td><input className="sheet-cell-input" type={key==="section_profile"?"text":"number"} min="0" step="any" value={value} placeholder="Not available — enter value" onChange={e=>{if(!e.currentTarget.validity.valid)return;const text=e.currentTarget.value;onChange({...data,manual_review_fields:{...data.manual_review_fields,[key]:true},manufacturing_review_fields:{...data.manufacturing_review_fields,[key]:text},review_confirmations:{...data.review_confirmations,[key]:""},[key]:key==="section_profile"?text:text===""?null:Number(text)});}}/><small className="summary-derived-note" title={data.stock_role_measurements?.[key]?.basis}>{reviewFieldStatus(data,key,value)} {reviewFieldStatus(data,key,value)!=="Manual"?(data.stock_role_measurements?.[key]?.basis||""):""}</small></td></tr>;
              })}
              <tr id="sheet-summary-quantity"><td>Product Quantity</td><td><input className="sheet-cell-input" type="number" min="1" step="1" value={data.product_quantity ?? drawing.quantity ?? ""} onChange={(e) => {if(e.currentTarget.validity.valid&&e.target.value)setSummaryNumber("product_quantity", e.target.value);}}/></td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <section className="sheet-section">
        <div className="sheet-section-title">
          <div><span>03</span><div><b>Drawing Features</b><small>Applicable engineering features and detected components</small></div></div>
          <label><span className="sr-only">Add feature table</span><select className="sheet-cell-input" aria-label="Add feature table" value="" onChange={e=>setOpenedFeature(e.target.value)}><option value="">+ Add feature table</option>{featureChoices.filter(([key])=>!show(key)).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
        </div>

        <div className="engineering-feature-stack">
          {show("assembly_parts") && <EditableFeatureTable sectionKey="assembly_parts" title="Assembly Components / Plates" columns={assemblyColumns} items={(data.assembly_parts || []) as Record<string, unknown>[]} onChange={(items) => setFeature("assembly_parts", items)}/>}
          {show("purchased_callouts") && <EditableFeatureTable sectionKey="purchased_callouts" title="Purchased / Standard Components" columns={[{key:"description",label:"Component"},{key:"specification",label:"Specification"},{key:"quantity",label:"Qty",kind:"number"},{key:"source",label:"Drawing Basis"}]} items={purchasedReviewItems(data,drawing,category) as Record<string,unknown>[]} onChange={items=>setFeature("purchased_callouts",items)}/>}
          {show("dimensions") && <EditableFeatureTable sectionKey="dimensions" title="Dimensions & Tolerances" columns={dimensionsColumns} items={uniqueDimensionRows((data.dimensions || []) as Record<string, unknown>[])} onChange={(items) => setFeature("dimensions", items)}/>}
          {show("holes") && <EditableFeatureTable sectionKey="holes" title="Holes / Slots / Counterbores" columns={holesColumns} items={(data.holes || []) as Record<string, unknown>[]} onChange={(items) => setFeature("holes", items)}/>}
          {show("threads") && <EditableFeatureTable sectionKey="threads" title="Threads / Tapping" columns={threadsColumns} items={(data.threads || []) as Record<string, unknown>[]} onChange={(items) => setFeature("threads", items)}/>}
          {show("chamfers") && <EditableFeatureTable sectionKey="chamfers" title="Chamfers" columns={chamferColumns} items={(data.chamfers || []) as Record<string, unknown>[]} onChange={(items) => setFeature("chamfers", items)}/>}
          {show("bends") && <EditableFeatureTable sectionKey="bends" title="Bends" columns={bendsColumns} items={(data.bends || []) as Record<string, unknown>[]} onChange={(items) => setFeature("bends", items)}/>}
          {show("studs") && <EditableFeatureTable sectionKey="studs" title="Studs / Fasteners" columns={studsColumns} items={(data.studs || []) as Record<string, unknown>[]} onChange={(items) => setFeature("studs", items)}/>}
          {show("welds") && <EditableFeatureTable sectionKey="welds" title="Welds" columns={weldsColumns} items={(data.welds || []) as Record<string, unknown>[]} onChange={(items) => setFeature("welds", items)}/>}
          {show("manufacturing_processes") && <EditableFeatureTable sectionKey="processes" title="Manufacturing Processes" columns={processColumns} items={(data.manufacturing_processes || []) as Record<string, unknown>[]} onChange={(items) => setFeature("manufacturing_processes", items)}/>}
        </div>
      </section>

      {show("surface_finish") && <section className="sheet-section">
        <div className="sheet-section-title">
          <div><span>04</span><div><b>Surface Finish</b><small>Detected finish and coating specifications</small></div></div>
        </div>
        <div className="engineering-feature-stack notes-stack">
          {show("surface_finish") && <EditableFeatureTable sectionKey="surface-finish" title="Surface Finish / Coating" columns={finishColumns} items={finishes} onChange={(items) => setFeature("surface_finish", items)}/>}
        </div>
      </section>}
    </div>
  );
}

function PremiumEstimatorPanel({
  estimate,
  busy,
  onRefresh,
  onApplyProcesses,
  actualCost,
  actualHours,
  actualNotes,
  onActualCostChange,
  onActualHoursChange,
  onActualNotesChange,
  onSaveActual,
  question,
  answer,
  onQuestionChange,
  onAsk
}: {
  estimate: PremiumEstimate | null;
  busy: boolean;
  onRefresh: () => void;
  onApplyProcesses: () => void;
  actualCost: number;
  actualHours: number;
  actualNotes: string;
  onActualCostChange: (value: number) => void;
  onActualHoursChange: (value: number) => void;
  onActualNotesChange: (value: string) => void;
  onSaveActual: () => void;
  question: string;
  answer: string;
  onQuestionChange: (value: string) => void;
  onAsk: () => void;
}) {
  if (!estimate) {
    return (
      <section className="premium-estimator-shell">
        <div className="premium-estimator-head">
          <div><span>PREMIUM ESTIMATOR</span><b>{busy ? "Calculating engineering intelligence…" : "Premium estimate not loaded"}</b></div>
          <button type="button" className="btn secondary" onClick={onRefresh} disabled={busy}>{busy ? "Calculating…" : "Generate Premium Estimate"}</button>
        </div>
      </section>
    );
  }

  const confidenceValues = [estimate.confidence.engineering, estimate.confidence.classification, estimate.confidence.cost, estimate.confidence.rate_coverage];
  const overallConfidence = confidenceValues.length ? Math.round(confidenceValues.reduce((a, b) => a + b, 0) / confidenceValues.length) : 0;

  return (
    <section className="premium-estimator-shell">
      <div className="premium-estimator-head">
        <div>
          <span>PREMIUM ESTIMATOR ENGINE</span>
          <b>Routing, cost intelligence, margin control & learning</b>
          <small>Uses extracted geometry + Rate Master + quotation history. No additional AI call is required for this panel.</small>
        </div>
        <div className="premium-estimator-actions">
          <button type="button" className="btn secondary" onClick={onRefresh} disabled={busy}>{busy ? "Refreshing…" : "Refresh"}</button>
          <button type="button" className="btn primary" onClick={onApplyProcesses}>Apply Process Costing</button>
        </div>
      </div>

      <div className="premium-kpi-grid">
        <article><span>Confidence</span><b>{overallConfidence}%</b><small>Engineering + classification + cost + rates</small></article>
        <article><span>Recommended Sell</span><b>{money(estimate.margin.recommended_sell)}</b><small>{estimate.margin.gross_margin_pct.toFixed(1)}% estimated gross margin</small></article>
        <article><span>Lead Time</span><b>{estimate.lead_time.working_days} days</b><small>Expedite planning: {estimate.lead_time.expedite_days} days</small></article>
        <article><span>Approval</span><b>{estimate.margin.approval_role}</b><small>{estimate.margin.approval_reason}</small></article>
      </div>

      <div className="premium-two-col">
        <div className="premium-card wide-card">
          <div className="premium-card-title"><div><span>PROCESS ROUTE</span><b>Setup + run-time costing</b></div><small>{estimate.process_route.length} stages</small></div>
          <div className="premium-route">
            {estimate.process_route.map((item) => (
              <div className="premium-route-row" key={`${item.sequence}-${item.process}`}>
                <strong>{item.sequence}</strong>
                <div><b>{item.process}</b><small>{item.reason}</small></div>
                <span>{item.setup_hours.toFixed(2)}h setup</span>
                <span>{item.run_hours_per_piece.toFixed(2)}h/pc</span>
                <span>{money(item.machine_rate + item.labour_rate)}/hr</span>
                <b>{money(item.total_cost)}</b>
                <em className={item.confidence >= 85 ? "good" : "review"}>{item.confidence}%</em>
              </div>
            ))}
          </div>
        </div>

        <div className="premium-card">
          <div className="premium-card-title"><div><span>QUANTITY BREAKS</span><b>Setup amortization</b></div></div>
          <div className="premium-mini-table">
            <div className="premium-mini-head"><span>Qty</span><span>Unit</span><span>Total</span></div>
            {estimate.quantity_breaks.map((item) => <div key={item.quantity}><b>{item.quantity}</b><span>{money(item.unit_price)}</span><span>{money(item.total_price)}</span></div>)}
          </div>
        </div>
      </div>

      <div className="premium-three-col">
        <div className="premium-card">
          <div className="premium-card-title"><div><span>REQUIREMENTS</span><b>Drawing notes that affect price</b></div></div>
          {estimate.requirements.length ? estimate.requirements.map((item, index) => (
            <div className={`premium-alert ${item.severity}`} key={`${item.name}-${index}`}><b>{item.name}</b><span>{item.action}</span></div>
          )) : <p className="premium-empty">No special commercial/manufacturing requirements detected.</p>}
        </div>

        <div className="premium-card">
          <div className="premium-card-title"><div><span>DFM / RISK</span><b>Manufacturability warnings</b></div></div>
          {estimate.dfm_warnings.length ? estimate.dfm_warnings.map((item, index) => (
            <div className={`premium-alert ${item.severity}`} key={index}><b>{item.severity === "high" ? "High risk" : "Review"}</b><span>{item.message}</span></div>
          )) : <p className="premium-empty">No deterministic DFM warning detected.</p>}
        </div>

        <div className="premium-card">
          <div className="premium-card-title"><div><span>ATTENTION</span><b>Release blockers</b></div></div>
          {estimate.attention.length ? estimate.attention.slice(0, 8).map((item, index) => <div className="premium-attention" key={index}>⚠ {item}</div>) : <p className="premium-empty">No unresolved extracted requirement.</p>}
        </div>
      </div>

      <div className="premium-three-col">
        <div className="premium-card">
          <div className="premium-card-title"><div><span>SIMILAR JOBS</span><b>Reuse historical knowledge</b></div></div>
          {estimate.similar_jobs.length ? estimate.similar_jobs.map((item) => (
            <div className="premium-similar" key={item.id}><div><b>{item.drawing_no || item.description || "Saved quotation"}</b><small>{item.material} · {item.weight_kg ? `${item.weight_kg.toFixed(2)} kg` : "weight n/a"}</small></div><strong>{item.score}%</strong><span>{money(item.selling_price)}</span></div>
          )) : <p className="premium-empty">No sufficiently similar saved quotation yet.</p>}
        </div>

        <div className="premium-card">
          <div className="premium-card-title"><div><span>NESTING / SHEET</span><b>Blank utilization estimate</b></div></div>
          {estimate.nesting.available ? <>
            <div className="premium-stat-line"><span>Blank</span><b>{estimate.nesting.blank_width_mm.toFixed(1)} × {estimate.nesting.blank_height_mm.toFixed(1)} mm</b></div>
            <div className="premium-stat-line"><span>Reference sheet</span><b>{estimate.nesting.standard_sheet}</b></div>
            <div className="premium-stat-line"><span>Parts / sheet</span><b>{estimate.nesting.parts_per_sheet}</b></div>
            <div className="premium-stat-line"><span>Utilization</span><b>{estimate.nesting.utilization_pct.toFixed(1)}%</b></div>
            <div className="premium-progress"><i style={{ width: `${Math.min(100, estimate.nesting.utilization_pct)}%` }}/></div>
            <small>{estimate.nesting.scrap_pct.toFixed(1)}% estimated envelope scrap before true nesting.</small>
          </> : <p className="premium-empty">Overall blank width/height not available for nesting estimate.</p>}
        </div>

        <div className="premium-card">
          <div className="premium-card-title"><div><span>ASSEMBLY / BUYOUT</span><b>Component intelligence</b></div></div>
          <div className="premium-stat-line"><span>Assembly parts</span><b>{estimate.assembly.parts.length}</b></div>
          <div className="premium-stat-line"><span>Bought-out candidates</span><b>{estimate.assembly.bought_out.length}</b></div>
          {estimate.assembly.bought_out.slice(0, 5).map((item, index) => <div className="premium-buyout" key={index}>{String(item.part_name || item.item_no || "Standard item")} · Qty {String(item.quantity || 1)}</div>)}
        </div>
      </div>

      <div className="premium-two-col">
        <div className="premium-card">
          <div className="premium-card-title"><div><span>WHAT-IF</span><b>Commercial sensitivity</b></div></div>
          <div className="premium-whatif">
            <div><span>Material +5%</span><b>{money(estimate.what_if.material_plus_5)}</b></div>
            <div><span>Urgent delivery</span><b>{money(estimate.what_if.urgent_delivery)}</b></div>
            <div><span>Markup -3%</span><b>{money(estimate.what_if.markup_minus_3)}</b></div>
          </div>
          <div className="premium-card-title secondary-title"><div><span>COST DRIVERS</span><b>Where the quote is going</b></div></div>
          {estimate.cost_drivers.map((item) => <div className="premium-stat-line" key={item.name}><span>{item.name}</span><b>{money(item.amount)}</b></div>)}
          {estimate.savings.map((item, index) => <div className="premium-saving" key={index}>↘ {item}</div>)}
        </div>

        <div className="premium-card">
          <div className="premium-card-title"><div><span>ACTUAL vs QUOTED LEARNING</span><b>Close the estimation loop</b></div><small>{estimate.learning.samples} samples</small></div>
          <div className="premium-learning-summary">
            <div><span>Historical cost bias</span><b>{estimate.learning.cost_bias_pct > 0 ? "+" : ""}{estimate.learning.cost_bias_pct.toFixed(1)}%</b></div>
            <div><span>Historical time bias</span><b>{estimate.learning.time_bias_pct > 0 ? "+" : ""}{estimate.learning.time_bias_pct.toFixed(1)}%</b></div>
          </div>
          <div className="premium-actual-form">
            <label><span>Actual job cost</span><input type="number" min="0" value={actualCost || ""} onChange={(e) => onActualCostChange(Number(e.target.value))}/></label>
            <label><span>Actual total hours</span><input type="number" min="0" step=".1" value={actualHours || ""} onChange={(e) => onActualHoursChange(Number(e.target.value))}/></label>
            <label className="wide"><span>Learning note</span><input value={actualNotes} onChange={(e) => onActualNotesChange(e.target.value)} placeholder="What differed from the quotation?"/></label>
            <button type="button" className="btn secondary" onClick={onSaveActual} disabled={actualCost <= 0 && actualHours <= 0}>Save Actual Result</button>
          </div>
        </div>
      </div>

      <div className="premium-card estimator-assistant-card">
        <div className="premium-card-title"><div><span>ESTIMATOR ASSISTANT</span><b>Ask about cost, risk, savings, lead time or similar jobs</b></div></div>
        <div className="premium-assistant-row">
          <input value={question} onChange={(e) => onQuestionChange(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") onAsk(); }} placeholder="Example: Why is this quote expensive?"/>
          <button type="button" className="btn primary" onClick={onAsk}>Ask</button>
        </div>
        {answer && <div className="premium-assistant-answer">{answer}</div>}
      </div>
    </section>
  );
}

function SummaryView({
  weightPerPiece,
  summary,
  commercialAmountOverrides,
  finalPriceOverride,
  onChange,
  onPercentChange
}: {
  weightPerPiece: number;
  summary: QuoteSummary;
  commercialAmountOverrides: CommercialAmountOverrides;
  finalPriceOverride: number | null;
  onChange: (
    field: "material_wastage" | "overhead" | "markup" | "selling_price",
    value: string
  ) => void;
  onPercentChange: (field: "material_wastage_pct" | "overhead_pct" | "markup_pct", value: string, commit?:boolean) => void;
}) {
  return (
    <div className="summary clean-summary editable-summary">
      <div>
        <span>Direct Cost</span>
        <b>{money(summary.direct_cost)}</b>
        <small>Material + Process + Labour rows</small>
      </div>

      <div>
        <span>Material Wastage</span>
        <input
          className="summary-amount-input"
          type="number"
          min="0"
          step="0.01"
          value={commercialAmountOverrides.material_wastage ?? summary.material_wastage}
          onChange={(e) => void onChange("material_wastage", e.target.value)}
        />
        <small className="summary-percent-edit">Wastage % <input type="number" min="0" step="0.1" value={summary.material_wastage_pct} onChange={(e) => void onPercentChange("material_wastage_pct", e.target.value)} onBlur={e=>void onPercentChange("material_wastage_pct",e.target.value,true)} onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur();}}/></small>
      </div>

      <div>
        <span>Overhead</span>
        <input
          className="summary-amount-input"
          type="number"
          min="0"
          step="0.01"
          value={commercialAmountOverrides.overhead ?? summary.overhead}
          onChange={(e) => void onChange("overhead", e.target.value)}
        />
        <small className="summary-percent-edit">Overhead % <input type="number" min="0" step="0.1" value={summary.overhead_pct} onChange={(e) => void onPercentChange("overhead_pct", e.target.value)} onBlur={e=>void onPercentChange("overhead_pct",e.target.value,true)} onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur();}}/></small>
      </div>

      <div className="blue">
        <span>Manufacturing Cost</span>
        <b>{money(summary.manufacturing_cost)}</b>
        <small>Calculated total</small>
      </div>

      <div>
        <span>Markup</span>
        <input
          className="summary-amount-input"
          type="number"
          min="0"
          step="0.01"
          value={commercialAmountOverrides.markup ?? summary.markup}
          onChange={(e) => void onChange("markup", e.target.value)}
        />
        <small className="summary-percent-edit">Markup % <input type="number" min="0" step="0.1" value={summary.markup_pct} onChange={(e) => void onPercentChange("markup_pct", e.target.value)} onBlur={e=>void onPercentChange("markup_pct",e.target.value,true)} onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur();}}/></small>
      </div>

      <div className="green">
        <span>Final Selling Price</span>
        <input
          className="summary-final-input"
          type="number"
          min="0"
          step="0.01"
          value={finalPriceOverride ?? summary.selling_price}
          onChange={(e) => void onChange("selling_price", e.target.value)}
        />
        <small>Weight / Piece: {weightPerPiece > 0 ? `${weightPerPiece.toFixed(3)} kg` : "—"}</small><small>Editable final quotation price</small>
      </div>
    </div>
  );
}



function Recent({
  quotes,
  onRename,
  onEdit,
  onDelete,
  onBulkDelete,
  deleting = false
}: {
  quotes: QuoteRecord[];
  onRename: (quote: QuoteRecord) => void;
  onEdit: (quote: QuoteRecord) => void;
  onDelete: (quote: QuoteRecord) => void;
  onBulkDelete?: (quotes: QuoteRecord[]) => void;
  deleting?: boolean;
}) {
  const [selected,setSelected]=useState<Set<string>>(new Set());
  const [search,setSearch]=useState("");
  const [status,setStatus]=useState("all");
  useEffect(() => {
    const present = new Set(quotes.map(q => q.id));
    setSelected(current => { const next = new Set([...current].filter(id => present.has(id))); return next.size === current.size ? current : next; });
  }, [quotes]);
  const filtered=quotes.filter(q=>[q.name,q.id,q.drawing_no,q.customer,q.description,q.revision].some(v=>String(v||"").toLowerCase().includes(search.trim().toLowerCase())) && (status==="all" || String(q.status||"Completed").toLowerCase().includes(status)));
  const selectedVisible = filtered.filter(q => selected.has(q.id));
  const allSelected = filtered.length > 0 && selectedVisible.length === filtered.length;
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(filtered.map(q => q.id)));
  return (
    <div className="quote-history-wrap">
      <div className="page-list-filter"><label>Search quotations<input type="search" value={search} onChange={e=>{setSearch(e.target.value);setSelected(new Set());}} placeholder="Customer, drawing or quotation"/></label><label>Status<select value={status} onChange={e=>{setStatus(e.target.value);setSelected(new Set());}}><option value="all">All statuses</option>{Array.from(new Set(quotes.map(q=>String(q.status||"Completed").toLowerCase()))).sort().map(v=><option key={v} value={v}>{v}</option>)}</select></label><span role="status">{filtered.length} of {quotes.length} quotations</span></div>
      {onBulkDelete && <div className="page-list-filter history-selection-toolbar">
        <button type="button" className="btn secondary" disabled={deleting || !filtered.length} onClick={toggleAll}>{allSelected ? "Deselect All" : "Select All"}</button>
        <span role="status">{selectedVisible.length} selected (current filter)</span>
        <button type="button" className="btn danger" disabled={deleting || !selectedVisible.length} onClick={() => onBulkDelete(selectedVisible)}>{deleting ? "Deleting…" : "Delete Selected"}</button>
      </div>}
      <div className={`quote-history-table${onBulkDelete ? " selectable-history" : ""}`}>
        <div className="qh-row qh-head">
          {onBulkDelete && <span><input type="checkbox" aria-label="Select all matching quotations" checked={allSelected} disabled={deleting || !filtered.length} onChange={toggleAll}/></span>}
          <span>Name</span>
          <span>Date & Time</span>
          <span>Drawing</span>
          <span>Customer</span>
          <span>Status</span>
          <span>Amount</span>
          <span>Actions</span>
        </div>

        {filtered.length ? filtered.slice().sort((a, b) => {
          const aTime = new Date(a.updated_at || a.created_at || 0).getTime();
          const bTime = new Date(b.updated_at || b.created_at || 0).getTime();
          return bTime - aTime;
        }).map((quote) => (
          <div className="qh-row" key={quote.id}>
            {onBulkDelete && <span><input type="checkbox" aria-label={`Select quotation ${quote.id}`} checked={selected.has(quote.id)} disabled={deleting} onChange={e => setSelected(current => {const next = new Set(current); if(e.target.checked) next.add(quote.id); else next.delete(quote.id); return next;})}/></span>}
            <span>
              <b>{quote.name || quote.description || quote.id}</b>
              <small>{quote.id}</small>
            </span>
            <span>{new Date(quote.created_at).toLocaleString()}</span>
            <span>
              <b>{quote.drawing_no}</b>
              <small>Rev {quote.revision || "—"}</small>
              {Number(quote.drawing?.weight_kg)>0&&<small>{Number(quote.drawing?.weight_kg).toFixed(3)} kg/pc</small>}
            </span>
            <span>{quote.customer}</span>
            <span><i className={`history-status ${String(quote.status || "").toLowerCase().includes("draft") ? "draft" : String(quote.status || "").toLowerCase().includes("revised") ? "revised" : "completed"}`}>{quote.status || "Completed"}</i></span>
            <span><b>{money(quote.selling_price)}</b></span>
            <span className="history-actions">
              <button type="button" className="mini save" onClick={() => onEdit(quote)}>
                {String(quote.status).toLowerCase().includes("draft") ? "Continue" : "Edit / Revise"}
              </button>
              <button type="button" className="mini" onClick={() => onRename(quote)}>
                Rename
              </button>
              <button type="button" className="mini delete" disabled={deleting} onClick={() => onDelete(quote)}>
                Delete
              </button>
            </span>
          </div>
        )) : (
          <div className="empty">{quotes.length ? "No matching quotations." : "No saved quotations yet."}</div>
        )}
      </div>
    </div>
  );
}


function RevisionList({ rows }: { rows: RevisionRecord[] }) {
  return (
    <div className="revision">
      <h3>Revision History</h3>
      {rows.length ? rows.slice().reverse().map((row) => (
        <div key={row.id}><b>{row.revision}</b><span>{row.note}</span><small>{new Date(row.created_at).toLocaleString()}</small></div>
      )) : <p>No revision snapshots yet.</p>}
    </div>
  );
}

function SettingsEditor({ value, setValue, save }: { value: Settings; setValue: (settings: Settings) => void; save: () => void }) {
  return (
    <section className="panel">
      <div className="heading row"><div><p className="eyebrow">ADMIN</p><h2>Settings</h2><p>Commercial defaults, criticality thresholds and continuous-learning controls.</p></div><button className="btn primary" onClick={save}>Save Settings</button></div>
      <div className="settings-grid">
        <label>Company Name<input value={value.company_name} onChange={(e) => setValue({ ...value, company_name: e.target.value })}/></label>
        <label>Currency<input value={value.currency} onChange={(e) => setValue({ ...value, currency: e.target.value })}/></label>
        <label>Material Wastage %<input type="number" value={value.material_wastage_pct} onChange={(e) => setValue({ ...value, material_wastage_pct: +e.target.value })}/></label>
        <label>Factory Overhead %<input type="number" value={value.overhead_pct} onChange={(e) => setValue({ ...value, overhead_pct: +e.target.value })}/></label>
        <label>Markup %<input type="number" value={value.markup_pct} onChange={(e) => setValue({ ...value, markup_pct: +e.target.value })}/></label>
        <label>Training Batch Threshold<input type="number" min="1" value={value.training_batch_threshold} onChange={(e) => setValue({ ...value, training_batch_threshold: +e.target.value })}/></label>
        <label>Medium Critical From<input type="number" min="0" max="100" value={value.critical_medium_threshold} onChange={(e) => setValue({ ...value, critical_medium_threshold: +e.target.value })}/></label>
        <label>High Critical From<input type="number" min="0" max="100" value={value.critical_high_threshold} onChange={(e) => setValue({ ...value, critical_high_threshold: +e.target.value })}/></label>
        <label className="check"><input type="checkbox" checked={value.auto_dataset_capture} onChange={(e) => setValue({ ...value, auto_dataset_capture: e.target.checked })}/> Auto Dataset Capture</label>
        <label className="check"><input type="checkbox" checked={value.learn_from_corrections} onChange={(e) => setValue({ ...value, learn_from_corrections: e.target.checked })}/> Reuse Reviewed Corrections</label>
      </div>
    </section>
  );
}
