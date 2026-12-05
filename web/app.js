// The Home Base chat page. Plain JavaScript, no build step.

const $ = (id) => document.getElementById(id);
let threadId = null;   // the open conversation, or null for a new one
let busy = false;

// --- talking to the server ------------------------------------------------

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const res = await fetch(path, options);
  if (res.status === 401 && path !== "/api/login") { showLogin(); throw new Error("Sign in first."); }
  return res;
}

// POST and read the server-sent events, calling onEvent for each one.
async function streamPost(path, body, onEvent) {
  const res = await api(path, body);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.error || "Something went wrong.");
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      if (chunk.startsWith("data: ")) onEvent(JSON.parse(chunk.slice(6)));
    }
  }
}

// --- drawing --------------------------------------------------------------

// The agent writes markdown; markdown.js draws it without ever using
// innerHTML, so HTML in a reply shows as text instead of running.
// Each reply sits under Sidney's face and name; returns the bubble itself.
function reply(text) {
  const row = document.createElement("div");
  row.className = "from-sidney";
  const face = document.createElement("img");
  face.className = "avatar";
  face.src = "/static/sidney-96.png";
  face.alt = "";
  const body = document.createElement("div");
  const name = document.createElement("div");
  name.className = "name";
  name.textContent = "Sidney";
  const el = document.createElement("div");
  el.className = "bubble assistant markdown";
  body.append(name, el);
  row.append(face, body);
  $("messages").append(row);
  setReply(el, text);
  row.scrollIntoView({ block: "end" });
  return el;
}

function setReply(el, text) {
  el.dataset.text = text;
  el.replaceChildren(renderMarkdown(text));
}

function addPhoto(src) {
  const el = Photos.bubble(src);
  $("messages").append(el);
  el.scrollIntoView({ block: "end" });
}

// A file sent in the chat: its name, opening it when it's saved.
function addFile(name, id = null) {
  const el = document.createElement(id ? "a" : "div");
  el.className = "bubble user file";
  el.textContent = `📄 ${name}`;
  if (id) el.href = `/api/files/${id}`;
  $("messages").append(el);
  el.scrollIntoView({ block: "end" });
}

function add(className, text) {
  const el = document.createElement("div");
  el.className = className;
  el.textContent = text;
  $("messages").append(el);
  el.scrollIntoView({ block: "end" });
  return el;
}

const STATUS = {
  done: "✓", error: "⚠ failed", approved: "✓ approved", declined: "✗ declined", pending: "waiting for a yes",
};

// The same action run several times in a row shows as one line with a
// count ("save go to meal ×6 · ✓"), not one line each.
function toolLine(name, status) {
  const last = $("messages").lastElementChild;
  if (last && last.classList.contains("tool") && last.dataset.name === name && last.dataset.status === status) {
    last.dataset.count = Number(last.dataset.count) + 1;
  } else {
    const el = add("tool", "");
    Object.assign(el.dataset, { name, status, count: 1 });
  }
  const el = $("messages").lastElementChild;
  const times = el.dataset.count > 1 ? ` ×${el.dataset.count}` : "";
  el.textContent = `${name.replaceAll("_", " ")}${times} · ${STATUS[status] || status}`;
  el.scrollIntoView({ block: "end" });
  return el;
}

// A tool line, or for offer_choices the form it asks for.
function toolItem(name, status, input, answered) {
  if (name === "offer_choices" && status === "done" && input) return choicesForm(input, answered);
  return toolLine(name, status);
}

// Sidney's pick-from-a-list question: checkboxes when several picks are
// allowed, round buttons when it's one. Submitting sends the picks as the
// person's next message ("My picks: 1. Tacos, 3. Chili"), so typing
// numbers still works too.
function choicesForm(input, answered = false) {
  const options = Array.isArray(input.options) ? input.options : [];
  const multiple = input.multiple === true;
  const form = document.createElement("form");
  form.className = "choices";
  const question = document.createElement("strong");
  question.textContent = input.question || "Pick one";
  const hint = document.createElement("div");
  hint.className = "hint";
  hint.textContent = multiple ? "Pick as many as you like." : "Pick one.";
  const list = document.createElement("div");
  list.className = "options";
  const group = `choice-${Math.random().toString(36).slice(2)}`;
  options.forEach((option, i) => {
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = multiple ? "checkbox" : "radio";
    box.name = group;
    box.value = `${i + 1}. ${option.label}`;
    const text = document.createElement("span");
    const title = document.createElement("span");
    title.className = "label";
    title.textContent = `${i + 1}. ${option.label}`;
    text.append(title);
    if (option.detail) {
      const detail = document.createElement("span");
      detail.className = "detail";
      detail.textContent = option.detail;
      text.append(detail);
    }
    label.append(box, text);
    list.append(label);
  });
  const submit = document.createElement("button");
  submit.type = "submit";
  submit.textContent = "Submit";
  form.append(question, hint, list, submit);
  const close = (note) => {
    form.querySelectorAll("input, button").forEach((el) => (el.disabled = true));
    submit.textContent = note;
  };
  if (answered) close("Answered");
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (busy) return;
    const picked = [...form.querySelectorAll("input:checked")].map((box) => box.value);
    if (!picked.length) { hint.textContent = multiple ? "Pick at least one." : "Pick one first."; return; }
    close("Sent");
    await send((picked.length > 1 ? "My picks: " : "My pick: ") + picked.join(", "));
  };
  $("messages").append(form);
  form.scrollIntoView({ block: "end" });
  return form;
}

// canDecide false: a kid's request, shown as waiting for a parent.
function approvalCard(callId, name, input, canDecide = true, askedBy = null) {
  const card = document.createElement("div");
  card.className = "approval";
  const title = document.createElement("strong");
  const what = name.replaceAll("_", " ");
  title.textContent = askedBy ? `${askedBy} asked to ${what}. Approve?`
    : canDecide ? `Approve ${what}?` : `${what}: waiting for a parent to approve`;
  const details = document.createElement("pre");
  details.textContent = Object.keys(input || {}).length ? JSON.stringify(input, null, 2) : "(no details)";
  const actions = document.createElement("div");
  actions.className = "actions";
  const yes = document.createElement("button");
  yes.textContent = "Approve";
  const no = document.createElement("button");
  no.textContent = "Decline";
  no.className = "plain";
  yes.onclick = () => decide(card, callId, true);
  no.onclick = () => decide(card, callId, false);
  actions.append(yes, no);
  card.append(title, details);
  if (canDecide) card.append(actions);
  $("messages").append(card);
  card.scrollIntoView({ block: "end" });
}

// Handles one streamed event; `state` holds the reply bubble being filled in.
function handle(event, state) {
  if (event.type === "thread") {
    threadId = event.id;
    loadThreads();
  } else if (event.type === "text") {
    state.bubble ||= reply("");
    setReply(state.bubble, state.bubble.dataset.text + event.text);
  } else if (event.type === "retry") {
    // A bigger model is redoing that step; drop what the first one wrote.
    if (state.bubble) state.bubble.closest(".from-sidney").remove();
    state.bubble = null;
  } else if (event.type === "tool") {
    state.bubble = null;
    toolItem(event.name, event.status, event.input, false);
  } else if (event.type === "approval") {
    state.bubble = null;
    approvalCard(event.call_id, event.name, event.input, event.can_decide);
  } else if (event.type === "done") {
    // The full reply is the final word (streamed pieces can repeat on a retry).
    if (event.text) setReply(state.bubble ||= reply(""), event.text);
    state.bubble = null;
  } else if (event.type === "error") {
    add("notice", event.message);
  }
}

async function run(path, body) {
  busy = true;
  $("send").disabled = true;
  const state = { bubble: null };
  try {
    await streamPost(path, body, (event) => handle(event, state));
  } catch (err) {
    add("notice", err.message);
  } finally {
    busy = false;
    $("send").disabled = false;
    loadThreads();
    loadWaiting();
  }
}

async function decide(card, callId, approve) {
  if (busy) return;
  card.querySelectorAll("button").forEach((b) => (b.disabled = true));
  card.querySelector(".actions").textContent = approve ? "Approved" : "Declined";
  await run(`/api/approvals/${callId}`, { approve });
}

// --- kids' requests waiting for a parent -----------------------------------

async function loadWaiting() {
  const list = await (await api("/api/approvals")).json();
  $("waiting").hidden = list.length === 0;
  $("waiting-list").replaceChildren(...list.map((w) => {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.href = "#";
    a.textContent = `${w.asked_by}: ${w.name.replaceAll("_", " ")}`;
    a.onclick = (e) => { e.preventDefault(); showWaiting(w); };
    li.append(a);
    return li;
  }));
}

// A kid's request on its own: the parent sees the request, not the kid's chat.
function showWaiting(w) {
  threadId = null;
  $("app").classList.remove("menu-open");
  $("title").textContent = `From ${w.asked_by}: ${w.thread_title}`;
  $("messages").replaceChildren();
  approvalCard(w.call_id, w.name, w.input, true, w.asked_by);
}

// --- conversations --------------------------------------------------------

async function loadThreads() {
  const res = await api("/api/threads");
  const list = await res.json();
  const ul = $("threads");
  ul.replaceChildren(...list.map((t) => {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.href = "#";
    a.textContent = t.title;
    if (t.id === threadId) { a.className = "active"; $("title").textContent = t.title; }
    a.onclick = (e) => { e.preventDefault(); openThread(t.id); };
    li.append(a);
    return li;
  }));
}

async function openThread(id) {
  $("app").classList.remove("menu-open");
  const res = await api(`/api/threads/${id}`);
  if (!res.ok) return;
  const thread = await res.json();
  threadId = thread.id;
  $("title").textContent = thread.title;
  $("messages").replaceChildren();
  // A form with a message from them after it has been answered.
  const lastUser = thread.items.map((item) => item.role).lastIndexOf("user");
  thread.items.forEach((item, i) => {
    if (item.role === "tool" && item.status === "pending") approvalCard(item.call_id, item.name, item.input, item.can_decide);
    else if (item.role === "tool") toolItem(item.name, item.status, item.input, i < lastUser);
    else if (item.image_id) addPhoto(`/api/images/${item.image_id}`);
    else if (item.file_id) addFile(item.file_name, item.file_id);
    else if (item.role === "assistant") reply(item.text);
    else add(`bubble ${item.role}`, item.text);
  });
  loadThreads();
}

function newChat() {
  threadId = null;
  $("title").textContent = "New chat";
  $("messages").replaceChildren();
  $("app").classList.remove("menu-open");
  Photos.clear();
  loadThreads();
  $("text").focus();
}

// --- sign in and wiring ---------------------------------------------------

function showLogin() {
  $("app").hidden = true;
  $("login").hidden = false;
}

async function showApp(user) {
  $("login").hidden = true;
  $("app").hidden = false;
  $("who").textContent = user.name;
  newChat();
  loadWaiting();
}

$("login-form").onsubmit = async (e) => {
  e.preventDefault();
  const form = new FormData(e.target);
  const res = await api("/api/login", { name: form.get("name"), password: form.get("password") });
  const body = await res.json();
  if (!res.ok) { $("login-error").textContent = body.error; return; }
  $("login-error").textContent = "";
  e.target.reset();
  showApp(body);
};

$("logout").onclick = async (e) => {
  e.preventDefault();
  await api("/api/logout", {});
  showLogin();
};

// `photos`: from Photos.take(), `files`: from Photos.takeFiles(), shown
// and sent with the words.
async function send(text, photos = [], files = []) {
  for (const photo of photos) addPhoto(photo.url);
  for (const file of files) addFile(file.name);
  if (text) add("bubble user", text);
  const images = photos.map(({ media_type, data }) => ({ media_type, data }));
  await run("/api/chat", { thread_id: threadId, text, images, files });
}

$("composer").onsubmit = async (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  if ((!text && !Photos.count()) || busy) return;
  if (Photos.loading()) { add("notice", "One moment, your photo is still being added."); return; }
  $("text").value = "";
  growBox();
  await send(text, Photos.take(), Photos.takeFiles());
};

// Enter makes a new line; Ctrl+Enter (Cmd+Enter on a Mac) sends, as does
// the Send button. The box grows with what's typed, up to a limit.
$("text").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("composer").requestSubmit(); }
});
function growBox() {
  const box = $("text");
  box.style.height = "auto";
  box.style.height = `${box.scrollHeight + 2}px`;
}
$("text").addEventListener("input", growBox);
$("new-chat").onclick = newChat;
Photos.init((message) => add("notice", message));

// If something on this page breaks, say so in the chat instead of failing
// silently, so a problem on a phone can be told back.
window.addEventListener("error", (e) => add("notice", `Something went wrong on this page: ${e.message}`));
window.addEventListener("unhandledrejection", (e) =>
  add("notice", `Something went wrong on this page: ${e.reason?.message || e.reason}`));
$("menu").onclick = () => $("app").classList.toggle("menu-open");

(async () => {
  const res = await fetch("/api/me");
  if (res.ok) showApp(await res.json());
  else showLogin();
})();
