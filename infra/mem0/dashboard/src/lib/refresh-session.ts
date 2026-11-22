import { createHash } from "node:crypto";

type Rotation = { status: number; access_token?: string; refresh_token?: string };
const rotations = new Map<string, { expires: number; result: Promise<Rotation> }>();

export async function readRefreshToken(request: Request): Promise<string | null> {
  try {
    const token = (await request.json())?.refresh_token;
    return typeof token === "string" && token.trim() ? token : null;
  } catch { return null; }
}

function digest(token: string): string {
  return createHash("sha256").update(token).digest("hex");
}

/** Makes room for one more rotation; a rotation still in flight is never dropped. */
function evict() {
  if (rotations.size < 128) return;
  for (const [key, entry] of rotations) {
    if (entry.expires !== Infinity) { rotations.delete(key); return; }
  }
}

/** Forgets the rotation a token belongs to, so a logout's token cannot reuse its result. */
export function forgetSession(token: string) {
  const entry = rotations.get(digest(token));
  if (!entry) return;
  for (const [key, value] of rotations) if (value === entry) rotations.delete(key);
}

export function rotateSession(token: string, baseUrl: string): Promise<Rotation> {
  const now = Date.now();
  for (const [key, entry] of rotations) if (entry.expires <= now) rotations.delete(key);
  const key = digest(token);
  const existing = rotations.get(key);
  if (existing) return existing.result;
  evict();
  const result: Promise<Rotation> = fetch(`${baseUrl}/auth/refresh`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: token }), cache: "no-store",
    signal: AbortSignal.timeout(10000),
  }).then(async (response) => {
    if (!response.ok) return { status: response.status };
    const data = await response.json();
    if (typeof data?.access_token !== "string" || !data.access_token ||
        typeof data?.refresh_token !== "string" || !data.refresh_token) return { status: 502 };
    return { status: 200, access_token: data.access_token, refresh_token: data.refresh_token };
  }).catch(() => ({ status: 502 }));
  const entry = { expires: Infinity, result };
  rotations.set(key, entry);
  void result.then((value) => {
    if (value.status !== 200 || !value.refresh_token) { rotations.delete(key); return; }
    if (rotations.get(key) !== entry) return;
    entry.expires = Date.now() + 5000;
    evict();
    rotations.set(digest(value.refresh_token), entry);
  });
  return result;
}
