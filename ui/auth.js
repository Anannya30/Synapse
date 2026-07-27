(function () {
    "use strict";

    // elements
    const modal = document.getElementById("auth-modal");
    const sheet = document.getElementById("auth-sheet");
    const inner = sheet.querySelector(".sheet-inner");
    const backdrop = document.getElementById("auth-backdrop");
    const closeBtn = document.getElementById("sheet-close");
    const form = document.getElementById("auth-form");
    const emailEl = document.getElementById("email");
    const passEl = document.getElementById("password");
    const confirmEl = document.getElementById("confirm");
    const confirmField = document.getElementById("confirm-field");
    const submitBtn = document.getElementById("submit-btn");
    const submitText = document.getElementById("submit-text");
    const msgEl = document.getElementById("form-msg");
    const modeLabel = document.getElementById("mode-label");
    const toggleText = document.getElementById("toggle-text");
    const toggleBtn = document.getElementById("toggle-mode");

    const openers = [
        document.getElementById("try-now"),
        document.getElementById("nav-login"),
        document.getElementById("nav-signup"),
    ].filter(Boolean);

    let mode = "login";
    let lastFocus = null;
    let busy = false;

    // supabase client
    let sb = null;
    const cfg = window.SYNAPSE_CONFIG || {};
    if (window.supabase && cfg.SUPABASE_URL && !cfg.SUPABASE_URL.includes("YOUR-")) {
        sb = window.supabase.createClient(cfg.SUPABASE_URL, cfg.SUPABASE_ANON_KEY);
    }

    // messages
    function setMsg(text, ok) {
        msgEl.textContent = text || "";
        msgEl.classList.toggle("ok", !!ok);
    }

    // password reveal
    const pwToggles = Array.prototype.slice.call(document.querySelectorAll(".pw-toggle"));

    function setReveal(btn, on) {
        const input = document.getElementById(btn.getAttribute("data-target"));
        if (!input) return;
        input.type = on ? "text" : "password";
        btn.classList.toggle("on", on);
        btn.setAttribute("aria-pressed", String(on));
        btn.setAttribute("aria-label", on ? "Hide password" : "Show password");
    }

    function hideAllReveals() {
        pwToggles.forEach(function (btn) { setReveal(btn, false); });
    }

    pwToggles.forEach(function (btn) {
        btn.addEventListener("click", function () {
            setReveal(btn, btn.getAttribute("aria-pressed") !== "true");
        });
    });

    // mode swap
    function applyMode(next) {
        mode = next;
        const signup = mode === "signup";

        inner.classList.add("swapping");
        setTimeout(function () {
            modeLabel.textContent = signup ? "sign up" : "log in";
            submitText.textContent = signup ? "SIGN UP" : "LOG IN";
            confirmField.hidden = !signup;
            toggleText.textContent = signup ? "already have an account?" : "no account?";
            toggleBtn.textContent = signup ? "log in" : "sign up";
            passEl.setAttribute("autocomplete", signup ? "new-password" : "current-password");
            hideAllReveals();
            setMsg("");
            inner.classList.remove("swapping");
        }, 140);
    }

    // open / close
    function openModal(which) {
        lastFocus = document.activeElement;
        modal.hidden = false;
        void modal.offsetWidth; // reflow so transition runs
        modal.classList.add("open");
        document.body.classList.add("modal-open");
        if (which && which !== mode) applyMode(which);
        setTimeout(function () { emailEl.focus(); }, 260);
    }

    function closeModal() {
        modal.classList.remove("open");
        document.body.classList.remove("modal-open");
        setTimeout(function () {
            modal.hidden = true;
            setMsg("");
            form.reset();
            hideAllReveals();
        }, 380);
        if (lastFocus) lastFocus.focus();
    }

    openers.forEach(function (btn) {
        btn.addEventListener("click", function () {
            openModal(btn.id === "nav-signup" ? "signup" : "login");
        });
    });

    closeBtn.addEventListener("click", closeModal);
    backdrop.addEventListener("click", closeModal);

    toggleBtn.addEventListener("click", function () {
        applyMode(mode === "login" ? "signup" : "login");
    });

    // esc + focus trap
    document.addEventListener("keydown", function (e) {
        if (modal.hidden) return;

        if (e.key === "Escape") {
            closeModal();
            return;
        }

        if (e.key !== "Tab") return;
        const items = sheet.querySelectorAll(
            'button, input, [href], select, textarea, [tabindex]:not([tabindex="-1"])'
        );
        const list = Array.prototype.filter.call(items, function (el) {
            return !el.disabled && el.offsetParent !== null;
        });
        if (!list.length) return;
        const first = list[0];
        const last = list[list.length - 1];

        if (e.shiftKey && document.activeElement === first) {
            e.preventDefault();
            last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
            e.preventDefault();
            first.focus();
        }
    });

    // validation
    function validate() {
        const email = emailEl.value.trim();
        const pass = passEl.value;

        if (!email) return "Email is required.";
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return "Enter a valid email address.";
        if (!pass) return "Password is required.";
        if (pass.length < 6) return "Password must be at least 6 characters.";
        if (mode === "signup") {
            if (!confirmEl.value) return "Please confirm your password.";
            if (confirmEl.value !== pass) return "Passwords do not match.";
        }
        return null;
    }

    // loading state
    function setBusy(on) {
        busy = on;
        submitBtn.disabled = on;
        submitText.textContent = on
            ? "AUTHENTICATING..."
            : mode === "signup" ? "SIGN UP" : "LOG IN";
    }

    // submit
    form.addEventListener("submit", async function (e) {
        e.preventDefault();
        if (busy) return;

        const err = validate();
        if (err) { setMsg(err); return; }

        if (!sb) {
            setMsg("Supabase keys not set in config.js.");
            return;
        }

        setBusy(true);
        setMsg("");

        const creds = { email: emailEl.value.trim(), password: passEl.value };

        try {
            const res = mode === "signup"
                ? await sb.auth.signUp(creds)
                : await sb.auth.signInWithPassword(creds);

            if (res.error) {
                setMsg(res.error.message);
                setBusy(false);
                return;
            }

            const session = res.data && res.data.session;

            // signup with email confirmation on -> no session yet
            if (!session) {
                setMsg("Check your email to confirm your account.", true);
                setBusy(false);
                return;
            }

            localStorage.setItem("synapse_token", session.access_token);
            setMsg("Success. Redirecting...", true);
            window.location.href = "dashboard.html";
        } catch (ex) {
            setMsg("Network error. Please try again.");
            setBusy(false);
        }
    });
})();