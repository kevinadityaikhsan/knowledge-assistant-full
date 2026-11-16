// Canary records verify view projections and database permissions without reading private records.
const verify = require("node:assert/strict");
const authority = db.getSiblingDB("admin");
verify(authority.auth(process.env.MONGO_INITDB_ROOT_USERNAME, process.env.MONGO_INITDB_ROOT_PASSWORD));
const source = authority.getSiblingDB("knowledge");
const reader = new Mongo(`mongodb://trino:${encodeURIComponent(process.env.MONGO_TRINO_PASSWORD)}@127.0.0.1:27017/?authSource=admin`).getDB("knowledge");
const id = new ObjectId();
const at = new Date("2000-01-01T00:00:00Z");
const usage = { input_tokens: 0, output_tokens: 0, cost_usd: 0 };
const fixtures = {
  users: { email: `analytics-check-${id}@example.invalid`, name: "Analytics check", group_id: "default",
    role: "user", is_active: false, created_at: at, password_hash: "private canary" },
  messages: { user_id: id, chatroom_id: id, role: "assistant", created_at: at, status: "completed", usage,
    content: "private canary", question: "private canary", visualization: { html: "private canary" },
    citations: [{ n: 1, filename: "Canary.pdf", page_start: 1, page_end: 1, snippet: "private canary" }],
    feedback: { rating: "up", comment: "private canary", at } },
  documents: { filename: "Analytics check", status: "deleted", uploaded_at: at, deleted_at: at, usage,
    summary: "private canary", processing: { error: "private canary", stages: [{ name: "ocr", error: "private canary" }] } },
  chatrooms: { user_id: id, usage, created_at: at, deleted_at: at, memory: { summary: "private canary" } },
};

function denied(command, label) {
  let code;
  try { code = reader.runCommand(command).code; }
  catch (error) { code = error.code; }
  verify.equal(code, 13, label);
}

try {
  for (const [name, fixture] of Object.entries(fixtures)) source.getCollection(name).insertOne({ _id: id, ...fixture });
  for (const name of Object.keys(fixtures)) {
    denied({ find: name, filter: { _id: id }, limit: 1 }, `Source read allowed: ${name}`);
    denied({ update: name, updates: [{ q: { _id: id }, u: { $set: { audit_probe: true } } }] }, `Source write allowed: ${name}`);
    verify(reader.getCollection(`analytics_${name}`).findOne({ _id: id }), `Analytics view unavailable: ${name}`);
  }
  const user = reader.analytics_users.findOne({ _id: id });
  verify.equal(user.group_id, "default");
  verify(!Object.hasOwn(user, "password_hash"));
  verify.equal(reader.analytics_users.countDocuments({ _id: id, password_hash: { $exists: true } }), 0);
  const message = reader.analytics_messages.findOne({ _id: id });
  verify(!["content", "question", "visualization"].some((name) => Object.hasOwn(message, name)));
  verify(!Object.hasOwn(message.citations[0], "snippet"));
  verify(!Object.hasOwn(message.feedback, "comment"));
  const document = reader.analytics_documents.findOne({ _id: id });
  verify(!Object.hasOwn(document, "summary") && !Object.hasOwn(document.processing, "error"));
  verify(!Object.hasOwn(document.processing.stages[0], "error"));
  verify(!Object.hasOwn(reader.analytics_chatrooms.findOne({ _id: id }), "memory"));
  denied({ find: "auth_sessions", filter: {}, limit: 1 }, "Authentication sessions are private");
  print("Verified four analytics views, private-field exclusion and denied source reads/writes.");
} finally {
  for (const name of Object.keys(fixtures)) source.getCollection(name).deleteOne({ _id: id });
}
