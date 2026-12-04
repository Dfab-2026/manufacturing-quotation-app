export type DrawingDetails = {
  quotation_scope?: string;
  manufacturing_category?: string;
  weight_basis?: string;
  drawing_no: string;
  revision: string;
  description: string;
  material: string;
  thickness_mm: number;
  weight_kg: number;
  quantity: number;
  notes: string[];
};

export type CostRow = {
  id: string;
  category: string;
  item: string;
  drawingQty: string;
  costingQty: number;
  unit: string;
  rate: number;
  cost: number;
  confidence: "Exact" | "Estimated" | "Assumed";
  rateId?: string | null;
  rateSource: string;
  criticalScore: number;
  manualQuantity?: boolean;
  stockUnitWeightKg?: number | null;
  stockCapacity?: number | null;
  manualStockSelection?: boolean | null;
  stockOrderQty?: number | null;
};

export type QuoteSummary = {
  direct_cost: number;
  material_wastage: number;
  overhead: number;
  manufacturing_cost: number;
  markup: number;
  selling_price: number;
  material_wastage_pct: number;
  overhead_pct: number;
  markup_pct: number;
  material_wastage_critical: number;
  overhead_critical: number;
  markup_critical: number;
};

export type EngineeringFeature = Record<string, unknown>;

export type AssemblyPartExtraction = {
  item_no?: string;
  part_name?: string;
  drawing_no?: string;
  quantity?: number;
  material?: string;
  length_mm?: number | null;
  width_mm?: number | null;
  height_mm?: number | null;
  thickness_mm?: number | null;
  description?: string;
  confidence?: number;
};

export type EngineeringEvidence = {
  field: string;
  value: string;
  basis: string;
  page?: number;
  confidence: number;
};

export type EngineeringCompleteness = {
  engineering_data: number;
  field_review?: {key:string; label:string; value:string; status:string; basis:string; required:boolean}[];
  cost_confidence: number;
  classification_confidence: number;
  rate_coverage: number;
  release_state: "READY" | "REVIEW" | "ATTENTION" | string;
  review_required: string[];
};

export type EngineeringIntelligence = {
  document_type: string;
  primary_manufacturing_type: string;
  manufacturing_types: string[];
  part_form: string;
  classification_confidence: number;
  process_route: string[];
  evidence: EngineeringEvidence[];
  completeness: EngineeringCompleteness;
  source_format?: string;
};

export type CostTraceItem = {
  id: string;
  category: string;
  item: string;
  drawing_basis: string;
  costing_qty: number;
  unit: string;
  rate: number;
  amount: number;
  formula: string;
  rate_source: string;
  confidence: string;
  critical_score: number;
};

export type AIExtraction = {
  category_reanalysis?: string;
  category_detected_before_reanalysis?: string;
  review_saved?: boolean;
  review_draft_edited?: boolean;
  learning_context?: {version:string;category:string;reference_count:number;reference_hashes?:string[];status:string};
  product_region_policy?: string;
  provider_runs?: {provider:string; status:string; detail:string; model?:string}[];
  edocr2_evidence?: {status:string; detail:string; page_count?:number; pages:{page:number; status:string; dimensions?:string; gdt?:string; tables?:string; other?:string; tesseract_dimensions?:string; error?:string; truncated?:boolean}[]};
  description_source?: string;
  material_source?: string;
  review_confirmations?: Record<string,string>;
  manufacturing_review_fields?: Record<string,string>;
  assembly_weight_includes_purchased_parts?: boolean;
  stock_role_measurements?: Record<string,{value:number;status:string;basis:string;formula?:string}>;
  stock_role_conflicts?: string[];
  manual_review_fields?: Record<string,boolean>;
  conflicting_fields?: string[];
  field_applicability?: Record<string, "not_applicable" | "review_required">;
  manufacturing_category?: string;
  quotation_scope?: string;
  scope_base_rows?: CostRow[];
  scope_applied?: string;
  category_applied?: string;
  drawing_locations?: { page?: number; label: string; value: string; x: number; y: number; w: number; h: number; kind?: string; callout?: string }[];
  geometry_locations?: { label: string; value_mm: number; points: number[][]; kind: string; basis: string }[];
  evidence_version?: number;
  evidence_hash?: string;
  evidence_preview?: string;
  evidence_pages?: Record<string,string>;
  evidence_page_count?: number;
  thickness_basis?: string;
  finished_diameter_mm?: number | null;
  length_mm?: number | null;
  width_mm?: number | null;
  height_mm?: number | null;
  drawing_no?: string;
  revision?: string;
  description?: string;
  drawing_type?: string;
  document_type?: string;
  primary_manufacturing_type?: string;
  manufacturing_types?: string[];
  part_form?: string;
  classification_confidence?: number;
  process_route?: string[];
  evidence?: EngineeringEvidence[];
  engineering_intelligence?: EngineeringIntelligence;
  assembly_parts?: AssemblyPartExtraction[];
  purchased_callouts?: {description:string; specification?:string; quantity?:number; source?:string}[];
  material?: {
    family?: string;
    grade?: string;
    specification?: string;
  };
  thickness_mm?: number | null;
  weight_kg?: number | null;
  weight_source?: string;
  historical_weight?: {weight_kg:number;category:string;material:string;dimensions:Record<string,number>;sample_count:number;basis:string};
  drawing_stated_weight_kg?: number;
  drawing_weight_candidate_kg?: number;
  weight_prediction?: {
    base_weight_kg: number;
    allowance_kg: number;
    total_weight_kg: number;
    basis: string;
    source?: string;
  };
  product_quantity?: number;
  dimensions?: EngineeringFeature[];
  holes?: EngineeringFeature[];
  slots?: EngineeringFeature[];
  threads?: EngineeringFeature[];
  chamfers?: EngineeringFeature[];
  bends?: EngineeringFeature[];
  studs?: EngineeringFeature[];
  welds?: EngineeringFeature[];
  surface_finish?: unknown[];
  manufacturing_processes?: EngineeringFeature[];
  notes?: unknown[];
  confidence?: Record<string, number>;
  missing_or_uncertain?: unknown[];
  cad_geometry?: {
    format?: string;
    parser_status?: string;
    root_name?: string;
    part_count?: number;
    mesh_count?: number;
    triangle_count?: number;
    dimensions_mm?: {
      x?: number;
      y?: number;
      z?: number;
    };
    surface_area_mm2?: number;
    volume_mm3?: number;
    component_names?: string[];
    shape_hint?: string;
    step_metadata?: {
      schema?: string;
      product_names?: string[];
      material_text?: string;
      entity_counts?: Record<string, number>;
      cylindrical_diameters_mm?: number[];
      thread_labels?: string[];
    };
  };
};

export type AnalysisResponse = {
  extraction_id: string;
  file_hash: string;
  learning_source: string;
  extraction_warnings?: string[];
  text_preview?: string;
  preview_image?: string;
  drawing: DrawingDetails;
  rows: CostRow[];
  ai_raw?: AIExtraction | null;
  engineering_intelligence?: EngineeringIntelligence;
  cost_trace?: CostTraceItem[];
  summary?: QuoteSummary;
  dfm?: DfmReport;
  bom?: BomReport;
  source_type?: "drawing" | "cad";
  source_format?: string;
};

export type Settings = {
  company_name: string;
  currency: string;
  material_wastage_pct: number;
  overhead_pct: number;
  markup_pct: number;
  auto_dataset_capture: boolean;
  learn_from_corrections: boolean;
  training_batch_threshold: number;
  critical_medium_threshold: number;
  critical_high_threshold: number;
};

export type RateItem = {
  length_mm?: number;
  width_mm?: number;
  thickness_mm?: number;
  density_kg_m3?: number;
  sheet_size?: "Full" | "Half" | "Quarter" | "Custom";
  sheet_weight_kg?: number;
  sheet_reference?: string;
  id: string;
  category: "MATERIAL" | "PROCESS" | "LABOUR" | "OTHER" | "COMMERCIAL";
  name: string;
  grade: string;
  unit: string;
  price: number;
  critical_score: number;
  active: boolean;
  notes: string;
  updated_at: string;
};

export type RateCatalog = {
  materials: Record<string, string[]>;
  processes: string[];
  labour: string[];
  commercial: string[];
  units: string[];
};

export type DatasetStats = {
  extractions: number;
  reviewed_samples: number;
  training_samples: number;
  unique_files: number;
  dataset_version: number;
  new_reviewed_since_version: number;
  new_training_since_version: number;
  training_batch_threshold: number;
  batch_ready: boolean;
  auto_dataset_capture: boolean;
  learn_from_corrections: boolean;
};

export type QuoteRecord = {
  id: string;
  created_at: string;
  updated_at?: string;
  name?: string;
  customer: string;
  drawing_no: string;
  revision: string;
  description: string;
  selling_price: number;
  status: string;
  drawing?: DrawingDetails;
  rows?: CostRow[];
  summary?: QuoteSummary;
  revision_of?: string;
};

export type RevisionRecord = {
  id: string;
  created_at: string;
  drawing_no: string;
  revision: string;
  description: string;
  material: string;
  note: string;
};

export type RevisionComparison = {
  available: boolean;
  drawing_no: string;
  baseline_revision: string;
  current_revision: string;
  changes: Array<{ field: string; previous: unknown; current: unknown }>;
  cost_delta: number;
};


export type BatchQuoteItem = {
  drawing: DrawingDetails;
  rows: CostRow[];
  summary: QuoteSummary;
};

export type BatchQuoteMode = "separate" | "merge";


export type ArtifactStatus = "PROCESSING" | "READY" | "REVIEW" | "ATTENTION" | "FAILED";

export type DfmCheck = {
  area: string;
  result: "PASS" | "REVIEW" | "FAIL" | string;
  finding: string;
  recommendation: string;
  standard: string;
};

export type DfmProcessPlanRow = {
  sequence: number;
  process: string;
  tooling: string;
  feasibility: string;
  inspection: string;
};

export type DfmReport = {
  id: string;
  created_at: string;
  name: string;
  file_hash: string;
  filename: string;
  drawing_no: string;
  revision: string;
  description: string;
  classification: string;
  document_type?: string;
  part_form?: string;
  classification_confidence?: number;
  status: ArtifactStatus | string;
  standards: Array<{ standard: string; scope: string }>;
  checks: DfmCheck[];
  process_plan: DfmProcessPlanRow[];
  notes: string[];
};

export type BomItem = {
  item_no: number;
  category: string;
  description: string;
  material: string;
  specification: string;
  dimensions: string;
  quantity: number;
  unit: string;
  weight_kg: number;
  unit_cost: number;
  total_cost: number;
  source: string;
  remarks: string;
};

export type BomReport = {
  id: string;
  created_at: string;
  name: string;
  file_hash: string;
  filename: string;
  drawing_no: string;
  revision: string;
  description: string;
  status: ArtifactStatus | string;
  items: BomItem[];
  notes: string[];
};

export type PremiumProcessEstimate = {
  sequence: number;
  process: string;
  setup_hours: number;
  run_hours_per_piece: number;
  machine_rate: number;
  labour_rate: number;
  setup_cost: number;
  run_cost_per_piece: number;
  total_cost: number;
  lead_days: number;
  rate_source: string;
  confidence: number;
  reason: string;
};

export type PremiumEstimate = {
  process_route: PremiumProcessEstimate[];
  requirements: Array<{ name: string; severity: string; action: string }>;
  dfm_warnings: Array<{ severity: string; message: string }>;
  confidence: { engineering: number; classification: number; cost: number; rate_coverage: number };
  attention: string[];
  similar_jobs: Array<{ id: string; score: number; drawing_no: string; description: string; material: string; weight_kg: number; selling_price: number; status: string; created_at: string }>;
  quantity_breaks: Array<{ quantity: number; unit_price: number; total_price: number; setup_cost: number }>;
  lead_time: { working_days: number; basis: string; expedite_days: number };
  margin: { estimated_direct_cost: number; recommended_sell: number; gross_margin_pct: number; target_markup_pct: number; approval_role: string; approval_reason: string };
  nesting: { available: boolean; blank_width_mm: number; blank_height_mm: number; standard_sheet: string; parts_per_sheet: number; utilization_pct: number; scrap_pct: number };
  assembly: { parts: Array<Record<string, unknown>>; bought_out: Array<Record<string, unknown>> };
  learning: { samples: number; cost_bias_pct: number; time_bias_pct: number };
  cost_drivers: Array<{ name: string; amount: number }>;
  savings: string[];
  what_if: { material_plus_5: number; urgent_delivery: number; markup_minus_3: number };
};
