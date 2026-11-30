// Bare UI: Conversation sidebar + streaming chat pane. No build step.
const api = "/api/v1/conversations";
const list = document.getElementById("conversation-list");
const scroller = document.getElementById("messages");
const form = document.getElementById("composer");
const input = document.getElementById("input");
let currentId = null;

// Each Conversation on screen gets its own thread element. A reply that is
// still streaming keeps writing into its Conversation's thread while another
// Conversation is shown, and that thread comes back when the User returns.
function newThread() {
  const thread = document.createElement("div");
  thread.className = "thread";
  scroller.replaceChildren(thread);
  return thread;
}
let pane = newThread();
function scrollDown(el) {
  if (el.isConnected) scroller.scrollTop = scroller.scrollHeight;
}

const renderMarkdown = (text) => DOMPurify.sanitize(marked.parse(text));
const visibleText = (blocks) =>
  blocks.filter((b) => b.type === "text").map((b) => b.text).join("");

// Web citations: each cited text block gets numbered chips linking its pages.
const escapeHtml = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
function citedText(blocks) {
  return blocks.filter((b) => b.type === "text").map((b) => {
    const urls = (b.citations ?? []).filter((c) => c.url);
    const chips = urls.map((c) =>
      ` <a class="citation" href="${escapeHtml(c.url)}" title="${escapeHtml(c.title ?? c.url)}" target="_blank" rel="noopener">[${escapeHtml(new URL(c.url).hostname)}]</a>`);
    // Source citations (search_result_location): one chip per distinct page.
    const pages = [...new Set((b.citations ?? []).filter((c) => !c.url && c.source).map((c) => c.source))];
    const sourceChips = pages.map((source) => {
      const cited = (b.citations ?? []).find((c) => c.source === source);
      return ` <span class="citation" title="${escapeHtml(cited?.cited_text ?? cited?.title ?? source)}">[${escapeHtml(source)}]</span>`;
    });
    return b.text + chips.join("") + sourceChips.join("");
  }).join("");
}

function addMessage(role, text, thread = pane) {
  const el = document.createElement("div");
  el.className = `message ${role}`;
  if (role === "assistant") el.innerHTML = renderMarkdown(text);
  else el.textContent = text;
  thread.appendChild(el);
  scrollDown(el);
  return el;
}

// A Visual's frame (ADR-0010): the server-framed page runs in an opaque-origin
// sandbox, so it can't reach the API, storage or this page. Never add
// allow-same-origin, and never pass a Visual through renderMarkdown. The card
// and the "open larger" dialog each build their own frame here.
function visualFrame(visual) {
  const frame = document.createElement("iframe");
  frame.className = "visual-frame";
  frame.setAttribute("sandbox", "allow-scripts");
  frame.title = visual.title;
  frame.srcdoc = visual.document;  // a property: no attribute escaping needed
  return frame;
}

// The framed page's error reporter posts {type: "visual-error"} once when the
// Visual throws. Opaque-origin frames all report origin "null", so the sender
// is matched by its window: only the frame that broke is swapped, and a frame
// no longer on the page is ignored. The error itself goes nowhere else.
window.addEventListener("message", (event) => {
  if (event.data?.type !== "visual-error") return;
  const frame = [...document.querySelectorAll("iframe.visual-frame")]
    .find((f) => f.contentWindow === event.source);
  if (frame) frame.replaceWith(brokenNotice());
});

function brokenNotice() {
  const notice = document.createElement("div");
  notice.className = "visual-broken";
  notice.setAttribute("role", "alert");
  notice.textContent = "This Visual broke while running. Ask the Tutor to explain the idea another way.";
  return notice;
}

// A Visual's header (its title and one button), frame and caption: the same
// in its card and in the "open larger" dialog.
function fillVisual(container, visual, button, caption) {
  const header = document.createElement("header");
  const title = document.createElement("h4");
  title.textContent = visual.title;
  header.append(title, button);
  caption.textContent = visual.caption;
  container.append(header, visualFrame(visual), caption);
  return container;
}

function visualButton(className, label, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = label;
  button.addEventListener("click", onClick);
  return button;
}

// "Open larger": a modal dialog with a fresh sandboxed frame of the same page.
function openLarger(visual) {
  const dialog = document.createElement("dialog");
  dialog.className = "visual-dialog";
  const caption = document.createElement("p");
  caption.className = "visual-caption";
  const close = visualButton("visual-close", "Close", () => dialog.close());
  fillVisual(dialog, visual, close, caption);
  // A click on the backdrop lands on the dialog itself.
  dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
}

function visualCard(visual) {
  const card = document.createElement("figure");
  card.className = "visual-card";
  const larger = visualButton("visual-open", "Open larger", () => openLarger(visual));
  return fillVisual(card, visual, larger, document.createElement("figcaption"));
}

// A Tutor reply: Markdown text segments with Visual cards between them, so
// each card sits where the Tutor called visualize.
function addReply() {
  const el = addMessage("assistant", "");
  let segment = null;
  return {
    el,
    // Renders the current segment's whole text (re-run on every delta).
    text(markdown) {
      if (!segment) { segment = document.createElement("div"); el.append(segment); }
      segment.innerHTML = renderMarkdown(markdown);
    },
    // Text after the card starts a new segment.
    card(visual) {
      el.append(visualCard(visual));
      segment = null;
      scrollDown(el);
    },
  };
}

// ---------------------------------------------------------------------------
// Trace: one collapsible list under each reply. Live events and stored blocks
// both become the same items, so a reloaded Conversation looks identical.
// ---------------------------------------------------------------------------
const NOTICES = {
  max_tokens: "The reply was cut off because it reached the length limit.",
  refusal: "The model declined to continue this reply.",
  tool_round_cap: "The reply stopped after reaching the tool step limit.",
  stopped: "Stopped.",
};
const short = (value) => (typeof value === "string" ? value : JSON.stringify(value));

function traceLine(item) {
  const li = document.createElement("li");
  if (item.kind === "thinking") li.textContent = `Thinking: ${item.text}`;
  else if (item.kind === "context") li.textContent = `Context message: ${item.text}`;
  else if (item.kind === "tool_call") li.textContent = `Call ${item.name} ${short(item.input)}`;
  else if (item.kind === "server_tool") {
    const hits = Array.isArray(item.results)
      ? item.results.map((r) => `${r.title} <${r.url}>`).join("; ")
      : `Error: ${short(item.results)}`;
    li.textContent = `Web search ${short(item.input?.query ?? item.input)}: ${hits}`;
  } else if (item.kind === "tool_result" && item.visual) {
    li.textContent = `Visual: ${item.visual.title}`;  // the page itself is in the card
  } else if (item.kind === "tool_result" && Array.isArray(item.content) && item.content[0]?.source) {
    li.textContent = `Retrieved: ${item.content.map((h) => `${h.source} (${h.title}): ${h.text.slice(0, 160)}`).join(" | ")}`;
  } else if (item.kind === "tool_result") {
    li.textContent = `${item.is_error ? "Error" : "Result"}: ${short(item.content)}`;
    li.classList.toggle("is-error", item.is_error);
  } else if (item.kind === "notice") li.textContent = `Notice: ${NOTICES[item.notice] ?? item.notice}`;
  else if (item.kind === "subagent") li.append(item.group.el);
  return li;
}

// Usage totals over requests: tokens by bucket, first request's time to first
// token, model time summed, cost (null while no request had a price). The same
// sums for live usage events and stored request metadata, so reload matches.
function newTotals() {
  return { input: 0, cacheRead: 0, cacheWrite: 0, output: 0, ttft: null, ms: 0, cost: null };
}
function addUsage(t, r) {
  const u = r.usage ?? {};
  t.input += u.input_tokens ?? 0;
  t.cacheRead += u.cache_read_input_tokens ?? 0;
  t.cacheWrite += u.cache_creation_input_tokens ?? 0;
  t.output += u.output_tokens ?? 0;
  t.ttft ??= r.time_to_first_token_ms;
  t.ms += r.total_ms ?? 0;
  if (r.cost_usd != null) t.cost = (t.cost ?? 0) + r.cost_usd;
}
// Stored totals (UsageTotalsOut) as the server summed them, in the same shape.
function fromTotals(t) {
  return {
    input: t.input_tokens, cacheRead: t.cache_read_input_tokens, cacheWrite: t.cache_creation_input_tokens,
    output: t.output_tokens, ttft: t.requests ? t.time_to_first_token_ms : null, ms: t.total_ms, cost: t.cost_usd,
  };
}
function totalsLabel(t) {
  if (t.ttft === null) return "";
  const cost = t.cost === null ? "cost n/a" : `$${t.cost.toFixed(4)}`;
  return ` · in ${t.input}, cache read ${t.cacheRead}, cache write ${t.cacheWrite}, out ${t.output}` +
    ` · first token ${(t.ttft / 1000).toFixed(1)}s, total ${(t.ms / 1000).toFixed(1)}s · ${cost}`;
}

// A Subagent run nested under its parent call: its own collapsible list.
const AGENT_NAMES = { grader: "Grader", visualizer: "Visualizer" };
function createRunGroup(agent) {
  const el = document.createElement("details");
  el.className = "subagent";
  const summary = document.createElement("summary");
  const list = document.createElement("ol");
  el.append(summary, list);
  let status = "running";
  let count = 0;
  let totals = newTotals();
  const label = () => {
    summary.textContent = `${AGENT_NAMES[agent] ?? agent} run (${status}, ${count} steps)${totalsLabel(totals)}`;
  };
  label();
  return {
    el,
    add(item) { list.appendChild(traceLine(item)); count++; label(); },
    end(s) { status = s; label(); },
    usage(r) { addUsage(totals, r); label(); },
    setTotals(t) { totals = fromTotals(t); label(); },
  };
}

// Trace items for one stored message's blocks (Tutor and Subagent alike). A
// context message (role system) is one item, as it streams live. `visuals`
// maps a visualize call's id to the Visual it made.
function blockItems(s, visuals = new Map()) {
  const items = [];
  if (s.role === "system") return [{ kind: "context", text: visibleText(s.content) }];
  for (const b of s.content) {
    if (b.type === "thinking" && b.thinking) items.push({ kind: "thinking", text: b.thinking });
    else if (b.type === "server_tool_use") {
      const result = s.content.find((r) => r.tool_use_id === b.id && r.type.endsWith("_tool_result"));
      const content = result?.content;
      const results = Array.isArray(content) ? content.map((h) => ({ url: h.url, title: h.title })) : content?.error_code;
      items.push({ kind: "server_tool", input: b.input, results });
    } else if (b.type === "tool_use") items.push({ kind: "tool_call", id: b.id, name: b.name, input: b.input });
    else if (b.type === "tool_result") {
      items.push({ kind: "tool_result", content: resultContent(b), is_error: !!b.is_error, visual: visuals.get(b.tool_use_id) });
    }
  }
  const stop = s.request?.stop_reason;
  if (stop === "max_tokens" || stop === "refusal") items.push({ kind: "notice", notice: stop });
  return items;
}

// A stored run: the brief is its first message and is not shown as a step,
// so the nested list matches what streamed live.
function storedRunGroup(run) {
  const group = createRunGroup(run.agent);
  run.messages.slice(1).forEach((m) => blockItems(m).forEach((item) => group.add(item)));
  group.setTotals(run.totals);
  group.end(run.status);
  return group;
}

// Returns {add(item), finish()} for one reply; the Trace appears once it has items.
function createTrace(afterEl) {
  const details = document.createElement("details");
  details.className = "trace";
  const summary = document.createElement("summary");
  const tutorLine = document.createElement("p");
  tutorLine.className = "run-totals";
  const list = document.createElement("ol");
  details.append(summary, tutorLine, list);
  let count = 0;
  let notice = null;
  let totals = newTotals();  // the whole reply, nested runs included
  let tutor = newTotals();  // the Tutor's own requests
  const label = () => {
    summary.textContent = `Trace (${count} steps)${totalsLabel(totals)}`;
    tutorLine.textContent = tutor.ttft === null ? "" : `Tutor run${totalsLabel(tutor)}`;
  };
  return {
    add(item) {
      if (count === 0) afterEl.after(details);
      list.appendChild(traceLine(item));
      count++;
      label();
      if (item.kind === "notice") notice = item.notice;
    },
    // Live: each usage event counts for the reply; the Tutor's (run_id null) for its run too.
    usage(r) { addUsage(totals, r); if (!r.run_id) addUsage(tutor, r); label(); },
    // Stored: the reply's sums as the server made them (ReplyOut).
    setTotals(reply) { totals = fromTotals(reply.totals); tutor = fromTotals(reply.tutor); label(); },
    finish() {
      if (!notice) return;
      const el = document.createElement("div");
      el.className = "notice";
      el.textContent = NOTICES[notice] ?? notice;
      (count ? details : afterEl).after(el);
    },
  };
}

function resultContent(block) {
  // search_sources results: show each retrieved chunk as the live Trace does.
  const hits = (block.content ?? []).filter((b) => b.type === "search_result");
  if (hits.length) return hits.map((h) => ({ source: h.source, title: h.title, text: h.content?.[0]?.text ?? "" }));
  const text = (block.content ?? []).filter((b) => b.type === "text").map((b) => b.text).join("");
  if (block.is_error) return text;
  try { return JSON.parse(text); } catch { return text; }
}

// A stored reply's text, split at each visualize call that made a Visual.
function storedReply(steps, visuals) {
  const reply = addReply();
  let text = "";
  for (const s of steps.filter((step) => step.role === "assistant")) {
    for (const b of s.content) {
      if (b.type === "text") text += citedText([b]);
      const visual = b.type === "tool_use" ? visuals.get(b.id) : undefined;
      if (!visual) continue;
      if (text) reply.text(text);
      reply.card(visual);
      text = "";
    }
  }
  if (text) reply.text(text);
  return reply.el;
}

// The User's side of a Quiz: each question with its answer (the option text or
// the free text), or the skip when `answers` is null. Live and reload share it.
function quizAnswerText(quiz, answers) {
  if (!answers) return `Skipped the Quiz: ${quiz.concept}`;
  const lines = quiz.questions.map((q, n) => `${n + 1}. ${q.prompt}\nAnswer: ${answers[n] ?? ""}`);
  return [`Quiz: ${quiz.concept}`, ...lines].join("\n");
}

// Renders each reply as the server grouped it (ReplyOut): the User's turn that
// opened it (their text, or their Quiz answers), then its steps, the results
// held while a Quiz was open, its nested runs, its notice and its totals. An
// answered Quiz's Grader runs and result open the reply after the answer, as
// they stream live. Each Visual sits in the reply at its visualize call.
function renderStored(messages, runs, replies, visuals = []) {
  const byId = new Map(messages.map((m) => [m.id, m]));
  const visualsById = new Map(visuals.map((v) => [v.tool_use_id, v]));
  const quizzes = new Map();  // ask_quiz tool_use id -> its input
  for (const m of messages.filter((m) => m.role === "assistant")) {
    for (const b of m.content) if (b.type === "tool_use" && b.name === "ask_quiz") quizzes.set(b.id, b.input);
  }
  for (const r of replies) {
    const opener = byId.get(r.opened_by);
    const answer = opener?.content.find((b) => b.type === "tool_result" && b.tool_use_id === r.quiz_tool_use_id);
    if (answer) {
      const result = resultContent(answer);
      const answers = result?.skipped ? null : (result?.questions ?? []).map((q) => q.answer);
      addMessage("user", quizAnswerText(quizzes.get(answer.tool_use_id), answers));
    } else if (opener) addMessage("user", visibleText(opener.content));
    const steps = r.steps.map((id) => byId.get(id));
    if (!steps.length && !answer && !r.notice) continue;
    const reply = storedReply(steps, visualsById);
    const trace = createTrace(reply);
    const nested = runs.filter((run) => r.runs.includes(run.id));
    const addRuns = (toolUseId) => nested.filter((run) => run.parent_tool_use_id === toolUseId)
      .forEach((run) => trace.add({ kind: "subagent", group: storedRunGroup(run) }));
    if (answer) {
      addRuns(answer.tool_use_id);
      trace.add({ kind: "tool_result", content: resultContent(answer), is_error: false });
    }
    for (const s of [...steps, { role: "user", content: r.held }]) {
      for (const item of blockItems(s, visualsById)) {
        trace.add(item);
        if (item.kind === "tool_call") addRuns(item.id);
      }
    }
    if (r.notice) trace.add({ kind: "notice", notice: r.notice });
    trace.setTotals(r);
    trace.finish();
  }
}

async function loadList() {
  const conversations = await (await fetch(api)).json();
  list.replaceChildren(...conversations.map((c) => {
    const li = document.createElement("li");
    li.textContent = c.title;
    li.title = c.title;
    li.classList.toggle("active", c.id === currentId);
    li.onclick = () => openConversation(c.id);
    if (demoMode) {
      const play = document.createElement("button");
      play.type = "button";
      play.className = "play";
      play.textContent = "Play";
      play.title = "Play this recorded Conversation back from its start";
      play.onclick = (e) => { e.stopPropagation(); startPlayback(c.id); };
      li.append(play);
    }
    return li;
  }));
}

async function openConversation(id) {
  currentId = id;
  const live = streams.get(id);
  if (live) {
    // Still streaming: show its thread as the stream left it.
    pane = live.thread;
    scroller.replaceChildren(pane);
    syncControls();
    scrollDown(pane);
    await loadList();
    return;
  }
  const conversation = await (await fetch(`${api}/${id}`)).json();
  if (currentId !== id) return;  // the User opened another one meanwhile
  pane = newThread();
  renderStored(conversation.messages, conversation.agent_runs, conversation.replies, conversation.visuals);
  showQuiz(conversation.pending_quiz);
  syncControls();
  prefillMessage();
  await loadList();
}

// Demo mode: playback pre-fills each recorded User message and Quiz answer;
// the User presses Send / Submit, and the recorded replies stream back.
let demoMode = false;
let playback = null;  // { id, steps, next }
function nextStep(kind) {
  if (!playback || playback.id !== currentId) return null;
  const step = playback.steps[playback.next];
  return step && step.kind === kind ? step : null;
}
function prefillMessage() {
  const step = nextStep("message");
  if (step) input.value = step.text;
}
async function startPlayback(id) {
  const response = await fetch(`/api/v1/demo/conversations/${id}/playback`, { method: "POST" });
  const body = await response.json();
  playback = { id: body.conversation_id, steps: body.steps, next: 0 };
  await openConversation(body.conversation_id);
}

// Quiz card: option buttons per question, Submit and Skip. While a Quiz is
// pending the chat box is locked (the server answers new messages with 409).
let quizLocked = false;
function lockChat(locked) {
  quizLocked = locked;
  input.disabled = locked;
  sendButton.disabled = locked;
  input.placeholder = locked ? "Answer or skip the Quiz first" : "Ask the Tutor…";
}

function showQuiz(pending) {
  lockChat(Boolean(pending));
  if (!pending) return;
  const card = document.createElement("div");
  card.className = "quiz-card";
  const title = document.createElement("h3");
  title.textContent = `Quiz: ${pending.quiz.concept}`;
  card.append(title);
  const chosen = pending.quiz.questions.map(() => null);
  const submit = document.createElement("button");
  submit.type = "button";
  submit.textContent = "Submit";
  submit.disabled = true;
  pending.quiz.questions.forEach((q, qi) => {
    const block = document.createElement("div");
    block.className = "quiz-question";
    const prompt = document.createElement("p");
    prompt.textContent = q.prompt;
    block.append(prompt);
    const buttons = q.options.map((text, oi) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "quiz-option";
      b.textContent = text;
      b.onclick = () => {
        chosen[qi] = oi;
        buttons.forEach((other) => other.classList.toggle("chosen", other === b));
        submit.disabled = chosen.includes(null);
      };
      return b;
    });
    block.append(...buttons);
    if (q.allow_free_text) {
      const text = document.createElement("textarea");
      text.className = "quiz-text";
      text.placeholder = "Or answer in your own words";
      text.oninput = () => {
        const value = text.value.trim();
        chosen[qi] = value ? value : null;
        buttons.forEach((other) => other.classList.remove("chosen"));
        submit.disabled = chosen.includes(null);
      };
      block.append(text);
    }
    card.append(block);
    const recorded = nextStep("quiz")?.answers?.[qi];
    if (typeof recorded === "number") buttons[recorded]?.click();
    else if (typeof recorded === "string") {
      const text = block.querySelector("textarea");
      if (text) { text.value = recorded; text.oninput(); }
    }
  });
  const skip = document.createElement("button");
  skip.type = "button";
  skip.textContent = "Skip";
  // `answers`: what the User picked, as text, for their turn in the chat.
  const resolve = (body, answers) => {
    if (nextStep("quiz")) playback.next += 1;
    card.remove();
    lockChat(false);
    addMessage("user", quizAnswerText(pending.quiz, answers));
    streamReply(`${api}/${currentId}/quiz`, { tool_use_id: pending.tool_use_id, ...body });
  };
  submit.onclick = () => resolve(
    { answers: chosen.map((a) => (typeof a === "string" ? { text: a } : { option: a })) },
    chosen.map((a, qi) => (typeof a === "string" ? a : pending.quiz.questions[qi].options[a])),
  );
  skip.onclick = () => resolve({ skipped: true }, null);
  card.append(submit, skip);
  pane.append(card);
  scrollDown(card);
}

async function newConversation() {
  const conversation = await (await fetch(api, { method: "POST" })).json();
  await openConversation(conversation.id);
}

// SSE over a POST: read with fetch + a stream reader, split on blank lines.
async function* readEvents(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    let end;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const fields = Object.fromEntries(frame.split("\n").map((l) => {
        const i = l.indexOf(": ");
        return [l.slice(0, i), l.slice(i + 2)];
      }));
      yield { name: fields.event, data: JSON.parse(fields.data) };
    }
  }
}

// Stop aborts the request; the server treats that as a disconnect and cancels
// the run. A failed run offers Retry, which re-runs from stored history. A
// refused request (4xx: a pending Quiz, a finished turn) offers none: the
// server would refuse the retry the same way.
const sendButton = document.getElementById("send");
const stopButton = document.getElementById("stop");
// Conversation id -> its reply still streaming: { controller, thread }. Each
// Conversation streams on its own; Stop and Send follow the one on screen.
const streams = new Map();
stopButton.onclick = () => streams.get(currentId)?.controller.abort();
function syncControls() {
  const streaming = streams.has(currentId);
  stopButton.hidden = !streaming;
  sendButton.disabled = quizLocked || streaming;
}

function showRetry(afterEl) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "retry";
  button.textContent = "Retry";
  button.onclick = () => { button.remove(); streamReply(`${api}/${currentId}/retry`, null); };
  afterEl.after(button);
}

// One map from a live event to its Trace item, for the Tutor and each Subagent
// run alike. Stored blocks become the same items (blockItems).
function eventItem(name, d) {
  switch (name) {
    case "context_message": return { kind: "context", text: d.text };
    case "thinking_summary": return { kind: "thinking", text: d.text };
    case "tool_call": return { kind: "tool_call", id: d.id, name: d.name, input: d.input };
    case "server_tool": return { kind: "server_tool", input: d.input, results: d.results };
    case "tool_result": return { kind: "tool_result", content: d.content, is_error: d.is_error };
    case "notice": return { kind: "notice", notice: d.kind };
    default: return null;
  }
}

async function streamReply(url, body) {
  const id = currentId;
  const thread = pane;  // stays this Conversation's, whichever is shown
  const controller = new AbortController();
  streams.set(id, { controller, thread });
  syncControls();
  const reply = addReply();
  let replyText = "";  // the current text segment's
  const toolNames = new Map();  // Tutor tool_use id -> tool name
  let failed = null;
  let ended = false;
  const trace = createTrace(reply.el);
  const runs = new Map();  // run_id -> nested group; tagged events go there
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body === null ? undefined : JSON.stringify(body),
      signal: controller.signal,
    });
    if (!response.ok) {
      const message = (await response.json()).error?.message ?? "Request failed";
      throw Object.assign(new Error(message), { status: response.status });
    }
    for await (const event of readEvents(response)) {
      const run = event.data.run_id ? runs.get(event.data.run_id) : null;
      const item = eventItem(event.name, event.data);
      if (event.name === "subagent_start") {
        const group = createRunGroup(event.data.agent);
        runs.set(event.data.run_id, group);
        trace.add({ kind: "subagent", group });
      } else if (event.name === "usage") {
        trace.usage(event.data);
        run?.usage(event.data);
      } else if (event.name === "subagent_end") {
        run?.end(event.data.status);
      } else if (item) {
        if (!run && item.kind === "tool_call") toolNames.set(item.id, item.name);
        // A Visual is what a visualize call returns when it succeeds; a
        // reload knows the same calls from the Conversation's `visuals`.
        if (!run && item.kind === "tool_result" && !item.is_error
            && toolNames.get(event.data.tool_use_id) === "visualize") {
          item.visual = item.content;
          reply.card(item.visual);
          replyText = "";
        }
        (run ?? trace).add(item);
      } else if (event.name === "error") {
        // A Subagent's failure is a step in its run; the Tutor's ends the reply.
        if (run) run.add({ kind: "tool_result", content: event.data.message, is_error: true });
        else failed = addMessage("error", event.data.message, thread);
      } else if (run) {
        // A Subagent's own text and turn end are not shown.
      } else if (event.name === "text_delta") {
        replyText += event.data.text;
        reply.text(replyText);
        scrollDown(reply.el);
      } else if (event.name === "turn_end" || event.name === "quiz_pending") {
        ended = true;  // the re-render below shows the Quiz card and locks the chat
      }
    }
  } catch (err) {
    if (err.name === "AbortError") trace.add({ kind: "notice", notice: "stopped" });
    else {
      const shown = addMessage("error", err.message, thread);
      if (!(err.status < 500)) failed = shown;  // no status: the network failed
    }
  } finally {
    trace.finish();
    if (failed) showRetry(failed);
    streams.delete(id);
    if (currentId !== id) await loadList();  // finished out of sight: reopening loads it
    else {
      syncControls();
      // Citations live only in the stored blocks: re-render the finished turn.
      if (ended) await openConversation(id);
      else { await loadList(); prefillMessage(); }
    }
  }
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = input.value.trim();
  if (!text || quizLocked || streams.has(currentId)) return;
  if (!currentId) await newConversation();
  input.value = "";
  if (nextStep("message")) playback.next += 1;
  addMessage("user", text);
  await streamReply(`${api}/${currentId}/messages`, { text });
});

input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
});
document.getElementById("new-conversation").onclick = newConversation;
fetch("/api/v1/demo").then((r) => r.json()).then((d) => { demoMode = d.enabled; loadList(); });

// Library: upload PDFs and poll their status while any is still processing.
const sourcesApi = "/api/v1/sources";
const sourceList = document.getElementById("source-list");
let pollTimer = null;

function sourceLine(s) {
  const li = document.createElement("li");
  li.className = `source ${s.status}`;
  const name = document.createElement("span");
  name.className = "name";
  name.textContent = s.filename;
  const meta = document.createElement("span");
  meta.className = "meta";
  const pages = s.page_count == null ? "" : ` - ${s.page_count} p.`;
  const skipped = s.skipped_pages.length ? ` - ${s.skipped_pages.length} image-only skipped` : "";
  meta.textContent = s.status === "failed" ? `failed: ${s.error}` : `${s.status}${pages}${skipped}`;
  li.append(name, meta);
  return li;
}

async function loadSources() {
  const sources = await (await fetch(sourcesApi)).json();
  sourceList.replaceChildren(...sources.map(sourceLine));
  clearTimeout(pollTimer);
  if (sources.some((s) => s.status === "processing")) pollTimer = setTimeout(loadSources, 1500);
}

document.getElementById("upload").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  const body = new FormData();
  body.append("file", file);
  const response = await fetch(sourcesApi, { method: "POST", body });
  if (!response.ok) alert((await response.json()).error?.message ?? "Upload failed.");
  loadSources();
});
loadSources();
