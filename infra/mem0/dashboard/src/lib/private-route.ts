// Operational and service-to-service routes stay inside the Compose network.
const PRIVATE = /^\/(metrics|openapi\.json|docs|redoc|health\/ready|internal)(\/|$)/;
// Dashboard API paths never decode to a delimiter, a backslash, a dot segment or an empty one.
const UNUSUAL = /[?#\\]|\/\.|\/\//;

/** Whether a Mem0 API path stays closed to the browser: its dot segments resolve first, then it
 * is judged decoded once, as the server routes it. A path that does not decode stays closed. */
export function isPrivate(path: string): boolean {
  try {
    const decoded = decodeURIComponent(new URL(`http://mem0${path}`).pathname);
    return UNUSUAL.test(decoded) || PRIVATE.test(decoded);
  } catch {
    return true;
  }
}
