// Trino reads projected analytics views and manages their column definitions in _schema.
const admin = db.getSiblingDB("admin");
const analytics = ["analytics_messages", "analytics_documents", "analytics_users", "analytics_chatrooms"];

const definition = {
  privileges: [
    { resource: { db: "knowledge", collection: "" }, actions: ["listCollections"] },
    ...analytics.map((collection) => ({
      resource: { db: "knowledge", collection },
      actions: ["find"],
    })),
    {
      resource: { db: "knowledge", collection: "_schema" },
      actions: ["find", "insert", "update", "remove", "createCollection", "createIndex", "listIndexes"],
    },
  ],
  roles: [],
};
if (admin.getRole("trinoReader")) admin.updateRole("trinoReader", definition);
else admin.createRole({ role: "trinoReader", ...definition });

const credentials = {
  pwd: process.env.MONGO_TRINO_PASSWORD,
  roles: [{ role: "trinoReader", db: "admin" }],
};
if (admin.getUser("trino")) admin.updateUser("trino", credentials);
else admin.createUser({ user: "trino", ...credentials });
