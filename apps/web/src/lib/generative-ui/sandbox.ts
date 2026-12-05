import RawWebsandbox from "websandbox-native";

import { newId } from "@/lib/utils";

const Native = (RawWebsandbox as unknown as { default?: typeof RawWebsandbox }).default ?? RawWebsandbox;
type LocalApi = Parameters<typeof Native.create>[0];
type Options = NonNullable<Parameters<typeof Native.create>[1]>;

function colors() {
  const style = getComputedStyle(document.documentElement);
  const variables: Record<string, string> = {
    "--color-background-primary": "--background", "--color-background-secondary": "--muted",
    "--color-text-primary": "--foreground", "--color-text-secondary": "--muted-foreground",
    "--color-border-tertiary": "--border", "--color-text-info": "--primary",
    "--bg-primary": "--background", "--bg-secondary": "--muted",
    "--text-primary": "--foreground", "--text-secondary": "--muted-foreground",
    "--border-color": "--border",
    ...Object.fromEntries([1, 2, 3, 4, 5].map((n) => [`--color-series-${n}`, `--chart-${n}`])),
  };
  return Object.entries(variables).map(([name, source]) => `${name}:${style.getPropertyValue(source).trim()}`).join(";");
}

type Sandbox = ReturnType<typeof Native.create>;

// A sweep destroys sandboxes whose frame left the page before the renderer destroyed them.
const live = new Set<Sandbox>();
let sweeper: number | undefined;
// Captures in progress per sandbox, which destroying the sandbox ends at once.
const captures = new WeakMap<Sandbox, Set<() => void>>();

export async function capturePanel(panel: HTMLElement, format: "png" | "jpeg"): Promise<string> {
  const sandbox = [...live].find((view) => panel.contains(view.iframe));
  if (!sandbox) throw new Error("The visualization is still loading.");
  const asset = new URL("/visualization-assets/html-to-image.js", window.location.origin).href;
  // The ID only pairs a reply with its request.
  const requestId = newId();
  // The capture is registered and timed from the start, so a frame that never loads ends it.
  return new Promise((resolve, reject) => {
    const pending = captures.get(sandbox) ?? new Set();
    captures.set(sandbox, pending);
    pending.add(finish);
    let source: Window | null = null;
    function finish(result?: unknown) {
      pending.delete(finish);
      window.removeEventListener("message", receive);
      window.clearTimeout(timer);
      if (typeof result === "string" && result.startsWith(`data:image/${format};base64,`) && result.length <= 24_000_000) resolve(result);
      else reject(new Error("This visualization could not be downloaded. Try reloading the view."));
    }
    function receive(event: MessageEvent) {
      if (source && event.source === source && event.origin === "null" && event.data?.visualizationCapture === requestId) finish(event.data.image);
    }
    const timer = window.setTimeout(finish, 10_000);
    window.addEventListener("message", receive);
    void sandbox.promise.then(() => {
      source = sandbox.iframe.contentWindow;
      if (!source || !live.has(sandbox) || !pending.has(finish)) return finish();
      return sandbox.run(`(async () => {
      // A failed load is not kept, so a later download loads the library again.
      if (!window.htmlToImage) await (window.__captureLibrary ??= new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = ${JSON.stringify(asset)};
        script.onload = resolve;
        script.onerror = (error) => { script.remove(); window.__captureLibrary = null; reject(error); };
        document.head.append(script);
      }));
      await document.fonts.ready;
      const { scrollWidth: width, scrollHeight: height } = document.body;
      if (!width || !height || width > 4000 || height > 12000) throw new Error('Unsupported export size');
      const backgroundColor = getComputedStyle(document.documentElement).getPropertyValue('--bg-primary').trim();
      const image = await window.htmlToImage.${format === "png" ? "toPng" : "toJpeg"}(document.body, {
        width, height, backgroundColor, quality: 0.94,
        fontEmbedCSS: '', pixelRatio: Math.min(2, Math.sqrt(12000000 / (width * height))),
      });
      parent.postMessage({ visualizationCapture: ${JSON.stringify(requestId)}, image }, ${JSON.stringify(location.origin)});
    })().catch(() => parent.postMessage({ visualizationCapture: ${JSON.stringify(requestId)} }, ${JSON.stringify(location.origin)}))`);
    }).catch(() => finish());
  });
}

/** The answer's numbering of its sources, kept only as whole positive numbers before it enters the frame's script. */
function readNumbering(json: string | undefined): Record<string, number> {
  try {
    const parsed: unknown = json ? JSON.parse(json) : {};
    if (typeof parsed !== "object" || parsed === null) return {};
    return Object.fromEntries(Object.entries(parsed).filter(([n, shown]) => /^\d{1,4}$/.test(n) && Number.isSafeInteger(shown) && shown > 0));
  } catch {
    return {};
  }
}

function sweep() {
  for (const sandbox of live) if (!sandbox.iframe.isConnected) sandbox.destroy();
  if (!live.size) {
    window.clearInterval(sweeper);
    sweeper = undefined;
  }
}

export default class DocumentSandbox {
  static create(localApi: LocalApi, options: Options = {}) {
    const container = typeof options.frameContainer === "string" ? document.querySelector(options.frameContainer) : options.frameContainer;
    if (!(container instanceof HTMLElement)) throw new Error("The UI container is unavailable.");
    const activityId = container.closest<HTMLElement>("[data-activity-id]")?.dataset.activityId;
    const numbering = readNumbering(container.closest<HTMLElement>("[data-citation-numbers]")?.dataset.citationNumbers);
    const api = { ...localApi };
    for (const name of ["getViewState", "saveViewState"]) {
      const handler = localApi[name];
      if (typeof handler === "function") api[name] = (args: unknown) => handler({ ...(typeof args === "object" && args !== null ? args : {}), activityId });
    }
    api.__reportSize = (height: unknown) => {
      if (typeof height === "number" && Number.isFinite(height)) {
        const value = `${Math.max(120, Math.min(12_000, Math.ceil(height)))}px`;
        if (container.style.height !== value) container.style.height = value;
      }
    };
    const reportError = () => container.dispatchEvent(new Event("visualization-error", { bubbles: true }));
    api.__reportError = reportError;
    api.__reportCitations = (numbers: unknown) => {
      if (Array.isArray(numbers) && numbers.length <= 100 && numbers.every((number) => Number.isSafeInteger(number) && number > 0)) {
        container.dispatchEvent(new CustomEvent("visualization-citations", { bubbles: true, detail: { activityId, numbers } }));
      }
    };
    api.__interact = () => container.dispatchEvent(new Event("visualization-interaction", { bubbles: true }));
    api.__escape = () => container.dispatchEvent(new Event("visualization-escape", { bubbles: true }));
    const origin = window.location.origin;
    const policy = `default-src 'none'; script-src 'unsafe-inline' ${origin}/visualization-assets/chart.umd.js ${origin}/visualization-assets/d3.min.js ${origin}/visualization-assets/dagre.min.js ${origin}/visualization-assets/html-to-image.js; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'`;
    const scheme = document.documentElement.classList.contains("dark") ? "dark" : "light";
    const head = `<meta http-equiv="Content-Security-Policy" content="${policy}"><meta name="referrer" content="no-referrer"><style id="host-theme">:root{color-scheme:${scheme};${colors()}}html,body{margin:0;min-height:0!important;height:auto!important;overflow:hidden!important;overflow-wrap:anywhere;font:14px/1.55 system-ui,sans-serif;color:var(--color-text-primary);background:transparent}*{box-sizing:border-box}svg,canvas{max-width:100%}button,input,select,textarea{font:inherit;color:inherit;min-width:0;max-width:100%}button,select{background:var(--color-background-secondary)}:focus-visible{outline:2px solid var(--color-text-info);outline-offset:2px}</style>`;
    const content = (options.frameContent ?? "").replace(/<!doctype[^>]*>/gi, "").replace(/<\/?head\b[^>]*>/gi, "").replace(/(["'])\/visualization-assets\//g, `$1${origin}/visualization-assets/`);
    const sandbox = Native.create(api, {
      ...options, frameContent: `<!DOCTYPE html><head>${head}</head>${content}`,
      sandboxAdditionalAttributes: "", allowAdditionalAttributes: "", frameSrc: null,
    });
    const connection = sandbox.connection!;
    const localCall = connection.callLocalApi.bind(connection);
    connection.callLocalApi = async (name, args) => {
      if (!Object.hasOwn(api, name) || typeof api[name] !== "function" || !Array.isArray(args) || JSON.stringify(args).length > 12_000) throw new Error("Unsupported host operation.");
      return localCall(name, args);
    };
    const serviceCall = connection.callLocalServiceMethod.bind(connection);
    connection.callLocalServiceMethod = (name, args) => name === "iframeInitialized" ? serviceCall(name, args) : Promise.reject(new Error("Unsupported sandbox service."));
    const setInterface = connection.setInterface.bind(connection);
    connection.setInterface = (names) => {
      if (!Array.isArray(names) || names.length > 40 || names.some((name) => typeof name !== "string" || !/^[a-zA-Z_][a-zA-Z0-9_]{0,99}$/.test(name) || ["__proto__", "constructor", "prototype"].includes(name))) return;
      setInterface(names);
    };
    const loaded = new Promise<void>((resolve) => sandbox.iframe.addEventListener("load", () => resolve(), { once: true }));
    sandbox.promise = Promise.all([sandbox.promise, loaded]);
    sandbox.iframe.title = "Interactive document explanation";
    const resize = (event: MessageEvent) => {
      if (event.source === sandbox.iframe.contentWindow && event.data?.type === "__ck_resize") {
        // Continuous body measurements own the frame height.
        event.stopImmediatePropagation();
      }
    };
    window.addEventListener("message", resize, true);
    const theme = new MutationObserver(() => {
      void sandbox.run(`document.documentElement.style.cssText=${JSON.stringify(`${colors()};color-scheme:${document.documentElement.classList.contains("dark") ? "dark" : "light"}`)}`);
    });
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    void sandbox.promise.then(() => sandbox.run(`
      (() => {
        const remote = Websandbox.connection.remote;
        let pending = 0;
        let fallback = 0;
        let citations = '';
        // Source markers read as the answer numbers its sources, and are reported by their own numbers.
        const shown = ${JSON.stringify(numbering)};
        const own = Object.fromEntries(Object.entries(shown).map(([n, reader]) => [reader, Number(n)]));
        const relabelled = new WeakMap();
        const relabel = () => {
          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            if (relabelled.get(node) === node.data || node.parentElement?.closest('script,style')) continue;
            const next = node.data.replace(/\\[(\\d+)\\]/g, (marker, n) => shown[n] ? '[' + shown[n] + ']' : marker);
            if (next !== node.data) node.data = next;
            relabelled.set(node, node.data);
          }
        };
        const measure = () => {
          cancelAnimationFrame(pending);
          clearTimeout(fallback);
          pending = 0;
          if (Object.keys(shown).length) relabel();
          remote.__reportSize(document.body.scrollHeight + 2);
          const numbers = [...new Set([...document.body.innerText.matchAll(/\\[(\\d+)\\]/g)].map(match => own[match[1]] ?? Number(match[1])))].filter(number => Number.isSafeInteger(number) && number > 0).slice(0, 100);
          const next = JSON.stringify(numbers);
          if (next !== citations) { citations = next; remote.__reportCitations(numbers); }
        };
        const report = () => {
          if (pending) return;
          pending = requestAnimationFrame(measure);
          // Offscreen iframe animation frames can pause during preloading.
          fallback = setTimeout(measure, 50);
        };
        new ResizeObserver(report).observe(document.body); report();
        new MutationObserver(report).observe(document.body, { childList: true, subtree: true, characterData: true });
        for (const type of ['click', 'input', 'change']) addEventListener(type, report);
        addEventListener('error', event => {
          if (event.error || !['ResizeObserver loop completed with undelivered notifications.', 'ResizeObserver loop limit exceeded'].includes(event.message)) remote.__reportError();
        });
        addEventListener('unhandledrejection', () => remote.__reportError());
        addEventListener('keydown', event => { if (event.key === 'Escape') remote.__escape(); });
        for (const type of ['pointerdown', 'wheel', 'touchmove', 'keydown']) addEventListener(type, () => { void remote.__interact().catch(() => {}); }, { passive: true });
      })();
    `)).catch(reportError);
    const destroy = sandbox.destroy.bind(sandbox);
    sandbox.destroy = () => {
      if (!live.delete(sandbox)) return;
      for (const end of captures.get(sandbox) ?? []) end();
      theme.disconnect();
      window.removeEventListener("message", resize, true);
      destroy();
    };
    live.add(sandbox);
    sweeper ??= window.setInterval(sweep, 10_000);
    return sandbox;
  }
}
