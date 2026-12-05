/* Oustal — the assistant: the chat page, the "Ask AI" panel of every page, and the sidebar's recent chats.
   Answers stream from the server as Server-Sent Events; their Markdown is rendered and cleaned ON THE SERVER, so this
   file only inserts server HTML (never text of the model as HTML) and builds the rest with textContent.
   Strict CSP: no inline script or style. */
(function () {
  "use strict";
  var doc = document;
  var O = window.oustal || {};
  var texts = (doc.getElementById("o-chat-texts") || {}).dataset || {};
  var csrf = (doc.querySelector('meta[name="csrf"]') || {}).content || "";

  function api(method, url, data) {
    return fetch(url, { method: method, credentials: "same-origin",
      headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch", "Content-Type": "application/json" },
      body: method === "GET" ? undefined : JSON.stringify(data || {}) }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (body) { if (!r.ok) { body.status = r.status; throw body; } return body; });
    });
  }
  function toast(msg, opts) { if (O.toast) { O.toast(msg, opts); } }
  function clone(id) { var tpl = doc.getElementById(id); return tpl ? tpl.content.firstElementChild.cloneNode(true) : doc.createElement("div"); }
  function iconNode(name) { var tpl = doc.getElementById("o-icon-" + name); return tpl ? tpl.content.cloneNode(true) : doc.createTextNode(""); }
  function fromHTML(html) { var tpl = doc.createElement("template"); tpl.innerHTML = html; return tpl.content; }
  function fmt(s, n) { return String(s || "").replace("{n}", n); }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* A conversation view: a log, a composer, and the turn being followed.                                          */
  /* ------------------------------------------------------------------------------------------------------------ */
  function Conversation(root, opts) {
    var self = this;
    this.root = root;
    this.opts = opts;
    this.log = root.querySelector("[data-log]");
    this.empty = root.querySelector("[data-empty]");
    this.scroller = root.querySelector("[data-scroll]");
    this.form = root.querySelector("[data-composer]");
    this.input = this.form.querySelector("[data-input]");
    this.sendBtn = this.form.querySelector("[data-send]");
    this.stopBtn = this.form.querySelector("[data-stop]");
    this.status = this.form.querySelector("[data-status]");
    this.slash = this.form.querySelector("[data-slash]");
    this.turn = null;
    this.es = null;
    this.files = this.form.querySelector("[data-attachments]") ? new Attachments(this) : null;
    this.dictation = this.form.querySelector("[data-mic]") ? new Dictation(this) : null;

    this.form.addEventListener("submit", function (e) { e.preventDefault(); self.submit(); });
    this.input.addEventListener("keydown", function (e) {
      if (self.slashKey(e)) { return; }
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); self.submit(); }
    });
    this.input.addEventListener("input", function () { self.grow(); self.slashUpdate(); });
    this.stopBtn.addEventListener("click", function () { self.stop(); });
    root.addEventListener("click", function (e) {
      var sug = e.target.closest("[data-suggest]");
      if (sug && root.contains(sug)) {
        e.preventDefault();
        var said = sug.getAttribute("data-text") || sug.textContent;
        /* core API 1.10: a prompt the person completes goes in the message box (its last space kept) instead of being sent */
        if (sug.hasAttribute("data-fill")) { self.fill(said.replace(/^\s+/, "")); } else { self.send(said.trim()); }
        return;
      }
      var act = e.target.closest("[data-act]");
      if (act && self.log.contains(act)) { e.preventDefault(); self.action(act.getAttribute("data-act"), act.closest("[data-msg]"), act); return; }
      var yes = e.target.closest("[data-confirm-call]");
      if (yes && self.turn) {
        e.preventDefault();
        var row = yes.closest(".o-tool");
        row.querySelectorAll("button").forEach(function (b) { b.disabled = true; });
        api("POST", "/api/chat/turns/" + self.turn + "/confirm", { call_id: yes.getAttribute("data-confirm-call"), approve: yes.getAttribute("data-approve") === "1" })
          .catch(function () { toast(texts.err, { error: true }); });
      }
    });
  }
  Conversation.prototype.grow = function () {
    this.input.style.height = "auto";
    this.input.style.height = Math.min(this.input.scrollHeight, 220) + "px";
  };
  Conversation.prototype.atBottom = function () {
    var s = this.scroller; return !s || s.scrollHeight - s.scrollTop - s.clientHeight < 160;
  };
  Conversation.prototype.down = function (force) {
    var s = this.scroller; if (s && (force || this._stick)) { s.scrollTop = s.scrollHeight; }
  };
  Conversation.prototype.busy = function (on) {
    this.sendBtn.hidden = on; this.stopBtn.hidden = !on;
    this.root.classList.toggle("is-busy", on);
    if (!on) { this.status.textContent = ""; }
  };
  Conversation.prototype.fill = function (text) {
    if (this.turn) { return; }
    this.input.value = text; this.grow(); this.input.focus();
    try { this.input.setSelectionRange(text.length, text.length); } catch (err) {}
  };
  Conversation.prototype.submit = function () {
    var text = this.input.value.trim();
    var withFiles = this.files && this.files.count() > 0;
    if ((!text && !withFiles) || this.turn) { return; }
    if (this.slashOpen()) { return; }
    this.send(text);
  };
  Conversation.prototype.userBubble = function (text, files) {
    var el = clone("o-tpl-user");
    var bubble = el.querySelector(".o-msg-bubble");
    bubble.textContent = text;
    bubble.hidden = !text;
    var list = el.querySelector(".o-msg-files");
    if (list && files && files.length) {
      list.hidden = false;
      files.forEach(function (f) { list.appendChild(fileChip(f, false)); });
    }
    this.log.appendChild(el);
    if (this.empty) { this.empty.hidden = true; }
    this.down(true);
    return el;
  };
  Conversation.prototype.send = function (text) {
    var self = this;
    if (this.turn) { return; }
    var files = [];
    if (this.files) {
      if (this.files.busy()) { toast(texts.fileWait, { error: true }); return; }
      files = this.files.ready();
      var refused = this.opts.checkFiles ? this.opts.checkFiles(files) : "";
      if (refused) { toast(refused, { error: true }); return; }
    }
    if (this.dictation) { this.dictation.cancel(); }
    this.input.value = ""; this.grow(); this.slashClose();
    var bubble = this.userBubble(text, files);
    if (this.files) { this.files.hide(true); }
    this.busy(true);
    this.opts.send(text, files.map(function (f) { return f.id; })).then(function (res) {
      if (self.files) { self.files.clear(); }
      if (res.command) { self.busy(false); self.reload(); return; }
      self.opts.started && self.opts.started(res);
      self.follow(res.turn_id, 0);
    }).catch(function (err) {
      self.busy(false);
      bubble.remove();
      if (self.files) { self.files.hide(false); }
      self.input.value = text; self.grow();
      if (self.empty && !self.log.children.length) { self.empty.hidden = false; }
      toast((err && err.error) || texts.err, { error: true });
    });
  };
  Conversation.prototype.reload = function () { if (this.opts.reload) { this.opts.reload(); } };

  Conversation.prototype.follow = function (turnId, after) {
    var self = this;
    this.turn = turnId;
    this.busy(true);
    var live = clone("o-tpl-ai");
    this.log.appendChild(live);
    if (this.empty) { this.empty.hidden = true; }
    var md = live.querySelector("[data-md]"), tools = live.querySelector(".o-tool-list"), liveText = live.querySelector("[data-live-text]");
    var liveBox = live.querySelector(".o-live-status");
    var started = Date.now(), label = texts.thinking, gotDone = false, errors = 0;
    var tick = setInterval(function () {
      var s = Math.round((Date.now() - started) / 1000);
      liveText.textContent = label + (s >= 5 ? " · " + fmt(texts.elapsed, s) : "");
    }, 1000);
    function say(text) { label = text; var s = Math.round((Date.now() - started) / 1000); liveText.textContent = text + (s >= 5 ? " · " + fmt(texts.elapsed, s) : ""); self.status.textContent = text; }
    this._stick = true;
    this.down(true);
    var es = new EventSource("/api/chat/turns/" + encodeURIComponent(turnId) + "/events?after=" + (after || 0));
    this.es = es;
    function data(e) { try { return JSON.parse(e.data); } catch (err) { return {}; } }
    es.addEventListener("queue", function (e) {
      var d = data(e);
      if (d.position > 1) { say(fmt(texts.queue, d.position - 1)); } else if (d.position === 1) { say(texts.queueNext); } else { say(texts.thinking); }
    });
    es.addEventListener("waiting", function () { say(texts.waiting); });
    es.addEventListener("start", function () { say(texts.thinking); });
    es.addEventListener("thinking", function () { say(texts.thinking); });
    es.addEventListener("text", function (e) {
      var stick = self.atBottom();
      md.innerHTML = data(e).html || "";            /* server-rendered, sanitised Markdown */
      say(texts.writing);
      self._stick = stick; self.down();
    });
    es.addEventListener("tool", function (e) {
      var d = data(e);
      self.toolRow(tools, d);
      say(d.status === "confirm" ? texts.toolConfirm : texts.toolRunning);
      self.down(d.status === "confirm");                          /* a question is always brought into view */
    });
    es.addEventListener("fail", function (e) { var d = data(e); if (d.message) { self._error = d.message; } });
    es.addEventListener("error", function () {
      errors += 1;
      if (es.readyState === 2 || errors > 4) { finish(); if (!gotDone) { toast(texts.err, { error: true }); live.remove(); } }
    });
    es.addEventListener("done", function (e) {
      gotDone = true;
      var d = data(e);
      var node = fromHTML(d.html || "");
      var art = node.firstElementChild;
      if (art) { live.replaceWith(node); } else { liveBox.remove(); }
      self.down();
    });
    es.addEventListener("title", function (e) { if (self.opts.title) { self.opts.title(data(e).title); } });
    es.addEventListener("end", function () { finish(); });
    function finish() {
      clearInterval(tick);
      es.close();
      if (self.es === es) { self.es = null; }
      self.turn = null;
      self.busy(false);
      if (self._error && !gotDone) { toast(self._error, { error: true }); }
      self._error = null;
      if (self.opts.ended) { self.opts.ended(); }
    }
  };
  Conversation.prototype.toolRow = function (list, d) {
    list.hidden = false;
    var row = null;
    list.querySelectorAll(".o-tool").forEach(function (r) { if (r.getAttribute("data-call") === d.id) { row = r; } });
    if (!row) { row = doc.createElement("li"); row.setAttribute("data-call", d.id); list.appendChild(row); }
    row.className = "o-tool o-tool--" + d.status;
    row.textContent = "";
    var ic = doc.createElement("span"); ic.className = "o-tool-icon";
    ic.appendChild(iconNode("tool-" + ({ done: "done", error: "error", stopped: "error", denied: "denied", confirm: "confirm" }[d.status] || "running")));
    row.appendChild(ic);
    var lab = doc.createElement("span"); lab.className = "o-tool-label"; lab.textContent = d.label || d.name; row.appendChild(lab);
    var det = doc.createElement("span"); det.className = "o-tool-detail";
    det.textContent = d.status === "done" ? (d.summary || texts.toolDone) : d.status === "denied" ? texts.toolDenied :
      d.status === "error" ? texts.toolFailed : d.status === "confirm" ? texts.toolConfirm : texts.toolRunning;
    row.appendChild(det);
    if (d.status === "confirm") {
      var box = doc.createElement("div"); box.className = "o-confirm-box";
      var q = doc.createElement("p"); q.className = "o-confirm-q"; q.textContent = d.question || ""; box.appendChild(q);
      var args = d.args || {};
      var keys = Object.keys(args);
      if (keys.length) {
        var dl = doc.createElement("dl"); dl.className = "o-confirm-args";
        keys.slice(0, 8).forEach(function (k) {
          var dt = doc.createElement("dt"); dt.textContent = k;
          var dd = doc.createElement("dd"); var v = args[k]; dd.textContent = typeof v === "string" ? v : JSON.stringify(v);
          dl.appendChild(dt); dl.appendChild(dd);
        });
        box.appendChild(dl);
      }
      var bar = doc.createElement("div"); bar.className = "o-confirm-bar";
      var yes = doc.createElement("button"); yes.type = "button"; yes.className = "o-btn o-btn--sm o-btn--danger";
      yes.textContent = texts.confirmYes; yes.setAttribute("data-confirm-call", d.id); yes.setAttribute("data-approve", "1");
      var no = doc.createElement("button"); no.type = "button"; no.className = "o-btn o-btn--sm";
      no.textContent = texts.confirmNo; no.setAttribute("data-confirm-call", d.id); no.setAttribute("data-approve", "0");
      var hint = doc.createElement("span"); hint.className = "o-confirm-hint"; hint.textContent = texts.confirmHint;
      bar.appendChild(yes); bar.appendChild(no); bar.appendChild(hint); box.appendChild(bar);
      row.appendChild(box);
    }
    if (d.status === "error" && d.error) { var er = doc.createElement("span"); er.className = "o-tool-error"; er.textContent = d.error; row.appendChild(er); }
  };
  Conversation.prototype.stop = function () {
    if (!this.turn) { return; }
    api("POST", "/api/chat/turns/" + this.turn + "/cancel", {}).catch(function () {});
  };
  Conversation.prototype.dropFrom = function (article) {
    var n = article;
    while (n) { var next = n.nextElementSibling; n.remove(); n = next; }
  };
  Conversation.prototype.action = function (what, article, btn) {
    var self = this;
    if (!article) { return; }
    var id = article.getAttribute("data-msg");
    var raw = article.querySelector("template[data-raw]");
    var text = raw ? raw.content.textContent : "";
    if (what === "copy") {
      var done = function () { var s = btn.querySelector("span"); if (s) { var old = s.textContent; s.textContent = texts.copied; setTimeout(function () { s.textContent = old; }, 1500); } };
      if (navigator.clipboard && navigator.clipboard.writeText) { navigator.clipboard.writeText(text).then(done, done); } else { done(); }
      return;
    }
    if (this.turn) { return; }
    if (what === "regenerate") {
      api("POST", "/api/chat/messages/" + id + "/regenerate", {}).then(function (res) {
        self.dropFrom(article); self.follow(res.turn_id, 0);
      }).catch(function (err) { toast((err && err.error) || texts.err, { error: true }); });
      return;
    }
    if (what === "undo") {
      btn.disabled = true;
      api("POST", "/api/chat/messages/" + id + "/undo", {}).then(function (res) {
        toast(res.message); btn.remove(); if (O.changed) { O.changed(); }
        doc.dispatchEvent(new CustomEvent("oustal:changed"));
      }).catch(function (err) { btn.disabled = false; toast((err && err.error) || texts.err, { error: true }); });
      return;
    }
    if (what === "edit") {
      if (article.querySelector(".o-msg-edit")) { return; }
      var box = doc.createElement("form"); box.className = "o-msg-edit";
      var ta = doc.createElement("textarea"); ta.className = "o-textarea"; ta.value = text; ta.rows = 3; box.appendChild(ta);
      var bar = doc.createElement("div"); bar.className = "o-msg-edit-bar";
      var cancel = doc.createElement("button"); cancel.type = "button"; cancel.className = "o-btn o-btn--sm"; cancel.textContent = texts.cancel;
      var go = doc.createElement("button"); go.type = "submit"; go.className = "o-btn o-btn--sm o-btn--primary"; go.textContent = texts.saveResend;
      bar.appendChild(cancel); bar.appendChild(go); box.appendChild(bar);
      article.appendChild(box); ta.focus();
      cancel.addEventListener("click", function () { box.remove(); });
      box.addEventListener("submit", function (e) {
        e.preventDefault();
        var value = ta.value.trim(); if (!value) { return; }
        go.disabled = true;
        api("POST", "/api/chat/messages/" + id + "/edit", { text: value }).then(function (res) {
          self.dropFrom(article); self.userBubble(value); self.follow(res.turn_id, 0);
        }).catch(function (err) { go.disabled = false; toast((err && err.error) || texts.err, { error: true }); });
      });
    }
  };

  /* ---- The "/" menu: saved prompts and commands of AI Task ---- */
  Conversation.prototype.slashOpen = function () { return this.slash && !this.slash.hidden; };
  Conversation.prototype.slashClose = function () { if (this.slash) { this.slash.hidden = true; this.slashItems = []; } };
  Conversation.prototype.slashUpdate = function () {
    var self = this, v = this.input.value;
    if (!this.slash || v.charAt(0) !== "/" || v.indexOf("\n") >= 0) { this.slashClose(); return; }
    var q = v.slice(1);
    var mine = (this._slashSeq = (this._slashSeq || 0) + 1);
    fetch("/api/ai-task/library?q=" + encodeURIComponent(q), { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (d) {
      if (mine !== self._slashSeq) { return; }
      self.slashRender(q, d.items || [], d.total || 0);
    }).catch(function () {});
  };
  Conversation.prototype.slashRender = function (q, items, total) {
    var self = this, box = this.slash;
    box.textContent = "";
    var head = doc.createElement("div"); head.className = "o-slash-head"; head.textContent = texts.slashHead + (q ? " — /" + q : ""); box.appendChild(head);
    this.slashItems = items; this.slashActive = items.length ? 0 : -1;
    if (!items.length) {
      var p = doc.createElement("p"); p.className = "o-slash-empty";
      p.textContent = total ? fmt(texts.slashNothing, "").replace("{q}", q) : texts.slashNone; box.appendChild(p);
    }
    items.forEach(function (it, i) {
      var row = doc.createElement("button"); row.type = "button"; row.className = "o-slash-row" + (i === 0 ? " is-active" : "");
      row.setAttribute("role", "option");
      var ic = doc.createElement("span"); ic.className = "o-slash-icon"; ic.appendChild(iconNode(it.kind === "prompt" ? "slash-prompt" : "slash-command")); row.appendChild(ic);
      var t = doc.createElement("span"); t.className = "o-slash-text";
      var n = doc.createElement("span"); n.className = "o-slash-name"; n.textContent = it.name; t.appendChild(n);
      var s = doc.createElement("span"); s.className = "o-slash-sub"; s.textContent = it.preview || ""; t.appendChild(s);
      row.appendChild(t);
      if (it.kind !== "prompt") { var b = doc.createElement("span"); b.className = "o-pal-badge"; b.textContent = texts.slashRuns; row.appendChild(b); }
      row.addEventListener("mousedown", function (e) { e.preventDefault(); self.slashUse(i); });
      box.appendChild(row);
    });
    var foot = doc.createElement("div"); foot.className = "o-slash-foot"; foot.textContent = texts.slashFoot; box.appendChild(foot);
    box.hidden = false;
  };
  Conversation.prototype.slashKey = function (e) {
    if (!this.slashOpen()) { return false; }
    var rows = this.slash.querySelectorAll(".o-slash-row"), n = rows.length;
    if (e.key === "Escape") { e.preventDefault(); this.slashClose(); return true; }
    if (!n) { return e.key === "Enter"; }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      this.slashActive = (this.slashActive + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
      var a = this.slashActive; rows.forEach(function (r, i) { r.classList.toggle("is-active", i === a); });
      return true;
    }
    if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); this.slashUse(this.slashActive); return true; }
    return false;
  };
  Conversation.prototype.slashUse = function (i) {
    var self = this, it = (this.slashItems || [])[i];
    if (!it) { return; }
    this.slashClose();
    if (it.kind === "prompt") { this.input.value = it.body || ""; this.grow(); this.input.focus(); return; }
    var run = function (confirmed) {
      self.input.value = "";
      api("POST", "/api/ai-task/library/" + it.id + "/run", { source: "menu", confirmed: !!confirmed }).then(function (res) {
        toast(res.message || "", { link: res.link });
        doc.dispatchEvent(new CustomEvent("oustal:changed"));
      }).catch(function (err) { toast((err && err.error) || texts.err, { error: true }); });
    };
    if (it.confirm) { askConfirm(fmt(texts.confirmRun, "").replace("{name}", it.name), function () { run(true); }); } else { run(false); }
  };

  /* ---- Attached files (chat page): the "+" menu, drag and drop, pasted pictures ---- */
  function sizeText(bytes) { return fmt(texts.fileKb, Math.max(1, Math.ceil((bytes || 0) / 1024))); }
  function fileChip(f, removable) {
    var li = doc.createElement("li");
    li.className = "o-msg-file" + (f.kind === "image" ? " o-msg-file--image" : "");
    li.setAttribute("role", "listitem");
    if (f.kind === "image" && f.id) {
      var img = doc.createElement("img"); img.src = "/api/chat/files/" + f.id; img.alt = f.name; li.appendChild(img);
    } else {
      li.appendChild(iconNode(f.state === "uploading" ? "file-loading" : "file-text"));
      var name = doc.createElement("span"); name.className = "o-msg-file-name"; name.textContent = f.name; li.appendChild(name);
      var meta = doc.createElement("span"); meta.className = "o-msg-file-meta";
      meta.textContent = f.state === "uploading" ? texts.fileUploading : sizeText(f.size) + (f.truncated ? " · " + texts.fileCut : f.empty ? " · " + texts.fileNoText : "");
      li.appendChild(meta);
    }
    li.title = f.name;
    if (removable) {
      var x = doc.createElement("button"); x.type = "button"; x.className = "o-file-x";
      x.setAttribute("aria-label", String(texts.fileRemove || "").replace("{name}", f.name)); x.title = x.getAttribute("aria-label");
      x.setAttribute("data-file-remove", ""); x.appendChild(iconNode("file-x")); li.appendChild(x);
    }
    if (f.state === "uploading") { li.classList.add("is-uploading"); }
    return li;
  }

  function Attachments(conv) {
    var self = this;
    this.conv = conv;
    this.list = conv.form.querySelector("[data-attachments]");
    this.drop = conv.form.querySelector("[data-drop]");
    this.input = conv.form.querySelector("[data-file-input]");
    this.items = [];
    var root = conv.root;
    this.max = parseInt(root.getAttribute("data-max-files"), 10) || 5;
    this.maxMb = parseInt(root.getAttribute("data-max-file-mb"), 10) || 20;
    this.input.addEventListener("change", function () { self.add(self.input.files); self.input.value = ""; });
    /* Drag and drop anywhere on the chat; pasted pictures in the message box. */
    var depth = 0;
    var hasFiles = function (e) { return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") >= 0; };
    root.addEventListener("dragenter", function (e) { if (!hasFiles(e)) { return; } e.preventDefault(); depth += 1; self.drop.hidden = false; conv.form.classList.add("is-dropping"); });
    root.addEventListener("dragover", function (e) { if (hasFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; } });
    root.addEventListener("dragleave", function (e) { if (!hasFiles(e)) { return; } depth = Math.max(0, depth - 1); if (!depth) { self.drop.hidden = true; conv.form.classList.remove("is-dropping"); } });
    root.addEventListener("drop", function (e) {
      if (!hasFiles(e)) { return; }
      e.preventDefault(); depth = 0; self.drop.hidden = true; conv.form.classList.remove("is-dropping");
      self.add(e.dataTransfer.files);
    });
    conv.input.addEventListener("paste", function (e) {
      var files = e.clipboardData && e.clipboardData.files;
      if (files && files.length) { e.preventDefault(); self.add(files); }
    });
    this.list.addEventListener("click", function (e) {
      var x = e.target.closest("[data-file-remove]");
      if (!x) { return; }
      var li = x.closest("li");
      var item = self.items.filter(function (it) { return it.el === li; })[0];
      if (item) { self.remove(item); }
    });
  }
  Attachments.prototype.count = function () { return this.items.length; };
  Attachments.prototype.busy = function () { return this.items.some(function (it) { return it.state === "uploading"; }); };
  Attachments.prototype.ready = function () { return this.items.filter(function (it) { return it.state === "ready"; }); };
  Attachments.prototype.open = function () { this.input.click(); };
  Attachments.prototype.sync = function () { this.list.hidden = !this.items.length; };
  Attachments.prototype.hide = function (on) { this.list.hidden = on || !this.items.length; };
  Attachments.prototype.draw = function (item) {
    var li = fileChip(item, true);
    if (item.el) { item.el.replaceWith(li); } else { this.list.appendChild(li); }
    item.el = li;
    this.sync();
  };
  Attachments.prototype.add = function (fileList) {
    var self = this;
    Array.prototype.forEach.call(fileList || [], function (file) {
      if (self.items.length >= self.max) { toast(fmt(texts.fileTooMany, self.max).replace("{n}", self.max), { error: true }); return; }
      if (file.size > self.maxMb * 1024 * 1024) {
        toast(String(texts.fileTooBig || "").replace("{name}", file.name).replace("{mb}", self.maxMb), { error: true }); return;
      }
      var item = { name: file.name || "image.png", size: file.size, kind: "text", state: "uploading" };   /* a spinner until the server says */
      self.items.push(item);
      self.draw(item);
      var fd = new FormData();
      fd.append("file", file, item.name);
      fetch("/api/chat/files", { method: "POST", credentials: "same-origin", body: fd,
        headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch" } }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (body) { if (!r.ok) { throw body; } return body; });
      }).then(function (d) {
        if (self.items.indexOf(item) < 0) {                      /* removed while it was uploading */
          api("DELETE", "/api/chat/files/" + d.id).catch(function () {}); return;
        }
        item.id = d.id; item.kind = d.kind; item.size = d.size; item.truncated = d.truncated; item.empty = d.empty; item.state = "ready";
        self.draw(item);
      }).catch(function (err) {
        self.items = self.items.filter(function (it) { return it !== item; });
        if (item.el) { item.el.remove(); }
        self.sync();
        toast((err && err.error) || texts.err, { error: true });
      });
    });
  };
  Attachments.prototype.remove = function (item) {
    this.items = this.items.filter(function (it) { return it !== item; });
    if (item.el) { item.el.remove(); }
    this.sync();
    if (item.id) { api("DELETE", "/api/chat/files/" + item.id).catch(function () {}); }
    this.conv.input.focus();
  };
  Attachments.prototype.clear = function () {
    this.items = []; this.list.textContent = ""; this.sync();
  };

  /* ---- Dictation: the microphone records (MediaRecorder), the Whisper server of Settings → Assistant writes the
     text, which goes in the message box for the person to read before sending (never sent by itself). ---- */
  var DICTATION_SECONDS = 120;
  function Dictation(conv) {
    var self = this;
    this.conv = conv;
    this.btn = conv.form.querySelector("[data-mic]");
    this.rec = null; this.stream = null; this.chunks = []; this.timer = null; this.discard = false;
    this.btn.addEventListener("click", function () { if (self.rec) { self.stop(); } else { self.start(); } });
    conv.input.addEventListener("keydown", function (e) { if (e.key === "Escape" && self.rec) { e.preventDefault(); self.cancel(); } });
  }
  /* Speech servers unload their model when idle: pressing the microphone asks the server to load it while the
     person speaks (core 0.6.2). Fire and forget, once a minute at most: recording never waits for it. */
  var warmedAt = 0;
  function warmUp() {
    var now = Date.now();
    if (now - warmedAt < 60000) { return; }
    warmedAt = now;
    try {
      fetch("/api/transcribe/warmup", { method: "POST", credentials: "same-origin", keepalive: true,
        headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch" } }).catch(function () {});
    } catch (err) {}
  }
  Dictation.prototype.state = function (name) {
    var b = this.btn;
    b.classList.toggle("is-recording", name === "recording");
    b.classList.toggle("is-working", name === "working");
    b.setAttribute("aria-pressed", name === "recording" ? "true" : "false");
    var label = b.getAttribute(name === "recording" ? "data-label-stop" : "data-label-start");
    b.title = label; b.setAttribute("aria-label", label);
    b.disabled = name === "working";
    this.conv.form.classList.toggle("is-recording", name === "recording");
  };
  Dictation.prototype.say = function (text) { this.conv.status.textContent = text || ""; };
  Dictation.prototype.start = function () {
    var self = this;
    if (this.rec || this.btn.disabled) { return; }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) { toast(texts.micUnsupported, { error: true }); return; }
    warmUp();
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      var type = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"].filter(function (t) {
        try { return MediaRecorder.isTypeSupported(t); } catch (err) { return false; }
      })[0];
      var rec;
      try { rec = type ? new MediaRecorder(stream, { mimeType: type }) : new MediaRecorder(stream); }
      catch (err) { stream.getTracks().forEach(function (t) { t.stop(); }); toast(texts.micUnsupported, { error: true }); return; }
      self.stream = stream; self.rec = rec; self.chunks = []; self.discard = false;
      rec.addEventListener("dataavailable", function (e) { if (e.data && e.data.size) { self.chunks.push(e.data); } });
      rec.addEventListener("stop", function () { self.done(rec.mimeType || type || "audio/webm"); });
      rec.start(1000);
      var started = Date.now();
      self.state("recording");
      var show = function () {
        var s = Math.floor((Date.now() - started) / 1000);
        self.say(texts.listening + " " + Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2));
        if (s >= DICTATION_SECONDS) { toast(texts.dictationLimit); self.stop(); }
      };
      show();
      self.timer = setInterval(show, 500);
    }).catch(function (err) {
      var name = err && err.name;
      toast(name === "NotAllowedError" || name === "SecurityError" ? texts.micDenied : name === "NotFoundError" ? texts.micNone : texts.micUnsupported, { error: true });
    });
  };
  Dictation.prototype.release = function () {
    clearInterval(this.timer); this.timer = null;
    if (this.stream) { this.stream.getTracks().forEach(function (t) { t.stop(); }); }
    this.stream = null;
  };
  Dictation.prototype.stop = function () {
    if (!this.rec) { return; }
    try { this.rec.stop(); } catch (err) { this.done(""); }
  };
  Dictation.prototype.cancel = function () {
    if (!this.rec) { return; }
    this.discard = true; this.stop();
  };
  Dictation.prototype.done = function (type) {
    var self = this;
    var blob = new Blob(this.chunks, { type: (type || "audio/webm").split(";")[0] });
    this.rec = null; this.chunks = [];
    this.release();
    if (this.discard || !blob.size) { this.state("idle"); this.say(""); return; }
    this.state("working");
    this.say(texts.transcribing);
    toWav(blob).then(function (audio) {
      var fd = new FormData();
      fd.append("audio", audio, "dictation." + (/wav/.test(audio.type) ? "wav" : /ogg/.test(audio.type) ? "ogg" : /mp4/.test(audio.type) ? "m4a" : "webm"));
      return fetch("/api/transcribe", { method: "POST", credentials: "same-origin", body: fd,
        headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch" } });
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (body) { if (!r.ok) { throw body; } return body; });
    }).then(function (d) {
      var said = String(d.text || "").trim();
      if (!said) { toast(texts.dictationEmpty); return; }
      var input = self.conv.input, before = input.value;
      input.value = before + (before && !/\s$/.test(before) ? " " : "") + said;
      self.conv.grow(); input.focus();
      try { input.setSelectionRange(input.value.length, input.value.length); } catch (err) {}
    }).catch(function (err) { toast((err && err.error) || texts.err, { error: true }); })
      .then(function () { self.state("idle"); self.say(""); });
  };

  /* The recording as 16 kHz mono 16-bit WAV: every Whisper server reads it (whisper.cpp's server cannot read
     webm/opus without ffmpeg), and two minutes stay under 4 MB. Any failure keeps the original recording. */
  function toWav(blob) {
    var Ctx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    var AC = window.AudioContext || window.webkitAudioContext;
    if (!Ctx || !AC || !blob.arrayBuffer) { return Promise.resolve(blob); }
    var rate = 16000;
    return blob.arrayBuffer().then(function (buf) {
      var ac = new AC();
      return new Promise(function (ok, ko) {
        var p = ac.decodeAudioData(buf, ok, ko);
        if (p && p.catch) { p.catch(function () {}); }   // the promise form rejects too: no unhandled rejection
      })
        .then(function (decoded) { try { ac.close(); } catch (err) {} return decoded; },
              function (err) { try { ac.close(); } catch (e) {} throw err; });
    }).then(function (decoded) {
      var length = Math.max(1, Math.ceil(decoded.duration * rate));
      var off = new Ctx(1, length, rate);
      var src = off.createBufferSource();
      src.buffer = decoded; src.connect(off.destination); src.start(0);
      return off.startRendering();
    }).then(function (rendered) {
      var pcm = rendered.getChannelData(0), n = pcm.length;
      var out = new DataView(new ArrayBuffer(44 + n * 2));
      function text(at, s) { for (var i = 0; i < s.length; i++) { out.setUint8(at + i, s.charCodeAt(i)); } }
      text(0, "RIFF"); out.setUint32(4, 36 + n * 2, true); text(8, "WAVE"); text(12, "fmt ");
      out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, 1, true);
      out.setUint32(24, rate, true); out.setUint32(28, rate * 2, true); out.setUint16(32, 2, true); out.setUint16(34, 16, true);
      text(36, "data"); out.setUint32(40, n * 2, true);
      for (var i = 0; i < n; i++) {
        var v = Math.max(-1, Math.min(1, pcm[i]));
        out.setInt16(44 + i * 2, v < 0 ? v * 0x8000 : v * 0x7fff, true);
      }
      return new Blob([out.buffer], { type: "audio/wav" });
    }).catch(function () { return blob; });
  }

  function askConfirm(question, ok) {
    var dlg = doc.getElementById("o-confirm");
    if (!dlg) { if (window.confirm(question)) { ok(); } return; }
    dlg.querySelector(".o-dialog-title").textContent = question;
    dlg.querySelector(".o-dialog-desc").textContent = "";
    var btn = dlg.querySelector("[data-confirm-ok]");
    btn.textContent = btn.getAttribute("data-default");
    btn.onclick = function () { dlg.close(); ok(); };
    dlg.showModal();
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* The chat page                                                                                                 */
  /* ------------------------------------------------------------------------------------------------------------ */
  var chatRoot = doc.getElementById("o-chat");
  if (chatRoot) {
    var convId = chatRoot.getAttribute("data-conv") || "";
    var model = chatRoot.getAttribute("data-model") || "";
    var temporary = chatRoot.getAttribute("data-temporary") === "1";
    var titleEl = chatRoot.querySelector("[data-title]");
    var webMode = chatRoot.getAttribute("data-web-mode") || "";
    var chat = new Conversation(chatRoot, {
      send: function (text, files) {
        return api("POST", "/api/chat/send", { conversation_id: convId || null, text: text, model: model, temporary: temporary,
          files: files || [], web: webMode || undefined });
      },
      /* A picture only goes to a model that reads pictures (Settings → Models → Choose models). */
      checkFiles: function (files) {
        var pictures = files.some(function (f) { return f.kind === "image"; });
        if (!pictures || chatRoot.getAttribute("data-model-vision") === "1") { return ""; }
        return String(texts.noVision || "").replace("{model}", chatRoot.querySelector("[data-model-label]").textContent.trim());
      },
      started: function (res) {
        if (!convId && res.conversation_id) {
          convId = String(res.conversation_id);
          chatRoot.setAttribute("data-conv", convId);
          try { history.replaceState(null, "", res.url); } catch (err) {}
          var keep = chatRoot.querySelector("[data-keep]"); if (keep) { keep.hidden = false; }
        }
      },
      reload: function () { if (convId) { window.location = "/chat/" + convId; } },
      title: function (title) { if (titleEl && title) { titleEl.textContent = title; doc.title = title + " · Oustal"; } },
      ended: function () {}
    });
    chat.grow();
    chat.down(true);
    var pending = chatRoot.getAttribute("data-turn");
    if (pending) { chat.follow(pending, 0); }
    var first = chatRoot.getAttribute("data-ask");
    if (first && !convId) { chat.send(first); try { history.replaceState(null, "", "/chat" + (temporary ? "?temporary=1" : "")); } catch (err) {} }
    else { chat.input.focus(); }

    doc.querySelectorAll("[data-model-value]").forEach(function (row) {
      row.addEventListener("click", function () {
        var value = row.getAttribute("data-model-value");
        var apply = function () {
          model = value;
          chatRoot.setAttribute("data-model", value);
          chatRoot.setAttribute("data-model-vision", row.getAttribute("data-model-vision") || "");
          chatRoot.querySelector("[data-model-label]").textContent = row.getAttribute("data-model-text");
          doc.querySelectorAll("[data-model-value]").forEach(function (r) {
            var on = r === row; r.classList.toggle("is-current", on); r.setAttribute("aria-checked", on ? "true" : "false");
          });
        };
        var menu = doc.getElementById("o-model-menu"); try { menu.hidePopover(); } catch (err) {}
        if (convId) { api("POST", "/api/chat/" + convId + "/model", { model: value }).then(apply).catch(function () { toast(texts.err, { error: true }); }); }
        else { apply(); }
      });
    });
    chatRoot.querySelectorAll("[data-rename]").forEach(function (b) {
      b.addEventListener("click", function () {
        var dlg = doc.getElementById("o-chat-rename");
        doc.querySelectorAll("[popover]").forEach(function (p) { try { p.hidePopover(); } catch (err) {} });
        if (dlg) { dlg.showModal(); var i = dlg.querySelector("input"); i.focus(); i.select(); }
      });
    });
    /* The "+" menu: attach files, dictate, web search (Off / Auto / Always, kept per conversation). */
    var plus = doc.getElementById("o-plus-menu");
    if (plus) {
      var plusMain = plus.querySelector("[data-plus-main]"), plusWeb = plus.querySelector("[data-plus-web]");
      var plusBtn = chatRoot.querySelector("[data-plus-btn]");
      var view = function (web) {
        plusMain.hidden = !!web; if (plusWeb) { plusWeb.hidden = !web; }
        /* the menu opens upwards: keep its bottom above the button when its height changes */
        var r = plusBtn.getBoundingClientRect();
        plus.style.top = Math.max(8, r.top - plus.offsetHeight - 6) + "px";
        var first = plus.querySelector(web ? "[data-plus-web] [aria-checked=true]" : "[data-plus-main] .o-menu-row");
        if (first) { first.focus(); }
      };
      plus.addEventListener("toggle", function (e) {
        if (e.newState !== "open") { return; }
        var opener = plus._opener;
        if (opener && opener.hasAttribute("data-web-status") && plusWeb) { setTimeout(function () { view(true); plus.style.left = Math.max(8, plusBtn.getBoundingClientRect().left) + "px"; }, 0); }
        else { plusMain.hidden = false; if (plusWeb) { plusWeb.hidden = true; } }
      });
      plus.addEventListener("click", function (e) {
        var row = e.target.closest("[data-plus]");
        var modeRow = e.target.closest("[data-web-mode]");
        if (row) {
          var what = row.getAttribute("data-plus");
          if (what === "web") { view(true); return; }
          if (what === "back") { view(false); return; }
          try { plus.hidePopover(); } catch (err) {}
          if (what === "attach" && chat.files) { chat.files.open(); }
          if (what === "dictate" && chat.dictation) { chat.dictation.start(); }
          return;
        }
        if (modeRow) {
          var mode = modeRow.getAttribute("data-web-mode");
          var apply = function () {
            webMode = mode;
            chatRoot.setAttribute("data-web-mode", mode);
            plus.querySelectorAll("[data-web-mode]").forEach(function (r) {
              var on = r === modeRow; r.classList.toggle("is-current", on); r.setAttribute("aria-checked", on ? "true" : "false");
            });
            var text = modeRow.getAttribute("data-web-text");
            var label = plus.querySelector("[data-web-label]"); if (label) { label.textContent = text; }
            var status = chatRoot.querySelector("[data-web-status]");
            if (status) { status.querySelector("span").textContent = status.getAttribute("data-tpl").replace("__M__", text); status.classList.toggle("is-off", mode === "off"); }
            try { plus.hidePopover(); } catch (err) {}
          };
          if (convId) { api("POST", "/api/chat/" + convId + "/web", { mode: mode }).then(apply).catch(function () { toast(texts.err, { error: true }); }); }
          else { apply(); }
        }
      });
    }

    var keep = chatRoot.querySelector("[data-keep]");
    if (keep) {
      keep.addEventListener("click", function () {
        api("POST", "/api/chat/" + convId + "/keep", {}).then(function () { temporary = false; var b = chatRoot.querySelector(".o-banner"); if (b) { b.remove(); } });
      });
    }
    window.addEventListener("pagehide", function () {
      if (temporary && convId && navigator.sendBeacon) {
        var fd = new FormData(); fd.append("_csrf", csrf);
        navigator.sendBeacon("/api/chat/" + convId + "/leave", fd);
      }
    });
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Ask AI panel                                                                                                  */
  /* ------------------------------------------------------------------------------------------------------------ */
  var panel = doc.getElementById("o-askai");
  var shell = doc.querySelector(".o-shell");
  var askConv = null;
  if (panel) {
    var scope = panel.getAttribute("data-scope");
    var askConvId = null, loaded = false;
    var home = panel.parentNode, homeNext = panel.nextSibling;
    var promptBox = panel.querySelector("[data-prompts]"), chips = panel.querySelector("[data-chips]");
    var scrim = doc.querySelector("[data-ask-scrim]");
    /* Where the panel goes (core 0.5.7), from the room the page needs (720 px at least):
       - 1400 px and wider: beside the page, the sidebar as the person left it;
       - 1160 to 1399 px: beside the page, and the open sidebar folds to its rail while the panel is open ("auto"
         fold: undone when the panel closes, never when the person folded it themselves);
       - narrower: over the page, as a drawer with a scrim (Escape, the scrim or ✕ close it), the page untouched. */
    var mqOverlay = window.matchMedia("(max-width: 1159px)");
    var mqFold = window.matchMedia("(min-width: 1160px) and (max-width: 1399px)");
    var autoFolded = false;
    var keep = function (key, value) { try { if (value) { sessionStorage.setItem(key, value); } else { sessionStorage.removeItem(key); } } catch (err) {} };
    var kept = function (key) { try { return sessionStorage.getItem(key); } catch (err) { return null; } };
    var fitSidebar = function () {
      if (!shell) { return; }
      var want = !panel.hidden && mqFold.matches && !kept("oustal.askai.side");
      if (want && !shell.classList.contains("is-collapsed")) { shell.classList.add("is-collapsed"); autoFolded = true; }
      else if (!want && autoFolded) { shell.classList.remove("is-collapsed"); autoFolded = false; }
      shell.classList.toggle("is-autofolded", autoFolded);
      doc.documentElement.classList.remove("askai-fold");          /* drawn early by early.js; the shell has it now */
    };
    /* The person unfolds the sidebar while it is folded for the panel: their choice, kept until the panel closes. */
    doc.querySelectorAll("form.js-collapse").forEach(function (form) {
      form.addEventListener("submit", function () {
        if (autoFolded) { autoFolded = false; shell.classList.remove("is-autofolded"); keep("oustal.askai.side", "open"); }
      });
    });
    var isOverlay = function () { return mqOverlay.matches && !panel.classList.contains("is-in-dialog"); };
    /* A modal dialog (a note open in Notes, a task…) makes the rest of the page inert: while one is open, the panel
       lives inside the topmost one, so that it stays usable. The core's confirmation and the Ctrl K search do not
       take it (short questions over the page). */
    var modalHost = function () {
      return Array.prototype.filter.call(doc.querySelectorAll("dialog[open]"), function (d) {
        try { return d.matches(":modal") && d.id !== "o-confirm" && d.id !== "o-search" && !d.hasAttribute("data-askai-stay"); } catch (err) { return false; }
      }).pop() || null;
    };
    var openedIn = null;                         /* the dialog the panel was opened from, closed with it */
    var place = function () {
      var modal = panel.hidden ? null : modalHost();
      if (modal && panel.parentNode !== modal) { modal.appendChild(panel); panel.classList.add("is-in-dialog"); }
      if (!modal && panel.parentNode !== home) { home.insertBefore(panel, homeNext); panel.classList.remove("is-in-dialog"); }
      if (shell) { shell.classList.toggle("has-aipanel", !panel.hidden && !modal); }
      if (scrim) { scrim.hidden = panel.hidden || !!modal || !mqOverlay.matches; }
      fitSidebar();
    };
    var setOpen = function (on) {
      panel.hidden = !on;
      if (!on) { openedIn = null; keep("oustal.askai.side", ""); }
      place();
      doc.querySelectorAll("[data-askai]").forEach(function (b) { b.setAttribute("aria-pressed", on ? "true" : "false"); });
      doc.documentElement.classList.toggle("askai-open", on);      /* hides the header button (see early.js) */
      /* Open in this tab: the next page opens it again, on its own place (it follows the person around). */
      keep("oustal.askai", on ? "open" : "");
    };
    [mqOverlay, mqFold].forEach(function (mq) {
      var again = function () { place(); };
      if (mq.addEventListener) { mq.addEventListener("change", again); } else if (mq.addListener) { mq.addListener(again); }
    });
    /* A dialog opened while the panel is open: the panel moves into it (it would be inert behind it otherwise). */
    if (window.HTMLDialogElement && HTMLDialogElement.prototype.showModal) {
      var showModal = HTMLDialogElement.prototype.showModal;
      HTMLDialogElement.prototype.showModal = function () {
        var out = showModal.apply(this, arguments);
        if (!panel.hidden) { place(); }
        return out;
      };
    }
    askConv = new Conversation(panel, {
      send: function (text) {
        return api("POST", "/api/ask", { scope: scope, text: text, path: location.pathname + location.search, title: doc.title.replace(/ · Oustal$/, "") });
      },
      started: function (res) { askConvId = res.conversation_id; },
      ended: function () { doc.dispatchEvent(new CustomEvent("oustal:changed")); }
    });
    /* The suggestions (core API 1.10) show in the empty panel, and as a row above the message box once the thread
       has messages, so that the page's own prompts stay at hand. */
    var syncChips = function () { if (chips) { chips.hidden = !askConv.log.children.length || !chips.children.length; } };
    if (window.MutationObserver) { new MutationObserver(syncChips).observe(askConv.log, { childList: true }); }
    var drawPrompts = function (list) {
      [[promptBox, "o-suggest"], [chips, "o-chip-prompt"]].forEach(function (pair) {
        var box = pair[0];
        if (!box) { return; }
        box.textContent = "";
        list.forEach(function (p) {
          var b = doc.createElement("button");
          b.type = "button"; b.className = pair[1]; b.textContent = p.label;
          b.setAttribute("data-suggest", ""); b.setAttribute("data-text", p.text || p.label);
          if (p.fill) { b.setAttribute("data-fill", ""); }
          box.appendChild(b);
        });
      });
      panel.setAttribute("data-prompts-for", where);
      syncChips();
    };
    /* The page changed without a reload (a note, a story or a task opened, a filter): its own prompts. The thread
       stays the place's; the context is read from the address when a question is sent. */
    var where = location.pathname + location.search;
    panel.setAttribute("data-prompts-for", where);
    var refreshTimer = null;
    var pageChanged = function () {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(function () {
        var now = location.pathname + location.search;
        if (now === where) { return; }
        where = now;
        fetch("/api/ask/prompts?scope=" + encodeURIComponent(scope) + "&path=" + encodeURIComponent(now), { credentials: "same-origin" })
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(function (d) { if (d && d.prompts && now === where) { drawPrompts(d.prompts); } })
          .catch(function () {});
      }, 60);
    };
    ["pushState", "replaceState"].forEach(function (name) {
      var orig = history[name];
      if (!orig) { return; }
      history[name] = function () { var out = orig.apply(this, arguments); pageChanged(); return out; };
    });
    window.addEventListener("popstate", pageChanged);
    var load = function () {
      if (loaded) { return Promise.resolve(); }
      loaded = true;
      return fetch("/api/ask?scope=" + encodeURIComponent(scope), { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (d) {
        askConvId = d.conversation_id;
        askConv.log.innerHTML = d.html || "";      /* server-rendered messages */
        askConv.empty.hidden = !!(d.html);
        if (d.turn_id) { askConv.follow(d.turn_id, 0); }
        askConv.down(true);
        syncChips();
      }).catch(function () { loaded = false; });
    };
    var open = function () { setOpen(true); load(); askConv.input.focus(); };
    /* Closing gives the focus back to the header button (shown again), in a dialog first if the panel was in one. */
    var close = function () {
      var where = panel.closest("dialog") || doc;
      setOpen(false);
      var back = Array.prototype.filter.call(where.querySelectorAll("[data-askai]"), function (b) { return b.offsetParent !== null; })[0] ||
        Array.prototype.filter.call(doc.querySelectorAll("[data-askai]"), function (b) { return b.offsetParent !== null; })[0];
      if (back) { back.focus(); }
    };
    /* Over the page (a phone, a narrow window): a link in an answer leads to the page itself, the panel stays closed there. */
    panel.addEventListener("click", function (e) {
      var a = e.target.closest("a[href]");
      if (a && askConv.log.contains(a) && (isOverlay() || panel.offsetWidth >= window.innerWidth - 1)) {
        try { sessionStorage.removeItem("oustal.askai"); } catch (err) {}
      }
    });
    doc.addEventListener("click", function (e) {
      var b = e.target.closest("[data-askai]");
      if (!b) { return; }
      e.preventDefault();
      /* Asked from inside a modal dialog (a note, a task) while open beside the page: the panel moves into the dialog. */
      var inDialog = b.closest("dialog");
      if (panel.hidden) { open(); openedIn = inDialog; }
      else if (inDialog && openedIn !== inDialog) { openedIn = inDialog; place(); askConv.input.focus(); }   /* already in it: about this dialog now */
      else { close(); }
    });
    /* The dialog holding the panel closes: opened from that dialog, the panel closes with it (as before); open
       before it, it goes back beside the page. A dialog closed then shown again at once (Notes switching notes) keeps it. */
    doc.addEventListener("close", function (e) {
      if (e.target.tagName !== "DIALOG" || !e.target.contains(panel)) { return; }
      if (e.target.open) { return; }
      if (openedIn === e.target) { setOpen(false); } else { place(); }
    }, true);
    if (scrim) { scrim.addEventListener("click", function () { close(); }); }
    panel.querySelector("[data-ask-close]").addEventListener("click", close);
    panel.querySelector("[data-ask-new]").addEventListener("click", function () {
      if (askConv.turn) { return; }
      api("DELETE", "/api/ask?scope=" + encodeURIComponent(scope)).then(function () {
        askConvId = null; askConv.log.textContent = ""; askConv.empty.hidden = false; syncChips(); askConv.input.focus();
      });
    });
    panel.querySelector("[data-ask-open]").addEventListener("click", function () {
      if (!askConvId) { window.location = "/chat"; return; }
      api("POST", "/api/chat/" + askConvId + "/to-chat", {}).then(function (res) { window.location = res.url; });
    });
    /* Escape closes the panel from inside it, and from anywhere when it covers the page (no dialog open above it). */
    doc.addEventListener("keydown", function (e) {
      if (e.key !== "Escape" || panel.hidden || askConv.slashOpen()) { return; }
      if (panel.contains(doc.activeElement) || (isOverlay() && !modalHost() && !doc.querySelector("dialog[open]"))) { close(); }
    });
    var restore = false;
    try { restore = !!sessionStorage.getItem("oustal.askai") && !!doc.querySelector("[data-askai]"); } catch (err) {}
    /* Not opened again here (a page without the header button, such as the chat a panel was expanded into): the
       classes early.js drew from the first paint go, the rail ("askai-fold") too, or it would keep the sidebar folded
       whatever its button does, until a resize (core 0.6.2). */
    if (restore) { open(); } else { doc.documentElement.classList.remove("askai-open", "askai-fold"); }
    /* Page script API (core API 1.5): an app opens the panel with a question ("Plan my day"). */
    O.askAI = function (text) { open(); load().then(function () { if (text) { askConv.send(text); } }); };
  } else {
    doc.documentElement.classList.remove("askai-open", "askai-fold");   /* no panel on this page */
  }
  window.oustal = O;

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Sidebar: recent chats (rename, delete)                                                                        */
  /* ------------------------------------------------------------------------------------------------------------ */
  var recentMenu = doc.getElementById("o-recent-menu");
  if (recentMenu) {
    var current = null;
    doc.addEventListener("click", function (e) {
      var b = e.target.closest(".o-recent-more");
      if (!b) { return; }
      var row = b.closest("[data-chat-id]");
      current = { id: row.getAttribute("data-chat-id"), title: b.getAttribute("data-chat-title") || "" };
      var del = recentMenu.querySelector("[data-recent-delete]");
      del.action = "/chat/" + current.id + "/delete";
      del.setAttribute("data-confirm-detail", (del.getAttribute("data-detail-tpl") || "").replace("{title}", current.title || texts.newTitle));
    }, true);
    recentMenu.querySelector("[data-recent-rename]").addEventListener("click", function () {
      if (!current) { return; }
      try { recentMenu.hidePopover(); } catch (err) {}
      var dlg = doc.getElementById("o-recent-rename");
      var form = dlg.querySelector("form");
      form.action = "/chat/" + current.id + "/rename";
      var input = form.querySelector("input[name=title]"); input.value = current.title;
      dlg.showModal(); input.focus(); input.select();
    });
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* AI Task: run a command from the library, copy a report, follow a run in progress                              */
  /* ------------------------------------------------------------------------------------------------------------ */
  doc.addEventListener("click", function (e) {
    var b = e.target.closest("[data-run-item]");
    if (!b) { return; }
    e.preventDefault();
    var run = function (confirmed) {
      b.disabled = true;
      api("POST", "/api/ai-task/library/" + b.getAttribute("data-run-item") + "/run", { source: "library", confirmed: confirmed }).then(function (res) {
        b.disabled = false; toast(res.message || "", { link: res.link || undefined });
      }).catch(function (err) { b.disabled = false; toast((err && err.error) || texts.err, { error: true }); });
    };
    if (b.getAttribute("data-confirm-run")) { askConfirm(String(texts.confirmRun || "").replace("{name}", b.getAttribute("data-name")), function () { run(true); }); }
    else { run(false); }
  });
  var copyReport = doc.querySelector("[data-copy-report]");
  if (copyReport) {
    copyReport.addEventListener("click", function () {
      var tpl = doc.querySelector("template[data-report]");
      var text = tpl ? tpl.content.textContent : "";
      var s = copyReport.querySelector("span");
      var done = function () { if (s) { var old = s.textContent; s.textContent = texts.copied; setTimeout(function () { s.textContent = old; }, 1500); } };
      if (navigator.clipboard && navigator.clipboard.writeText) { navigator.clipboard.writeText(text).then(done, done); } else { done(); }
    });
  }
  var runDetail = doc.getElementById("o-rundetail");
  if (runDetail && runDetail.getAttribute("data-live") === "1") {
    var poll = setInterval(function () {
      if (doc.hidden) { return; }
      fetch("/api/ai-task/" + runDetail.getAttribute("data-task") + "/state", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (d) {
        if (!d.live) { clearInterval(poll); window.location.reload(); }
      }).catch(function () {});
    }, 2000);
  }
})();
