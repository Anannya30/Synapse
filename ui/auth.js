(function () {
    "use strict";

    // elements
    const modal = document.getElementById("auth-modal");
    const sheet = document.getElementById("auth-sheet");
    const inner = sheet.querySelector(".sheet-inner");
    const backdrop = document.getElementById("auth-backdrop");
    const closeBtn = document.getElementById("sheet-close");
    const form = document.getElementById("auth-form");
    const emailField = document.getElementById("email-field");
    const emailEl = document.getElementById("email");
    const passField = document.getElementById("password-field");
    const passLabel = document.getElementById("password-label");
    const passEl = document.getElementById("password");
    const confirmEl = document.getElementById("confirm");
    const confirmField = document.getElementById("confirm-field");
    const forgotRow = document.getElementById("forgot-row");
    const forgotBtn = document.getElementById("forgot-btn");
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

    let mode = "login"; // "login" | "signup" | "forgot" | "reset"
    let lastFocus = null;
    let busy = false;

    const MODE_UI = {
        login: {
            label: "log in",
            submit: "LOG IN",
            busy: "AUTHENTICATING...",
            passLabel: "password",
            passAutocomplete: "current-password",
            showEmail: true,
            showPass: true,
            showConfirm: false,
            showForgot: true,
            toggleText: "no account?",
            toggleBtn: "sign up",
        },
        signup: {
            label: "sign up",
            submit: "SIGN UP",
            busy: "AUTHENTICATING...",
            passLabel: "password",
            passAutocomplete: "new-password",
            showEmail: true,
            showPass: true,
            showConfirm: true,
            showForgot: false,
            toggleText: "already have an account?",
            toggleBtn: "log in",
        },
        forgot: {
            label: "reset password",
            submit: "SEND RESET LINK",
            busy: "SENDING...",
            passLabel: "password",
            passAutocomplete: "current-password",
            showEmail: true,
            showPass: false,
            showConfirm: false,
            showForgot: false,
            toggleText: "remembered it?",
            toggleBtn: "log in",
        },
        reset: {
            label: "new password",
            submit: "UPDATE PASSWORD",
            busy: "UPDATING...",
            passLabel: "new password",
            passAutocomplete: "new-password",
            showEmail: false,
            showPass: true,
            showConfirm: true,
            showForgot: false,
            toggleText: "back to",
            toggleBtn: "log in",
        },
    };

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

    function renderMode(next) {
        mode = next;
        const spec = MODE_UI[mode] || MODE_UI.login;
        modeLabel.textContent = spec.label;
        submitText.textContent = spec.submit;
        if (emailField) emailField.hidden = !spec.showEmail;
        if (passField) passField.hidden = !spec.showPass;
        if (passLabel) passLabel.textContent = spec.passLabel;
        confirmField.hidden = !spec.showConfirm;
        if (forgotRow) forgotRow.hidden = !spec.showForgot;
        toggleText.textContent = spec.toggleText;
        toggleBtn.textContent = spec.toggleBtn;
        passEl.setAttribute("autocomplete", spec.passAutocomplete);
        hideAllReveals();
    }

    // mode swap
    function applyMode(next, immediate) {
        if (immediate) {
            renderMode(next);
            setMsg("");
            return;
        }
        inner.classList.add("swapping");
        setTimeout(function () {
            renderMode(next);
            setMsg("");
            inner.classList.remove("swapping");
        }, 140);
    }

    // open / close
    function openModal(which) {
        lastFocus = document.activeElement;
        if (which && which !== mode) applyMode(which, modal.hidden);
        modal.hidden = false;
        void modal.offsetWidth; // reflow so transition runs
        modal.classList.add("open");
        document.body.classList.add("modal-open");
        setTimeout(function () {
            const target = mode === "reset" ? passEl : emailEl;
            if (target) target.focus();
        }, 260);
    }

    function closeModal() {
        modal.classList.remove("open");
        document.body.classList.remove("modal-open");
        setTimeout(function () {
            modal.hidden = true;
            setMsg("");
            form.reset();
            hideAllReveals();
            renderMode("login");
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
        if (busy) return;
        applyMode(mode === "login" ? "signup" : "login");
    });

    if (forgotBtn) {
        forgotBtn.addEventListener("click", function (e) {
            e.preventDefault();
            if (busy) return;
            applyMode("forgot");
            setTimeout(function () { emailEl.focus(); }, 180);
        });
    }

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

        if (mode !== "reset") {
            if (!email) return "Email is required.";
            if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return "Enter a valid email address.";
        }
        if (mode !== "forgot") {
            if (!pass) return "Password is required.";
            if (pass.length < 6) return "Password must be at least 6 characters.";
        }
        if (mode === "signup" || mode === "reset") {
            if (!confirmEl.value) return "Please confirm your password.";
            if (confirmEl.value !== pass) return "Passwords do not match.";
        }
        return null;
    }

    // loading state
    function setBusy(on) {
        busy = on;
        submitBtn.disabled = on;
        const spec = MODE_UI[mode] || MODE_UI.login;
        submitText.textContent = on ? spec.busy : spec.submit;
    }

    function clearAuthUrlParams() {
        if (window.history && window.history.replaceState) {
            window.history.replaceState(null, "", window.location.pathname);
        }
    }

    // handle Supabase password recovery links & expired-link redirects
    function handleRecoveryFromUrl() {
        const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ""));
        const searchParams = new URLSearchParams(window.location.search);
        const errDesc = hashParams.get("error_description") || searchParams.get("error_description");
        if (errDesc) {
            clearAuthUrlParams();
            openModal("forgot");
            setMsg(errDesc.replace(/\+/g, " "));
            return;
        }
        if (hashParams.get("type") === "recovery" || searchParams.get("type") === "recovery") {
            openModal("reset");
        }
    }

    if (sb) {
        sb.auth.onAuthStateChange(function (event) {
            if (event === "PASSWORD_RECOVERY") {
                clearAuthUrlParams();
                if (modal.hidden || mode !== "reset") {
                    openModal("reset");
                }
            }
        });
    }
    handleRecoveryFromUrl();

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

        const email = emailEl.value.trim();
        const password = passEl.value;

        try {
            if (mode === "forgot") {
                const redirectTo = new URL("landing.html", window.location.href).href;
                const res = await sb.auth.resetPasswordForEmail(email, { redirectTo: redirectTo });
                if (res.error) {
                    setMsg(res.error.message);
                    setBusy(false);
                    return;
                }
                setMsg("Check your email for the password reset link.", true);
                setBusy(false);
                return;
            }

            if (mode === "reset") {
                const res = await sb.auth.updateUser({ password: password });
                if (res.error) {
                    setMsg(res.error.message);
                    setBusy(false);
                    return;
                }
                clearAuthUrlParams();
                const sessRes = await sb.auth.getSession();
                const session = sessRes.data && sessRes.data.session;
                if (session && session.access_token) {
                    localStorage.setItem("synapse_token", session.access_token);
                    setMsg("Password updated. Redirecting...", true);
                    window.location.href = "dashboard.html";
                    return;
                }
                applyMode("login");
                setBusy(false);
                setMsg("Password updated. Please log in.", true);
                return;
            }

            const creds = { email: email, password: password };
            const res = mode === "signup"
                ? await sb.auth.signUp(creds)
                : await sb.auth.signInWithPassword(creds);

            if (res.error) {
                setMsg(res.error.message);
                setBusy(false);
                return;
            }

            const user = res.data && res.data.user;
            if (mode === "signup" && user && Array.isArray(user.identities) && user.identities.length === 0) {
                setMsg("An account with this email already exists. Try logging in.");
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