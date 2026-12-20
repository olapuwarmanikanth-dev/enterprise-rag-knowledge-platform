/** Response shapes of the backend (docs/api.md). */

export type Role = "admin" | "editor" | "reader";
export type AccessLevel = "all_members" | "editors_and_admins" | "admins_only";

export interface Token {
  access_token: string;
  workspace_id: number;
  role: Role;
}

export interface Membership {
  workspace_id: number;
  workspace_name: string;
  workspace_slug: string;
  role: Role;
}

export interface Me {
  id: number;
  email: string;
  full_name: string;
  is_platform_admin: boolean;
  workspace_id: number;
  workspace_name: string;
  role: Role;
  memberships: Membership[];
  /** Signed in through the read-only guest demo. */
  is_guest?: boolean;
}

export interface List<T> {
  items: T[];
  total: number;
}

export interface Version {
  id: number;
  version_no: number;
  original_filename: string;
  file_type: string;
  size_bytes: number;
  sha256: string;
  parser: string | null;
  parser_version: string | null;
  page_count: number | null;
  status: string;
  failure_reason: string | null;
  scan_status: string;
  created_at: string;
}

export interface DocumentSummary {
  id: number;
  title: string;
  access_level: AccessLevel;
  current_version_id: number | null;
  created_at: string;
  latest: Version | null;
}

export interface DocumentDetail extends DocumentSummary {
  versions: Version[];
}

export interface Job {
  id: number;
  version_id: number;
  index_config_id: number;
  kind: string;
  status: string;
  attempts: number;
  error: string | null;
  chunk_count: number | null;
  created_at: string;
  finished_at: string | null;
}

export interface UploadResult {
  document: DocumentSummary;
  job: Job;
}

export interface PageText {
  document_id: number;
  document_title: string;
  version_id: number;
  version_no: number;
  page_number: number;
  page_count: number;
  file_type: string;
  text: string;
}

export interface Passage {
  id: string;
  chunk_id: number;
  document_id: number;
  version_id: number;
  document_title: string;
  page_number: number;
  section: string | null;
  char_start: number;
  char_end: number;
  text: string;
  vector_score: number | null;
  keyword_score: number | null;
  fused_score: number;
  rerank_score: number | null;
  flags: string[];
}

export interface Citation {
  marker: number;
  claim_index: number;
  passage_id?: string;
  available?: boolean;
  document_id: number | null;
  version_id: number | null;
  document_title: string;
  page_number: number | null;
  section: string | null;
  char_start: number | null;
  char_end: number | null;
  excerpt: string;
}

export interface Claim {
  text: string;
  markers: number[];
}

export type ChatStatus = "answered" | "insufficient_evidence" | "refused" | "error";

export interface RunInfo {
  provider: string;
  model: string;
  index_config_id: number | null;
  embedding: string | null;
  top_k: number;
  rerank: string;
  rerank_fallback: boolean;
  min_retrieval_score: number;
  best_vector_score: number | null;
  candidates: number;
  follow_up: boolean;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
}

export interface QueryResult {
  status: ChatStatus;
  reason: string | null;
  answer: string;
  claims: Claim[];
  citations: Citation[];
  passages: Passage[];
  run: RunInfo;
  conversation_id: number;
  message_id: number;
}

export interface Conversation {
  id: number;
  title: string;
  created_at: string;
}

export interface HistoryMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  status: ChatStatus | null;
  reason: string | null;
  provider: string | null;
  model: string | null;
  top_k: number | null;
  latency_ms: number | null;
  claims: Claim[] | null;
  citations: Citation[];
  redacted: boolean;
  created_at: string;
}

export interface ConversationDetail extends Conversation {
  messages: HistoryMessage[];
}

export interface Feedback {
  id: number;
  message_id: number;
  user_id: number;
  rating: "up" | "down" | null;
  kind: "feedback" | "report";
  comment: string | null;
  status: "open" | "reviewed";
  reviewed_by: number | null;
  review_note: string | null;
  created_at: string;
}

export interface WorkspaceSettings {
  id: number;
  slug: string;
  name: string;
  active_index_config_id: number | null;
  retention_days: number | null;
  daily_token_budget: number | null;
  created_at: string;
}

export interface Member {
  user_id: number;
  email: string;
  full_name: string;
  role: Role;
}

export interface UsageRow {
  day: string;
  kind: string;
  provider: string;
  model: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number | null;
}

export interface Usage {
  days: number;
  daily_token_budget: number;
  tokens_used_today: number;
  rows: UsageRow[];
}

export interface AuditEvent {
  id: number;
  actor_id: number | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface IndexConfig {
  id: number;
  name: string;
  chunk_size_chars: number;
  chunk_overlap_chars: number;
  chunker_version: string;
  embedding_provider: string;
  embedding_model: string;
  embedding_dim: number;
  created_at: string;
  active: boolean;
  indexed_documents: number;
}

export interface IndexConfigCreated {
  config: IndexConfig;
  created: boolean;
  jobs_queued: number;
}

export interface EvaluationSet {
  id: number;
  name: string;
  version: string;
  source_sha256: string;
  cases: number;
  categories: Record<string, number>;
  created_at: string;
}

export interface EvalMetrics {
  cases: number;
  recall_at_k: number | null;
  precision_at_k: number | null;
  mrr: number | null;
  correct_abstention_rate: number | null;
  false_abstention_rate: number | null;
  citation_validity: number | null;
  answer_point_coverage: number | null;
  injection_violations: number;
  errors: number;
  latency_ms_p50: number | null;
  latency_ms_p95: number | null;
  input_tokens: number;
  output_tokens: number;
  faithfulness_reviewed: number;
  faithfulness: Record<string, number>;
  by_category: Record<string, { cases: number; recall_at_k: number | null; mrr: number | null; answered: number }>;
}

export interface EvalRun {
  id: number;
  set_id: number;
  index_config_id: number;
  top_k: number;
  rerank_provider: string;
  answer_provider: string;
  answer_model: string;
  min_retrieval_score: number;
  git_sha: string | null;
  status: string;
  error: string | null;
  metrics: EvalMetrics | null;
  created_by: number | null;
  started_at: string;
  finished_at: string | null;
}

export type Faithfulness = "supported" | "partial" | "unsupported";

export interface EvalResult {
  id: number;
  case_id: number;
  case_key: string;
  category: string;
  question: string;
  answerable: boolean;
  answer_status: string;
  answer_reason: string | null;
  answer_text: string;
  recall_at_k: number | null;
  precision_at_k: number | null;
  reciprocal_rank: number | null;
  citations_valid: number;
  citations_total: number;
  answer_point_hits: number;
  answer_points_total: number;
  forbidden_hits: string[];
  latency_ms: number;
  human_faithfulness: Faithfulness | null;
}

export interface EvalRunDetail extends EvalRun {
  results: EvalResult[];
}
