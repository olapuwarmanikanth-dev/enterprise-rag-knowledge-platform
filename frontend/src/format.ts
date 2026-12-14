/** Display helpers shared by the pages. */

export function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "—";
}

export function ms(value: number | null): string {
  if (value === null) return "—";
  return value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(1)} s`;
}

export function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export const ACCESS_LABELS: Record<string, string> = {
  all_members: "All members",
  editors_and_admins: "Editors and admins",
  admins_only: "Admins only",
};

export const REASON_LABELS: Record<string, string> = {
  no_passages: "No document you can access matched the question.",
  low_retrieval_score: "The closest passages were not similar enough to the question.",
  model_abstained: "The retrieved passages do not contain an answer.",
  no_supported_claims: "No statement in the draft answer was supported by the passages.",
  daily_token_budget: "The workspace has used its daily token budget.",
  no_active_index: "The workspace has no active index configuration.",
  embedding_unavailable: "The embedding provider is unavailable.",
  answer_provider_unavailable: "The answer provider is unavailable.",
};
