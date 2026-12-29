"use strict";
const el = id => document.getElementById(id);
const add = (parent, type, text = "") => {
  const child = document.createElement(type);
  child.textContent = text;
  parent.append(child);
  return child;
};
let token = "";
let current;

function clearChat() {
  el("messages").replaceChildren();
  el("clear").hidden = true;
  el("question").value = "";
  el("notice").textContent = "";
}

function disconnect() {
  current?.abort();
  current = undefined;
  token = "";
  clearChat();
  el("examples").replaceChildren();
  el("desk").hidden = el("logout").hidden = true;
  el("gate").hidden = false;
  el("key").value = "";
  el("key").focus();
}

async function run(question) {
  if (current) return;
  const controller = current = new AbortController();
  const controls = document.querySelectorAll("main button, main input");
  controls.forEach(node => node.disabled = true);
  el("notice").textContent = question ? "Checking source evidence…" : "Connecting…";
  const timer = setTimeout(() => controller.abort(), 18000);
  try {
    const response = await fetch(question ? "./v1/ask" : "./v1/about", {
      method: question ? "POST" : "GET",
      headers: {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
      body: question ? JSON.stringify({question}) : undefined,
      signal: controller.signal,
      credentials: "omit", redirect: "error"
    });
    const result = await response.json();
    if (current !== controller) return;
    if (!response.ok) {
      if (response.status === 401) disconnect();
      el("notice").textContent = result.answer || "The request could not be completed.";
      return;
    }
    el("notice").textContent = "";
    if (question) {
      showAnswer(question, result);
      el("question").value = "";
      el("clear").hidden = false;
    } else {
      for (const sample of result.examples) {
        add(el("examples"), "button", sample).onclick = () => run(sample);
      }
      el("gate").hidden = true;
      el("desk").hidden = el("logout").hidden = false;
    }
  } catch {
    if (current === controller) el("notice").textContent = "NEO did not respond. Check the connection and try again.";
  } finally {
    clearTimeout(timer);
    controls.forEach(node => node.disabled = false);
    if (current === controller) {
      current = undefined;
      if (el("gate").hidden) el("question").focus();
      else { token = ""; el("key").focus(); }
    }
  }
}

function showAnswer(question, result) {
  const messages = el("messages");
  if (messages.children.length >= 12) messages.firstChild.remove();
  const panel = add(messages, "article");
  add(panel, "h2", question);
  add(panel, "small", (result.draft ? "Draft • " : "") + "Plan " + result.plan_id +
    " • Revision " + result.revision + " • As of " + result.as_of);
  add(panel, "p", result.answer);
  if (result.aircraft.length) {
    const table = add(add(panel, "div"), "table");
    const header = add(add(table, "thead"), "tr");
    const headings = result.part ? ["Aircraft", "Jobs", "Planned finish"] : ["Aircraft", "Planned finish"];
    for (const heading of headings) add(header, "th", heading).scope = "col";
    const body = add(table, "tbody");
    for (const aircraft of result.aircraft) {
      const row = add(body, "tr");
      add(row, "td", aircraft.label + " · " + aircraft.id);
      if (result.part) add(row, "td", aircraft.jobs);
      add(row, "td", aircraft.finish || "Unknown");
    }
  }
  const evidence = add(panel, "details");
  add(evidence, "summary", "Sources (" + result.citations.length + ")");
  const list = add(evidence, "ol");
  for (const cite of result.citations) {
    const item = add(list, "li", cite.source + " · " + cite.id + " · version " + cite.version);
    add(item, "small", cite.path);
  }
  add(evidence, "small", "Trace " + result.trace_id);
}

el("connect").onsubmit = event => {
  event.preventDefault();
  if (current) return;
  token = el("key").value.trim();
  el("key").value = "";
  run();
};
el("ask").onsubmit = event => {
  event.preventDefault();
  const question = el("question").value.trim();
  if (question.length >= 2) run(question);
  else el("notice").textContent = "Enter a question.";
};
el("clear").onclick = () => { clearChat(); el("question").focus(); };
el("logout").onclick = disconnect;
window.addEventListener("pagehide", disconnect);
