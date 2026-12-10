"use strict";
(() => {
  const page = document.body.dataset.page;
  const view = document.getElementById("view"), notice = document.getElementById("notice");
  let me, scope, csrf, agent, configuration, conversation, pending, conversationCursor, messageCursor, generation = 0;
  let streamController, currentCursor, stopped = false, seen = new Set();
  const node = (tag, text, attrs = {}) => {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    for (const [key, value] of Object.entries(attrs)) element.setAttribute(key, value);
    return element;
  };
  const button = (text, action) => {
    const element = node("button", text, {type: "button"});
    element.addEventListener("click", () => run(action)); return element;
  };
  const message = text => { notice.textContent = text; };
  const scopeQuery = () => new URLSearchParams({owner_id: scope.owner_id, domain: scope.domain});
  const scoped = path => path + "?" + scopeQuery();
  const can = role => scope && scope.roles.includes(role);
  async function api(path, body, signal) {
    const expectedGeneration = generation;
    const options = {credentials: "same-origin", cache: "no-store", redirect: "error", signal};
    if (body !== undefined) {
      const pdf = body instanceof Blob;
      options.method = "POST"; options.headers = {"Content-Type": pdf ? "application/pdf" : "application/json"};
      if (csrf) options.headers["X-CSRF-Token"] = csrf;
      options.body = pdf ? body : JSON.stringify(body);
    }
    let response;
    try { response = await fetch(path, options); }
    catch (error) { if (error.name === "AbortError") throw error; throw {code: "unavailable", status: 503}; }
    const value = await response.json();
    if (generation !== expectedGeneration) throw new DOMException("Workspace changed", "AbortError");
    if (!response.ok) throw {code: value.code, status: response.status};
    return value;
  }
  function clearPrivate() {
    generation++; document.getElementById("preview").close();
    streamController?.abort();
    view.replaceChildren(); document.getElementById("scope-bar").hidden = true;
    document.getElementById("roles").textContent = "";
    document.getElementById("scope").replaceChildren();
    document.getElementById("account").replaceChildren();
  }
  function problem(error) {
    if (error.name === "AbortError") return;
    if (error.status === 401) {
      stopped = true; clearPrivate(); message("Your session has expired. Sign in again to continue.");
      view.append(node("a", "Sign in", {href: "/app/sign-in"})); return;
    }
    if (error.code === "bill-erasure-pending") {
      run(async () => { await billsPage(); message("The bill is deleted. Its original is not erased yet. Use Finish deleting to try again."); });
      return;
    }
    const text = {403: "Your current permissions do not allow this action. Reload your workspace.",
      404: "This item is unavailable in the selected workspace.",
      409: error.code === "resync-required" ? "Activity needs to be reloaded before updates can resume." : error.code === "conflict" && page === "bills" ? "This bill was deleted and its original is still being erased. Finish deleting it, then try again." : "The item changed. Reload it and review the change again.",
      413: "The request is too large.", 429: "A usage limit was reached. Wait before trying again.",
      400: "Check the input and try again.", 503: "The service is unavailable. No completion is assumed; retry the same pending request."};
    message(text[error.status] || "The request could not be completed.");
    if (error.status === 403 || error.status === 503) {
      clearPrivate(); view.append(button("Reload workspace", initialize));
    }
  }
  async function run(action) { try { await action(); } catch (error) { problem(error); } }
  function field(form, label, name, type = "text", max = 256) {
    const id = "field-" + name;
    const input = node(type === "textarea" ? "textarea" : "input", undefined, {id, name, maxlength: String(max), required: ""});
    if (type !== "textarea") input.type = type;
    form.append(node("label", label, {for: id}), input); return input;
  }
  function review(title, details, apply) {
    const dialog = document.getElementById("preview"), content = document.getElementById("preview-body");
    document.getElementById("preview-title").textContent = title;
    content.replaceChildren();
    const list = node("dl");
    for (const [label, value] of details) list.append(node("dt", label), node("dd", String(value)));
    content.append(list);
    document.getElementById("preview-cancel").onclick = () => dialog.close();
    document.getElementById("preview-apply").onclick = async () => {
      dialog.close(); await run(apply);
    };
    dialog.showModal();
  }
  async function signIn() {
    const flow = await api("/auth/login", {schema_version: 1});
    const source = new URL(flow.authorization_url), target = new URL("/app/authorize", location.origin);
    for (const key of ["state", "nonce", "code_challenge"]) target.searchParams.set(key, source.searchParams.get(key));
    target.searchParams.set("mode", "browser"); location.assign(target);
  }
  if (page === "privacy") return;
  if (page === "sign-in") {
    document.getElementById("begin-login").onclick = () => run(signIn); return;
  }
  if (page === "authorize") {
    const form = document.getElementById("authorize");
    form.addEventListener("submit", event => { event.preventDefault(); run(async () => {
      const values = Object.fromEntries(new FormData(form));
      try {
        const value = await api("/auth/fixture/authorize", {schema_version: 1, ...values});
        if (value.mode === "browser") {
          if (!value.callback_path.startsWith("/auth/callback?")) throw {status: 400};
          location.assign(value.callback_path);
        } else {
          form.hidden = true; const result = document.getElementById("authorization-result");
          result.append(node("h2", "Finish terminal sign-in"), node("p", "Paste this one-use code into the waiting terminal. It expires shortly."),
            node("pre", value.code, {id: "cli-code", tabindex: "0"}));
        }
      } finally { form.elements.credential.value = ""; }
    }); }); return;
  }
  async function initialize() {
    generation++;
    stopped = false; streamController?.abort(); currentCursor = undefined; seen = new Set();
    me = await api("/api/v1/me"); csrf = me.csrf_token;
    const select = document.getElementById("scope"), account = document.getElementById("account");
    account.replaceChildren(button("Renew session", async () => { await api("/api/v1/session/refresh", {schema_version: 1}); message("Session renewed within its original maximum lifetime."); }), button("Sign out", async () => {
      try { await api("/api/v1/session/logout", {schema_version: 1}); }
      finally { clearPrivate(); location.assign("/app/sign-in"); }
    }));
    select.replaceChildren();
    for (const membership of me.memberships) select.append(node("option", membership.domain + " · " + membership.owner_id.slice(0, 8), {value: membership.owner_id + ":" + membership.domain}));
    if (!me.memberships.length) {
      view.replaceChildren(node("p", "No workspace access has been assigned to this account."));
      document.getElementById("scope-bar").hidden = true; return;
    }
    const previous = scope && me.memberships.find(m => m.owner_id === scope.owner_id && m.domain === scope.domain);
    scope = previous || me.memberships[0]; select.value = scope.owner_id + ":" + scope.domain;
    document.getElementById("scope-bar").hidden = false;
    select.onchange = () => run(async () => {
      if (pending) { select.value = scope.owner_id + ":" + scope.domain; message("Retry the pending send before changing workspaces."); return; }
      generation++; document.getElementById("preview").close();
      streamController?.abort(); pending = undefined; conversation = undefined; conversationCursor = undefined; messageCursor = undefined; currentCursor = undefined; seen = new Set();
      scope = me.memberships.find(m => m.owner_id + ":" + m.domain === select.value);
      await load();
    });
    for (const anchor of document.querySelectorAll("nav a")) if (anchor.pathname.endsWith("/" + page)) anchor.setAttribute("aria-current", "page");
    await load();
  }
  async function load() {
    streamController?.abort(); message("");
    document.getElementById("roles").textContent = scope.roles.join(", ");
    view.replaceChildren(node("p", "Loading…"));
    const agents = await api(scoped("/api/v1/agents")); agent = agents[0];
    if (page === "bills" && me.bill_knowledge_available) await billsPage();
    else if (page === "mail" && me.mail_available) await mailPage();
    else if (page === "conversations") await conversations();
    else if (page === "agents") await agentsPage();
    else if (page === "configuration") await configurationPage();
    else if (page === "activity") {
      view.replaceChildren(node("p", "Committed workspace activity. Showing the latest 100 loaded entries."), node("div", undefined, {id: "activity-items"}));
      const first = await api(scoped("/api/v1/activity") + "&limit=100");
      first.items.forEach(addActivity); currentCursor = first.next_cursor;
      watch();
    } else if (page === "approvals") await approvalsPage();
  }
  async function mailPage() {
    const results = {connected: "Gmail is connected. The first import starts shortly.", declined: "Google access was not given. Nothing changed.",
      expired: "The connection request expired. Start again.", conflict: "Another Gmail address is connected, or a disconnect is still running. Nothing changed.",
      failed: "Gmail could not be connected. Nothing was stored."};
    if (results[location.hash.slice(1)]) { message(results[location.hash.slice(1)]); history.replaceState(null, "", location.pathname); }
    const box = await api(scoped("/api/v1/mail"));
    const states = {none: "No Gmail account is connected.", connected: "Gmail is connected. MarkOS reads only the labels below.",
      disconnecting: "Disconnecting. MarkOS is stopping the watch and deleting its access.", disconnected: "Gmail is disconnected. Stored records are kept."};
    view.replaceChildren(node("p", states[box.state]));
    if (box.state === "connected") {
      view.append(node("h2", "Allowed labels"), node("p", box.labels.join(", ")));
      if (box.watch_expires_at) view.append(node("p", "Change alerts are active until " + new Date(box.watch_expires_at).toLocaleString() + ". They renew daily."));
      view.append(node("h2", "Bills from mail"), node("p", box.bill_label ? "PDF bills in " + box.bill_label + " are imported." : "No bill label is set. No bills are imported."));
      const b = box.bills;
      view.append(node("p", b.imported + " imported, " + b.duplicate + " already stored, " + b.waiting + " waiting, " + b.review + " to review, " + b.rejected + " not readable."));
      if (b.review) view.append(node("p", "Bills to review are from an unknown supplier or over the bill limit. They stay in Gmail."));
    }
    const records = await api(scoped("/api/v1/mail/records"));
    view.append(node("h2", "Mail records"), node("p", records.items.length ? "MarkOS keeps a pointer to each message. The email stays in Gmail." : "No mail records are stored."));
    for (const item of records.items) {
      const card = node("article");
      card.append(node("p", new Date(item.received_at).toLocaleString() + " · " + item.labels.join(", ") + " · " + item.attachments + " attachments"));
      if (item.bill_outcomes.length) card.append(node("p", "Bill import: " + item.bill_outcomes.join(", ")));
      if (can("operator")) card.append(button("Delete record", () => review("Delete mail record", [["Received", new Date(item.received_at).toLocaleString()],
        ["Effect", "The record, its labels and attachment references are deleted now. The email stays in Gmail."],
        ["Bills", "A bill imported from this message is kept."], ["Resync", "This message is not stored again."]], async () => {
          await api(scoped("/api/v1/mail/records/" + item.message_id + "/delete"), {schema_version: 1}); await mailPage(); message("Mail record deleted.");
        })));
      view.append(card);
    }
    if (!can("administrator")) { view.append(node("p", "Only a workspace administrator can change the mail connection.")); return; }
    if (box.state === "disconnecting") return;
    const form = node("form"), labels = field(form, "Allowed Gmail label IDs, separated by commas", "mail-labels", "text", 1400);
    if (box.labels) labels.value = box.labels.join(", ");
    const chosen = () => labels.value.split(",").map(label => label.trim()).filter(Boolean);
    form.append(node("p", "MarkOS reads only mail with at least one of these labels. Use label IDs such as Label_123, not names."));
    if (box.state === "connected") {
      form.append(button("Save labels", async () => {
        const body = {schema_version: 1, labels: chosen()};
        review("Change allowed labels", [["Labels", body.labels.join(", ")], ["Effect", "The watch is renewed with the new labels. A bill label that is no longer allowed is cleared."]], async () => {
          await api(scoped("/api/v1/mail/labels"), body); await mailPage(); message("Labels saved.");
        });
      }));
      const chooser = node("select", undefined, {id: "bill-label"});
      chooser.append(node("option", "No bill label", {value: ""}));
      for (const label of box.labels) chooser.append(node("option", label, {value: label}));
      chooser.value = box.bill_label || "";
      form.append(node("label", "Bill label", {for: "bill-label"}), chooser, button("Save bill label", async () => {
        const body = {schema_version: 1, label: chooser.value || null};
        review("Change bill label", [["Bill label", body.label || "None"], ["Effect", body.label ? "PDF bills in this label are imported, back to 2020." : "No more bills are imported."]], async () => {
          await api(scoped("/api/v1/mail/bill-label"), body); await mailPage(); message("Bill label saved.");
        });
      }), button("Disconnect Gmail", async () => {
        review("Disconnect Gmail", [["Effect", "MarkOS stops reading mail now, then revokes and deletes its access."], ["Stored records", "Kept"]], async () => {
          await api(scoped("/api/v1/mail/disconnect"), {schema_version: 1}); await mailPage(); message("Disconnect started.");
        });
      }));
    } else {
      form.append(button("Connect Gmail", async () => {
        const flow = await api(scoped("/api/v1/mail/connect"), {schema_version: 1, labels: chosen()});
        location.assign(flow.authorization_url);
      }));
    }
    view.append(form);
  }
  async function billsPage() {
    view.replaceChildren(node("p", "Save a bill, check its figures, and ask a question with source evidence."));
    if (can("operator")) {
      const form = node("form"), name = field(form, "Bill name", "bill-name", "text", 120);
      const text = field(form, "Bill text", "bill-text", "textarea", 16384);
      form.append(node("p", "Paste a short bill’s selectable text, or upload an Amber Electric or Origin Energy PDF below."));
      form.append(button("Try sample bill", async () => {
        const sample = await api(scoped("/api/v1/bills/sample")); name.value = sample.name; text.value = sample.text;
      }));
      const save = node("button", "Save bill", {type: "submit"}); form.append(save);
      form.onsubmit = event => { event.preventDefault(); run(async () => {
        save.disabled = true;
        try {
          const value = await api(scoped("/api/v1/bills"), {schema_version: 1, name: name.value, text: text.value});
          await billsPage(); await showBill(value.bill_id); message("Bill saved. Check the figures and their source lines.");
        } finally { save.disabled = false; }
      }); }; view.append(form);
      const upload = node("form"), pdfName = field(upload, "PDF bill name", "pdf-name", "text", 120);
      const file = field(upload, "PDF bill file", "bill-pdf", "file"); file.accept = "application/pdf";
      upload.append(node("p", "Amber Electric or Origin Energy PDF bills only, up to 2 MiB and 20 pages. Scanned bills are not supported."));
      const send = node("button", "Upload PDF bill", {type: "submit"}); upload.append(send);
      upload.onsubmit = event => { event.preventDefault(); run(async () => {
        send.disabled = true;
        try {
          const value = await api(scoped("/api/v1/bills/pdf") + "&name=" + encodeURIComponent(pdfName.value), file.files[0]);
          await billsPage(); await showBill(value.bill_id); message("PDF bill saved. Check the figures and their source pages.");
        } finally { send.disabled = false; }
      }); }; view.append(upload);
    }
    const list = await api(scoped("/api/v1/bills"));
    view.append(node("h2", "Saved bills"));
    if (list.items.length) view.append(button("Show bill history", () => showHistory()));
    for (const bill of list.items) view.append(button(bill.name, () => showBill(bill.bill_id)));
    if (!list.items.length) view.append(node("p", "No saved bills yet. Start with the sample or paste bill text."));
    if (list.erasures_pending.length) {
      view.append(node("h2", "Deleted bills"), node("p", "These bills are deleted. Their originals are not erased yet."));
      for (const item of list.erasures_pending)
        view.append(button("Finish deleting " + item.bill_id, () => deleteBill(item.bill_id)));
    }
    view.append(node("section", undefined, {id: "bill-detail", "aria-label": "Bill details"}));
  }
  function where(evidence) {
    return (evidence.page ? "Source page " + evidence.page + ", line " : "Source line ") + evidence.line;
  }
  function correction(id, fact, corrected) {
    const form = node("form"), key = "fix-" + fact.key;
    const value = field(form, "Correct " + fact.label.toLowerCase() + " to", key, "text", 40);
    const reason = field(form, "Reason for the correction", key + "-reason", "text", 200);
    const send = body => review("Correct " + fact.label, [["New value", body.value === null ? "Use the extracted value" : body.value], ["Reason", body.reason]], async () => {
      await api(scoped("/api/v1/bills/" + id + "/corrections"), body); await showBill(id); message("Correction saved. The bill and its citations are unchanged.");
    });
    form.append(node("button", "Review correction", {type: "submit"}));
    form.onsubmit = event => { event.preventDefault(); send({schema_version: 1, key: fact.key, value: value.value, reason: reason.value}); };
    if (corrected) form.append(button("Withdraw correction", () => {
      if (reason.reportValidity()) send({schema_version: 1, key: fact.key, value: null, reason: reason.value});
    }));
    return form;
  }
  async function showHistory() {
    const region = document.getElementById("bill-detail");
    const history = await api(scoped("/api/v1/bills/history"));
    if (!region.isConnected) return;
    region.replaceChildren(node("h2", "Bill history"), node("p", "Costs include GST. Per-day figures count the first and last day of each period."));
    for (const notice of history.notices) region.append(node("p", notice));
    const table = node("table"), head = node("tr");
    for (const title of ["Bill", "Supplier", "Period", "Days", "Bill total", "Per day", "Used", "kWh a day", "Export credit", "Solar exported"]) head.append(node("th", title, {scope: "col"}));
    table.append(head);
    const figure = (item, name, unit) => {
      const value = item.figures[name];
      if (!value) return "";
      return value.value === null ? (value.state === "missing" ? "None" : "Not established") : (unit === "AUD" ? "$" + value.value : value.value + " " + unit);
    };
    for (const item of history.items) {
      const tr = node("tr"), name = node("td");
      name.append(button(item.name + (item.corrected ? " (corrected)" : ""), () => showBill(item.bill_id)));
      tr.append(name);
      if (!item.available) { tr.append(node("td", "Original failed its check", {colspan: "9"})); table.append(tr); continue; }
      const cells = [item.supplier, item.start ? item.start + " to " + item.end : "Not established", item.days ?? "",
        figure(item, "bill_total", "AUD"), item.cost_per_day === null ? "Not established" : "$" + item.cost_per_day,
        figure(item, "usage_kwh", "kWh"), item.kwh_per_day ?? "Not established", figure(item, "export_credit", "AUD"),
        item.export_kwh !== null ? item.export_kwh + " kWh" : item.exports_pending ? "Not read yet" : "Not established"];
      for (const cell of cells) tr.append(node("td", String(cell)));
      table.append(tr);
    }
    region.append(table);
    const unread = me.plan_review_available ? history.items.filter(item => item.exports_pending) : [];
    if (unread.length && can("operator")) {
      region.append(node("p", unread.length + " bill(s) have not had their solar exports read. Reading checks each original again."));
      region.append(button("Read solar exports", async () => {
        for (const item of unread) await api(scoped("/api/v1/bills/" + item.bill_id + "/exports"), {schema_version: 1});
        await showHistory(); message("Solar exports read. The stored bill figures are unchanged.");
      }));
    }
    region.append(node("h3", "Unusual bills"));
    if (!history.anomalies.length) region.append(node("p", "Nothing unusual."));
    for (const anomaly of history.anomalies) {
      const item = node("p", anomaly.text);
      for (const citation of anomaly.citations) { item.append(" "); item.append(button("Open " + citation.name, () => showBill(citation.bill_id))); }
      region.append(item);
    }
    if (me.plan_review_available) region.append(planReview());
    const answers = node("section", undefined, {"aria-label": "History answer", "aria-live": "polite"});
    region.append(node("h3", "Ask about your bill history"));
    const ask = async question => {
      const result = await api(scoped("/api/v1/bills/history/questions"), {schema_version: 1, question});
      if (!answers.isConnected) return;
      answers.replaceChildren(node("p", result.answer));
      for (const citation of result.citations) answers.append(node("p", "Source: " + citation.name + ", " + citation.period));
    };
    for (const question of ["How much electricity did I use each period?", "How has my bill changed?", "Is anything unusual?"])
      region.append(button(question, () => ask(question)));
    region.append(answers);
  }
  function planReview() {
    const section = node("section", undefined, {"aria-label": "Compare with another plan"});
    const results = node("div", undefined, {"aria-live": "polite"});
    const form = node("form");
    section.append(node("h3", "Compare with another plan"), node("p", "Enter a plan's published rates, including GST. MarkOS works out what each bill would have cost. Nothing is saved."), form, results);
    const name = field(form, "Plan name", "plan-name", "text", 60);
    const rate = (label, key) => { const input = field(form, label, key, "text", 9); input.inputMode = "decimal"; return input; };
    const usage = rate("Usage rate (cents per kWh)", "plan-usage");
    const supply = rate("Daily supply charge (cents per day)", "plan-supply");
    const feedIn = rate("Solar feed-in rate (cents per kWh)", "plan-feed-in");
    const subscription = rate("Subscription ($ per month, 0 if none)", "plan-subscription");
    subscription.value = "0";
    form.append(node("button", "Compare", {type: "submit"}));
    form.onsubmit = event => { event.preventDefault(); run(async () => {
      const result = await api(scoped("/api/v1/bills/history/plan"), {schema_version: 1, name: name.value,
        usage_cents_per_kwh: usage.value, supply_cents_per_day: supply.value, feed_in_cents_per_kwh: feedIn.value,
        subscription_per_month: subscription.value});
      if (!results.isConnected) return;
      results.replaceChildren(node("p", result.summary));
      const table = node("table"), head = node("tr");
      for (const title of ["Bill", "Period", "Billed", "At entered rates", "Difference"]) head.append(node("th", title, {scope: "col"}));
      table.append(head);
      for (const row of result.rows) {
        const tr = node("tr");
        const cells = [row.bill.name, row.bill.period, row.actual ?? "Not established", row.estimate ?? row.note, row.difference ?? ""];
        for (const cell of cells) tr.append(node("td", cell));
        table.append(tr);
      }
      results.append(table);
      for (const note of result.notes) results.append(node("p", note));
    }); };
    return section;
  }
  async function deleteBill(id) {
    await api(scoped("/api/v1/bills/" + id + "/delete"), {schema_version: 1});
    await billsPage(); message("Bill deleted. Its original, figures and corrections are erased.");
  }
  async function compare(id, region) {
    const report = (await api(scoped("/api/v1/bills/history"))).reports[id];
    if (!region.isConnected) return;
    region.replaceChildren();
    for (const note of report.review) region.append(node("p", "About this bill: " + note));
    for (const notice of report.notices) region.append(node("p", notice));
    for (const text of report.anomalies) region.append(node("p", "Unusual: " + text));
    for (const comparison of report.comparisons) {
      const heading = node("p", "Against " + comparison.against + ": ");
      heading.append(button(comparison.bill.name + " (" + comparison.bill.period + ")", () => showBill(comparison.bill.bill_id)));
      region.append(heading);
      for (const note of comparison.review) region.append(node("p", "About that bill: " + note));
      const table = node("table"), head = node("tr");
      for (const title of ["Figure", "This bill", "Earlier bill", "Change"]) head.append(node("th", title, {scope: "col"}));
      table.append(head);
      for (const row of comparison.rows) {
        const tr = node("tr");
        for (const cell of [row.figure, row.this_bill, row.earlier, row.change]) tr.append(node("td", cell));
        table.append(tr);
      }
      region.append(table);
    }
  }
  async function showBill(id) {
    const region = document.getElementById("bill-detail");
    const bill = await api(scoped("/api/v1/bills/" + id));
    if (!region.isConnected) return;
    region.replaceChildren(node("h2", bill.name));
    for (const notice of bill.effective.notices) region.append(node("p", notice));
    const source = node("section", undefined, {"aria-label": "Original bill text"});
    region.append(node("h3", "Figures"));
    const shown = fact => ["found", "corrected"].includes(fact.state) ? (fact.value + " " + fact.unit).trim() : "Needs review: " + fact.state;
    bill.effective.facts.forEach((fact, index) => {
      const card = node("article"), extracted = bill.report.facts[index];
      card.append(node("h4", fact.label), node("p", shown(fact)));
      const history = bill.corrections.filter(item => item.key === fact.key);
      if (history.length) {
        card.append(node("p", "Extracted from the bill: " + shown(extracted)));
        for (const item of history)
          card.append(node("p", new Date(item.created_at).toLocaleString() + ": " + (item.value === null ? "withdrawn" : "corrected to " + item.value) + " (" + item.reason + ")"));
      }
      for (const evidence of fact.evidence) card.append(node("p", where(evidence) + ": " + evidence.quote));
      if (can("operator")) card.append(correction(id, fact, history.length && history[history.length - 1].value !== null));
      region.append(card);
    });
    const compared = node("section", undefined, {"aria-label": "Compared with earlier bills", "aria-live": "polite"});
    region.append(node("h3", "Compared with earlier bills"), button("Compare with earlier bills", () => compare(id, compared)), compared);
    const answers = node("section", undefined, {"aria-label": "Bill answer", "aria-live": "polite"});
    region.append(node("h3", "Ask about this bill"));
    const ask = async question => {
      const result = await api(scoped("/api/v1/bills/" + id + "/questions"), {schema_version: 1, question});
      if (!answers.isConnected) return;
      answers.replaceChildren(node("p", result.answer));
      for (const citation of result.citations) answers.append(node("p", where(citation) + ": " + citation.quote));
    };
    for (const question of ["How much do I owe?", "How much electricity did I use?", "What dates does this bill cover?", "What are the charges?"])
      region.append(button(question, () => ask(question)));
    const form = node("form"), question = field(form, "Your question", "bill-question", "text", 500);
    form.append(node("button", "Ask", {type: "submit"}));
    form.onsubmit = event => { event.preventDefault(); run(() => ask(question.value)); };
    region.append(form, answers, button("Show original text", async () => {
      const result = await api(scoped("/api/v1/bills/" + id + "/source"));
      if (!source.isConnected) return;
      source.replaceChildren(node("h3", "Original bill text"), node("p", "Source fingerprint: " + result.source_sha256));
      for (const page of result.pages || [{lines: result.lines}]) {
        if (page.page) source.append(node("h4", "Page " + page.page));
        page.lines.forEach((line, index) => source.append(node("p", (index + 1) + ": " + line)));
      }
    }), source);
    if (can("operator")) region.append(button("Delete bill", () => review("Delete bill", [["Bill", bill.name],
      ["Effect", "The original, figures and corrections are erased now. This cannot be undone."],
      ["Mail", "A bill from mail is not imported again. You can still save the same bill yourself."]],
      () => deleteBill(id))));
  }
  async function approvalsPage(cursor) {
    const value = await api(scoped("/api/v1/approvals") + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""));
    view.replaceChildren(node("p", value.available ? "Approval records. Decisions never dispatch a call directly." : "Approvals are unavailable in this test release."));
    if (!value.available) {
      const disabled = button("Approve", async () => {}); disabled.disabled = true;
      disabled.setAttribute("aria-describedby", "approval-note");
      view.append(node("p", "No tool dispatch or effect can be authorized here.", {id: "approval-note"}), disabled); return;
    }
    view.append(button("Refresh approvals", () => approvalsPage()));
    for (const item of value.items) {
      const card = node("article"), intent = item.intent;
      card.append(node("h2", item.status === "revoked" ? "Request cancelled" : "Approval · " + item.status));
      if (item.status === "revoked") {
        const reasons = {
          "test-service-check-failed": "Cancelled because the test service did not respond as expected.",
          "requester-signed-out": "Cancelled because the person who sent this request signed out.",
          "sign-in-expired": "Cancelled because the sender’s sign-in expired.",
          "access-changed": "Cancelled because permissions for this request changed.",
          "settings-changed": "Cancelled because the agent or request settings changed.",
          "preview-restored": "Cancelled because the preview was restored from a backup.",
          "request-cancelled": "Cancelled because the sender cancelled the request.",
          "approval-withdrawn": "Cancelled because the approval was withdrawn.",
        };
        card.append(node("p", reasons[item.cancellation_reason] || "This request was cancelled, but the reason wasn’t recorded."),
          node("p", "Send a new request to try again."));
      }
      card.append(node("p", item.intent_id));
      if (intent) {
        card.append(node("p", intent.preview), node("pre", JSON.stringify(intent.arguments, null, 2)),
          node("p", "Destination: " + item.endpoint), node("p", "Intent digest: " + item.intent_sha256));
        if (can("approver") && ["awaiting", "approved"].includes(item.status)) {
          const actions = item.status === "awaiting" ? ["approve", "reject"] : ["revoke"];
          for (const decision of actions) card.append(button("Review " + decision, async () => {
            const body = {schema_version: 1, intent_id: item.intent_id, intent_sha256: item.intent_sha256, expected_revision: item.revision, decision};
            review("Review exact " + decision + " decision", [["Workspace", scope.owner_id + " · " + scope.domain], ["Arguments", JSON.stringify(intent.arguments)], ["Preview", intent.preview], ["Destination", item.endpoint], ["Recipient", intent.recipient], ["Effect and classification", intent.effect + " · " + intent.data_class], ["Tool and schema", intent.tool + " · " + intent.tool_schema_sha256], ["Grant and policy revisions", intent.grant_revision + " · " + intent.policy_revision], ["Task / suspension fence", intent.task_id + " · " + intent.task_fence], ["Expiry", item.expires_at], ["Attempts", intent.max_attempts], ["Intent digest", item.intent_sha256]], async () => {
              await api(scoped("/api/v1/approvals/" + item.intent_id + "/decisions"), body);
              await approvalsPage(); message("Decision recorded. A worker must recheck current authority before dispatch.");
            });
          }));
        }
      } else card.append(node("p", "Sensitive preview has been purged under the test retention policy."));
      view.append(card);
    }
    if (!value.items.length) view.append(node("p", "No approvals on this page."));
    if (cursor) view.append(button("First approval page", () => approvalsPage()));
    if (value.items.length === 50) view.append(button("Next approval page", () => approvalsPage(value.next_cursor)));
    const attempts = await api(scoped("/api/v1/tool-dispatches"));
    view.append(node("h2", "Dispatch outcomes"));
    for (const attempt of attempts.items) {
      const card = node("article"); card.append(node("p", "Outcome: " + attempt.state), node("p", "Operation: " + attempt.operation_id));
      if (attempt.result) card.append(node("pre", JSON.stringify(attempt.result, null, 2)));
      if (attempt.state === "unknown" && can("approver")) {
        card.append(node("p", "Check the test results before recording an outcome. This does not run the request again."));
        for (const outcome of ["observed-succeeded", "not-observed", "unresolved"]) card.append(button("Review " + outcome, async () => {
          const body = {schema_version: 1, dispatch_id: attempt.dispatch_id, expected_revision: attempt.revision, outcome, evidence: "synthetic-ledger-reviewed"};
          review("Record test outcome", [["Operation", attempt.operation_id], ["Outcome", outcome], ["Authority", "Human attestation after ledger review; no automatic retry or reply"]], async () => {
            await api(scoped("/api/v1/tool-dispatches/" + attempt.dispatch_id + "/reconcile"), body); await approvalsPage();
          });
        }));
      }
      view.append(card);
    }
  }

  async function conversations() {
    const result = await api(scoped("/api/v1/conversations") + "&limit=100" + (conversationCursor ? "&cursor=" + encodeURIComponent(conversationCursor) : ""));
    const chooser = node("select", undefined, {id: "conversation"});
    view.replaceChildren(node("label", "Conversation", {for: "conversation"}), chooser);
    for (const item of result.items) {
      const value = item.conversation;
      chooser.append(node("option", new Date(value.created_at).toLocaleString() + " · " + value.conversation_id.slice(0, 8), {value: value.conversation_id}));
    }
    if (!conversation) { conversation = result.items[0]?.conversation.conversation_id; messageCursor = undefined; }
    else if (!result.items.some(x => x.conversation.conversation_id === conversation)) chooser.append(node("option", "Selected conversation · " + conversation.slice(0, 8), {value: conversation}));
    if (conversation) chooser.value = conversation;
    chooser.onchange = () => run(async () => { if (pending) { message("Retry the pending send before changing conversations."); chooser.value = conversation; return; } conversation = chooser.value; messageCursor = undefined; await showMessages(); });
    if (can("operator")) view.append(button("New conversation", async () => {
      if (pending) { message("Retry the pending send first."); return; }
      const id = crypto.randomUUID(), key = "conversation:" + id;
      await api(scoped("/api/v1/conversations"), {schema_version: 1, domain: scope.domain, conversation_id: id, operation_key: key});
      conversation = id; conversationCursor = undefined; messageCursor = undefined; await conversations();
    }));
    const turnPage = cursor => async () => {
      if (pending) { message("Retry the pending send before changing pages."); return; }
      conversationCursor = cursor; conversation = undefined; messageCursor = undefined; await conversations();
    };
    if (conversationCursor) view.append(button("First conversation page", turnPage(undefined)));
    if (result.items.length === 100) view.append(button("Next conversation page", turnPage(result.next_cursor)));
    if (!result.items.length) view.append(node("p", "No conversations on this page."));
    view.append(node("div", undefined, {id: "messages"}));
    if (conversation) await showMessages();
  }
  async function showMessages() {
    const selectedConversation = conversation, selectedCursor = messageCursor;
    const region = document.getElementById("messages"); region.replaceChildren();
    const result = await api(scoped("/api/v1/conversations/" + conversation + "/messages") + "&limit=100" + (messageCursor ? "&cursor=" + encodeURIComponent(messageCursor) : ""));
    if (selectedConversation !== conversation || selectedCursor !== messageCursor || !region.isConnected) return;
    for (const item of result.items) {
      const article = node("article"); article.append(node("h2", item.author_kind === "human" ? "Workspace member" : "Test agent"), node("p", item.body, {class: "message"}));
      if (item.author_kind === "human") article.append(button("Check request status", async () => {
        const path = "/api/v1/conversations/" + item.conversation_id + "/messages/" + item.message_id;
        const state = await api(scoped(path + "/status"));
        article.append(node("p", "Request state: " + state.state + (state.reason ? " (" + state.reason + ")" : ""), {role: "status"}));
        if (state.can_cancel) article.append(button("Review cancellation", async () => {
          review("Cancel this request", [["Message", item.body], ["Current state", state.state]], async () => {
            const result = await api(scoped(path + "/cancel"), {schema_version: 1});
            await showMessages(); message("Request state: " + result.state);
          });
        }));
      }));
      region.append(article);
    }
    const turnPage = cursor => async () => {
      if (pending) { message("Retry the pending send before changing pages."); return; }
      messageCursor = cursor; await showMessages();
    };
    if (messageCursor) region.append(button("First message page", turnPage(undefined)));
    if (result.items.length === 100) region.append(button("Next message page", turnPage(result.next_cursor)));
    if (!result.items.length) region.append(node("p", "No messages on this page."));
    region.append(button("Refresh messages", showMessages));
    if (!can("operator")) { region.append(node("p", "You can read this conversation. Sending requires the operator role.")); return; }
    if (!agent?.enabled) { region.append(node("p", "The test agent is unavailable. An administrator must enable it and review its configuration.")); return; }
    const form = node("form"), text = field(form, "Message", "message", "textarea", 16384);
    if (pending) text.value = pending.text;
    const send = node("button", pending ? "Retry pending send" : "Send message", {type: "submit"}); form.append(send);
    text.readOnly = !!pending;
    form.onsubmit = event => { event.preventDefault(); run(async () => {
      if (!pending) {
        if (!text.value.trim() || new TextEncoder().encode(text.value).length > 16384) { message("Enter a message of at most 16 KiB."); return; }
        pending = {schema_version: 1, domain: scope.domain, conversation_id: conversation, operation_key: "message:" + crypto.randomUUID(), agent_id: "control-test-agent", expected_agent_revision: agent.manifest.revision, text: text.value};
      }
      text.readOnly = true; send.disabled = true;
      try {
        const receipt = await api(scoped(pending.fixture_arguments ? "/api/v1/tool-requests" : "/api/v1/conversations/" + conversation + "/messages"), pending);
        pending = undefined; message("Message stored. Waiting for the test agent."); await showMessages();
        pollRun(receipt);
      } catch (error) {
        if (error.status && error.status !== 503) pending = undefined;
        throw error;
      } finally { send.disabled = false; send.textContent = pending ? "Retry pending send" : "Send message"; text.readOnly = !!pending; }
    }); }; region.append(form);
    if (me.synthetic_tool_schema_sha256) {
      const label = field(form, "Test label", "fixture-label", "text", 256); label.required = false;
      form.append(button("Review test request", async () => {
        if (pending) { message("Retry the pending send first."); return; }
        if (!text.value.trim() || !label.value.trim() || new TextEncoder().encode(text.value).length > 16384) { message("Enter a message and test label before review."); return; }
        const grant = await api(scoped("/api/v1/tools/grant"));
        if (!grant?.enabled) { message("Test access is not enabled for this workspace."); return; }
        const body = {schema_version: 1, domain: scope.domain, conversation_id: conversation, operation_key: "message:" + crypto.randomUUID(), agent_id: "control-test-agent", expected_agent_revision: agent.manifest.revision, text: text.value, fixture_arguments: {schema_version: 1, label: label.value}};
        review("Review test request", [["Message", body.text], ["Label", body.fixture_arguments.label], ["Destination", grant.endpoint], ["Approval", grant.require_approval ? "Approval required" : "Approved test access; permissions are checked before use"], ["Effect", "Read test data only"]], async () => { pending = body; form.requestSubmit(); });
      }));
    }
  }
  async function pollRun(receipt) {
    const selectedConversation = conversation, expectedGeneration = generation;
    for (let i = 0; i < 30 && !stopped && document.visibilityState === "visible"; i++) {
      await new Promise(resolve => setTimeout(resolve, 1000));
      if (expectedGeneration !== generation || selectedConversation !== conversation) return;
      try {
        const path = "/api/v1/conversations/" + selectedConversation + "/messages/" + receipt.message_id;
        const value = await api(scoped(path + "/status"));
        if (expectedGeneration !== generation || selectedConversation !== conversation) return;
        message("Message state: " + value.state + (value.reason ? " (" + value.reason + ")" : ""));
        if (["succeeded", "failed", "cancelled", "awaiting-decision", "unknown"].includes(value.state)) { await showMessages(); return; }
      } catch (error) { problem(error); return; }
    }
    message("The request remains stored. Refresh messages to check its result.");
  }
  async function agentsPage() {
    const health = await api(scoped("/api/v1/status")); view.replaceChildren();
    if (!agent) {
      view.append(node("p", "No test agent is registered."));
      if (can("administrator")) {
        const form = node("form"), description = field(form, "Agent description", "description", "text", 512);
        form.append(node("button", "Review registration", {type: "submit"}));
        form.onsubmit = event => { event.preventDefault(); const body = {schema_version: 1, owner_id: scope.owner_id, domain: scope.domain, agent_id: "control-test-agent", revision: 1, description: description.value}; review("Register disabled test agent", [["Description", body.description], ["Initial state", "Disabled"], ["Model and tools", "None"]], async () => {
          await api("/api/v1/agents", body); await load();
        }); }; view.append(form);
      } return;
    }
    view.append(node("h2", agent.manifest.description), node("p", "Revision " + agent.manifest.revision + " · " + (agent.enabled ? "Enabled" : "Disabled")));
    if (!health.services.length) view.append(node("p", "Health is unknown: no current observation."));
    for (const item of health.services) view.append(node("p", item.service_id + " · " + item.state + " · " + new Date(item.seen_at).toLocaleString()));
    if (can("administrator")) {
      const form = node("form"), reason = field(form, "Reason for state change", "reason");
      form.append(node("button", agent.enabled ? "Review disable" : "Review enable", {type: "submit"}));
      form.onsubmit = event => { event.preventDefault(); const body = {schema_version: 1, expected_revision: agent.manifest.revision, enabled: !agent.enabled, reason: reason.value};
        review("Change test agent state", [["Expected revision", body.expected_revision], ["New state", body.enabled ? "Enabled" : "Disabled"], ["Reason", body.reason]], async () => {
          await api(scoped("/api/v1/agents/control-test-agent/state"), body); await load(); message("State changed. Review a new configuration revision before sending messages.");
        }); }; view.append(form);
    }
  }
  async function configurationPage() {
    configuration = await api(scoped("/api/v1/configuration")); view.replaceChildren();
    view.append(node("p", configuration ? "Current configuration revision " + configuration.revision : "No configuration has been reviewed."));
    if (configuration) {
      const details = node("dl");
      for (const [label, value] of [["Agent revision", configuration.agent.revision], ["Description", configuration.agent.description], ["Reason", configuration.reason], ["Model and tools", "None"]]) details.append(node("dt", label), node("dd", String(value)));
      view.append(details);
    }
    if (me.synthetic_tool_schema_sha256) await grantPage();
    if (!agent || !can("administrator")) { view.append(node("p", "An administrator and a registered test agent are required to change configuration.")); return; }
    const form = node("form"), reason = field(form, "Reason for configuration revision", "reason");
    form.append(node("button", "Review configuration", {type: "submit"}));
    form.onsubmit = event => { event.preventDefault(); const body = {schema_version: 1, owner_id: scope.owner_id, domain: scope.domain, revision: (configuration?.revision || 0) + 1, previous_revision: configuration?.revision || 0, agent: agent.manifest, reason: reason.value};
      review("Apply configuration revision " + body.revision, [["Workspace", scope.domain], ["Previous revision", body.previous_revision], ["Agent revision", body.agent.revision], ["Description", body.agent.description], ["Reason", body.reason], ["Model and tools", "None"]], async () => { await api("/api/v1/configuration/revisions", body); await load(); message("Configuration revision applied."); });
    }; view.append(form);
  }
  async function grantPage() {
    const current = await api(scoped("/api/v1/tools/grant"));
    view.append(node("h2", "Test service access"), node("p", current ? (current.enabled ? "Enabled" : "Disabled") + " · revision " + current.revision + " · " + current.endpoint : "Test access has not been set up."));
    if (!can("administrator")) return;
    const form = node("form"), endpoint = field(form, "Test service address", "fixture-endpoint", "url", 256), reason = field(form, "Reason for access", "fixture-reason");
    endpoint.value = current?.endpoint || "";
    const enabled = node("input", undefined, {id: "fixture-enabled", type: "checkbox"}), approval = node("input", undefined, {id: "fixture-approval", type: "checkbox"});
    enabled.checked = !!current?.enabled; approval.checked = current?.require_approval ?? true;
    form.append(enabled, node("label", "Allow this test service", {for: "fixture-enabled"}), approval, node("label", "Require approval for each request", {for: "fixture-approval"}), node("button", "Review test access", {type: "submit"}));
    form.onsubmit = event => { event.preventDefault(); const body = {schema_version: 1, owner_id: scope.owner_id, domain: scope.domain, grant_id: current?.grant_id || crypto.randomUUID(), revision: (current?.revision || 0) + 1, previous_revision: current?.revision || 0, agent_id: "control-test-agent", server_id: "synthetic-mcp-fixture", endpoint: endpoint.value, protocol: "2026-07-28", tool: "fixture.read", tool_schema_sha256: me.synthetic_tool_schema_sha256, data_class: "synthetic", recipient: "synthetic-mcp-fixture", effect: "read", require_approval: approval.checked, enabled: enabled.checked, reason: reason.value};
      review("Review test access", [["Destination", body.endpoint], ["Grant revision", body.revision], ["Enabled", body.enabled], ["Separate approval", body.require_approval], ["Tool", body.tool], ["Data and effect", "Read test data only; no paid or real tools"], ["Reason", body.reason]], async () => { await api(scoped("/api/v1/tools/grant"), body); await load(); message("Test access updated. Earlier pending approvals no longer apply."); });
    }; view.append(form);
  }
  function addActivity(item) {
    if (seen.has(item.activity_id)) return; seen.add(item.activity_id);
    const target = document.getElementById("activity-items"); if (!target) return;
    const card = node("article"); card.append(node("h2", item.kind), node("p", new Date(item.recorded_at).toLocaleString()), node("p", "Conversation " + item.conversation_id));
    target.append(card); while (target.children.length > 100) target.firstElementChild.remove();
    if (seen.size > 200) seen = new Set([item.activity_id]);
  }
  async function watch() {
    streamController?.abort(); const controller = new AbortController(); streamController = controller;
    for (let attempt = 0; attempt < 3 && !controller.signal.aborted && !stopped; attempt++) {
      try {
        const headers = currentCursor ? {"Last-Event-ID": currentCursor} : {};
        const response = await fetch(scoped("/api/v1/activity/stream"), {headers, credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal});
        if (!response.ok) { const error = await response.json(); throw {status: response.status, code: error.code}; }
        const reader = response.body.getReader(), decoder = new TextDecoder(); let buffer = "";
        while (true) {
          const value = await reader.read(); if (value.done) break;
          buffer += decoder.decode(value.value, {stream: true});
          let boundary;
          while ((boundary = buffer.indexOf("\n\n")) >= 0) {
            const frame = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 2);
            if (frame.length > 8192) throw {status: 409, code: "resync-required"};
            let id, data, kind;
            for (const line of frame.split("\n")) {
              if (line.startsWith("id: ")) id = line.slice(4);
              if (line.startsWith("data: ")) data = line.slice(6);
              if (line.startsWith("event: ")) kind = line.slice(7);
            }
            if (kind === "resync-required") throw {status: 409, code: "resync-required"};
            if (kind === "activity" && data && id) { addActivity(JSON.parse(data)); currentCursor = id; }
          }
          if (buffer.length > 8192) throw {status: 409, code: "resync-required"};
        }
      } catch (error) {
        if (controller.signal.aborted) return;
        if ([400, 401, 403, 409, 429].includes(error.status)) { problem(error); return; }
      }
      await new Promise(resolve => setTimeout(resolve, 1000 * (attempt + 1)));
    }
    if (!controller.signal.aborted) message("Activity updates paused. Reload activity to reconnect.");
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { streamController?.abort(); clearPrivate(); }
    else run(initialize);
  });
  setInterval(() => { if (!document.hidden && !stopped) run(async () => {
    const current = await api("/api/v1/me");
    if (JSON.stringify(current.memberships) !== JSON.stringify(me?.memberships)) await initialize();
  }); }, 10000);
  // The sign-in token lasts 5 minutes. Renew it while the page is in use; stop after
  // 2 hours without a click or key press. The server's 8-hour limit still applies.
  let lastUse = Date.now();
  for (const kind of ["pointerdown", "keydown"])
    document.addEventListener(kind, () => { lastUse = Date.now(); }, {capture: true, passive: true});
  setInterval(() => { if (me && !stopped && Date.now() - lastUse < 2 * 60 * 60 * 1000) run(async () => {
    await api("/api/v1/session/refresh", {schema_version: 1});
  }); }, 4 * 60 * 1000);
  run(initialize);
})();
