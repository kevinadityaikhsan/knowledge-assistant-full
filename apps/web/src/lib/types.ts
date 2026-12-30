export type SpaceId = string;
/** The language of a user's latest chat, which suggestions follow. */
export type Language = "en" | "id";
export type ReasoningEffort = "low" | "medium" | "high";
export type Role = "user" | "admin";

export interface Usage {
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
}

export interface User {
  id: string;
  email: string;
  name: string;
  group_id: string;
  role: Role;
  must_change_password: boolean;
  suggestion_language: Language;
  created_at: string;
}

/** An account as admins manage it. */
export interface Account extends User {
  is_active: boolean;
  /** The account's own daily cost limit, where null is the shared default. */
  daily_cost_limit_usd: number | null;
}

export interface AdminUser extends Account {
  /** `limit_usd` is the limit that applies today, null for admins. */
  usage_today: { cost_usd: number; limit_usd: number | null };
  usage_total: Usage;
}

export interface Me {
  user: User;
  quota: {
    active_chatrooms: number;
    pending_uploads: number;
    max_pending_uploads: number | null;
  };
  /** `limit_usd` is null for admins, who have no daily limit. */
  usage_today: { cost_usd: number; limit_usd: number | null; resets_at: string };
  usage_total: Usage;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

export interface CatalogEntry {
  id: string;
  name: string;
  description: string;
}

export interface Space extends CatalogEntry {
  indexed_documents: number;
}

export interface Chatroom {
  id: string;
  title: string;
  section_id: string | null;
  space_ids: SpaceId[];
  /** Documents the answers are limited to, or empty for the whole of the spaces. */
  documents: { id: string; filename: string; space_id: SpaceId }[];
  usage: Usage;
  created_at: string;
  updated_at: string;
  last_message_at: string | null;
}

export interface ChatSection {
  id: string;
  name: string;
}

export interface ChatroomPage {
  items: Chatroom[];
  has_more: boolean;
}

export type DocumentStatus =
  | "pending_review"
  | "queued"
  | "processing"
  | "indexed"
  | "inactive"
  | "failed"
  | "rejected"
  | "replaced"
  | "deleted";

/** Words of a page, with the words around them that tell them from the same words elsewhere on it. */
export interface Quote {
  text: string;
  before?: string;
  after?: string;
  /** Whether only the page's picture shows these words and no other reading or text confirmed them. */
  unconfirmed?: boolean;
  /** The page that prints these words, where a passage a page break carried spans two. */
  page?: number | null;
  /** The words on each page where a page break cuts the quote, each marked on its own page. */
  parts?: { text: string; page: number }[];
}

/** A citation marker's source and the sentences of it that state what the answer says there. */
export interface Proof {
  source: number;
  quotes: Quote[];
}

export interface Citation {
  n: number;
  document_id: string;
  filename: string;
  page_start: number;
  page_end: number;
  snippet: string;
  document_status: DocumentStatus;
  /** Whether the cited passage holds words that only its page's picture shows, which its proof names. */
  unconfirmed: boolean;
  worksheet?: string;
  cell_range?: string;
  /** The cells a query on one worksheet table read or a table's passage quotes, such as E2677, empty when a query read too many to name and absent on a row passage. */
  cells?: string[];
}

export interface MessagePage {
  items: Message[];
  has_more: boolean;
}

export interface Message {
  id: string;
  chatroom_id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  status?: "completed" | "refused" | "failed";
  space_ids?: SpaceId[];
  language?: "en" | "id";
  citations?: Citation[];
  usage?: Usage;
  latency?: { first_token_ms: number; total_ms: number };
  /** Each marker's source and the sentences that prove it, null until they are found. */
  proofs?: Proof[] | null;
  reasoning_effort?: ReasoningEffort | null;
  feedback?: { rating: "up" | "down"; reason: FeedbackReason | null; comment: string | null; at: string } | null;
  /** Questions to ask next, from the cited documents. */
  suggestions?: string[];
  /** The entities the cited passages name, those named in most of them first. */
  topics?: Topic[];
  visualization_id?: string | null;
  visualization_error?: string | null;
  parts?: ({ type: "text"; id: string; text: string } | { type: "activity"; id: string })[];
  visualization_parent_id?: string | null;
  /** The first view of the family this view belongs to. */
  visualization_root_id?: string | null;
  /** The question this answer answers. */
  user_message_id?: string | null;
}

export type FeedbackReason = "wrong" | "incomplete" | "outdated" | "off_topic";

export interface Actor {
  user_id: string | null;
  name: string;
}

export interface DocumentRef {
  id: string;
  filename: string;
  status: DocumentStatus;
  uploaded_by: Actor;
  indexed_at: string | null;
}

export interface Stage {
  name: string;
  attempt: number;
  started_at: string;
  duration_ms: number;
  /** Why the stage failed, or null for a stage that finished. */
  error: string | null;
  /** Why each model answer the stage refused was refused, before one passed or the stage failed. */
  refused: string[];
  input_tokens?: number;
  output_tokens?: number;
  cost_usd?: number;
}

export interface KnowledgeDocument {
  id: string;
  space_id: SpaceId;
  filename: string;
  source_format: string;
  original_available: boolean;
  size_bytes: number;
  /** For a page document its pages, and for a spreadsheet its worksheets. */
  page_count: number;
  summary: string | null;
  /** The language the document's facts are written in. */
  language: Language | "other" | null;
  /** Questions the document answers, in both languages. */
  questions: { en: string; id: string; entities: string[] }[] | null;
  /** What indexing put into the knowledge graph. */
  knowledge: {
    entities: number;
    facts: number;
    merged: number;
  } | null;
  status: DocumentStatus;
  status_history: { status: DocumentStatus; at: string; by: Actor; note: string | null }[];
  uploaded_by: Actor;
  uploaded_at: string;
  reviewed_by: Actor | null;
  reviewed_at: string | null;
  review_note: string | null;
  replaced_by: string | null;
  replaced_at: string | null;
  would_replace: DocumentRef[];
  /** Older versions this document replaced, newest first. */
  previous_versions: DocumentRef[];
  /** What changed since the version this document replaced. */
  changes: DocumentChanges | null;
  processing: {
    stage: string | null;
    progress: { done: number; total: number } | null;
    queue_position: number | null;
    attempts: number;
    queued_at: string | null;
    started_at: string | null;
    finished_at: string | null;
    duration_ms: number | null;
    error: string | null;
    stages: Stage[];
  };
  usage?: Usage;
}

/** Where in its document a source stands, a spreadsheet's by its worksheet. */
export interface Place {
  page: number;
  worksheet?: string | null;
}

export interface DocumentChange extends Place {
  kind: "added" | "removed" | "changed";
  summary: string;
  before: string | null;
  after: string | null;
}

export interface DocumentChanges {
  previous: { id: string; filename: string; indexed_at: string | null };
  items: DocumentChange[];
  compared_at: string;
}

/** Information people asked for that the documents lack. */
export interface KnowledgeGap {
  missing: string;
  questions: string[];
  count: number;
  people: number;
  space_ids: SpaceId[];
  last_at: string;
  message_ids: string[];
}

export interface UsageDay {
  date: string;
  questions: number;
  full: number;
  partial: number;
  none: number;
}

interface UsageTotals extends Omit<UsageDay, "date"> {
  people: number;
  helpful: number;
  unhelpful: number;
}

export interface UsageReport extends UsageTotals {
  /** The same number of days before this period. */
  previous: UsageTotals;
  daily: UsageDay[];
  documents: { id: string; filename: string; answers: number }[];
  unused_documents: { id: string; filename: string }[];
}

export interface RatedAnswer {
  message_id: string;
  question: string;
  answer: string;
  citations: Citation[];
  reason: FeedbackReason | null;
  comment: string | null;
  at: string;
  space_ids: SpaceId[];
}

export interface Conflict {
  id: string;
  space_id: SpaceId;
  entity: { id: string; name: string };
  statements: (Place & { statement: string; quotes: Quote[]; document_id: string; filename: string })[];
  status: "open" | "dismissed";
  found_at: string;
}

export interface Page<T> {
  items: T[];
  page: number;
  page_size: number;
  total: number;
}

export interface GraphNode {
  id: string;
  name: string;
  type: string;
  /** Facts the node takes part in. */
  degree: number;
  /** The active documents that mention it. */
  document_ids: string[];
}

export interface GraphDocument {
  id: string;
  filename: string;
}

/** A drawn graph: the API's, or one the client assembles from expansions or paths. */
export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
  documents: GraphDocument[];
}

/** A space's graph as the API returns it. */
export interface GraphResponse extends GraphData {
  /** Other active documents sharing entities with a document-filtered graph. */
  related_documents: (GraphDocument & { shared_entities: number })[];
}

export interface GraphEdge {
  source: string;
  target: string;
  /** The documents' own actions from the source to the target, commonest first. */
  actions: string[];
  forces: Force[];
  facts: number;
}

/** How a fact binds its subject, after ODRL and LegalRuleML. */
export type Force = "obligation" | "prohibition" | "permission" | "recommendation" | "definition" | "statement";

/** A condition a fact holds under: what it is about, an ODRL operator and the condition's words. */
export interface Constraint {
  operand: string;
  operator: "eq" | "neq" | "lt" | "lteq" | "gt" | "gteq" | "isA" | "isPartOf" | "isAnyOf";
  value: string;
}

export interface EntityRef {
  id: string;
  name: string;
  type: string;
}

/** An entity an answer's cited passages name, which opens in Explore. */
export interface Topic extends EntityRef {
  space_id: SpaceId;
}

export interface EntityMatch extends EntityRef {
  aliases: string[];
  /** Search results only: whether the name or an alias matched, or the meaning came close. */
  match?: "name" | "meaning";
}

/** What a search across the spaces found, each result naming its space. */
export interface SearchResults {
  documents: { id: string; filename: string; summary: string | null; space_id: SpaceId }[];
  topics: (EntityMatch & { space_id: SpaceId })[];
  facts: (Fact & { space_id: SpaceId })[];
}

export interface EntityListItem extends EntityMatch {
  degree: number;
}

export interface Fact extends Place {
  id: string;
  force: Force;
  /** What the fact says of its subject, in the document's own words. */
  action: string;
  value: string | null;
  constraints: Constraint[];
  statement: string;
  /** The places of its page that state it, in reading order, each with the words around it. */
  quotes: Quote[];
  /** The titles its page prints over the table cells it comes from. */
  titles: string[];
  document_id: string;
  filename: string;
  subject: EntityRef;
  object: EntityRef | null;
  /** The law, policy or document the passage names as setting the fact. */
  based_on: EntityRef | null;
}

export interface FactPath {
  /** The entities in order, where facts[i] links entities[i] and entities[i + 1]. */
  entities: EntityRef[];
  facts: Fact[];
}

export interface PathResult {
  source: EntityRef;
  target: EntityRef;
  paths: FactPath[];
}

export interface SpaceOverview {
  language: Language;
  documents: { id: string; filename: string; summary: string | null; facts: number; entities: number }[];
  facts: number;
  entities: number;
  /** Entities that more than one document mentions. */
  shared: (EntityRef & { document_ids: string[]; degree: number })[];
  fact: Fact | null;
  /** Questions the space's documents answer, in the user's chat language. */
  questions: string[];
}

export interface Entity extends EntityRef {
  space_id: SpaceId;
  /** What its documents call this sort of thing, or what the space's owner renamed it. */
  kind: string | null;
  aliases: string[];
  facts: Fact[];
  documents: { document_id: string; filename: string; places: Place[] }[];
  /** Questions the documents answer about it, in the user's chat language. */
  questions: string[];
}

/** One of a space's kinds of things, with how many entities it names and a few of them. */
export interface SpaceKind {
  kind: string;
  entities: number;
  examples: string[];
}
