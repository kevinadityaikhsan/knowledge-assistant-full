# OpenIntelligentUI MCP

The internal stateless Streamable HTTP server exposes OpenIntelligentUI's pinned design skills at port 3100. The `get_design_guidance` tool returns accessibility guidance and SVG component examples selected by `src/guidance.ts`. The API caches this text per process. Application prompts define the runtime capabilities. Skill resources are readable through `skills://{name}`. `fetch_source.py` selects the upstream skills and resource loader, and the image includes the upstream MIT license.

The service has no model credentials, published port or browser process. It shares an internal network with the API and rejects browser-origin requests. CopilotKit's native runtime and renderer handle UI streaming and execution in the web app.

Build and start with `docker compose up -d --build open-intelligent-ui`.
