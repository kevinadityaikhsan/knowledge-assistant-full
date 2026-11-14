// Projected MongoDB views enforce the analytics field boundary for SQL and native queries.
const usage = "row(input_tokens bigint, output_tokens bigint, cost_usd double)";
const actor = "row(user_id ObjectId, name varchar)";

const schemas = {
  messages: [
    ["chatroom_id", "ObjectId"],
    ["user_id", "ObjectId"],
    ["role", "varchar"],
    ["created_at", "timestamp(3)"],
    ["status", "varchar"],
    ["space_ids", "array(varchar)"],
    ["language", "varchar"],
    [
      "citations",
      "array(row(n bigint, document_id varchar, filename varchar, page_start bigint, page_end bigint))",
    ],
    ["usage", usage],
    ["latency", "row(first_token_ms bigint, total_ms bigint)"],
    ["feedback", "row(rating varchar, at timestamp(3))"],
    ["reasoning_effort", "varchar"],
    ["trace_id", "varchar"],
  ],
  documents: [
    ["space_id", "varchar"],
    ["filename", "varchar"],
    ["source_format", "varchar"],
    ["size_bytes", "bigint"],
    ["page_count", "bigint"],
    ["status", "varchar"],
    ["uploaded_by", actor],
    ["uploaded_at", "timestamp(3)"],
    ["reviewed_by", actor],
    ["reviewed_at", "timestamp(3)"],
    ["replaced_at", "timestamp(3)"],
    [
      "processing",
      "row(attempts bigint, queued_at timestamp(3), started_at timestamp(3), " +
        "finished_at timestamp(3), duration_ms bigint, stages array(row(name varchar, " +
        "attempt bigint, duration_ms bigint, input_tokens bigint, output_tokens bigint, " +
        "cost_usd double)))",
    ],
    ["usage", usage],
    ["deleted_at", "timestamp(3)"],
  ],
  users: [
    ["email", "varchar"],
    ["name", "varchar"],
    ["department", "varchar"],
    ["role", "varchar"],
    ["is_active", "boolean"],
    ["created_at", "timestamp(3)"],
  ],
  chatrooms: [
    ["user_id", "ObjectId"],
    ["space_ids", "array(varchar)"],
    ["usage", usage],
    ["created_at", "timestamp(3)"],
    ["last_message_at", "timestamp(3)"],
    ["deleted_at", "timestamp(3)"],
  ],
};

const nested = {
  usage: ["input_tokens", "output_tokens", "cost_usd"],
  citations: ["n", "document_id", "filename", "page_start", "page_end"],
  latency: ["first_token_ms", "total_ms"],
  feedback: ["rating", "at"],
  uploaded_by: ["user_id", "name"],
  reviewed_by: ["user_id", "name"],
  processing: [
    "attempts", "queued_at", "started_at", "finished_at", "duration_ms", "stages.name",
    "stages.attempt", "stages.duration_ms", "stages.input_tokens", "stages.output_tokens", "stages.cost_usd",
  ],
};
const knowledge = db.getSiblingDB("knowledge");
const schema = knowledge.getCollection("_schema");
for (const [source, fields] of Object.entries(schemas)) {
  const table = `analytics_${source}`;
  const projection = {};
  for (const [name, type] of fields) {
    if (type.includes("row(") && !nested[name]) throw new Error(`Missing analytics projection for ${name}`);
    for (const path of nested[name] ?? [""]) projection[path ? `${name}.${path}` : name] = 1;
  }
  const pipeline = [{ $project: projection }];
  const result = knowledge.getCollectionInfos({ name: table }).length
    ? knowledge.runCommand({ collMod: table, viewOn: source, pipeline })
    : knowledge.createView(table, source, pipeline);
  assert(result.ok === 1, `Cannot configure analytics view: ${table}`);
  schema.replaceOne(
    { table },
    {
      table,
      fields: [
        { name: "_id", type: "ObjectId", hidden: true },
        ...fields.map(([name, type]) => ({ name, type, hidden: false })),
      ],
    },
    { upsert: true },
  );
}
