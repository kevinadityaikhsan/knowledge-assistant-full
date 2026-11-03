// Columns Trino exposes for each analytics collection; queries reach these fields.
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

const schema = db.getSiblingDB("knowledge").getCollection("_schema");
for (const [table, fields] of Object.entries(schemas)) {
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
