(function () {
  "use strict";

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const wordmarkEl = document.getElementById("wordmark-type");
  const taglineEl = document.getElementById("tagline-type");
  const lines = Array.from(document.querySelectorAll("#bootlog .line"));

  // timing
  const WORDMARK_CHAR_MS = 130;
  const TAGLINE_CHAR_MS = 34;
  const BOOT_CHAR_MS = 42;
  const BOOT_LINE_GAP_MS = 340;
  const AFTER_WORDMARK_MS = 260;
  const AFTER_TAGLINE_MS = 420;
  const START_DELAY_MS = 380;

  const WORDMARK = "SYNAPSE";
  const FIRE_INDEX = 3; // the A

  // wordmark typing
  function renderWordmark(count) {
    let html = "";
    for (let i = 0; i < count; i++) {
      const ch = WORDMARK[i];
      html += i === FIRE_INDEX ? '<span class="fire">' + ch + "</span>" : ch;
    }
    wordmarkEl.innerHTML = html;
  }

  function typeWordmark(done) {
    let i = 0;
    (function step() {
      i++;
      renderWordmark(i);
      if (i < WORDMARK.length) setTimeout(step, WORDMARK_CHAR_MS);
      else if (done) done();
    })();
  }

  // tagline typing
  const TAGLINE = "You Ask.  Agents Execute.";

  function typeTagline(done) {
    let i = 0;
    (function step() {
      if (i < TAGLINE.length) {
        taglineEl.textContent += TAGLINE[i++];
        setTimeout(step, TAGLINE_CHAR_MS);
      } else if (done) done();
    })();
  }

  // boot-log typing
  function promptSpan() {
    const s = document.createElement("span");
    s.className = "prompt";
    s.textContent = ">";
    return s;
  }
  function cursorSpan() {
    const c = document.createElement("span");
    c.className = "cursor";
    c.textContent = "_";
    return c;
  }
  function typeBootLine(lineEl, text, done) {
    lineEl.textContent = "";
    lineEl.appendChild(promptSpan());
    const body = document.createTextNode("");
    lineEl.appendChild(body);
    const cursor = cursorSpan();
    lineEl.appendChild(cursor);
    let i = 0;
    (function step() {
      if (i < text.length) {
        body.textContent += text[i++];
        setTimeout(step, BOOT_CHAR_MS);
      } else if (done) done(cursor);
    })();
  }
  function runBootlog() {
    let idx = 0;
    let prevCursor = null;
    (function next() {
      if (idx >= lines.length) return;
      if (prevCursor && prevCursor.parentNode) {
        prevCursor.parentNode.removeChild(prevCursor);
      }
      const el = lines[idx];
      const text = el.getAttribute("data-text") || "";
      typeBootLine(el, text, function (cursor) {
        prevCursor = cursor;
        idx += 1;
        setTimeout(next, BOOT_LINE_GAP_MS);
      });
    })();
  }

  // reduced-motion fallback
  function renderFinalState() {
    renderWordmark(WORDMARK.length);
    taglineEl.textContent = TAGLINE;
    lines.forEach(function (el, k) {
      const text = el.getAttribute("data-text") || "";
      el.textContent = "";
      el.appendChild(promptSpan());
      el.appendChild(document.createTextNode(text));
      if (k === lines.length - 1) el.appendChild(cursorSpan());
    });
  }

  // sequence
  if (reduceMotion) {
    renderFinalState();
  } else {
    setTimeout(function () {
      typeWordmark(function () {
        setTimeout(function () {
          typeTagline(function () {
            setTimeout(runBootlog, AFTER_TAGLINE_MS);
          });
        }, AFTER_WORDMARK_MS);
      });
    }, START_DELAY_MS);
  }

  // mouse-trail
  const canvas = document.getElementById("trail");
  if (!canvas || reduceMotion) return;

  const ctx = canvas.getContext("2d");
  let dpr = Math.min(window.devicePixelRatio || 1, 2);

  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.floor(window.innerWidth * dpr);
    canvas.height = Math.floor(window.innerHeight * dpr);
    canvas.style.width = window.innerWidth + "px";
    canvas.style.height = window.innerHeight + "px";
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resize();
  window.addEventListener("resize", resize);

  const MAX_PARTICLES = 90;
  const particles = [];
  const WHITE = "244, 244, 244";
  const GREEN = "93, 202, 165";
  let lastSpawn = 0;
  const SPAWN_EVERY_MS = 16;

  function spawn(x, y) {
    const size = 2 + Math.floor(Math.random() * 3);
    const green = Math.random() < 0.28;
    particles.push({
      x: x + (Math.random() * 6 - 3),
      y: y + (Math.random() * 6 - 3),
      size: size, life: 1,
      decay: 0.018 + Math.random() * 0.02,
      color: green ? GREEN : WHITE,
    });
    if (particles.length > MAX_PARTICLES) {
      particles.splice(0, particles.length - MAX_PARTICLES);
    }
  }

  window.addEventListener("mousemove", function (e) {
    const now = performance.now();
    if (now - lastSpawn < SPAWN_EVERY_MS) return;
    lastSpawn = now;
    spawn(e.clientX, e.clientY);
  });

  function frame() {
    ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);
    for (let i = particles.length - 1; i >= 0; i--) {
      const p = particles[i];
      p.life -= p.decay;
      if (p.life <= 0) { particles.splice(i, 1); continue; }
      const px = Math.round(p.x);
      const py = Math.round(p.y);
      ctx.fillStyle = "rgba(" + p.color + "," + p.life.toFixed(3) + ")";
      ctx.fillRect(px, py, p.size, p.size);
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
})();