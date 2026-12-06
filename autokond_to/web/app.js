"use strict";
const $ = (id) => document.getElementById(id);
let profile, currentDoc, poll, requestKey;
const labels = { vin: "VIN (\u0435\u0441\u043B\u0438 \u0443\u043A\u0430\u0437\u0430\u043D)", reg_number: "\u0413\u043E\u0441\u0443\u0434\u0430\u0440\u0441\u0442\u0432\u0435\u043D\u043D\u044B\u0439 \u043D\u043E\u043C\u0435\u0440", brand: "\u041C\u0430\u0440\u043A\u0430", model: "\u041C\u043E\u0434\u0435\u043B\u044C", category: "\u041A\u0430\u0442\u0435\u0433\u043E\u0440\u0438\u044F (\u043D\u0430\u043F\u0440\u0438\u043C\u0435\u0440 D/M3)", owner: "\u0421\u043E\u0431\u0441\u0442\u0432\u0435\u043D\u043D\u0438\u043A", year: "\u0413\u043E\u0434 \u0432\u044B\u043F\u0443\u0441\u043A\u0430", body_number: "\u041D\u043E\u043C\u0435\u0440 \u043A\u0443\u0437\u043E\u0432\u0430", chassis_number: "\u041D\u043E\u043C\u0435\u0440 \u0448\u0430\u0441\u0441\u0438" };
function notice(text) {
  $("notice").textContent = text;
}
async function api(url, options = {}) {
  const headers = new Headers(options.headers);
  if (profile) headers.set("x-csrf-token", profile.csrf);
  if (options.body && !(options.body instanceof FormData)) headers.set("content-type", "application/json");
  const response = await fetch("/api" + url, { ...options, headers });
  const data = await response.json();
  if (!response.ok) throw Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
  return data;
}
function row(text, button, action) {
  const r = document.createElement("div");
  r.className = "row";
  const span = document.createElement("span");
  span.textContent = text;
  r.append(span);
  if (button) {
    const b = document.createElement("button");
    b.textContent = button;
    b.onclick = action;
    r.append(b);
  }
  return r;
}
function tab(id) {
  if (poll) clearTimeout(poll);
  for (const n of ["documents", "review", "history", "admin"]) $(n).hidden = n !== id;
  document.querySelectorAll("[data-tab]").forEach((b) => {
    const active = b.dataset.tab === (id === "review" ? "documents" : id);
    b.classList.toggle("active", active);
    if (active) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  $("section-name").textContent = { documents: "\u0414\u043E\u043A\u0443\u043C\u0435\u043D\u0442\u044B", review: "\u041F\u0440\u043E\u0432\u0435\u0440\u043A\u0430 \u0434\u043E\u043A\u0443\u043C\u0435\u043D\u0442\u0430", history: "\u0422\u0440\u0430\u043D\u0441\u043F\u043E\u0440\u0442 \u0438 \u043E\u0441\u043C\u043E\u0442\u0440\u044B", admin: "\u0423\u043F\u0440\u0430\u0432\u043B\u0435\u043D\u0438\u0435" }[id];
}
let documents = [], documentFilter = "all";
function renderDocuments() {
  const term = $("document-search").value.trim().toLowerCase();
  const docs = documents.filter((d) => (documentFilter === "all" || (documentFilter === "busy" ? ["queued", "processing"].includes(d.status) : d.status === documentFilter)) && String(d.id).includes(term));
  $("document-count").textContent = String(documents.length);
  const box = $("document-list");
  box.replaceChildren();
  if (!docs.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = documents.length ? "\u041F\u043E \u0432\u0430\u0448\u0435\u043C\u0443 \u0437\u0430\u043F\u0440\u043E\u0441\u0443 \u0434\u043E\u043A\u0443\u043C\u0435\u043D\u0442\u044B \u043D\u0435 \u043D\u0430\u0439\u0434\u0435\u043D\u044B" : "\u0414\u043E\u043A\u0443\u043C\u0435\u043D\u0442\u044B \u043F\u043E\u043A\u0430 \u043D\u0435 \u0437\u0430\u0433\u0440\u0443\u0436\u0435\u043D\u044B. \u0414\u043E\u0431\u0430\u0432\u044C\u0442\u0435 \u043F\u0435\u0440\u0432\u044B\u0439 \u0444\u0430\u0439\u043B \u0432\u044B\u0448\u0435.";
    box.append(empty);
    return;
  }
  const wrapper = document.createElement("div");
  wrapper.className = "table-scroll";
  const table = document.createElement("table");
  const head = table.createTHead().insertRow();
  for (const title of ["\u0414\u043E\u043A\u0443\u043C\u0435\u043D\u0442", "\u0417\u0430\u0433\u0440\u0443\u0436\u0435\u043D", "\u0421\u0442\u0430\u0442\u0443\u0441", "\u0414\u0435\u0439\u0441\u0442\u0432\u0438\u0435"]) {
    const th = document.createElement("th");
    th.scope = "col";
    th.textContent = title;
    head.append(th);
  }
  const body = table.createTBody();
  for (const d of docs) {
    const tr = body.insertRow();
    tr.insertCell().textContent = "\u0414\u043E\u043A\u0443\u043C\u0435\u043D\u0442 \u2116 " + d.id;
    tr.insertCell().textContent = d.created_at;
    const badge = document.createElement("span");
    badge.className = "badge " + d.status;
    badge.textContent = { queued: "\u0412 \u043E\u0447\u0435\u0440\u0435\u0434\u0438", processing: "\u0420\u0430\u0441\u043F\u043E\u0437\u043D\u0430\u0451\u0442\u0441\u044F", confirmed: "\u041F\u043E\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043D", completed: "\u041D\u0430 \u043F\u0440\u043E\u0432\u0435\u0440\u043A\u0435", failed: "\u041D\u0443\u0436\u0435\u043D \u0440\u0443\u0447\u043D\u043E\u0439 \u0432\u0432\u043E\u0434" }[d.status] || d.status;
    tr.insertCell().append(badge);
    const button = document.createElement("button");
    button.textContent = "\u041E\u0442\u043A\u0440\u044B\u0442\u044C \u2192";
    button.onclick = () => safe(() => open(d.id));
    tr.insertCell().append(button);
  }
  wrapper.append(table);
  box.append(wrapper);
}
async function refresh() {
  documents = await api("/documents");
  renderDocuments();
}
async function enter() {
  profile = await api("/me");
  $("login").hidden = true;
  $("workspace").hidden = false;
  $("logout").hidden = false;
  $("identity").textContent = profile.username + " \xB7 " + profile.roles.map((r) => r === "manager" ? "\u041E\u0442\u0432\u0435\u0442\u0441\u0442\u0432\u0435\u043D\u043D\u044B\u0439 \u0441\u043E\u0442\u0440\u0443\u0434\u043D\u0438\u043A" : "\u041C\u0435\u0445\u0430\u043D\u0438\u043A").join(", ");
  $("admin-tab").hidden = !profile.roles.includes("manager");
  $("upload-box").hidden = !profile.roles.includes("mechanic");
  tab("documents");
  await refresh();
}
async function safe(action) {
  try {
    await action();
  } catch (e) {
    notice(e.message);
  }
}
async function open(id) {
  currentDoc = id;
  requestKey = crypto.randomUUID();
  tab("review");
  $("doc-number").textContent = String(id);
  if (id !== null) $("original").src = `/api/documents/${id}/original`;
  $("confirm-form").querySelectorAll("input,textarea,select").forEach((e) => e.disabled = false);
  $("confirm-form").reset();
  $("fields").replaceChildren();
  for (const [name, title] of Object.entries(labels)) {
    const label = document.createElement("label");
    label.textContent = title;
    const input = document.createElement("input");
    input.name = name;
    input.required = ["reg_number", "brand", "model", "category", "owner"].includes(name);
    input.maxLength = 200;
    label.append(input);
    $("fields").append(label);
  }
  setupReviewMode(id === null);
  await state(true);
}
async function state(fill = false) {
  if (currentDoc === null) {
    $("job-state").textContent = "\u0420\u0443\u0447\u043D\u043E\u0439 \u0432\u0432\u043E\u0434 \u2014 \u0434\u043E\u043A\u0443\u043C\u0435\u043D\u0442 \u043D\u0435 \u0442\u0440\u0435\u0431\u0443\u0435\u0442\u0441\u044F";
    $("confirm-button").disabled = !profile.roles.includes("mechanic");
    return;
  }
  const data = await api(`/documents/${currentDoc}/recognition`);
  const j = data.job;
  const busy = j && ["queued", "processing"].includes(j.status);
  $("job-state").textContent = (j ? { queued: "\u041E\u0436\u0438\u0434\u0430\u043D\u0438\u0435 \u043E\u0431\u0440\u0430\u0431\u043E\u0442\u0447\u0438\u043A\u0430", processing: "\u0420\u0430\u0441\u043F\u043E\u0437\u043D\u0430\u0432\u0430\u043D\u0438\u0435", completed: "\u0427\u0435\u0440\u043D\u043E\u0432\u0438\u043A \u0433\u043E\u0442\u043E\u0432 \u2014 \u0441\u0432\u0435\u0440\u044C\u0442\u0435 \u043A\u0430\u0436\u0434\u043E\u0435 \u043F\u043E\u043B\u0435", failed: "\u0420\u0430\u0441\u043F\u043E\u0437\u043D\u0430\u0432\u0430\u043D\u0438\u0435 \u043D\u0435 \u0443\u0434\u0430\u043B\u043E\u0441\u044C. \u0414\u043E\u0441\u0442\u0443\u043F\u0435\u043D \u0440\u0443\u0447\u043D\u043E\u0439 \u0432\u0432\u043E\u0434." }[j.status] : "\u0420\u0443\u0447\u043D\u043E\u0439 \u0432\u0432\u043E\u0434") + (j?.error ? " \xB7 " + j.error : "") + (data.inspection_id ? " \xB7 \u041E\u0441\u043C\u043E\u0442\u0440 \u0443\u0436\u0435 \u043F\u043E\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043D \u2116 " + data.inspection_id : "");
  $("raw-text").textContent = j?.raw_text || "\u0422\u0435\u043A\u0441\u0442 \u043F\u043E\u043A\u0430 \u043E\u0442\u0441\u0443\u0442\u0441\u0442\u0432\u0443\u0435\u0442";
  $("retry").disabled = busy || !!data.inspection_id;
  $("retry").hidden = !profile.roles.includes("mechanic");
  $("confirm-button").disabled = busy || !!data.inspection_id || !profile.roles.includes("mechanic");
  if (fill || !busy && $("fields").dataset.pending === "1") {
    for (const field of data.fields) {
      const input = $("confirm-form").elements.namedItem(field.name);
      if (input) input.value = field.verified_value ?? field.original_value ?? "";
    }
  }
  $("fields").dataset.pending = busy ? "1" : "0";
  if (busy) poll = window.setTimeout(() => safe(() => state()), 2e3);
}
$("login-form").onsubmit = (e) => {
  e.preventDefault();
  safe(async () => {
    const f = new FormData(e.target);
    await api("/login", { method: "POST", body: JSON.stringify(Object.fromEntries(f)) });
    notice("");
    await enter();
  });
};
$("logout").onclick = () => safe(async () => {
  await api("/logout", { method: "POST" });
  location.reload();
});
$("upload-form").onsubmit = (e) => {
  e.preventDefault();
  safe(async () => {
    const button = e.target.querySelector("button");
    button.disabled = true;
    try {
      const result = await api("/documents", { method: "POST", body: new FormData(e.target) });
      notice(result.duplicate ? "\u042D\u0442\u043E\u0442 \u0434\u043E\u043A\u0443\u043C\u0435\u043D\u0442 \u0443\u0436\u0435 \u0437\u0430\u0433\u0440\u0443\u0436\u0435\u043D" : "\u0414\u043E\u043A\u0443\u043C\u0435\u043D\u0442 \u0437\u0430\u0433\u0440\u0443\u0436\u0435\u043D");
      await open(result.id);
    } finally {
      button.disabled = false;
    }
  });
};
$("refresh").onclick = () => safe(refresh);
$("back").onclick = () => safe(async () => {
  tab("documents");
  await refresh();
});
$("retry").onclick = () => safe(async () => {
  await api(`/documents/${currentDoc}/retry`, { method: "POST" });
  await state();
});
$("confirm-form").onsubmit = (e) => {
  e.preventDefault();
  safe(async () => {
    const f = new FormData(e.target);
    const values = Object.fromEntries(Object.keys(labels).map((k) => [k, String(f.get(k) || "")]));
    const body = { request_key: requestKey, values, datetime: f.get("datetime"), mileage: Number(f.get("mileage")), result: f.get("result"), remarks: f.get("remarks"), conclusion: f.get("conclusion") };
    const result = await api(currentDoc === null ? "/inspections/manual" : `/documents/${currentDoc}/confirm`, { method: "POST", body: JSON.stringify(body) });
    notice("\u041E\u0441\u043C\u043E\u0442\u0440 \u2116 " + result.id + " \u043F\u043E\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043D \u0438 \u0441\u043E\u0445\u0440\u0430\u043D\u0451\u043D");
    if (currentDoc === null) {
      tab("history");
      await history();
    } else await state();
  });
};
async function history(q = "") {
  const [vehicles, inspections] = await Promise.all([api("/vehicles?q=" + encodeURIComponent(q)), api("/inspections?q=" + encodeURIComponent(q))]);
  const name = (v) => [v.brand, v.model].filter(Boolean).join(" ");
  const badge = (text, kind = "") => {
    const el = document.createElement("span");
    el.className = "badge " + kind;
    el.textContent = text;
    return el;
  };
  registryTable("vehicle-list", ["\u0413\u043E\u0441\u043D\u043E\u043C\u0435\u0440", "\u041C\u0430\u0440\u043A\u0430 \u0438 \u043C\u043E\u0434\u0435\u043B\u044C", "\u041A\u0430\u0442\u0435\u0433\u043E\u0440\u0438\u044F", "\u0421\u043E\u0431\u0441\u0442\u0432\u0435\u043D\u043D\u0438\u043A", "VIN"], vehicles.map((v) => [v.reg_number, name(v), badge(v.category), v.owner, v.vin || "\u041D\u0435 \u0443\u043A\u0430\u0437\u0430\u043D"]));
  registryTable("inspection-list", ["\u0414\u0430\u0442\u0430 \u0438 \u0432\u0440\u0435\u043C\u044F", "\u0422\u0440\u0430\u043D\u0441\u043F\u043E\u0440\u0442", "\u0421\u043E\u0431\u0441\u0442\u0432\u0435\u043D\u043D\u0438\u043A", "\u0420\u0435\u0437\u0443\u043B\u044C\u0442\u0430\u0442", "\u041F\u0440\u043E\u0431\u0435\u0433", "\u0417\u0430\u043A\u043B\u044E\u0447\u0435\u043D\u0438\u0435", "\u0414\u043E\u043A\u0443\u043C\u0435\u043D\u0442"], inspections.map((i) => {
    const date = String(i.datetime).match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2})/);
    const transport = document.createElement("div");
    const plate = document.createElement("strong");
    plate.textContent = i.reg_number;
    const model = document.createElement("small");
    model.textContent = name(i);
    transport.append(plate, model);
    const action = document.createElement("button");
    action.textContent = "\u041E\u0442\u043A\u0440\u044B\u0442\u044C \u2192";
    action.onclick = () => safe(() => open(i.document_id));
    return [
      date ? `${date[3]}.${date[2]}.${date[1]}, ${date[4]}` : i.datetime,
      transport,
      i.owner,
      i.source === "legacy" ? badge("\u041D\u0435 \u0443\u043A\u0430\u0437\u0430\u043D") : badge(i.result === "passed" ? "\u0421\u043E\u043E\u0442\u0432\u0435\u0442\u0441\u0442\u0432\u0443\u0435\u0442" : "\u041D\u0435 \u0441\u043E\u043E\u0442\u0432\u0435\u0442\u0441\u0442\u0432\u0443\u0435\u0442", i.result === "passed" ? "confirmed" : "failed"),
      i.mileage == null ? "\u2014" : Number(i.mileage).toLocaleString("ru-RU") + " \u043A\u043C",
      i.conclusion || "\u2014",
      i.document_id ? action : "\u041D\u0435 \u043F\u0440\u0438\u043A\u0440\u0435\u043F\u043B\u0451\u043D"
    ];
  }));
}
function registryTable(id, headers, rows) {
  const box = $(id);
  box.replaceChildren();
  if (!rows.length) {
    box.append(row("\u0417\u0430\u043F\u0438\u0441\u0438 \u043D\u0435 \u043D\u0430\u0439\u0434\u0435\u043D\u044B"));
    return;
  }
  const wrap = document.createElement("div");
  wrap.className = "table-card registry-table";
  const scroll = document.createElement("div");
  scroll.className = "table-scroll";
  const table = document.createElement("table");
  const head = table.createTHead().insertRow();
  headers.forEach((title) => {
    const th = document.createElement("th");
    th.scope = "col";
    th.textContent = title;
    head.append(th);
  });
  const body = table.createTBody();
  rows.forEach((values) => {
    const tr = body.insertRow();
    values.forEach((value, index) => {
      const td = tr.insertCell();
      td.dataset.label = headers[index];
      if (value instanceof HTMLElement) td.append(value);
      else td.textContent = value;
    });
  });
  scroll.append(table);
  wrap.append(scroll);
  box.append(wrap);
}
$("search-form").onsubmit = (e) => {
  e.preventDefault();
  safe(() => history(String(new FormData(e.target).get("q") || "")));
};
async function admin() {
  const [users, dictionary] = await Promise.all([api("/users"), api("/dictionaries")]);
  $("dictionary-form").elements.namedItem("categories").value = dictionary.categories.join(", ");
  $("user-list").replaceChildren(...users.map((u) => {
    const r = row(`${u.username} \xB7 ${u.roles} \xB7 ${u.active ? "\u0410\u043A\u0442\u0438\u0432\u0435\u043D" : "\u041E\u0442\u043A\u043B\u044E\u0447\u0451\u043D"}`);
    if (u.id !== profile.id) {
      for (const [text, change] of [["\u0412\u043A\u043B\u044E\u0447\u0438\u0442\u044C / \u043E\u0442\u043A\u043B\u044E\u0447\u0438\u0442\u044C", { active: !u.active }], ["\u0422\u043E\u043B\u044C\u043A\u043E \u043C\u0435\u0445\u0430\u043D\u0438\u043A", { roles: ["mechanic"] }], ["\u0422\u043E\u043B\u044C\u043A\u043E \u043E\u0442\u0432\u0435\u0442\u0441\u0442\u0432\u0435\u043D\u043D\u044B\u0439", { roles: ["manager"] }], ["\u041E\u0431\u0435 \u0440\u043E\u043B\u0438", { roles: ["mechanic", "manager"] }]]) {
        const b = document.createElement("button");
        b.textContent = text;
        b.onclick = () => safe(async () => {
          await api("/users/" + u.id, { method: "PUT", body: JSON.stringify({ active: !!u.active, roles: u.roles.split(","), ...change }) });
          await admin();
        });
        r.append(b);
      }
    }
    return r;
  }));
}
$("user-form").onsubmit = (e) => {
  e.preventDefault();
  safe(async () => {
    const f = new FormData(e.target);
    await api("/users", { method: "POST", body: JSON.stringify({ username: f.get("username"), password: f.get("password"), roles: ["mechanic", "manager"].filter((r) => f.has(r)) }) });
    e.target.reset();
    notice("\u041F\u043E\u043B\u044C\u0437\u043E\u0432\u0430\u0442\u0435\u043B\u044C \u0441\u043E\u0437\u0434\u0430\u043D");
    await admin();
  });
};
$("dictionary-form").onsubmit = (e) => {
  e.preventDefault();
  safe(async () => {
    const values = String(new FormData(e.target).get("categories")).split(",").map((s) => s.trim());
    await api("/dictionaries/categories", { method: "PUT", body: JSON.stringify(values) });
    notice("\u0421\u043F\u0440\u0430\u0432\u043E\u0447\u043D\u0438\u043A \u0441\u043E\u0445\u0440\u0430\u043D\u0451\u043D");
  });
};
document.querySelectorAll("[data-tab]").forEach((b) => b.onclick = () => safe(async () => {
  tab(b.dataset.tab);
  if (b.dataset.tab === "history") await history();
  if (b.dataset.tab === "admin") await admin();
  if (b.dataset.tab === "documents") await refresh();
}));
$("document-search").oninput = renderDocuments;
document.querySelectorAll("[data-filter]").forEach((b) => b.onclick = () => {
  documentFilter = b.dataset.filter;
  document.querySelectorAll("[data-filter]").forEach((x) => x.classList.toggle("active", x === b));
  renderDocuments();
});
const fileInput = document.querySelector("#upload-form input[type=file]");
fileInput.onchange = () => {
  $("file-name").textContent = fileInput.files?.[0]?.name || "\uFF0B \u0412\u044B\u0431\u0440\u0430\u0442\u044C \u0444\u0430\u0439\u043B";
};
const manualButton = document.createElement("button");
manualButton.type = "button";
manualButton.className = "secondary manual-button";
manualButton.textContent = "\uFF0B \u0414\u043E\u0431\u0430\u0432\u0438\u0442\u044C \u0432\u0440\u0443\u0447\u043D\u0443\u044E \u0431\u0435\u0437 \u0434\u043E\u043A\u0443\u043C\u0435\u043D\u0442\u0430";
manualButton.onclick = () => safe(() => open(null));
$("upload-box").append(manualButton);
function setupReviewMode(manual) {
  const review = document.querySelector(".review");
  review.classList.toggle("manual-mode", manual);
  review.firstElementChild.hidden = manual;
  $("retry").hidden = manual;
  $("doc-number").textContent = manual ? "\u2014 \u0440\u0443\u0447\u043D\u043E\u0439 \u0432\u0432\u043E\u0434" : String(currentDoc);
  const checkbox = document.querySelector("#confirm-form input[type=checkbox]");
  if (checkbox.parentElement?.lastChild) checkbox.parentElement.lastChild.textContent = manual ? "\u042F \u043F\u0440\u043E\u0432\u0435\u0440\u0438\u043B \u0432\u0432\u0435\u0434\u0451\u043D\u043D\u044B\u0435 \u0440\u0435\u043A\u0432\u0438\u0437\u0438\u0442\u044B \u0438 \u043F\u043E\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0430\u044E \u0440\u0435\u0437\u0443\u043B\u044C\u0442\u0430\u0442\u044B \u043E\u0441\u043C\u043E\u0442\u0440\u0430" : "\u042F \u0441\u0432\u0435\u0440\u0438\u043B \u0440\u0435\u043A\u0432\u0438\u0437\u0438\u0442\u044B \u0441 \u043E\u0440\u0438\u0433\u0438\u043D\u0430\u043B\u043E\u043C \u0438 \u043F\u043E\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0430\u044E \u0432\u0432\u0435\u0434\u0451\u043D\u043D\u044B\u0435 \u0440\u0435\u0437\u0443\u043B\u044C\u0442\u0430\u0442\u044B \u043E\u0441\u043C\u043E\u0442\u0440\u0430";
}
safe(async () => {
  try {
    await enter();
  } catch {
    $("login").hidden = false;
  }
});
