export type Language = "en" | "ar";
export type Theme = "light" | "dark" | "system";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: "user" | "admin";
  email_verified: boolean;
  preferred_language: Language;
  theme: Theme;
  created_at: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: User;
}

export interface Session {
  id: string;
  user_agent: string | null;
  ip_address: string | null;
  created_at: string;
  last_used_at: string;
  current: boolean;
}

export interface Activity {
  id: string;
  action: string;
  created_at: string;
}

export interface Dashboard {
  total_documents: number;
  documents_processing: number;
  recent_documents: unknown[];
  recent_conversations: unknown[];
  recent_comparisons: unknown[];
  recent_activity: Activity[];
  quick_actions: { key: string; available: boolean }[];
}

export interface AdminUser {
  id: string;
  email: string;
  full_name: string;
  role: "user" | "admin";
  is_active: boolean;
  email_verified: boolean;
  last_login_at: string | null;
  created_at: string;
}

export type DocumentStatus =
  | "UPLOADED" | "QUEUED" | "PROCESSING" | "OCR_PROCESSING" | "EXTRACTING"
  | "CHUNKING" | "INDEXING" | "READY" | "FAILED" | "DELETING" | "DELETED";

export const IN_PROGRESS: DocumentStatus[] = [
  "UPLOADED", "QUEUED", "PROCESSING", "OCR_PROCESSING", "EXTRACTING", "CHUNKING", "INDEXING",
];

export interface DocumentItem {
  id: string;
  filename: string;
  mime_type: string;
  file_type: "pdf" | "docx" | "txt" | "png" | "jpeg";
  file_size: number;
  checksum: string;
  page_count: number | null;
  language: string | null;
  document_type: string | null;
  status: DocumentStatus;
  ocr_status: "not_needed" | "pending" | "completed" | "failed";
  extraction_status: string | null;
  processing_error: string | null;
  created_at: string;
  updated_at: string;
  processed_at: string | null;
  parser: string | null;
  ocr_engine: string | null;
  ocr_confidence: number | null;
  chunk_count: number | null;
  embedding_model: string | null;
  indexed_at: string | null;
  sensitive?: Record<string, { count: number; pages: number[] }>;
}

export interface DocumentList {
  items: DocumentItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface UploadErrorItem {
  filename: string;
  code: string;
  message: string;
  existing_document_id: string | null;
}

export interface UploadResult {
  documents: DocumentItem[];
  errors: UploadErrorItem[];
}

export interface DocPage {
  page_number: number;
  extracted_text: string;
  char_count: number;
  needs_ocr: boolean;
  ocr_used: boolean;
  ocr_confidence: number | null;
  ocr_engine: string | null;
  language: string | null;
  width: number | null;
  height: number | null;
  blocks: { type: string; text: string; bbox: number[] | null; confidence: number | null; source: string }[];
  low_confidence: boolean;
}

export interface SearchHit {
  document_id: string;
  filename: string;
  chunk_id: string;
  page_start: number;
  page_end: number;
  section: string;
  snippet: string;
  score: number;
  language: string | null;
  from_ocr: boolean;
  low_ocr_confidence: boolean;
  bboxes: { page: number; bbox: number[] }[];
}

export interface SearchResponse {
  query: string;
  mode: string;
  results: SearchHit[];
}

export interface Citation {
  number: number;
  marker: string;
  chunk_id: string;
  document_id: string;
  filename: string;
  page_start: number;
  page_end: number;
  quote: string;
  bboxes: { page: number; bbox: number[] }[];
  from_ocr: boolean;
  low_ocr_confidence: boolean;
}

export interface Segment {
  text: string;
  kind: "fact" | "general" | "structure" | "unsupported";
  citations: number[];
  issues: string[];
  new_line: boolean;
}

export interface ChatMsg {
  id: string;
  conversation_id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  segments: Segment[];
  status: "complete" | "not_found" | "streaming" | "incomplete" | "failed" | "superseded";
  model_name: string | null;
  prompt_version: string | null;
  reply_to_id: string | null;
  created_at: string | null;
}

export interface ConversationSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  question_count: number;
  documents: { id: string; filename: string; file_type: string; page_count: number | null }[];
}

export interface ConversationDetail extends ConversationSummary {
  messages: ChatMsg[];
}

export interface DocSummary {
  document_id: string;
  type: "quick" | "detailed" | "executive";
  language: string;
  status: "queued" | "running" | "complete" | "empty" | "failed";
  content: string | null;
  citations: Citation[];
  segments: Segment[];
  error: string | null;
  model_name: string | null;
  prompt_version: string | null;
  updated_at: string;
}

export type Severity = "informational" | "low" | "medium" | "high" | "critical";

export interface ComparisonItem {
  id: string;
  document_a_id: string | null;
  document_b_id: string | null;
  document_a_name: string;
  document_b_name: string;
  comparison_type: string;
  status: "queued" | "running" | "complete" | "failed";
  progress: { stage?: string };
  summary: string | null;
  stats: {
    differences?: number;
    by_severity?: Record<Severity, number>;
    by_category?: Record<string, number>;
    review_recommended?: number;
    llm_used?: boolean;
    llm_note?: string | null;
    language?: string;
  };
  error: string | null;
  severity_policy: string | null;
  model_name: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface Difference {
  id: string;
  number: number;
  category: string;
  severity: Severity;
  original_text: string | null;
  revised_text: string | null;
  explanation: string;
  original_page: number | null;
  revised_page: number | null;
  confidence: number;
  review_recommended: boolean;
  metadata: {
    kind: string;
    flags: string[];
    reasons: string[];
    diff: [string, string][];
    numeric_changes: { from: string | null; to: string | null; relative_percent?: number | null }[];
    original_bbox: number[] | null;
    revised_bbox: number[] | null;
    section: string;
    similarity: number;
  };
}

export interface AlignedUnit {
  text: string;
  page: number;
  bbox: number[] | null;
  section: string;
}

export interface AlignmentPage {
  total: number;
  offset: number;
  rows: { a: AlignedUnit | null; b: AlignedUnit | null; d: number | null }[];
}

export interface TranslationIssue extends Omit<Difference, "metadata"> {
  metadata: {
    mismatch_type: string;
    classification: "meaning_changing" | "needs_review" | "informational";
    types: string[];
    issues: { type: string; detail?: string }[];
    alignment_score: number;
    kind: string;
    source_bbox?: number[][];
    target_bbox?: number[][];
    source_numbers?: string[];
    target_numbers?: string[];
    suggestion?: string | null;
    ai?: boolean;
  };
}

export interface TranslationSide {
  text: string;
  page: number;
  bboxes: number[][];
}

export interface TranslationAlignment {
  total: number;
  source_language: string | null;
  target_language: string | null;
  rows: { source: TranslationSide | null; translation: TranslationSide | null; d: number | null; score: number }[];
}

// ---------------------------------------------------------------- extraction (M7)
export type FieldKind = "string" | "text" | "number" | "integer" | "date" | "currency" | "array";

export interface TemplateField {
  name: string;
  kind: FieldKind;
  label: string;
  important: boolean;
  items?: TemplateField[];
}

export interface ExtractionTemplate {
  name: string;
  version: number;
  title: string;
  description: string;
  fields: TemplateField[];
}

export interface ExtractionItem {
  id: string;
  document_id: string;
  document_name: string;
  schema_name: string;
  schema_version: number;
  status: "queued" | "running" | "complete" | "failed";
  progress: { stage?: string };
  stats: { method?: "llm" | "rules"; notes?: string[]; missing_important?: string[]; by_status?: Record<string, number> };
  error: string | null;
  model_name: string | null;
  prompt_version: string | null;
  corrections: number;
  created_at: string;
  completed_at: string | null;
}

export type CellStatus = "verified" | "relocated" | "supported" | "unverified" | "invalid" | "not_found" | "added" | "corrected";

export interface ExtractedCell {
  path: string;
  name: string;
  label: string;
  kind: FieldKind;
  value: string | number | null;
  model_value: string | number | null;
  corrected: boolean;
  corrected_at: string | null;
  status: CellStatus;
  model_status: CellStatus;
  confidence: number;
  source: { passage: string; page: number; page_end: number; bboxes: { page: number; bbox: number[] }[]; ocr: boolean } | null;
  note: string | null;
  important: boolean;
  review: boolean;
}

export interface ExtractionResult {
  extraction: ExtractionItem;
  template: ExtractionTemplate;
  data: Record<string, unknown>;
  fields: ExtractedCell[];
  rows: Record<string, { index: number; added: boolean; cells: ExtractedCell[] }[]>;
  checks: { name: string; status: "ok" | "failed"; fields: string[]; message: string }[];
  valid: boolean;
  counts: { fields: number; filled: number; review: number; corrected: number };
}

export interface ReportEntry {
  kind: "comparison" | "translation" | "extraction" | "summary";
  id: string;
  title: string;
  detail: Record<string, string | number | null>;
  created_at: string;
  open: string;
  exports: { format: string; url: string }[];
}

// ---------------------------------------------------------------- usage (M8)
export type QuotaStatus = Record<"storage_mb" | "documents" | "pages_per_month" | "ai_requests_per_day", { used: number; limit: number | null }>;

export interface MyUsage {
  quotas: QuotaStatus;
  retention_days: number | null;
}
