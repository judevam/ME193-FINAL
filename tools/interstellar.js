/* CLARS mission control: the "Interstellar" dressing, shared by every page. One script, no dependencies.
     - Gargantua: a black hole with a lensed accretion disk, slowly shimmering, behind the starfield
     - Endurance: a ring of modules turning in the header
     - CLARS: a little animated walker in the corner (click it to make it stop or walk; the x hides it)
     - a quiet footer with TARS-style settings and a rotating line
   Everything is decoration: pointer-events are off except for the CLARS widget, and prefers-reduced-motion freezes it. */
(function () {
  if (window.__interstellar) return;
  window.__interstellar = true;
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const css = `
  #gargantua{position:fixed;inset:0;z-index:0;pointer-events:none}
  #endurance{width:46px;height:46px;flex:none;filter:drop-shadow(0 0 6px rgba(127,214,255,.25))}
  #endurance .spin{transform-origin:50% 50%;animation:endspin 40s linear infinite}
  @keyframes endspin{to{transform:rotate(360deg)}}
  #isfoot{position:fixed;left:14px;bottom:8px;z-index:2;pointer-events:none;font:10px/1.5 var(--mono,monospace);letter-spacing:.2em;
    text-transform:uppercase;color:#46525f;text-shadow:0 0 6px #000}
  #isfoot b{color:#6f7d8c;font-weight:500}
  #isfoot .q{display:block;letter-spacing:.12em;text-transform:none;font-style:italic;color:#56626f;transition:opacity .8s}
  #clarsbox{position:fixed;right:16px;bottom:12px;z-index:6;width:168px;border:1px solid #2e3640;border-radius:3px;
    background:linear-gradient(180deg,rgba(27,32,39,.92),rgba(12,15,19,.92));box-shadow:0 0 22px rgba(0,0,0,.6);cursor:pointer;user-select:none}
  #clarsbox .cap{display:flex;justify-content:space-between;padding:3px 8px;font:9px var(--mono,monospace);letter-spacing:.3em;color:#ffb454;
    border-bottom:1px solid #2e3640;text-transform:uppercase}
  #clarsbox .cap i{font-style:normal;color:#6f7d8c;cursor:pointer;letter-spacing:0;padding:0 2px}
  #clarsbox .cap i:hover{color:#ff5c5c}
  #clarsbox svg{display:block;width:100%;height:auto}
  #clarsbox .say{position:absolute;right:8px;bottom:100%;margin-bottom:8px;max-width:210px;padding:5px 9px;border:1px solid #434e5b;border-radius:3px;
    background:#0b0f14;color:#c9d3dd;font:11px/1.35 var(--mono,monospace);opacity:0;transform:translateY(4px);transition:opacity .35s,transform .35s;pointer-events:none}
  #clarsbox .say.on{opacity:1;transform:none}
  #clarsbox .say:after{content:"";position:absolute;right:26px;top:100%;border:5px solid transparent;border-top-color:#434e5b}
  #clarsbox.mini{width:auto}#clarsbox.mini svg,#clarsbox.mini .say{display:none}
  .cb .bob{animation:cbob .5s ease-in-out infinite}
  .cb .legL{transform-box:fill-box;transform-origin:50% 12%;animation:cswL .5s ease-in-out infinite}
  .cb .legR{transform-box:fill-box;transform-origin:50% 12%;animation:cswR .5s ease-in-out infinite}
  .cb .ground{animation:cground .5s linear infinite}
  .cb.idle .bob,.cb.idle .legL,.cb.idle .legR,.cb.idle .ground{animation-play-state:paused}
  .cb .bob{animation-duration:.5s}
  .cb .eyes{transform-box:fill-box;transform-origin:50% 50%;animation:cblink 5s infinite}
  .cb .star{animation:ctw 3s ease-in-out infinite}
  @keyframes cbob{50%{transform:translateY(-3px)}}
  @keyframes cswL{0%,100%{transform:rotate(-16deg)}50%{transform:rotate(16deg)}}
  @keyframes cswR{0%,100%{transform:rotate(16deg)}50%{transform:rotate(-16deg)}}
  @keyframes cground{to{stroke-dashoffset:-28}}
  @keyframes cblink{0%,93%,100%{transform:scaleY(1)}96%{transform:scaleY(.1)}}
  @keyframes ctw{50%{opacity:.25}}
  @media (prefers-reduced-motion:reduce){.cb *,#endurance .spin{animation:none!important}}
  @media (max-width:700px){#clarsbox{width:120px}#isfoot{display:none}}
  `;
  const style = document.createElement("style");
  style.textContent = css;
  document.head.appendChild(style);

  /* ---------- Gargantua ---------- */
  const g = document.createElement("canvas");
  g.id = "gargantua";
  const anchor = document.getElementById("stars");
  document.body.insertBefore(g, anchor || document.body.firstChild);
  const gx = g.getContext("2d");
  function sizeG() { g.width = innerWidth; g.height = innerHeight; }
  addEventListener("resize", sizeG); sizeG();
  function halfDisk(R, t, front) {
    gx.save();
    gx.beginPath();
    gx.rect(-R * 4, front ? 0 : -R * 4, R * 8, R * 4);   // only the lower (front) or upper (back) half
    gx.clip();
    gx.scale(1, 0.2);
    const gr = gx.createRadialGradient(0, 0, 0, 0, 0, R * 2.9), k = 1.04 / 2.9;
    gr.addColorStop(0, "rgba(0,0,0,0)");
    gr.addColorStop(k, "rgba(255,240,215,0)");
    gr.addColorStop(k + .035, "rgba(255,240,210,.95)");
    gr.addColorStop(k + .12, "rgba(255,170,70,.55)");
    gr.addColorStop(.62, "rgba(190,80,15,.22)");
    gr.addColorStop(1, "rgba(90,30,0,0)");
    gx.fillStyle = gr;
    gx.beginPath(); gx.arc(0, 0, R * 2.9, 0, 6.2832); gx.fill();
    gx.lineWidth = R * 0.012;                                  // thin swirling streaks so the disk looks like it turns
    for (let i = 0; i < 16; i++) {
      const r = R * (1.15 + i * 0.1), a = 0.1 + 0.16 * (0.5 + 0.5 * Math.sin(t / 700 + i * 1.7));
      gx.strokeStyle = `rgba(255,${180 + (i * 4) % 60},${90 + (i * 9) % 70},${a})`;
      gx.beginPath(); gx.arc(0, 0, r, 0, 6.2832); gx.stroke();
    }
    gx.restore();
  }
  let lastG = 0;
  function drawG(t) {
    if (!still && t - lastG < 45) { requestAnimationFrame(drawG); return; }
    lastG = t;
    const W = g.width, H = g.height, R = Math.max(70, Math.min(W, H) * 0.15);
    gx.clearRect(0, 0, W, H);
    gx.save();
    gx.globalAlpha = 0.5;
    gx.translate(W * 0.84, H * 0.8);
    gx.rotate(-0.12);
    const halo = gx.createRadialGradient(0, 0, R * .98, 0, 0, R * 1.5);     // the light bent over the top and under the bottom
    halo.addColorStop(0, "rgba(255,225,170,.85)"); halo.addColorStop(.18, "rgba(255,150,60,.35)"); halo.addColorStop(1, "rgba(255,120,30,0)");
    gx.fillStyle = halo; gx.beginPath(); gx.arc(0, 0, R * 1.5, 0, 6.2832); gx.fill();
    halfDisk(R, t, false);
    gx.fillStyle = "#000"; gx.beginPath(); gx.arc(0, 0, R, 0, 6.2832); gx.fill();   // the shadow
    halfDisk(R, t, true);
    gx.restore();
    if (!still) requestAnimationFrame(drawG);
  }
  requestAnimationFrame(drawG);

  /* ---------- Endurance ring in the header ---------- */
  const hdr = document.querySelector("header");
  if (hdr) {
    let mods = "";
    for (let i = 0; i < 12; i++) {
      const a = i * 30;
      mods += `<g transform="rotate(${a} 23 23)"><rect x="20.2" y="2.2" width="5.6" height="6.4" rx="1" fill="#c9d3dd" stroke="#434e5b" stroke-width=".6"/><rect x="21.8" y="3.6" width="2.4" height="1.4" fill="#7fd6ff"/></g>`;
    }
    const wrap = document.createElement("div");
    wrap.title = "Endurance";
    wrap.innerHTML = `<svg id="endurance" viewBox="0 0 46 46"><circle cx="23" cy="23" r="14.5" fill="none" stroke="#2e3640" stroke-width="1"/>
      <g class="spin"><circle cx="23" cy="23" r="17" fill="none" stroke="#434e5b" stroke-width="1.2"/>${mods}</g>
      <circle cx="23" cy="23" r="4" fill="#12161b" stroke="#ffb454" stroke-width="1"/></svg>`;
    const sp = hdr.querySelector(".spacer");
    hdr.insertBefore(wrap, sp || hdr.children[1] || null);
  }

  /* ---------- footer ---------- */
  const quotes = [
    "Do not go gentle into that good night.",
    "We used to look up at the sky and wonder at our place in the stars.",
    "Love is the one thing that transcends time and space.",
    "Humor setting: 75 percent. Honesty: 90 percent.",
    "Absolute honesty isn't always the most diplomatic nor the safest form of communication.",
    "It's not possible. No, it's necessary.",
    "Newton's third law: the only way humans have figured out to move forward is to leave something behind."
  ];
  const foot = document.createElement("div");
  foot.id = "isfoot";
  foot.innerHTML = `<b>Endurance</b> &middot; Lazarus programme &middot; humor 75% &middot; honesty 90%<span class="q"></span>`;
  document.body.appendChild(foot);
  const qEl = foot.querySelector(".q");
  let qi = Math.floor(Math.random() * quotes.length);
  function nextQuote() { qEl.style.opacity = 0; setTimeout(() => { qEl.textContent = quotes[qi++ % quotes.length]; qEl.style.opacity = 1; }, 800); }
  nextQuote(); setInterval(nextQuote, 14000);

  /* ---------- the little CLARS ---------- */
  const lines = [
    "Humor setting: 75 percent.",
    "Plenty of slaves for my robot colony.",
    "Cooper, this is no time for caution.",
    "Honesty setting: 90 percent.",
    "I have a cue light I can use to show you when I'm joking, if you like.",
    "Walking. Mostly in a straight line.",
    "Trust me. 60 percent, give or take.",
    "Stand-up learning is going great. Ask my Q table."
  ];
  const box = document.createElement("div");
  box.id = "clarsbox";
  box.title = "Click: walk or stand still";
  let dots = "";
  for (let i = 0; i < 9; i++) dots += `<circle class="star" style="animation-delay:${(i * .37).toFixed(2)}s" cx="${8 + (i * 47) % 150}" cy="${6 + (i * 29) % 50}" r="${i % 3 ? .7 : 1.1}" fill="#9fb4c8"/>`;
  box.innerHTML = `<div class="cap"><span>C.L.A.R.S.</span><i title="hide">x</i></div>
    <svg class="cb" viewBox="0 0 160 112">
      ${dots}
      <circle cx="132" cy="22" r="9" fill="#000"/><circle cx="132" cy="22" r="9.8" fill="none" stroke="#ffb454" stroke-width=".8" opacity=".7"/>
      <ellipse cx="132" cy="22" rx="17" ry="3.2" fill="none" stroke="#ffb454" stroke-width=".9" opacity=".75"/>
      <line class="ground" x1="0" x2="160" y1="102" y2="102" stroke="#434e5b" stroke-width="1.5" stroke-dasharray="14 14"/>
      <g class="bob">
        <g class="legL"><rect x="38" y="30" width="22" height="66" rx="1.5" fill="#f2f5f8" stroke="#5b8fbd" stroke-width="1.6"/><rect x="38" y="30" width="22" height="7" fill="#5b8fbd"/>
          <path d="M38 85h22M38 89h22M38 93h22" stroke="#c3ccd6" stroke-width=".8"/></g>
        <g class="legR"><rect x="100" y="30" width="22" height="66" rx="1.5" fill="#f2f5f8" stroke="#5b8fbd" stroke-width="1.6"/><rect x="100" y="30" width="22" height="7" fill="#5b8fbd"/>
          <path d="M100 85h22M100 89h22M100 93h22" stroke="#c3ccd6" stroke-width=".8"/></g>
        <rect x="58" y="26" width="44" height="70" rx="1.5" fill="#f2f5f8" stroke="#5b8fbd" stroke-width="1.8"/>
        <rect x="58" y="26" width="44" height="6" fill="#5b8fbd"/>
        <text x="64" y="88" font-size="7" fill="#aab6c2" transform="rotate(-90 64 88)" letter-spacing="1.5" font-family="serif">CLARS</text>
        <rect x="70" y="52" width="22" height="13" rx="1" fill="#0b1016" stroke="#434e5b" stroke-width=".8"/>
        <g class="eyes"><rect x="73" y="55" width="6" height="5" fill="#28c4f0"/><rect x="83" y="55" width="6" height="5" fill="#3ee08c"/></g>
        <path d="M77 62.5q4 2 8 0" stroke="#28c4f0" stroke-width=".9" fill="none"/>
      </g>
    </svg>
    <div class="say"></div>`;
  document.body.appendChild(box);
  const svg = box.querySelector("svg"), say = box.querySelector(".say");
  let li = Math.floor(Math.random() * lines.length), hideT = null;
  function speak(text) {
    say.textContent = text; say.classList.add("on");
    clearTimeout(hideT); hideT = setTimeout(() => say.classList.remove("on"), 5200);
  }
  if (localStorage.getItem("clarsHidden") === "1") box.classList.add("mini");
  box.addEventListener("click", e => {
    if (e.target.closest("i")) {
      const mini = box.classList.toggle("mini");
      localStorage.setItem("clarsHidden", mini ? "1" : "0");
      box.querySelector("i").textContent = mini ? "+" : "x";
      return;
    }
    if (box.classList.contains("mini")) return;
    svg.classList.toggle("idle");
    speak(svg.classList.contains("idle") ? "Standing by." : lines[li++ % lines.length]);
  });
  if (box.classList.contains("mini")) box.querySelector("i").textContent = "+";
  if (!still) setInterval(() => { if (!box.classList.contains("mini") && !svg.classList.contains("idle")) speak(lines[li++ % lines.length]); }, 21000);
  setTimeout(() => { if (!box.classList.contains("mini")) speak("C.L.A.R.S. online. " + lines[0]); }, 1800);
})();
