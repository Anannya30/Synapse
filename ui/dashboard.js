(function () {
    "use strict";

    // flip to false to use the real API

    const cfg = window.SYNAPSE_CONFIG || {};
    const API = (cfg.API_BASE_URL || "http://localhost:8000").replace(/\/+$/, "");
    const POLL_MS = 2500;

    // elements
    const input = document.getElementById("task-input");
    const promptBox = document.getElementById("prompt-box");
    const runBtn = document.getElementById("run-btn");
    const runText = document.getElementById("run-text");
    const planErr = document.getElementById("plan-error");
    const statusEl = document.getElementById("run-status");
    const statusText = document.getElementById("status-text");
    const chain = document.getElementById("chain");
    const logWrap = document.getElementById("log-wrap");
    const logToggle = document.getElementById("log-toggle");
    const logBody = document.getElementById("log-body");
    const live = document.getElementById("live-region");
    const histModal = document.getElementById("history-modal");
    const histPanel = document.getElementById("history");
    const histList = document.getElementById("history-list");
    const histScrim = document.getElementById("history-scrim");

    let timer = null;
    let busy = false;
    let lastSteps = {};   // step_id -> status, to avoid re-render
    let lastEventCount = 0;

    // auth
    function token() { return localStorage.getItem("synapse_token"); }

    function detailText(d) {
        if (!d) return "";
        if (typeof d === "string") return d;
        if (Array.isArray(d)) {
            const msgs = d
                .map(function (item) { return item && item.msg; })
                .filter(function (msg) { return typeof msg === "string"; });
            if (msgs.length) return msgs.join("; ");
        }
        return JSON.stringify(d);
    }

    function outputText(out) {
        if (!out) return "";
        if (typeof out === "string") return out;
        if (typeof out.structuredContent?.fileText === "string") {
            return out.structuredContent.fileText || "(empty file)";
        }
        if (Array.isArray(out.content)) {
            const embedded = out.content.filter(block => typeof block?.resource?.text === "string");
            if (embedded.length) return embedded.map(block => block.resource.text || "(empty file)").join("\n");
            const parts = out.content
                .map(function (block) { return block && block.text; })
                .filter(function (text) { return typeof text === "string"; });
            if (parts.length) return parts.join("\n");
        }
        return JSON.stringify(out, null, 2);
    }

    function requireAuth() {
        if (!token()) { window.location.href = "landing.html"; return false; }
        return true;
    }

    function logout() {
        localStorage.removeItem("synapse_token");
        window.location.href = "landing.html";
    }

    // show email from stored jwt
    function showEmail() {
        const t = token();
        if (!t) return;
        try {
            const payload = JSON.parse(atob(t.split(".")[1]));
            console.log(payload.email || "");
        } catch (e) { /* ignore */ }
    }

    // fetch wrapper
    async function api(path, opts) {
        const o = opts || {};
        o.headers = Object.assign({ "Content-Type": "application/json" },
            o.headers || {}, { Authorization: "Bearer " + token() });
        const res = await fetch(API + path, o);
        if (res.status === 401) { logout(); throw new Error("unauthorized"); }
        return res;
    }

    // textarea autogrow
    function grow() {
        input.style.height = "auto";
        input.style.height = input.scrollHeight + "px";
    }
    input.addEventListener("input", grow);
    input.addEventListener("focus", function () { promptBox.classList.add("focused"); });
    input.addEventListener("blur", function () { promptBox.classList.remove("focused"); });

    // status line
    function setStatus(text, kind, pulsing) {
        statusEl.hidden = false;
        statusText.textContent = text;
        statusEl.classList.toggle("done", kind === "done");
        statusEl.classList.toggle("fail", kind === "fail");
        statusEl.classList.toggle("live", !!pulsing);
        live.textContent = text;
    }

    function setBusy(on) {
        busy = on;
        runBtn.disabled = on;
        runText.textContent = on ? "RUNNING" : "RUN";
    }

    // step rendering — only touch cards whose status changed
    function renderSteps(steps) {
        const seen = {};
        steps.forEach(function (s, i) {
            seen[s.step_id] = true;
            const status = (s.status || "PENDING").toLowerCase();
            const prev = lastSteps[s.step_id];

            let card = document.getElementById("step-" + s.step_id);

            if (!card) {
                card = document.createElement("div");
                card.id = "step-" + s.step_id;
                card.style.animationDelay = (i * 120) + "ms";
                chain.appendChild(card);

                const conn = document.createElement("div");
                conn.id = "conn-" + s.step_id;
                conn.className = "conn dashed";
                chain.appendChild(conn);
            }

            if (prev === status && card.dataset.built === "1") return;

            card.className = "step " + status;
            card.dataset.built = "1";
            card.innerHTML = "";

            const row = document.createElement("div");
            row.className = "step-row";

            const dot = document.createElement("span");
            dot.className = "dot";

            const tool = document.createElement("span");
            tool.className = "tool";
            tool.textContent = s.tool_name || s.step_id;

            const lab = document.createElement("span");
            lab.className = "st-label";
            lab.textContent =
                status === "succeeded" ? "\u2713 succeeded"
                    : status === "running" ? "running"
                        : status === "failed" ? "\u2715 failed"
                            : status === "awaiting_approval" ? "awaiting approval"
                            : status === "uncertain" ? "outcome unknown" : "queued";

            row.appendChild(dot); row.appendChild(tool); row.appendChild(lab);
            card.appendChild(row);

            if (s.tool_args && Object.keys(s.tool_args).length) {
                const a = document.createElement("div");
                a.className = "args";
                a.textContent = JSON.stringify(s.tool_args);
                card.appendChild(a);
            }
            if (status === "succeeded" && s.output) {
                const text = outputText(s.output);
                if (text) {
                    const o = document.createElement("div");
                    o.className = "step-output";
                    o.textContent = text;
                    card.appendChild(o);
                }
            }

            if (status === "failed" && s.error) {
                const e = document.createElement("div");
                e.className = "step-err";
                e.textContent = s.error;
                card.appendChild(e);
            }

            lastSteps[s.step_id] = status;
        });

        // connectors: solid+pulse only after a succeeded step
        steps.forEach(function (s, i) {
            const conn = document.getElementById("conn-" + s.step_id);
            if (!conn) return;
            const isLast = i === steps.length - 1;
            if (isLast) { conn.style.display = "none"; return; }
            conn.style.display = "";
            const done = (s.status || "").toUpperCase() === "SUCCEEDED";
            conn.className = "conn " + (done ? "solid" : "dashed");
        });
    }

    // events
    function renderEvents(events) {
        if (!events.length) return;
        logWrap.hidden = false;
        if (events.length === lastEventCount) return;

        logBody.innerHTML = "";
        events.forEach(function (ev) {
            const line = document.createElement("div");
            const t = ev.event_type || "";
            line.className = "log-line " +
                (t.indexOf("SUCCEEDED") > -1 ? "ok"
                    : t.indexOf("FAILED") > -1 ? "bad"
                        : t.indexOf("STARTED") > -1 ? "run" : "");

            const time = document.createElement("span");
            time.className = "lt";
            const d = ev.created_at ? new Date(ev.created_at) : new Date();
            time.textContent = d.toLocaleTimeString([], { hour12: false });

            const body = document.createElement("span");
            body.className = "le";
            body.textContent = t + (ev.step_id ? "  " + ev.step_id : "");

            line.appendChild(time); line.appendChild(body);
            logBody.appendChild(line);
        });
        lastEventCount = events.length;
    }

    logToggle.addEventListener("click", function () {
        const open = logBody.hidden;
        logBody.hidden = !open;
        logToggle.classList.toggle("open", open);
        logToggle.setAttribute("aria-expanded", String(open));
    });


    async function fetchHistory() {
        try {
            const res = await api("/workflows");
            if (!res.ok) return [];
            return await res.json();
        } catch (e) {
            return [];
        }
    }

    async function renderHistory() {
        const list = await fetchHistory();
        histList.innerHTML = "";
        if (!list.length) {
            const p = document.createElement("p");
            p.className = "hist-empty";
            p.textContent = "no runs yet";
            histList.appendChild(p);
            return;
        }
        list.forEach(function (r) {
            const wrap = document.createElement("div");
            wrap.className = "hist-item-wrap";

            const b = document.createElement("button");
            b.className = "hist-item";
            b.type = "button";

            const d = document.createElement("span");
            const st = (r.status || "PENDING").toLowerCase();
            d.className = "dot";
            if (st === "completed") d.style.background = "#5dcaa5";
            else if (st === "failed") d.style.background = "#e24b4a";
            else d.style.background = "#454545";

            const t = document.createElement("span");
            t.className = "htext";
            t.textContent = r.task || "(untitled run)";

            const open = document.createElement("span");
            open.className = "hist-open";
            open.textContent = "view \u2192";

            b.appendChild(d); b.appendChild(t); b.appendChild(open);
            b.addEventListener("click", function () { openRun(r); });
            wrap.appendChild(b);

            const meta = document.createElement("div");
            meta.className = "hist-meta";
            const bits = [st];
            if (r.created_at) {
                bits.push(new Date(r.created_at).toLocaleString([], {
                    month: "short", day: "numeric",
                    hour: "2-digit", minute: "2-digit", hour12: false
                }));
            }
            meta.textContent = bits.join("  \u00b7  ");
            wrap.appendChild(meta);

            histList.appendChild(wrap);
        });
    }
    async function openRun(run) {
        closeHistory();
        resetView();
        input.value = run.task || "";
        grow();

        try {
            const [wRes, eRes] = await Promise.all([
                api("/workflows/" + run.workflow_id),
                api("/workflows/" + run.workflow_id + "/events"),
            ]);
            const w = wRes.ok ? await wRes.json() : null;
            const events = eRes.ok ? await eRes.json() : [];

            if (!w) { planErr.textContent = "Could not load that run."; return; }

            renderSteps(w.steps || []);
            renderEvents(events);

            if (events.length) {
                logWrap.hidden = false;
                logBody.hidden = false;
                logToggle.classList.add("open");
                logToggle.setAttribute("aria-expanded", "true");
            }

            const s = (w.status || "").toUpperCase();
            setStatus(
                s === "COMPLETED" ? "COMPLETED" : s === "FAILED" ? "FAILED" : "QUEUED",
                s === "COMPLETED" ? "done" : s === "FAILED" ? "fail" : "",
                false
            );
        } catch (e) {
            planErr.textContent = "Could not load that run.";
        }
    }
    function openHistory() {
        renderHistory();
        histModal.hidden = false;
        void histModal.offsetWidth;
        histModal.classList.add("open");
        document.body.classList.add("modal-open");
    }
    function closeHistory() {
        histModal.classList.remove("open");
        document.body.classList.remove("modal-open");
        setTimeout(function () { histModal.hidden = true; }, 340);
    }
    document.getElementById("history-toggle").addEventListener("click", openHistory);
    document.getElementById("history-close").addEventListener("click", closeHistory);
    histScrim.addEventListener("click", closeHistory);
    document.getElementById("logout").addEventListener("click", logout);

    document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && !histModal.hidden) closeHistory();
    });

    function resetView() {
        if (timer) { clearInterval(timer); timer = null; }
        chain.innerHTML = "";
        logBody.innerHTML = "";
        logWrap.hidden = true;
        logBody.hidden = true;
        logToggle.classList.remove("open");
        statusEl.hidden = true;
        statusEl.className = "run-status";
        planErr.textContent = "";
        lastSteps = {};
        lastEventCount = 0;
    }
    //real api
    async function realRun(task) {
        let id;
        try {
            const res = await api("/workflows", {
                method: "POST",
                body: JSON.stringify({ task: task }),
            });

            if (res.status === 422) {
                const b = await res.json().catch(function () { return {}; });
                planErr.textContent = detailText(b.detail) || "Could not generate a valid plan.";
                setBusy(false);
                statusEl.hidden = true;
                return;
            }
            if (!res.ok) {
                const b = await res.json().catch(function () { return {}; });
                planErr.textContent = detailText(b.detail) || ("Request failed (" + res.status + ")");
                setBusy(false);
                statusEl.hidden = true;
                return;
            }

            const data = await res.json();
            id = data.workflow_id;
        } catch (e) {
            planErr.textContent = "Network error. Is the API running?";
            setBusy(false);
            statusEl.hidden = true;
            return;
        }

        setStatus("QUEUED \u00b7 waiting for worker", "", true);
        poll(id);
        timer = setInterval(function () { poll(id); }, POLL_MS);
    }

    async function poll(id) {
        try {
            const [wRes, eRes] = await Promise.all([
                api("/workflows/" + id),
                api("/workflows/" + id + "/events"),
            ]);
            if (!wRes.ok) {
                if (wRes.status >= 400 && wRes.status < 500) {
                    const b = await wRes.json().catch(function () { return {}; });
                    planErr.textContent = detailText(b.detail) || "This run could not be loaded.";
                    setStatus("FAILED", "fail", false);
                    stop();
                }
                return;
            }

            const w = await wRes.json();
            const events = eRes.ok ? await eRes.json() : [];

            dropReconnect();
            renderSteps(w.steps || []);
            renderEvents(events);

            const steps = w.steps || [];
            const done = steps.filter(function (s) {
                return (s.status || "").toUpperCase() === "SUCCEEDED";
            }).length;
            const running = steps.some(function (s) {
                return (s.status || "").toUpperCase() === "RUNNING";
            });

            const source = steps.some(step => (step.tool_name || "").startsWith("github::")) ? "GitHub " : "";
            const ws = (w.status || "").toUpperCase();

            if (ws === "COMPLETED") {
                setStatus(source + "COMPLETED", "done", false);
                stop();
            } else if (ws === "FAILED") {
                setStatus("FAILED", "fail", false);
                stop();
            } else if (ws === "UNCERTAIN" || steps.some(step => step.status === "UNCERTAIN")) {
                setStatus("GitHub outcome unknown. Inspect GitHub before taking action.", "fail", false);
                stop();
            } else if (steps.some(step => step.status === "AWAITING_APPROVAL")) {
                setStatus("GitHub approval required", "", false);
            } else if (running || done > 0) {
                setStatus(source + "EXECUTING \u00b7 " + (done + (running ? 1 : 0)) + " of " + steps.length, "", true);
            } else {
                setStatus("QUEUED \u00b7 waiting for worker", "", true);
            }
        } catch (e) {
            showReconnect();
        }
    }

    function stop() {
        if (timer) { clearInterval(timer); timer = null; }
        setBusy(false);
        renderHistory();
    }

    function showReconnect() {
        if (document.getElementById("recon")) return;
        const p = document.createElement("p");
        p.id = "recon";
        p.className = "reconnect";
        p.textContent = "reconnecting...";
        chain.parentNode.insertBefore(p, chain.nextSibling);
    }
    function dropReconnect() {
        const p = document.getElementById("recon");
        if (p) p.remove();
    }

    // submit
    function submit() {
        if (busy) return;
        const task = input.value.trim();
        planErr.textContent = "";
        if (!task) { input.focus(); return; }

        resetView();
        setBusy(true);
        setStatus("PLANNING", "", true);
        realRun(task);
    }

    runBtn.addEventListener("click", submit);
    input.addEventListener("keydown", function (e) {
        if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); submit(); }
    });

    // Only the authenticated status endpoint can confirm a connection.
    async function initGitHub() {
        const label = document.getElementById("github-status");
        const action = document.getElementById("github-action");
        const error = document.getElementById("github-error");
        const options = document.getElementById("github-options");
        const selection = document.getElementById("github-installation");
        const base = "/integrations/github/";
        let active = false;
        const url = new URL(window.location.href);
        if (url.searchParams.has("github")) {
            if (url.searchParams.get("github") === "failed") {
                error.textContent = "Connection failed. Retry, or enter an installation ID if you have several.";
            }
            url.searchParams.delete("github");
            history.replaceState(null, "", url);
        }

        async function refresh() {
            action.disabled = true;
            try {
                const response = await api(base + "status", { cache: "no-store" });
                if (!response.ok) throw new Error();
                const data = await response.json();
                active = data.status === "active";
                label.textContent = active ? "Connected as @" + data.username :
                    !data.configured ? "App not configured" :
                    data.status === "pending" ? "Connection pending" :
                    data.status === "error" ? "Needs reconnection" : "Disconnected";
                action.textContent = active ? "Disconnect" :
                    data.status === "disconnected" ? "Connect GitHub" : "Reconnect";
                action.disabled = !data.configured && !active;
                options.hidden = active || !data.configured;
                action.onclick = change;
                if (active) {
                    try {
                        const tools = await api(base + "tools", { cache: "no-store" });
                        const info = await tools.json();
                        if (!tools.ok) error.textContent = info.detail || "GitHub tools unavailable";
                        else if (info.length <= 1) error.textContent = "Check repository selection and GitHub App read permissions.";
                    } catch {
                        error.textContent = "Could not verify GitHub access. Retry later.";
                    }
                }
            } catch {
                label.textContent = "Status unavailable";
                action.disabled = false;
                action.textContent = "Retry";
                action.onclick = refresh;
            }
        }

        async function change() {
            if (!active && !selection.checkValidity()) {
                options.open = true;
                selection.reportValidity();
                return;
            }
            action.disabled = true;
            error.textContent = "";
            label.textContent = active ? "Disconnecting…" : "Opening GitHub…";
            try {
                const request = { method: "POST", credentials: "include" };
                if (!active && selection.value) {
                    request.body = JSON.stringify({ installation_id: selection.value });
                }
                const response = await api(base + (active ? "disconnect" : "connect"), request);
                if (!response.ok) throw new Error();
                if (!active) {
                    const target = new URL((await response.json()).authorization_url);
                    if (target.origin !== "https://github.com" || target.pathname !== "/login/oauth/authorize") {
                        throw new Error();
                    }
                    window.location.assign(target.href);
                    return;
                }
                selection.value = "";
            } catch {
                error.textContent = "Could not update GitHub. Check your connection and retry.";
            }
            await refresh();
        }
        window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
        await refresh();
    }

    function initApprovals() {
        const panel = document.getElementById("approvals");
        const message = document.getElementById("approval-message");
        let busy = false;
        let previous = "";
        function add(parent, tag, value) {
            const el = document.createElement(tag);
            el.textContent = value;
            parent.appendChild(el);
            return el;
        }
        async function decide(item, action, card) {
            if (busy) return;
            busy = true;
            card.querySelectorAll("button").forEach(b => { b.disabled = true; });
            try {
                const r = await api("/approvals/" + item.id + "/" + action, {method:"POST"});
                message.textContent = r.ok ? "Decision recorded." : "Decision unavailable. Check the current status.";
                renderHistory();
            } catch {
                message.textContent = "Decision unconfirmed. Check the current status before trying again.";
            } finally {
                previous = "";
                busy = false;
                refresh();
            }
        }
        async function refresh() {
            if (busy || document.hidden) return;
            busy = true;
            try {
                const r = await api("/approvals", {cache:"no-store"});
                if (!r.ok) throw new Error();
                const items = await r.json();
                const snapshot = JSON.stringify(items);
                if (previous === snapshot) return;
                panel.replaceChildren();
                if (items.length) add(panel, "h3", "GitHub approvals");
                for (const item of items) {
                    const args = item.arguments || {};
                    const active = item.status === "PENDING";
                    const card = add(panel, "details", "");
                    card.open = active || item.execution === "UNCERTAIN";
                    const state = item.execution === "READY" ? item.status : item.status + " / " + item.execution;
                    add(card, "summary", state + " ? " + item.repository + " ? " + (args.method || "issue") + (args.issue_number ? " #" + args.issue_number : ""));
                    add(card, "p", "Workflow " + item.workflow_id + " ? Step " + item.step_id);
                    add(card, "p", "Operation " + item.id + " ? Expires " + new Date(item.expires_at).toLocaleString());
                    add(card, "pre", JSON.stringify(args, null, 2));
                    if (item.execution === "UNCERTAIN") add(card, "strong", "Outcome unknown. Inspect GitHub manually. Do not retry.");
                    if (active && item.arguments) {
                        for (const action of ["approve","reject"]) {
                            const b = add(card, "button", action === "approve" ? "Approve" : "Reject");
                            b.type = "button";
                            b.onclick = () => decide(item, action, card);
                        }
                    }
                }
                previous = snapshot;
            } catch {
                message.textContent = "Could not refresh GitHub approvals.";
            } finally { busy = false; }
        }
        refresh();
        setInterval(refresh, 5000);
    }

    // init
    if (requireAuth()) {
        showEmail();
        initGitHub();
        initApprovals();
        renderHistory();
        grow();
        input.focus();
    }
})();