export { cn } from "cn"

/** A unique client ID; origins served without HTTPS have no randomUUID. */
export function newId(): string {
  return crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
