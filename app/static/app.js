// Bare UI: Conversation sidebar + streaming chat pane. No build step.
const api = "/api/v1/conversations";
const list = document.getElementById("conversation-list");
const pane = document.getElementById("messages");
const form = document.getElementById("composer");
const input = document.getElementById("input");
let currentId = null;

const renderMarkdown = (text) => DOMPurify.sanitize(marked.parse(text));
const visibleText = (blocks) =>
  blocks.filter((b) => b.type === "text").map((b) => b.text).join("");

function addMessage(role, text) {
  const el = document.createElement("div");
  el.className = `message ${role}`;
  if (role === "assistant") el.innerHTML = renderMarkdown(text);
  else el.textContent = text;
  pane.appendChild(el);
  pane.scrollTop = pane.scrollHeight;
  return el;
}

async function loadList() {
  const conversations = await (await fetch(api)).json();
  list.replaceChildren(...conversations.map((c) => {
    const li = document.createElement("li");
    li.textContent = c.title;
    li.title = c.title;
    li.classList.toggle("active", c.id === currentId);
    li.onclick = () => openConversation(c.id);
    return li;
  }));
}

async function openConversation(id) {
  currentId = id;
  const conversation = await (await fetch(`${api}/${id}`)).json();
  pane.replaceChildren();
  for (const m of conversation.messages) addMessage(m.role, visibleText(m.content));
  await loadList();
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

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  if (!currentId) await newConversation();
  input.value = "";
  form.querySelector("button").disabled = true;
  addMessage("user", text);
  const reply = addMessage("assistant", "");
  let replyText = "";
  try {
    const response = await fetch(`${api}/${currentId}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    if (!response.ok) throw new Error((await response.json()).error?.message ?? "Request failed");
    for await (const event of readEvents(response)) {
      if (event.name === "text_delta") {
        replyText += event.data.text;
        reply.innerHTML = renderMarkdown(replyText);
        pane.scrollTop = pane.scrollHeight;
      } else if (event.name === "error") {
        addMessage("error", event.data.message);
      }
    }
  } catch (err) {
    addMessage("error", err.message);
  } finally {
    form.querySelector("button").disabled = false;
    await loadList();
  }
});

input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
});
document.getElementById("new-conversation").onclick = newConversation;
loadList();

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
