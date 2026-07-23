// api.js — bridge between the UI and the FastAPI backend.
// Attaches the Supabase JWT (stored by auth.js at login) to every request.
(function () {
    "use strict";

    const cfg = window.SYNAPSE_CONFIG || {};
    const BASE = cfg.API_BASE_URL || "http://localhost:8000";
    const TOKEN_KEY = "synapse_token";

    function getToken() {
        return localStorage.getItem(TOKEN_KEY);
    }

    function clearToken() {
        localStorage.removeItem(TOKEN_KEY);
    }

    // Token missing or rejected -> send the user back to log in.
    function requireLogin() {
        clearToken();
        window.location.href = "landing.html";
    }

    // Core request helper: attaches the JWT, handles 401s and error messages.
    async function request(path, options) {
        const token = getToken();
        if (!token) {
            requireLogin();
            throw new Error("Not logged in");
        }

        const opts = options || {};
        const res = await fetch(BASE + path, {
            method: opts.method || "GET",
            headers: {
                "Content-Type": "application/json",
                Authorization: "Bearer " + token,
            },
            body: opts.body ? JSON.stringify(opts.body) : undefined,
        });

        // require_user rejected the token (expired / invalid).
        if (res.status === 401) {
            requireLogin();
            throw new Error("Session expired");
        }

        const data = await res.json().catch(function () { return null; });

        if (!res.ok) {
            // FastAPI returns errors as {"detail": "..."}
            const msg = data && data.detail ? data.detail : "Request failed (" + res.status + ")";
            throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
        }

        return data;
    }

    // Public surface — mirrors the FastAPI routes.
    window.SynapseAPI = {
        isLoggedIn: function () {
            return !!getToken();
        },

        logout: function () {
            clearToken();
            window.location.href = "landing.html";
        },

        createWorkflow: function (task) {
            return request("/workflows", { method: "POST", body: { task: task } });
        },

        getWorkflow: function (id) {
            return request("/workflows/" + id);
        },

        getEvents: function (id) {
            return request("/workflows/" + id + "/events");
        },

        listWorkflows: function () {
            return request("/workflows");
        },
    };
})();