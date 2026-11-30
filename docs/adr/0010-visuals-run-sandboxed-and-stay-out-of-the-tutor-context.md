---
status: accepted
---

# Visuals run in an opaque-origin sandbox and stay out of the Tutor's context

The Tutor can call a `visualize` tool to have the Visualizer Subagent (ADR-0005) write a Visual: one self-contained HTML page with inline JS and CSS. That code is model-written and the app has no login, so if it ran on the app's origin it could call any API route, including the ones that delete Sources. Visuals therefore render only in an `<iframe srcdoc sandbox="allow-scripts">`, without `allow-same-origin`, behind a CSP that blocks every network load. The frame gets an opaque origin, which cuts it off from the API, storage and the parent page, and it also rules out CDN libraries, so Visuals are vanilla by construction. The `visualize` tool returns only the Visual's title and caption to the Tutor, never the HTML: Conversations are replayed append-only (ADR-0002), so 10–50 KB of HTML would be paid for on every later turn and would churn the prompt cache.

## Considered options

- **Sanitizing into the reply** (DOMPurify, as replies are today): this strips the scripts, so nothing is interactive. Rejected.
- **Serving Visuals from a second origin or port**: gives the same isolation with more moving parts. Rejected.
- **Server-side render check in headless Chromium before showing**: would catch runtime errors, but adds a browser dependency to the app. Rejected. The Visualizer instead gets a `check_visual` tool that parses the HTML and every inline script with tree-sitter and reports syntax errors with positions. `submit_visual` runs the same check, and only a passing submit ends the run.

## Consequences

- Checks cover syntax only. Runtime errors are caught inside the frame and shown to the User as a broken Visual. The Tutor never learns of them.
- There is no code-enforced size cap and no URL check. The CSP is what stops external loads, and the Visualizer's `max_tokens` bounds size.
- The frame's own CSP does not stop a Visual navigating its frame to another URL, and the sandbox allows it. Nothing could leave that way (the opaque origin holds no data), but an outside page could appear inside the card. So the app sends `Content-Security-Policy: frame-src 'none'` with every response: the embedding page's `frame-src` governs its frames' navigations, and a `srcdoc` frame fetches nothing, so Visuals still load.
- The Tutor can describe a Visual's controls only from its caption, so the Visualizer prompt must write captions that name the controls.
- The app injects a base stylesheet (fonts, colour variables, light/dark) into every frame, so Visuals look native and stay small.
