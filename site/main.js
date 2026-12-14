// The hero's trade session, and the newest release's links.
(() => {
  "use strict";

  const GAMES = {
    gen1: { console: "3DS", top: "Trade Center", sub: "Cable Club",
      todo: "On the 3DS, choose Host in the VC link menu, then go to the Pokémon Center's Trade Center and sit at the table." },
    gen2: { console: "3DS", top: "Time Capsule", sub: "Cable Club",
      todo: "On the 3DS, choose Host in the VC link menu, then sit at the Trade Center table, or the Time Capsule's to trade with Gen 1." },
    gen4: { console: "DS", top: "Union Room", sub: "Trade?",
      todo: "On the DS, go into the Union Room, talk to PokeUDS's trainer and choose Trade." },
    gen5: { console: "DS", top: "Union Room", sub: "Trade?",
      todo: "On the DS, go into the Union Room and wait: PokeUDS calls your DS and asks for a trade." },
    gen6: { console: "3DS", top: "PSS", sub: "Trade",
      todo: "On the 3DS, open the PSS with local wireless on, then ask PokeUDS for a trade, or accept its request." },
    gen7: { console: "3DS", top: "Festival Plaza", sub: "Link Trade",
      todo: "On the 3DS, open the Festival Plaza, then invite PokeUDS to a Link Trade, or accept its invite." },
  };
  const ORDER = Object.keys(GAMES);
  const STATES = ["Ready", "Running", "Running", "Running", "Done"];

  // The pokeldn strip: once closed, it stays closed on this browser.
  const promo = document.querySelector("[data-promo]");
  if (promo) {
    const KEY = "pokeuds-promo-closed";
    try { if (localStorage.getItem(KEY)) promo.hidden = true; } catch (e) { /* storage blocked: keep it shown */ }
    promo.querySelector("[data-promo-close]").addEventListener("click", () => {
      promo.hidden = true;
      try { localStorage.setItem(KEY, "1"); } catch (e) { /* closed for this visit only */ }
    });
  }

  const demo = document.querySelector(".link-demo");
  if (demo) {
    const chips = [...demo.querySelectorAll("[data-game]")];
    const steps = [...demo.querySelectorAll("[data-step]")];
    const pill = demo.querySelector("[data-state]");
    const todo = demo.querySelector("[data-todo]");
    const word = demo.querySelector("[data-console-word]");
    const top = demo.querySelector(".screen-text");
    const sub = demo.querySelector(".screen-sub");
    const label = demo.querySelector(".console-label");
    let game = "gen4", phase = 0, timer = 0, pinned = false;

    const show = () => {
      const g = GAMES[game];
      chips.forEach(c => c.setAttribute("aria-pressed", String(c.dataset.game === game)));
      word.textContent = g.console;
      top.textContent = g.top;
      sub.textContent = g.sub;
      label.textContent = g.console === "DS" ? "Nintendo DS" : "Nintendo 3DS";
      todo.textContent = g.todo;
      demo.dataset.phase = String(phase);
      steps.forEach((s, i) => s.classList.toggle("on", i < phase));
      pill.textContent = STATES[phase];
      pill.className = "pill" + (phase === 4 ? " done" : phase > 0 ? " running" : "");
    };

    const tick = () => {
      phase += 1;
      if (phase > 4) {
        phase = 0;
        if (!pinned) game = ORDER[(ORDER.indexOf(game) + 1) % ORDER.length];
      }
      show();
      timer = setTimeout(tick, phase === 4 ? 3200 : phase === 0 ? 1600 : 1300);
    };

    chips.forEach(c => c.addEventListener("click", () => {
      clearTimeout(timer);
      game = c.dataset.game;
      pinned = true;
      phase = 0;
      show();
      timer = setTimeout(tick, 900);
    }));

    show();
    timer = setTimeout(tick, 1200);
  }

  // The board screen: frames recorded from the firmware's drawing code (oled-frames.js), played 50 ms apart.
  const TICK_MS = 50, SCALE = 4;
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const unpack = async ({ frames, runs }) => {
    const packed = Uint8Array.from(atob(frames), c => c.charCodeAt(0));
    const stream = new Blob([packed]).stream().pipeThrough(new DecompressionStream("gzip"));
    const raw = new Uint8Array(await new Response(stream).arrayBuffer());
    const timeline = [];
    for (let i = 0; i < runs.length; i += 2) for (let n = 0; n < runs[i + 1]; n++) timeline.push(runs[i]);
    return { raw, timeline };
  };

  const player = async (figure, data) => {
    const { raw, timeline } = await unpack(data);
    const canvas = figure.querySelector("canvas");
    const ctx = canvas.getContext("2d");
    const chips = [...figure.querySelectorAll("[data-at]")];
    let tick = 0, last = 0, visible = false, shown = -1;

    const draw = () => {
      const frame = timeline[tick];
      if (frame === shown) return;
      shown = frame;
      const base = frame * 1024;
      ctx.fillStyle = "#050608";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.fillStyle = "#d8ecff";
      for (let y = 0; y < 64; y++) {
        const row = base + 128 * (y >> 3), bit = 1 << (y & 7);
        for (let x = 0; x < 128; x++) if (raw[row + x] & bit) ctx.fillRect(x * SCALE, y * SCALE, SCALE - 0.6, SCALE - 0.6);
      }
      const at = tick * TICK_MS;
      let current = chips[0];
      chips.forEach(c => { if (Number(c.dataset.at) <= at) current = c; });
      chips.forEach(c => c.setAttribute("aria-pressed", String(c === current)));
    };

    const loop = now => {
      if (visible && !still && now - last >= TICK_MS) {
        last = now;
        tick = (tick + 1) % timeline.length;
        draw();
      }
      requestAnimationFrame(loop);
    };

    chips.forEach(c => c.addEventListener("click", () => {
      tick = Math.min(timeline.length - 1, Math.round(Number(c.dataset.at) / TICK_MS));
      draw();
    }));
    new IntersectionObserver(entries => { visible = entries[0].isIntersecting; }).observe(canvas);
    draw();
    requestAnimationFrame(loop);
  };

  if (window.OLED_FRAMES && "DecompressionStream" in window) {
    document.querySelectorAll("[data-oled]").forEach(figure => {
      const data = window.OLED_FRAMES[figure.dataset.oled];
      if (data) player(figure, data).catch(() => {});
    });
  }

  // Release links: the newest published release (PokeUDS's are pre-releases, so /releases/latest does not find them).
  const REPO = "Gr3nSkyDragon/PokeUDS";
  fetch(`https://api.github.com/repos/${REPO}/releases?per_page=5`, { headers: { Accept: "application/vnd.github+json" } })
    .then(r => (r.ok ? r.json() : Promise.reject(r.status)))
    .then(list => {
      const rel = list.find(r => !r.draft);
      if (!rel) return;
      const version = rel.tag_name.replace(/^v/, "");
      const assets = Object.fromEntries(rel.assets.map(a => [a.name, a.browser_download_url]));
      document.querySelectorAll("[data-asset]").forEach(a => {
        const url = assets[a.dataset.asset];
        if (url) a.href = url;
      });
      document.querySelectorAll("[data-version]").forEach(e => { e.textContent = `Version ${version}`; });
      document.querySelectorAll("[data-version-short]").forEach(e => { e.textContent = version; });
      document.querySelectorAll("[data-release-link]").forEach(e => { e.href = rel.html_url; });
      const when = new Date(rel.published_at || rel.created_at);
      if (!isNaN(when)) {
        const text = when.toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric" });
        document.querySelectorAll("[data-date]").forEach(e => { e.textContent = text; });
      }
    })
    .catch(() => { /* keep the links written into the page */ });
})();
