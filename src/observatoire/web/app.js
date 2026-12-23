// Interface sans dependance. Tout texte venant des sources passe par des noeuds texte.
const $ = (s) => document.querySelector(s);
const main = $("#main");
let S = null; // /api/status

const SVG = "http://www.w3.org/2000/svg";
function add(el, props, kids) {
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "checked" || k === "value") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(3)) if (kid != null && kid !== false) el.append(kid);
  return el;
}
const h = (tag, props, ...kids) => add(document.createElement(tag), props, kids);
const s = (tag, props, ...kids) => add(document.createElementNS(SVG, tag), props, kids);

// Version en ligne : memes ecrans, reponses figees dans data/, rien a lancer ni a regler.
const STATIC = "static" in document.documentElement.dataset;
async function api(path, method = "GET", body) {
  let res;
  if (STATIC) {
    res = await fetch(`data/${path.replace("?month=", "-")}.json`, { cache: "no-cache" }).catch(() => null);
    if (!res) throw new Error("Connexion impossible. Vérifie ta connexion internet.");
    if (!res.ok) throw new Error("Cette page n'existe pas dans le suivi en ligne.");
    return res.json();
  }
  try {
    res = await fetch("/api/" + path, {
      method, headers: method === "GET" ? {} : { "X-Observatoire": "1", "Content-Type": "application/json" },
      body: body && JSON.stringify(body),
    });
  } catch {
    throw new Error("L'application ne répond plus. Vérifie qu'elle est toujours lancée.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error(data?.detail || "Erreur interne. Consulte la fenêtre de l'application.");
  return data;
}

// -- Formats -----------------------------------------------------------
const nf = (v, d = 1, sign = false) => v == null ? "–" : new Intl.NumberFormat("fr-FR", {
  minimumFractionDigits: d, maximumFractionDigits: d, signDisplay: sign ? "exceptZero" : "auto" }).format(v);
const tie = (t) => t.replaceAll(" %", "\u00a0%");
const day = (iso) => iso ? iso.slice(0, 10).split("-").reverse().join("/") : "–";
const when = (iso, opt = { dateStyle: "short", timeStyle: "short" }) => iso
  ? new Intl.DateTimeFormat("fr-FR", { ...opt, timeZone: S.timezone }).format(new Date(iso)) : "–";
const price = (id, v) => {
  const a = S.assets[id] || S.macros[id];
  const d = S.mode === "demo" && S.assets[id] ? 2 : a.decimals;
  const unit = S.mode === "demo" && S.assets[id] ? "(base 100)" : a.unit;
  return nf(v, d) + (unit ? "\u00a0" + unit : "");
};
const SCEN = { up: "Haussier", flat: "Neutre", down: "Baissier" };
const horizon = (n) => n === 1 ? "24 heures" : n + " jours";

function mark(k) {
  const shape = { up: "M6 1l5 10H1z", down: "M6 11L1 1h10z", flat: "M1 4h10v4H1z" }[k];
  return s("svg", { width: 12, height: 12, viewBox: "0 0 12 12", "aria-hidden": "true" },
    s("path", { d: shape, fill: `var(--${k})` }));
}
const scen = (k) => h("span", { class: "scen" }, mark(k), SCEN[k]);

const tip = $("#tip");
function showTip(e, text) {
  tip.textContent = text; tip.hidden = false;
  const x = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8);
  tip.style.left = x + "px"; tip.style.top = e.clientY - 38 + "px";
}
const hideTip = () => { tip.hidden = true; };

// -- Graphiques --------------------------------------------------------
function spark(id, pts) {
  const W = 190, H = 44, v = pts.map((p) => p[1]);
  const lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
  const x = (i) => 3 + i / (pts.length - 1) * (W - 8), y = (n) => H - 5 - (n - lo) / span * (H - 10);
  const dot = s("circle", { r: 4, fill: "var(--accent)", stroke: "var(--surface)", "stroke-width": 2 });
  const hair = s("line", { y1: 0, y2: H, stroke: "var(--axis)", visibility: "hidden" });
  const place = (i) => { dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(v[i])); };
  place(pts.length - 1);
  return s("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": `${pts.length} dernières clôtures, de ${price(id, v[0])} à ${price(id, v.at(-1))}`,
    onpointermove: (e) => {
      const r = e.currentTarget.getBoundingClientRect();
      const i = Math.max(0, Math.min(pts.length - 1, Math.round((e.clientX - r.left - 3) / (W - 8) * (pts.length - 1))));
      place(i); hair.setAttribute("x1", x(i)); hair.setAttribute("x2", x(i)); hair.setAttribute("visibility", "visible");
      showTip(e, `${price(id, v[i])}, ${day(pts[i][0])}`);
    },
    onpointerleave: () => { place(pts.length - 1); hair.setAttribute("visibility", "hidden"); hideTip(); } },
  hair, s("path", { d: pts.map((p, i) => (i ? "L" : "M") + x(i).toFixed(1) + " " + y(p[1]).toFixed(1)).join(""),
    fill: "none", stroke: "var(--accent)", "stroke-width": 2, "stroke-linejoin": "round" }), dot);
}

// La zone annoncee, puis le resultat : meme dessin avant et apres verification.
function zone(p, W = 240) {
  const max = Math.max(p.range_pct * 1.6, Math.abs(p.return_pct ?? 0) * 1.1);
  const x = (v) => W / 2 + v / max * (W / 2 - 6), H = 26, b = p.band_pct;
  const seg = { up: [b, max], flat: [-b, b], down: [-max, -b] }[p.scenario];
  const done = p.return_pct != null;
  const label = `Zone annoncée : ${{ up: "au-dessus de " + nf(b, 1, true), down: "en dessous de " + nf(-b, 1), flat: "entre −" + nf(b) + " et +" + nf(b) }[p.scenario]} %`
    + (done ? `. Résultat : ${nf(p.return_pct, 1, true)} %` : "");
  return s("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label,
    onpointermove: (e) => showTip(e, label), onpointerleave: hideTip },
  s("rect", { width: W, height: H, fill: "transparent" }),
  s("rect", { x: 6, width: W - 12, y: 9, height: 8, rx: 2, fill: "var(--band)" }),
  s("rect", { x: x(seg[0]), width: x(seg[1]) - x(seg[0]), y: 9, height: 8, rx: 2, fill: `var(--${p.scenario})` }),
  s("line", { x1: x(0), x2: x(0), y1: 4, y2: 22, stroke: "var(--ink)", "stroke-width": 1 }),
  done && s("circle", { cx: x(p.return_pct), cy: 13, r: 6, fill: "var(--ink)", stroke: "var(--surface)", "stroke-width": 2 }));
}

const STATUS = {
  ok: () => h("span", { class: "ok" }, "✓ À jour"),
  stale: () => h("span", { class: "warn" }, "! Périmée"),
  error: () => h("span", { class: "bad" }, "✕ Indisponible"),
};
const table = (head, rows) => h("div", { class: "scroll" }, h("table", {},
  h("thead", {}, h("tr", {}, head.map((c) => h("th", { scope: "col", class: c.startsWith(">") ? "r" : null }, c.replace(">", ""))))),
  h("tbody", {}, rows)));

// -- Vue quotidienne ---------------------------------------------------
function verdict(p) {
  return p.confirmed ? h("span", { class: "ok" }, "✓ Exact") : h("span", { class: "bad" }, "✕ Inexact");
}

function assetRow(p, obs) {
  const a = S.assets[p.asset_id], level = ["faible", "moyenne", "élevée"].indexOf(p.confidence) + 1;
  const today = new Date().toISOString().slice(0, 10);
  return h("div", { class: "asset" },
    h("div", {}, h("h3", {}, a.name), h("div", { class: "price num" }, price(p.asset_id, p.ref_value)),
      obs?.points.length > 1 && spark(p.asset_id, obs.points),
      h("div", { class: "small muted" }, `Clôture du ${day(p.ref_date)}`, h("br"),
        obs?.url ? h("a", { href: obs.url, target: "_blank", rel: "noreferrer" }, p.source) : p.source, obs && `, récupérée à ${when(obs.fetched_at, { timeStyle: "short" })}`)),
    h("div", {}, scen(p.scenario),
      h("div", { class: "conf", "aria-hidden": "true" }, [1, 2, 3].map((i) => h("i", { class: i <= level ? "on" : null }))),
      h("div", { class: "small muted" }, `Confiance ${p.confidence}`)),
    h("div", {}, h("p", {}, tie(p.rationale)),
      h("details", {}, h("summary", {}, "Voir les signaux utilisés"),
        h("table", { class: "signals" }, h("tbody", {}, p.signals.map((g) => h("tr", {},
          h("td", {}, g.label), h("td", {}, g.text),
          h("td", { class: "r" }, g.value == null ? h("span", { class: "warn" }, "Manquant")
            : g.value > 0.05 ? "Favorable" : g.value < -0.05 ? "Défavorable" : "Sans effet"))))))),
    h("div", {}, trade(p), h("div", { class: "small", style: "margin-top:4px" }, goals(p)),
      h("div", { class: "small muted", style: "margin-top:4px" }, p.closed_at ? [VERDICT[p.won ? "won" : "lost"](), ` : ${ending(p)}`]
        : p.due_date < today ? `Échue le ${day(p.due_date)}, résultat en attente` : `En cours jusqu'au ${day(p.due_date)}`)));
}

function runView(run, latest) {
  const by = Object.fromEntries(run.observations.map((o) => [o.series_id, o]));
  const problems = run.observations.filter((o) => o.status !== "ok");
  const nameOf = (id) => (S.assets[id] || S.macros[id])?.name || id;
  const cats = {};
  for (const [id, a] of Object.entries(S.assets)) {
    const p = run.predictions.find((q) => q.asset_id === id);
    if (p) (cats[a.category] ||= []).push(assetRow(p, by[id]));
    else if (by[id]) (cats[a.category] ||= []).push(h("div", { class: "asset missing" }, h("h3", {}, a.name),
      h("p", {}, h("strong", {}, "Pas de prévision. "), by[id].status === "stale"
        ? `Dernière donnée du ${day(by[id].last_date)}, trop ancienne.` : by[id].error)));
  }
  const factor = (title, items) => h("div", {}, h("h3", {}, title),
    items.length ? h("ul", {}, items.map((t) => h("li", {}, tie(t)))) : h("p", { class: "muted" }, "Aucun facteur net."));
  const macros = run.observations.filter((o) => S.macros[o.series_id]);
  return [
    h("div", { class: "day" },
      h("div", {}, h("h1", {}, (latest ? "Avis du " : "Archive du ") + when(run.issued_at, { dateStyle: "full" })),
        !latest && h("p", { class: "muted" }, "Texte et données tels qu'ils étaient à la publication. ", h("a", { href: "#/historique" }, "Retour à l'historique")),
        h("p", { class: "lead" }, run.summary),
        h("div", { class: "factors" }, factor("Facteurs favorables", run.favorable), factor("Facteurs défavorables", run.unfavorable))),
      h("dl", { class: "facts" }, [
        ["Publié à", when(run.issued_at, { timeStyle: "short" }) + " (" + S.timezone + ")"],
        ["Déclenchement", { manual: "Manuel", scheduled: "Planifié", demo: "Démonstration" }[run.trigger]],
        ["Horizon", horizon(run.horizon_days)], ["Confiance d'ensemble", run.confidence],
        ["Marchés évalués", `${run.predictions.length} sur ${run.observations.filter((o) => S.assets[o.series_id]).length}`],
        latest && ["Prochaine analyse", S.cloud?.enabled ? "En ligne, sur GitHub" : S.next_run ? (new Date(S.next_run) < new Date() ? "Imminente" : when(S.next_run)) : "Planification désactivée"],
      ].filter(Boolean).map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v))))),
    problems.length > 0 && h("div", { class: "notice" }, h("strong", {}, "Données absentes de cette analyse"),
      h("ul", {}, problems.map((o) => h("li", {}, `${nameOf(o.series_id)} (${o.source}) : `
        + (o.status === "stale" ? `dernière valeur du ${day(o.last_date)}, périmée.` : o.error))))),
    h("section", {}, h("h2", {}, "Hypothèses par marché"),
      h("div", { class: "list" }, Object.entries(cats).map(([c, rows]) => [h("div", { class: "group" }, c), rows])),
      h("p", { class: "small muted", style: "margin-top:10px;max-width:90ch" },
        "Take profit et stop loss sont simulés : ils servent à noter la prévision, aucun ordre n'est passé. Sur la barre, le côté vert mène au gain, le côté rouge à la perte, et le trait fin est le cours de référence. La confiance mesure l'accord entre les signaux, pas une probabilité de réussite.")),
    h("section", {}, h("h2", {}, "Indicateurs macroéconomiques observés"),
      table(["Indicateur", ">Valeur", "Date de la donnée", "Récupérée le", "Source", "État"], macros.map((o) => h("tr", {},
        h("td", {}, nameOf(o.series_id)), h("td", { class: "r num" }, o.last_value == null ? "–" : price(o.series_id, o.last_value)),
        h("td", { class: "num" }, S.macros[o.series_id].monthly && o.last_date ? o.last_date.slice(5, 7) + "/" + o.last_date.slice(0, 4) : day(o.last_date)),
        h("td", { class: "num" }, when(o.fetched_at)),
        h("td", {}, o.url ? h("a", { href: o.url, target: "_blank", rel: "noreferrer" }, o.source) : o.source),
        h("td", {}, STATUS[o.status]()))))),
  ];
}

async function viewDay(id) {
  const run = await api("runs/" + (id || "latest"));
  if (run) return runView(run, !id);
  return h("div", { class: "empty" }, h("h1", {}, "Aucune analyse pour le moment"),
    h("p", { class: "lead" }, "Lance la première analyse pour récupérer les données du jour et enregistrer tes premières hypothèses. Compte jusqu'à une minute."),
    S.last_attempt && !S.last_attempt.ok && h("p", { class: "notice" }, "Dernier essai : " + S.last_attempt.message),
    !STATIC && h("button", { class: "primary", type: "button", onclick: runNow }, "Lancer l'analyse"));
}

// -- Historique et calendrier -------------------------------------------
const VERDICT = {
  won: () => h("span", { class: "ok" }, "✓ Gagnée"),
  lost: () => h("span", { class: "bad" }, "✕ Perdue"),
  pending: () => h("span", { class: "wait" }, "… En cours"),
};
const REASON = { tp: "take profit atteint", sl: "stop loss atteint", horizon: "échéance" };
const plural = (n, one, many = one + "s") => `${n} ${n > 1 ? many : one}`;
const balance = (t) => [t.won && plural(t.won, "gagnée"), t.lost && plural(t.lost, "perdue"), t.pending && `${t.pending} en cours`].filter(Boolean).join(", ");
const longDate = (iso, opt) => new Intl.DateTimeFormat("fr-FR", { ...opt, timeZone: "UTC" }).format(new Date(iso + "T12:00:00Z"));
const shift = (month, n) => { const [y, m] = month.split("-").map(Number); return new Date(Date.UTC(y, m - 1 + n, 1)).toISOString().slice(0, 7); };

// Niveaux simules : meme dessin avant et apres le resultat.
function trade(p, W = 240) {
  const done = p.exit_pct != null, tp = p.tp_pct, sl = p.sl_pct;
  const max = Math.max(sl * 1.35, Math.abs(p.exit_pct ?? 0) * 1.1), H = 26;
  const x = (v) => W / 2 + v / max * (W / 2 - 7), side = { up: 1, down: -1, flat: 0 }[p.scenario];
  const label = (side ? `Take profit à ${nf(side * tp, 1, true)} %, stop loss à ${nf(-side * sl, 1, true)} %` : `Couloir de −${nf(sl)} à +${nf(sl)} %`)
    + (done ? `. Résultat : ${nf(p.exit_pct, 1, true)} %` : "");
  const bar = (a, b, fill) => s("rect", { x: x(Math.min(a, b)), width: Math.abs(x(a) - x(b)), y: 9, height: 8, fill });
  const post = (v, fill) => s("rect", { x: x(v) - 1.5, width: 3, y: 4, height: 18, fill });
  return s("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label,
    onpointermove: (e) => showTip(e, label), onpointerleave: hideTip },
  s("rect", { width: W, height: H, fill: "transparent" }), s("rect", { x: 6, width: W - 12, y: 9, height: 8, rx: 2, fill: "var(--band)" }),
  side ? [bar(0, side * tp, "var(--win)"), bar(0, -side * sl, "var(--loss)"), post(side * tp, "var(--ok-ink)"), post(-side * sl, "var(--bad-ink)")]
    : [bar(-sl, sl, "var(--win)"), post(-sl, "var(--bad-ink)"), post(sl, "var(--bad-ink)")],
  s("line", { x1: x(0), x2: x(0), y1: 5, y2: 21, stroke: "var(--ink)", "stroke-width": 1 }),
  done && s("circle", { cx: x(p.exit_pct), cy: 13, r: 6, fill: "var(--ink)", stroke: "var(--surface)", "stroke-width": 2 }));
}
const goals = (p) => p.scenario === "flat"
  ? h("dl", { class: "goals num" }, h("div", {}, h("dt", {}, "Couloir"), h("dd", {}, `${price(p.asset_id, p.low)} à ${price(p.asset_id, p.high)}`)), h("div", {}, h("dt", {}, "Sortie"), h("dd", {}, `±${nf(p.sl_pct, 2)} % = perdue`)))
  : h("dl", { class: "goals num" }, h("div", {}, h("dt", {}, "Take profit"), h("dd", {}, `${price(p.asset_id, p.tp)} (${nf(p.scenario === "up" ? p.tp_pct : -p.tp_pct, 2, true)} %)`)),
    h("div", {}, h("dt", {}, "Stop loss"), h("dd", {}, `${price(p.asset_id, p.sl)} (${nf(p.scenario === "up" ? -p.sl_pct : p.sl_pct, 2, true)} %)`)));
const ending = (p) => `${nf(p.exit_pct, 2, true)} % au ${day(p.exit_date)}, ${p.reason === "sl" && p.scenario === "flat" ? "sortie du couloir" : p.reason === "horizon" && p.scenario === "flat" ? "resté dans le couloir" : REASON[p.reason]}`;

function calendar(d, selected) {
  const [y, m] = d.month.split("-").map(Number);
  const count = new Date(Date.UTC(y, m, 0)).getUTCDate(), lead = (new Date(Date.UTC(y, m - 1, 1)).getUTCDay() + 6) % 7;
  const cells = Array.from({ length: lead }, () => h("div", {}));
  for (let n = 1; n <= count; n++) {
    const iso = `${d.month}-${String(n).padStart(2, "0")}`, t = d.days[iso];
    const text = t ? balance(t) : iso > d.today ? "à venir" : "aucune prévision";
    cells.push(h(t ? "a" : "div", { class: `cell ${t ? t.color : iso > d.today ? "future" : "gray none"}`,
      href: t && `#/historique/${d.month}/${iso}`, "aria-current": iso === selected && "date",
      "aria-label": `${longDate(iso, { dateStyle: "full" })} : ${text}`, role: t ? null : "img" },
    h("span", { class: iso === d.today ? "n today" : "n" }, n),
    t && h("span", { class: "marks num", "aria-hidden": "true" },
      t.won > 0 && h("b", {}, "✓ " + t.won), t.lost > 0 && h("b", {}, "✕ " + t.lost), t.pending > 0 && h("span", {}, "… " + t.pending))));
  }
  const nav = (n, label, off) => off ? h("span", { class: "step off", "aria-hidden": "true" }, label)
    : h("a", { class: "step", href: "#/historique/" + shift(d.month, n) }, label);
  return h("div", { class: "cal" },
    h("div", { class: "calhead" }, nav(-1, ["‹ ", h("span", { class: "wide" }, "Mois "), "précédent"], d.month <= d.first_month),
      h("h2", {}, longDate(d.month + "-01", { month: "long", year: "numeric" })), nav(1, [h("span", { class: "wide" }, "Mois "), "suivant ›"], d.month >= d.last_month)),
    h("div", { class: "grid dow", "aria-hidden": "true" }, ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"].map((x) => h("div", {}, x))),
    h("div", { class: "grid" }, cells));
}

function dayCard(p) {
  const link = (url, text) => url ? h("a", { href: url, target: "_blank", rel: "noreferrer" }, text) : text;
  const late = p.due_date < new Date().toISOString().slice(0, 10);
  return h("article", { class: "asset followed" },
    h("div", {}, h("h3", {}, S.assets[p.asset_id].name), h("div", { style: "margin-top:4px" }, scen(p.scenario)),
      h("div", { class: "small muted" }, `Horizon ${horizon(p.horizon_days)}, confiance ${p.confidence}`)),
    h("div", {}, h("p", {}, tie(p.rationale)),
      p.levels_late && h("p", { class: "small muted", style: "margin-top:6px" }, "Avis publié avant l'ajout des niveaux : ils sont calculés avec la même formule, à partir de la volatilité enregistrée ce jour-là."),
      !p.repeat && !p.counted && h("p", { class: "small muted", style: "margin-top:6px" }, "Même clôture de référence qu'un jour précédent : non comptée dans le taux de réussite.")),
    h("div", {}, h("div", {}, VERDICT[p.verdict]()), trade(p),
      p.closed_at ? h("p", { class: "small" }, ending(p)) : h("p", { class: "small muted" }, late ? `Échéance du ${day(p.due_date)} passée, clôture encore manquante.` : `Échéance le ${day(p.due_date)}.`)),
    h("div", { class: "small" }, goals(p), h("dl", { class: "proof" },
      h("div", {}, h("dt", {}, "Référence"), h("dd", { class: "num" }, `${price(p.asset_id, p.ref_value)}, clôture du ${day(p.ref_date)}`), h("dd", { class: "muted" }, link(p.url, p.source), `, lue le ${when(p.fetched_at)}`)),
      p.closed_at && h("div", {}, h("dt", {}, "Résultat"), h("dd", { class: "num" }, `${price(p.asset_id, p.exit_value)}, clôture du ${day(p.exit_date)}`), h("dd", { class: "muted" }, link(p.url, p.result_source), `, vérifié le ${when(p.closed_at)}`)))));
}

function dayDetail(d, iso) {
  const t = d.days[iso];
  if (!t) return h("section", { id: "detail" }, h("h2", {}, longDate(iso, { dateStyle: "full" })), h("p", { class: "muted" }, "Aucune prévision publiée ce jour-là."));
  const first = t.rows.filter((r) => !r.repeat), again = t.rows.filter((r) => r.repeat), order = { won: 0, lost: 1, pending: 2 };
  first.sort((a, b) => order[a.verdict] - order[b.verdict]);
  const runs = [...new Map(t.rows.map((r) => [r.run_id, r.issued_at]))];
  return h("section", { id: "detail" }, h("h2", { tabindex: "-1" }, "Prévisions du " + longDate(iso, { dateStyle: "full" })),
    h("p", {}, h("span", { class: "chip " + t.color }, { red: "Rouge", green: "Vert", gray: "Gris" }[t.color]), " ", h("strong", {}, balance(t)), ".",
      t.color !== "gray" ? ` La majorité des ${first.length} prévisions est ${t.color === "green" ? "gagnante" : "perdante"}.`
        : t.pending ? ` Il faut ${Math.floor(first.length / 2) + 1} résultats identiques sur ${first.length} pour colorer la journée.` : " Égalité : aucune majorité."),
    h("p", { class: "small muted", style: "margin:4px 0 12px" }, "Toutes les données utilisées : ", runs.map(([id, at], i) => [i ? ", " : "", h("a", { href: "#/avis/" + id }, "avis de " + when(at, { timeStyle: "short" }))])),
    h("div", { class: "list" }, first.map(dayCard)),
    again.length > 0 && h("details", {}, h("summary", {}, `Voir ${plural(again.length, "prévision")} d'une analyse relancée le même jour, hors bilan`), h("div", { class: "list", style: "margin-top:10px" }, again.map(dayCard))));
}

async function viewHistory(month, iso) {
  const d = await api("calendar" + (month ? "?month=" + encodeURIComponent(month) : "")), r = d.rule;
  const published = Object.keys(d.days).sort();
  const selected = iso?.startsWith(d.month) ? iso : published.at(-1);
  const runs = (await api("runs")).filter((x) => published.some((k) => d.days[k].rows.some((q) => q.run_id === x.id)));
  const T = d.total, M = d.month_total;
  const stat = (v, label) => h("div", {}, h("strong", { class: "num" }, v), h("span", { class: "muted" }, label));
  return [h("h1", {}, "Historique et suivi des prévisions"),
    h("p", { class: "muted" }, "Une prévision enregistrée n'est jamais modifiée. Son résultat est enregistré à part, avec la date de vérification."),
    h("div", { class: "score" }, stat(pct(T.rate), `de réussite, sur ${plural(T.won + T.lost, "terminée")}`),
      stat(T.won, T.won > 1 ? "gagnées" : "gagnée"), stat(T.lost, T.lost > 1 ? "perdues" : "perdue"), stat(T.pending, "en cours")),
    h("p", { class: "small muted", style: "margin-top:10px" }, `Depuis le début. Pour ce mois : ${balance(M) || "aucune prévision comptée"}`, M.rate != null && `, soit ${pct(M.rate)} de réussite`, "."),
    h("section", { class: "follow" }, calendar(d, selected),
      h("aside", {}, h("h2", {}, "Lire les couleurs"),
        h("ul", { class: "legend" },
          h("li", {}, h("i", { class: "cell green" }), "Majorité de prévisions gagnées"),
          h("li", {}, h("i", { class: "cell red" }), "Majorité de prévisions perdues"),
          h("li", {}, h("i", { class: "cell gray" }), "Pas encore de majorité, ou rien de publié")),
        h("p", { class: "small muted" }, "Chaque case correspond au jour de publication : sa couleur change quand les résultats arrivent."),
        h("h2", { style: "margin-top:22px" }, "Gagnée ou perdue ?"),
        h("ul", { class: "rules small" },
          h("li", {}, mark("up"), h("span", {}, h("strong", {}, "Hausse, "), mark("down"), h("strong", {}, " baisse : "), "gagnée si le take profit est atteint en premier, perdue si c'est le stop loss. À l'échéance, c'est le sens du mouvement qui tranche.")),
          h("li", {}, mark("flat"), h("span", {}, h("strong", {}, "Neutre : "), "gagnée si le cours reste dans le couloir jusqu'à l'échéance, perdue s'il en sort."))),
        h("p", { class: "small" }, `Take profit et stop loss sont à la même distance : ${nf(r.target_sigma)} fois la volatilité attendue sur l'horizon. Le couloir neutre fait ± ${nf(r.corridor_sigma, 0)} fois cette volatilité.`),
        h("p", { class: "small muted", style: "margin-top:8px" }, `Les niveaux sont comparés aux cours de clôture, pas aux extrêmes en séance. Sans clôture dans les ${r.max_wait_days} jours suivant l'échéance, ou si la source a révisé la référence de plus de ${nf(r.max_revision_pct, 0)} %, la prévision n'est pas jugée.`))),
    selected ? dayDetail(d, selected) : h("section", {}, h("p", { class: "muted" }, "Aucune prévision publiée ce mois-ci.")),
    h("section", { class: "notice" }, h("strong", {}, "Ce que ce score ne dit pas. "),
      "Une prévision passée juste ne garantit pas les suivantes. Un taux calculé sur peu de prévisions ne veut presque rien dire, et des avis quotidiens dont les horizons se chevauchent ne sont pas indépendants. Avec ces niveaux, des prévisions tirées au hasard gagneraient déjà environ une fois sur deux : seul un taux nettement supérieur, sur beaucoup de prévisions, aurait un sens. Les niveaux sont simulés, sans frais ni ordre réel."),
    runs.length > 0 && h("section", {}, h("h2", {}, "Avis publiés ce mois-ci"), table(["Publié le", "Déclenchement", "Horizon", ">Haussiers", ">Neutres", ">Baissiers", "Confiance", ""],
      runs.map((x) => h("tr", { class: "click", onclick: () => { location.hash = "#/avis/" + x.id; } },
        h("td", { class: "num" }, when(x.issued_at)), h("td", {}, { manual: "Manuel", scheduled: "Planifié", demo: "Démonstration" }[x.trigger]),
        h("td", {}, horizon(x.horizon_days)), h("td", { class: "r num" }, x.up), h("td", { class: "r num" }, x.flat), h("td", { class: "r num" }, x.down),
        h("td", {}, x.confidence), h("td", {}, h("a", { href: "#/avis/" + x.id }, "Ouvrir"))))))];
}

// -- Verification ------------------------------------------------------
const pct = (v) => v == null ? "–" : nf(v * 100, 0) + " %";

async function viewCheck() {
  const d = await api("evaluation"), st = d.stats;
  const intro = [h("h1", {}, "Précision des scénarios"),
    h("p", { class: "muted" }, "Test plus strict que le calendrier : à l'échéance, le cours a-t-il fini dans la zone annoncée (hausse, neutre ou baisse), sans tenir compte des take profit et stop loss ?")];
  const btn = h("button", { type: "button", onclick: async () => {
    btn.disabled = true; btn.textContent = "Vérification en cours…";
    try {
      const r = await api("evaluate", "POST");
      const why = Object.entries(r.waiting).map(([k, n]) => `${n} en attente : ${k}`).join(" ");
      toast(r.evaluated ? `${r.evaluated} hypothèse(s) vérifiée(s). ${why}` : why || "Aucune hypothèse arrivée à échéance.");
      await render();
    } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "Vérifier les échéances"; }
  } }, "Vérifier les échéances");
  const counts = h("p", { class: "small muted", style: "margin:14px 0" }, `${d.pending} hypothèse(s) pas encore à échéance, ${d.overdue} échue(s) sans donnée pour trancher.`);
  if (STATIC) btn.hidden = true;
  if (!st.n) return [...intro, h("div", { class: "empty" }, h("p", { class: "lead" }, "Aucune hypothèse vérifiée pour l'instant. Les premiers résultats arriveront une fois l'horizon atteint."), counts, btn)];

  const filter = h("select", { onchange: () => draw() }, h("option", { value: "" }, "Tous les marchés"),
    Object.entries(S.assets).map(([id, a]) => h("option", { value: id }, a.name)));
  const result = h("select", { onchange: () => draw() }, h("option", { value: "" }, "Tous"),
    h("option", { value: "1" }, "Exacts"), h("option", { value: "0" }, "Inexacts"));
  const box = h("div", {});
  function draw() {
    const rows = d.rows.filter((r) => (!filter.value || r.asset_id === filter.value) && (!result.value || String(r.confirmed) === result.value));
    box.replaceChildren(rows.length ? table(["Référence", "Échéance", "Marché", "Annoncé", "Zone annoncée et résultat", ">Variation", ">Écart à la zone", "Verdict"],
      rows.map((r) => h("tr", {}, h("td", { class: "num" }, h("a", { href: "#/avis/" + r.run_id }, day(r.ref_date))), h("td", { class: "num" }, day(r.result_date)),
        h("td", {}, S.assets[r.asset_id].name), h("td", {}, scen(r.scenario)), h("td", {}, zone(r, 200)),
        h("td", { class: "r num" }, nf(r.return_pct, 1, true) + " %"),
        h("td", { class: "r num" }, r.confirmed ? "Dans la zone" : nf(r.gap_pct, 1, true) + " pt"), h("td", {}, verdict(r)))))
      : h("p", { class: "muted" }, "Aucun résultat pour ce filtre."));
  }
  draw();
  const bars = (obj, name) => table([name, "Scénarios exacts", ">Vérifiés"], Object.entries(obj).map(([k, v]) => h("tr", {},
    h("td", {}, S.assets[k]?.name || "Confiance " + k),
    h("td", {}, h("div", { style: "display:flex;gap:10px;align-items:center" }, h("div", { class: "bar", style: "flex:1" }, h("i", { style: `width:${v.rate * 100}%` })), h("span", { class: "num" }, pct(v.rate)))),
    h("td", { class: "r num" }, v.n))));
  return [...intro,
    h("div", { class: "score" },
      h("div", {}, h("strong", {}, pct(st.rate)), h("span", { class: "muted" }, "scénarios exacts")),
      h("div", {}, h("strong", {}, pct(st.always_flat)), h("span", { class: "muted" }, "en répondant toujours « neutre »")),
      h("div", {}, h("strong", {}, st.n), h("span", { class: "muted" }, "vérifiées")),
      h("div", {}, h("strong", {}, nf(st.mean_abs_gap) + " pt"), h("span", { class: "muted" }, "écart moyen à la zone"))),
    h("p", { style: "margin-top:16px;max-width:80ch" }, st.n < 100 ? "Échantillon trop petit pour conclure quoi que ce soit. " : "",
      st.rate > st.always_flat ? "Le modèle fait mieux que la réponse « toujours neutre » sur cet échantillon, ce qui peut encore relever du hasard."
        : "Le modèle ne fait pas mieux que la réponse « toujours neutre » : ses règles n'apportent rien de démontré à ce stade."),
    h("p", { class: "small muted", style: "margin-top:6px;max-width:80ch" }, "Des avis quotidiens sur plusieurs jours se chevauchent : ces résultats ne sont pas indépendants, l'échantillon réel est donc plus petit qu'il n'en a l'air."),
    counts, btn,
    h("section", { class: "two" }, h("div", {}, h("h2", {}, "Par marché"), bars(st.by_asset, "Marché")),
      h("div", {}, h("h2", {}, "Par niveau de confiance"), bars(st.by_confidence, "Niveau"),
        h("h2", { style: "margin-top:24px" }, "Annoncé et réalisé"),
        table(["Annoncé", ">Réalisé haussier", ">Réalisé neutre", ">Réalisé baissier"], ["up", "flat", "down"].map((k) => h("tr", {}, h("td", {}, scen(k)),
          ["up", "flat", "down"].map((r) => h("td", { class: "r num", style: r === k ? "font-weight:650" : null }, st.matrix[k][r]))))))),
    h("section", {}, h("h2", {}, "Détail des résultats"),
      h("div", { class: "filters" }, h("label", { class: "f" }, "Marché", filter), h("label", { class: "f" }, "Verdict", result)), box,
      d.rows.length < st.n && h("p", { class: "small muted" }, `${d.rows.length} résultats les plus récents affichés sur ${st.n}.`))];
}

// -- Configuration -----------------------------------------------------
async function viewSettings() {
  const p = await api("settings");
  const radio = (v, title, text) => h("label", { class: "check" }, h("input", { type: "radio", name: "data_mode", value: v, checked: p.data_mode === v }), h("span", {}, h("strong", {}, title), h("br"), h("span", { class: "small muted" }, text)));
  const box = (name, v, on, title, text) => h("label", { class: "check" }, h("input", { type: "checkbox", name, value: v, checked: on }), h("span", {}, title, text && [h("br"), h("span", { class: "small muted" }, text)]));
  const zones = Intl.supportedValuesOf ? Intl.supportedValuesOf("timeZone") : [];
  const checks = h("div", {});
  const checkBtn = h("button", { type: "button", onclick: async () => {
    checkBtn.disabled = true; checkBtn.textContent = "Test en cours…";
    try {
      const rows = await api("sources/check", "POST");
      checks.replaceChildren(h("div", { style: "margin-top:14px" }, table(["Donnée", "Source", "Dernière valeur", "Testée le", "État"], rows.map((o) => h("tr", {},
        h("td", {}, (S.assets[o.series_id] || S.macros[o.series_id]).name), h("td", {}, o.source), h("td", { class: "num" }, day(o.last_date)), h("td", { class: "num" }, when(o.fetched_at)),
        h("td", {}, STATUS[o.status](), o.error && h("div", { class: "small muted" }, o.error)))))));
    } catch (e) { toast(e.message, true); }
    checkBtn.disabled = false; checkBtn.textContent = "Tester les sources";
  } }, "Tester les sources");
  const t = S.telegram;
  const testBtn = h("button", { type: "button", disabled: !t.configured, style: t.configured ? null : "cursor:not-allowed", onclick: async () => {
    testBtn.disabled = true;
    try { toast((await api("notify/test", "POST")).message); } catch (e) { toast(e.message, true); }
    await refresh(); await render();
  } }, "Envoyer un message de test");
  const syncBtn = h("button", { type: "button", onclick: async () => {
    syncBtn.disabled = true; syncBtn.textContent = "Récupération…";
    try { const r = await api("sync", "POST"); toast(r.added ? `${r.added} avis récupéré(s).` : r.message); } catch (e) { toast(e.message, true); }
    await refresh(); await render();
  } }, "Récupérer l'historique en ligne");
  const form = h("form", { onsubmit: async (e) => {
    e.preventDefault();
    const f = new FormData(form);
    try {
      await api("settings", "PUT", { data_mode: f.get("data_mode"), schedule_enabled: f.has("schedule_enabled"), schedule_time: f.get("schedule_time"),
        timezone: f.get("timezone").trim(), horizon_days: Number(f.get("horizon_days")), notify_enabled: f.has("notify_enabled"), ...("cloud_sync" in p && { cloud_sync: f.has("cloud_sync") }), assets: f.getAll("assets"), sources: f.getAll("sources") });
      await refresh(); await render(); toast("Configuration enregistrée.");
    } catch (err) { toast(err.message, true); }
  } },
  h("div", { class: "panel" }, h("h2", {}, "Analyse quotidienne"), h("div", { class: "fields" },
    h("label", { class: "f" }, "Heure", h("input", { type: "time", name: "schedule_time", value: p.schedule_time, required: true })),
    h("label", { class: "f" }, "Fuseau horaire", h("input", { name: "timezone", value: p.timezone, list: "zones", required: true }), h("datalist", { id: "zones" }, zones.map((z) => h("option", { value: z })))),
    h("label", { class: "f" }, "Horizon des prévisions", h("select", { name: "horizon_days" }, [1, 7, 14, 30].map((n) => h("option", { value: n, selected: n === p.horizon_days }, horizon(n)))))),
    h("div", { style: "margin-top:12px" }, box("schedule_enabled", "1", p.schedule_enabled, "Lancer l'analyse chaque jour à cette heure", "L'application doit être ouverte. Si l'heure est passée au démarrage, l'analyse du jour est rattrapée.")),
    "cloud_sync" in p && box("cloud_sync", "1", p.cloud_sync, "L'analyse quotidienne tourne en ligne, sur GitHub", "Ce PC n'analyse plus et n'envoie plus rien tout seul : il récupère l'historique. L'heure et l'horizon en ligne se règlent dans config-en-ligne.json."),
    S.cloud?.enabled && h("div", { style: "margin-top:10px" }, syncBtn, S.cloud.last && h("p", { class: "small " + (S.cloud.last.ok ? "muted" : "bad"), style: "margin-top:6px;white-space:normal" }, `Le ${when(S.cloud.last.at)} : ${S.cloud.last.message}`))),
  h("div", { class: "panel" }, h("h2", {}, "Notification sur téléphone"),
    h("p", {}, "Telegram : ", t.configured ? h("span", { class: "ok" }, "✓ Configuré") : h("span", { class: "warn" }, "! À configurer")),
    !t.configured && h("p", { class: "small muted", style: "margin-top:4px" }, "Renseigne ", h("code", {}, "TELEGRAM_BOT_TOKEN"), " et ", h("code", {}, "TELEGRAM_CHAT_ID"), " dans le fichier ", h("code", {}, ".env"), ", puis redémarre l'application. Les étapes sont dans le README."),
    t.last && h("p", { class: "small muted", style: "margin-top:4px" }, `Dernier envoi le ${when(t.last.at)} : ${t.last.message}`),
    box("notify_enabled", "1", p.notify_enabled, "Envoyer l'avis après chaque analyse planifiée"), h("div", { style: "margin-top:10px" }, testBtn)),
  h("div", { class: "panel" }, h("h2", {}, "Données"),
    radio("live", "Données réelles", "Sources publiques ci-dessous, sans clé."), radio("demo", "Démonstration", "Cours et historique fictifs, rangés dans une base séparée."),
    h("div", { class: "two", style: "margin-top:16px" },
      h("div", {}, h("h3", {}, "Sources actives"), Object.entries(S.sources).map(([id, x]) => box("sources", id, p.sources.includes(id), x.name, x.note)),
        h("p", { class: "small muted" }, "Sans aucune source active, l'application passe en démonstration.")),
      h("div", {}, h("h3", {}, "Marchés suivis"), Object.entries(S.assets).map(([id, a]) => box("assets", id, p.assets.includes(id), a.name, a.category)))),
    h("div", { style: "margin-top:14px" }, checkBtn), checks),
  h("div", { class: "save" }, h("button", { class: "primary", type: "submit" }, "Enregistrer"), h("span", { class: "small muted" }, "Les prévisions déjà publiées ne changent pas.")));
  return [h("h1", {}, "Configuration"), h("section", { style: "margin-top:20px" }, form)];
}

// -- Cadre -------------------------------------------------------------
let timer;
function toast(text, bad, stay) {
  const t = $("#toast"); t.textContent = text; t.className = "toast" + (bad ? " bad" : ""); t.hidden = false;
  clearTimeout(timer); if (!stay) timer = setTimeout(() => { t.hidden = true; }, 7000);
}
async function refresh() {
  S = await api("status"); $("#demo").hidden = S.mode !== "demo";
  if (!STATIC) return;
  const old = Date.now() - new Date(S.static) > 36 * 3600e3;
  const tag = $(".sim"); tag.className = "sim shown" + (old ? " warn" : "");
  tag.textContent = (old ? "! Pas de mise à jour depuis le " : "Mis à jour le ") + when(S.static);
}

let seq = 0;
async function render() {
  const mine = ++seq, [, page = "jour", id, sub] = (location.hash || "#/jour").split("/");
  const views = { jour: () => viewDay(), avis: () => viewDay(id), historique: () => viewHistory(id, sub), verification: viewCheck, configuration: STATIC ? undefined : viewSettings };
  for (const a of document.querySelectorAll("nav a")) {
    const on = a.hash === "#/" + (page === "avis" ? "historique" : page);
    on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  }
  hideTip();
  try {
    if (!S) await refresh();
    const view = await (views[page] || views.jour)();
    if (mine === seq) main.replaceChildren(...[view].flat(3).filter(Boolean));
  } catch (e) {
    if (mine === seq) main.replaceChildren(h("div", { class: "empty" }, h("h1", {}, "Affichage impossible"), h("p", { class: "lead" }, e.message),
      h("button", { type: "button", onclick: render }, "Réessayer")));
  }
}

if (STATIC) { $("#run").remove(); $('nav a[href="#/configuration"]').remove(); }
const runBtn = $("#run");
async function runNow() {
  runBtn.disabled = true; runBtn.textContent = "Analyse en cours…";
  toast("Récupération des données. Cela peut prendre jusqu'à une minute si une source est lente.", false, true);
  try {
    await api("run", "POST"); await refresh();
    if (location.hash === "#/jour" || !location.hash) await render(); else location.hash = "#/jour";
    toast("Analyse publiée et enregistrée.");
  } catch (e) { toast(e.message, true); await refresh().catch(() => {}); }
  runBtn.disabled = false; runBtn.textContent = "Lancer l'analyse";
}
runBtn?.addEventListener("click", runNow);
addEventListener("hashchange", async (e) => {
  const parts = (url) => (url.split("#")[1] || "").split("/");
  const a = parts(e.oldURL), b = parts(e.newURL);
  await render();
  if (b[1] !== "historique" || a[1] !== "historique") scrollTo(0, 0);
  else if (b[3]) {  // jour choisi dans le calendrier : amener son detail a l'ecran
    const title = $("#detail h2");
    title?.focus({ preventScroll: true });
    title?.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }
});
// Une analyse planifiee peut etre publiee pendant que la page reste ouverte.
setInterval(async () => {
  const stamp = () => S?.static || S?.last_attempt?.id, before = stamp();
  try { await refresh(); if (stamp() !== before && /^(#\/jour)?$/.test(location.hash)) await render(); } catch { /* prochain essai */ }
}, STATIC ? 600000 : 60000);
render();
