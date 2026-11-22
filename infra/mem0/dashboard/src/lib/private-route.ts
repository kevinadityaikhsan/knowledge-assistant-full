// Operational and service-to-service routes stay inside the Compose network.
const PRIVATE = /^\/(metrics|openapi\.json|docs|redoc|health\/ready|internal)(\/|$)/;

/** Whether a Mem0 API path stays closed to the browser, judged as the server routes it: decoded
 * once. A path that does not decode stays closed. */
export function isPrivate(path: string): boolean {
  try {
    return PRIVATE.test(decodeURIComponent(path));
  } catch {
    return true;
  }
}
