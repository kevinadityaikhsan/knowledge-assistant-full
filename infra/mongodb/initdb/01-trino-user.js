// Trino reads the collections behind the analytics dashboards and keeps their column definitions in _schema.
const admin = db.getSiblingDB("admin");
const analytics = ["messages", "documents", "users", "chatrooms"];

admin.createRole({
  role: "trinoReader",
  privileges: [
    { resource: { db: "knowledge", collection: "" }, actions: ["listCollections"] },
    ...analytics.map((collection) => ({
      resource: { db: "knowledge", collection },
      actions: ["find", "listIndexes", "collStats"],
    })),
    {
      resource: { db: "knowledge", collection: "_schema" },
      actions: ["find", "insert", "update", "remove", "createCollection", "createIndex", "listIndexes"],
    },
  ],
  roles: [],
});

admin.createUser({
  user: "trino",
  pwd: process.env.MONGO_TRINO_PASSWORD,
  roles: [{ role: "trinoReader", db: "admin" }],
});
