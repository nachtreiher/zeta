"use strict";
// Linezeta admin panel. Talks to lz/admin.py (/api/...). No build step, no dependencies.

const S = { meta: null, robots: {}, pilots: {}, players: [], mailTo: null };

// ---------------------------------------------------------------- helpers
async function api(method, path, body) {
  const opt = { method, headers: {} };
  if (method !== "GET") {
    opt.headers["X-Admin"] = "1";
    opt.headers["Content-Type"] = "application/json";
    opt.body = JSON.stringify(body || {});
  }
  const res = await fetch(path, opt);
  let data = {};
  try { data = await res.json(); } catch (e) { /* empty */ }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

// el("div", {class: "x", onclick: fn}, "text", child, [children]) - text is always set as text, never HTML
function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k === "style" && typeof v === "object") Object.assign(n.style, v);
    else if (k === "value") n.value = v;
    else if (k === "checked") n.checked = !!v;
    else n.setAttribute(k, v === true ? "" : v);
  }
  const add = (c) => {
    if (c === null || c === undefined || c === false) return;
    if (Array.isArray(c)) c.forEach(add);
    else n.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  };
  kids.forEach(add);
  return n;
}
const $ = (sel, root) => (root || document).querySelector(sel);
const fmt = (n) => (n === null || n === undefined ? "—" : Number(n).toLocaleString("en-US"));
const stars = (n) => el("span", { class: "stars", title: `${n} stars` }, "★".repeat(n));

function ago(ms) {
  if (!ms) return "never";
  const s = Math.round((Date.now() - ms) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}
const when = (ms) => (ms ? new Date(ms).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—");

function toast(msg, bad) {
  const t = el("div", { class: "toast" + (bad ? " bad" : "") }, msg);
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), bad ? 6000 : 3000);
}

async function act(fn, okMsg) {
  try {
    const r = await fn();
    if (okMsg) toast(okMsg);
    return r;
  } catch (e) {
    toast(e.message, true);
    return null;
  }
}

function robotImg(id, cls) {
  const r = S.robots[id];
  return r && r.icon ? el("img", { src: `robots/${id}.png`, alt: "", loading: "lazy", class: cls })
    : el("div", { class: "noimg " + (cls || "") });
}

function rewardText(a) {
  if (!a) return "";
  const [type, num, id, level] = a;
  if (type === 5) return `${(S.robots[id] || {}).name || "Robot #" + id} Lv${level || 1}` + (num > 1 ? ` ×${num}` : "");
  return `${fmt(num)} ${S.meta.reward_types[type] || "type " + type}`;
}

// ---------------------------------------------------------------- modal
function modal(title, content, buttons, narrow) {
  const root = $("#modal-root");
  const close = () => { root.innerHTML = ""; document.removeEventListener("keydown", esc); };
  const esc = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", esc);
  const foot = buttons ? el("footer", {}, buttons(close)) : null;
  const box = el("div", { class: "modal" + (narrow ? " narrow" : "") },
    el("header", {}, el("h2", {}, title), el("button", { class: "x", onclick: close, title: "Close" }, "×")),
    el("div", { class: "content" }, content), foot);
  const bd = el("div", { class: "backdrop", onmousedown: (e) => { if (e.target === bd) close(); } }, box);
  root.innerHTML = "";
  root.appendChild(bd);
  return close;
}

function confirmBox(title, text, okLabel, onOk) {
  modal(title, el("p", {}, text), (close) => [
    el("button", { class: "btn", onclick: close }, "Cancel"),
    el("button", { class: "btn primary", onclick: async () => { close(); await onOk(); } }, okLabel),
  ], true);
}

// A grid of every robot with search and filters; onPick(robot) when one is clicked.
function robotPicker(onPick, selected) {
  const q = el("input", { placeholder: "Search name or id…", style: { flex: 1 } });
  const starSel = el("select", {}, el("option", { value: "" }, "All stars"),
    [1, 2, 3, 4, 5, 6, 7].map((s) => el("option", { value: s }, "★".repeat(s))));
  const colorSel = el("select", {}, el("option", { value: "" }, "All colors"),
    ["red", "blue", "green", "yellow", "violet"].map((c) => el("option", { value: c }, c)));
  const grid = el("div", { class: "grid picker" });
  const draw = () => {
    const text = q.value.trim().toLowerCase();
    grid.innerHTML = "";
    const list = S.meta.robots.filter((r) =>
      (!text || r.name.toLowerCase().includes(text) || String(r.id) === text) &&
      (!starSel.value || r.rare === +starSel.value) && (!colorSel.value || r.color === colorSel.value));
    for (const r of list.slice(0, 400)) {
      grid.appendChild(el("div", {
        class: "pick" + (selected === r.id ? " on" : ""), title: `#${r.id} ${r.name} · ${r.rare}★ · max Lv${r.max_lv}`,
        onclick: () => onPick(r),
      }, robotImg(r.id), el("span", {}, r.name), stars(r.rare)));
    }
    if (!list.length) grid.appendChild(el("div", { class: "empty" }, "No robot matches."));
  };
  [q, starSel, colorSel].forEach((x) => x.addEventListener("input", draw));
  draw();
  setTimeout(() => q.focus(), 30);
  return el("div", {}, el("div", { class: "row", style: { marginBottom: "12px" } }, q, starSel, colorSel), grid);
}

function numField(label, value, min, max, attrs) {
  const input = el("input", Object.assign({ type: "number", value, min, max }, attrs || {}));
  return [el("label", { class: "f" }, label, input), input];
}

// ---------------------------------------------------------------- router
const pages = {
  overview: pageOverview, players: pagePlayers, mail: pageMail, events: pageEvents, login: pageLogin, news: pageNews,
  coupons: pageCoupons, notices: pageNotices, rankings: pageRankings, chat: pageChat,
};

async function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/");
  const page = pages[parts[0]] ? parts[0] : "overview";
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("on", a.dataset.page === page));
  const main = $("#main");
  try {
    const view = parts[0] === "players" && parts[1] ? await pagePlayer(+parts[1], parts[2] || "resources")
      : parts[0] === "events" && parts[1] === "file" ? await pageEventsFile()
      : await pages[page](parts[1]);
    main.innerHTML = "";
    main.appendChild(view);
  } catch (e) {
    main.innerHTML = "";
    main.appendChild(el("div", { class: "card err" }, "Could not load this page: " + e.message));
  }
}
const rerender = () => route();

// ---------------------------------------------------------------- overview
async function pageOverview() {
  const [o, p] = await Promise.all([api("GET", "/api/overview"), api("GET", "/api/players")]);
  S.players = p.players;
  const stat = (label, value, extra) => el("div", { class: "stat" }, el("small", {}, label), el("b", {}, value), extra || null);
  const recent = [...p.players].sort((a, b) => b.last_seen - a.last_seen).slice(0, 8);
  return el("div", {},
    el("h1", {}, "Overview"),
    el("p", { class: "sub" }, `Server time ${when(o.server_time)} · in-game (Korean) time ${o.kst}`),
    el("div", { class: "grid stats", style: { marginBottom: "18px" } },
      stat("Players", fmt(o.pilots), o.players !== o.pilots ? el("div", { class: "muted small" }, `${o.players - o.pilots} without a character`) : null),
      stat("Online in last 24 h", fmt(o.active_today)),
      stat("Robots owned", fmt(o.robots)),
      stat("Gems held", fmt(o.gems)),
      stat("Gold held", fmt(o.gold)),
      stat("Unclaimed mail", fmt(o.unread_mail)),
      stat("VIP or VVIP now", fmt(o.vip)),
      stat("In chat now", o.chat_online === null ? "off" : fmt(o.chat_online))),
    el("div", { class: "two" },
      el("div", { class: "card" }, el("div", { class: "row" }, el("h2", {}, "Recently played"), el("span", { class: "spacer" }),
        el("a", { href: "#/players" }, "All players")),
      playerTable(recent)),
      el("div", { class: "card" }, el("h2", {}, "Events live now"), eventSummary(o.events),
        el("div", { style: { marginTop: "12px" } }, el("a", { href: "#/events" }, "Edit events")))));
}

function eventSummary(ev) {
  const items = [];
  const range = (i) => `until ${when(i.end_ts)}`;
  const bonusName = { 1: "drop rate", 2: "“+” robots", 3: "gold", 4: "energy cost" };
  if (ev.special_planets) items.push(["Special planets", `${ev.special_planets} open`]);
  for (const b of ev.planet_bonuses) {
    const where = b.dungeon_id >= 10000 ? ["all normal planets", "all special planets", "", "", "", "normal 2 planets", "normal 3 planets"][b.dungeon_id - 10000] || `category ${b.dungeon_id - 10000}` : `planet ${b.dungeon_id}`;
    items.push([`${bonusName[b.event_type] || "bonus"} ${b.event_value}%`, `${where}, ${range(b)}`]);
  }
  for (const s of ev.skillup) items.push([`Skill-up ×${s.event_value / 100}`, range(s)]);
  for (const g of ev.gacha) items.push(["Special capsule", `${g.event_sub_type === 32 ? "Elemental" : "Madchen"} Armor, ${range(g)}`]);
  for (const g of ev.gem) items.push(["Gem-pack bonus", `${g.bonus_list.join(" / ")}, ${range(g)}`]);
  if (ev.calendar_today) items.push(["Today's login stamp", rewardText(ev.calendar_today)]);
  for (const k of ev.coupons || []) items.push([`Coupon ${k.code}`, `${rewardText(k.reward)}, used ${k.used}${k.uses ? " of " + k.uses : ""} times, ${range(k)}`]);
  if (!items.length) return el("div", { class: "empty" }, "No event is running.");
  const list = el("div", { class: "ev-list" }, items.map(([a, b]) => el("div", { class: "ev" }, el("b", {}, a), el("span", { class: "muted" }, b))));
  if (ev.planet_bonuses_soon && ev.planet_bonuses_soon.length) {
    list.appendChild(el("div", { class: "muted small" }, "Coming up: " + ev.planet_bonuses_soon.map((b) =>
      `${bonusName[b.event_type]} ${b.event_value}% from ${when(b.start_ts)}`).join("; ")));
  }
  return list;
}

// ---------------------------------------------------------------- players
function playerTable(list) {
  if (!list.length) return el("div", { class: "empty" }, "No players yet.");
  return el("table", {},
    el("thead", {}, el("tr", {}, ["Player", "ID", "Lv", "Gems", "Gold", "Energy", "Robots", "Last seen"].map((h, i) =>
      el("th", { class: i >= 2 && i <= 6 ? "num" : "" }, h)))),
    el("tbody", {}, list.map((p) => el("tr", { class: "click", onclick: () => { location.hash = `#/players/${p.uid}`; } },
      el("td", {}, p.nick || el("i", { class: "muted" }, "no character yet")),
      el("td", { class: "muted" }, p.uid),
      el("td", { class: "num" }, p.level),
      el("td", { class: "num" }, fmt(p.gem)),
      el("td", { class: "num" }, fmt(p.gold)),
      el("td", { class: "num" }, `${p.energy}/${p.energy_max}`),
      el("td", { class: "num" }, `${p.robots}/${p.inven_max}`),
      el("td", { class: "muted" }, ago(p.last_seen))))));
}

async function pagePlayers() {
  const p = await api("GET", "/api/players");
  S.players = p.players;
  const holder = el("div", {}, playerTable(p.players));
  const q = el("input", { placeholder: "Search name or ID…", style: { width: "260px" }, oninput: () => {
    const t = q.value.trim().toLowerCase();
    holder.innerHTML = "";
    holder.appendChild(playerTable(p.players.filter((x) => !t || x.nick.toLowerCase().includes(t) || String(x.uid).includes(t))));
  } });
  return el("div", {}, el("h1", {}, "Players"), el("p", { class: "sub" }, `${p.players.length} accounts. Pick one to edit.`),
    el("div", { class: "card" }, el("div", { class: "row", style: { marginBottom: "10px" } }, q), holder));
}

async function pagePlayer(uid, tab) {
  const p = await api("GET", `/api/players/${uid}`);
  const pilot = S.pilots[p.pilot];
  const tabs = [["resources", "Resources"], ["hangar", "Hangar", `${p.robots}/${p.inven_max}`], ["pilots", "Pilots", p.pilots_owned.length],
    ["mail", "Mailbox", p.mail.length], ["more", "VIP and more"]];
  const body = { resources: tabResources, hangar: tabHangar, pilots: tabPilots, mail: tabMail, more: tabMore }[tab] || tabResources;
  return el("div", {},
    el("div", { class: "small", style: { marginBottom: "12px" } }, el("a", { href: "#/players" }, "Back to players")),
    el("div", { class: "phead" },
      el("div", { class: "avatar" }, pilot ? el("img", { src: `pilots/${p.pilot}.png`, alt: "", style: { objectPosition: "top" } }) : null),
      el("div", {},
        el("h1", {}, p.nick || "(no character yet)", el("span", { class: "pill acc" }, `Lv ${p.level}`)),
        el("div", { class: "muted" }, `ID ${p.uid} · pilot ${pilot ? pilot.name : p.pilot} · last seen ${ago(p.last_seen)} · joined ${when(p.created)}`),
        el("div", { class: "row small", style: { marginTop: "6px" } },
          el("span", { class: "pill" + (p.tutorial_clear ? " ok" : " warn") }, p.tutorial_clear ? "tutorial done" : "in tutorial"),
          p.vip ? el("span", { class: "pill acc" }, p.vip === 2 ? "VVIP" : "VIP") : null,
          el("span", { class: "pill" }, `${p.login_days} login days`),
          el("span", { class: "pill" }, `${p.achievements} achievements`),
          el("span", { class: "pill" }, `${p.friends.length} friends`)))),
    el("div", { class: "tabs" }, tabs.map(([key, label, count]) => el("button", {
      class: key === tab ? "on" : "", onclick: () => { location.hash = `#/players/${uid}/${key}`; },
    }, label, count !== undefined ? el("span", { class: "pill" }, count) : null))),
    body(p));
}

function tabResources(p) {
  const L = S.meta.limits;
  const fields = [
    ["gem", "Gems", "Rare capsule costs 5"], ["gold", "Gold", ""], ["energy", "Energy", `max ${p.energy_max} at this level; regenerates 1 per 5 min`],
    ["helper_point", "Helper points", "Helper capsule costs 200"], ["ticket", "Shooting-star tickets", ""],
    ["zeta_ticket", "Zeta tickets", ""], ["inven_max", "Hangar size", `${p.robots} robots now; max ${L.inven_max[1]}`],
    ["friend_max_buy", "Bought friend slots", ""],
  ];
  const inputs = {};
  const cards = fields.map(([key, label, hint]) => {
    inputs[key] = el("input", { type: "number", value: p[key], min: L[key][0], max: L[key][1] });
    const quick = {
      gem: [["+10", 10], ["+100", 100]], gold: [["+10k", 10000], ["+1M", 1000000]], energy: [["Refill", p.energy_max - p.energy]],
      helper_point: [["+200", 200], ["+2000", 2000]], ticket: [["+1", 1], ["+10", 10]], zeta_ticket: [["+1", 1], ["+10", 10]],
    }[key] || [];
    return el("div", { class: "stat" }, el("small", {}, label), inputs[key],
      el("div", { class: "row", style: { marginTop: "8px", gap: "6px" } },
        quick.map(([t, d]) => el("button", { class: "btn sm", onclick: () => { inputs[key].value = Math.max(0, (+inputs[key].value || 0) + d); } }, t)),
        hint ? el("span", { class: "hint" }, hint) : null));
  });
  const nick = el("input", { value: p.nick, maxlength: 16 });
  const level = el("select", {}, S.meta.levels.map((l) => el("option", { value: l.level, selected: l.level === p.level }, `Lv ${l.level}`)));
  const exp = el("input", { type: "number", value: p.exp, min: 0 });
  level.addEventListener("change", () => {
    const l = S.meta.levels.find((x) => x.level === +level.value);
    exp.value = l ? l.exp : exp.value;
  });
  const save = async () => {
    const body = {};
    for (const [key] of fields) if (String(inputs[key].value) !== String(p[key])) body[key] = inputs[key].value;
    if (nick.value !== p.nick) body.nick = nick.value;
    if (String(exp.value) !== String(p.exp)) body.exp = exp.value;
    if (!Object.keys(body).length) return toast("Nothing changed.");
    if (await act(() => api("POST", `/api/players/${p.uid}`, body), "Saved.")) rerender();
  };
  return el("div", {},
    el("div", { class: "card" }, el("h2", {}, "Profile"),
      el("div", { class: "row" }, el("label", { class: "f" }, "Nickname", nick), el("label", { class: "f" }, "Player level", level),
        el("label", { class: "f" }, "Experience", exp), el("div", { class: "muted small", style: { alignSelf: "flex-end", paddingBottom: "8px" } },
          "Picking a level sets the experience to that level's start."))),
    el("div", { class: "grid res" }, cards),
    el("div", { class: "row", style: { marginTop: "18px" } },
      el("button", { class: "btn primary", onclick: save }, "Save changes"),
      el("button", { class: "btn", onclick: rerender }, "Discard"),
      el("span", { class: "note" }, "The game shows new values after its next refresh; reopen the app if a number looks stale.")),
    p.friends.length ? el("div", { class: "card", style: { marginTop: "18px" } }, el("h2", {}, "Friends"),
      el("div", { class: "row" }, p.friends.map((f) => el("a", { class: "pill", href: `#/players/${f.uid}` }, `${f.nick} · ${f.uid}`)))) : null);
}

function tabHangar(p) {
  const q = el("input", { placeholder: "Filter by name…", style: { width: "220px" } });
  const sort = el("select", {}, [["slot", "Newest last"], ["new", "Newest first"], ["rare", "Stars"], ["level", "Level"], ["name", "Name"]]
    .map(([v, t]) => el("option", { value: v }, t)));
  const grid = el("div", { class: "grid robots" });
  const draw = () => {
    const t = q.value.trim().toLowerCase();
    const keyFn = { slot: (r) => r.slot, new: (r) => -r.slot, rare: (r) => -r.rare * 1000 - r.level, level: (r) => -r.level, name: (r) => r.name }[sort.value];
    const list = p.robot_list.filter((r) => !t || r.name.toLowerCase().includes(t))
      .sort((a, b) => { const x = keyFn(a), y = keyFn(b); return x < y ? -1 : x > y ? 1 : 0; });
    grid.innerHTML = "";
    for (const r of list) {
      grid.appendChild(el("div", { class: "robot", title: `#${r.id} ${r.name}${r.squad ? " · " + r.squad : ""}`, onclick: () => editRobot(p, r) },
        r.squad ? el("span", { class: "tag" }, r.squad.startsWith("Friend") ? "LEAD" : r.squad.replace("Squad ", "S").replace(" leader", "★")) : null,
        r.locked ? el("span", { class: "lock", title: "Locked (protected from selling)" }, "locked") : null,
        robotImg(r.id), el("div", { class: "nm" }, r.name), stars(r.rare),
        el("div", { class: "lv" }, `Lv ${r.level}/${r.max_lv}` + (r.hp + r.atk + r.rec ? ` · +${r.hp + r.atk + r.rec}` : ""))));
    }
    if (!list.length) grid.appendChild(el("div", { class: "empty" }, "The hangar is empty."));
  };
  q.addEventListener("input", draw);
  sort.addEventListener("input", draw);
  draw();
  const full = p.robots >= p.inven_max;
  return el("div", {},
    el("div", { class: "row", style: { marginBottom: "14px" } }, q, sort, el("span", { class: "spacer" }),
      el("span", { class: full ? "pill warn" : "pill" }, `${p.robots} / ${p.inven_max} slots`),
      el("button", { class: "btn primary", onclick: () => addRobots(p) }, "+ Add robots")),
    grid);
}

function editRobot(p, r) {
  const [lvL, lv] = numField(`Level (1–${r.max_lv})`, r.level, 1, r.max_lv);
  const [skL, sk] = numField(`Skill level (1–${r.skill_max})`, r.skill, 1, r.skill_max);
  const [hpL, hp] = numField("+HP (0–99)", r.hp, 0, 99);
  const [atL, at] = numField("+ATK (0–99)", r.atk, 0, 99);
  const [reL, re] = numField("+REC (0–99)", r.rec, 0, 99);
  const lock = el("input", { type: "checkbox", checked: r.locked });
  const content = el("div", {},
    el("div", { class: "chosen", style: { marginBottom: "16px" } }, robotImg(r.id),
      el("div", {}, el("b", {}, r.name), el("div", {}, stars(r.rare)), el("div", { class: "muted small" }, `#${r.id} · ${r.color} · slot ${r.slot}` + (r.squad ? ` · ${r.squad}` : "")))),
    el("div", { class: "row" }, lvL, el("button", { class: "btn sm", style: { alignSelf: "flex-end", marginBottom: "4px" }, onclick: () => { lv.value = r.max_lv; sk.value = r.skill_max; } }, "Max all"), skL),
    el("div", { class: "row", style: { marginTop: "12px" } }, hpL, atL, reL),
    el("label", { class: "check", style: { marginTop: "14px" } }, lock, "Locked (the player can't sell or fuse it)"));
  modal("Edit robot", content, (close) => [
    el("button", { class: "btn danger", style: { marginRight: "auto" }, onclick: () => confirmBox("Delete robot?",
      `Remove ${r.name} (Lv ${r.level}) from ${p.nick}'s hangar? This can't be undone.`, "Delete", async () => {
        if (await act(() => api("DELETE", `/api/robots/${r.slot}`), "Robot deleted.")) rerender();
      }) }, "Delete"),
    el("button", { class: "btn", onclick: close }, "Cancel"),
    el("button", { class: "btn primary", onclick: async () => {
      const ok = await act(() => api("POST", `/api/robots/${r.slot}`, { level: lv.value, skill: sk.value, hp: hp.value, atk: at.value, rec: re.value, locked: lock.checked }), "Robot saved.");
      if (ok) { close(); rerender(); }
    } }, "Save"),
  ]);
}

function addRobots(p) {
  let chosen = null;
  const [lvL, lv] = numField("Level", 1, 1, 99);
  const [cnL, cn] = numField("Copies", 1, 1, 50);
  const [skL, sk] = numField("Skill level", 1, 1, 10);
  const [hpL, hp] = numField("+HP", 0, 0, 99);
  const [atL, at] = numField("+ATK", 0, 0, 99);
  const [reL, re] = numField("+REC", 0, 0, 99);
  const head = el("div", { class: "chosen", style: { marginBottom: "14px" } }, el("span", { class: "muted" }, "Pick a robot below."));
  const setChosen = (r) => {
    chosen = r;
    lv.max = r.max_lv; sk.max = r.skill_max;
    if (+lv.value > r.max_lv) lv.value = r.max_lv;
    if (+sk.value > r.skill_max) sk.value = r.skill_max;
    head.innerHTML = "";
    head.append(robotImg(r.id), el("div", {}, el("b", {}, r.name), el("div", {}, stars(r.rare)),
      el("div", { class: "muted small" }, `#${r.id} · ${r.color} · max Lv ${r.max_lv} · skill max ${r.skill_max}`)),
      el("button", { class: "btn sm", style: { marginLeft: "auto" }, onclick: () => { lv.value = r.max_lv; sk.value = r.skill_max; } }, "Max level & skill"));
    pickerHolder.querySelectorAll(".pick").forEach((x) => x.classList.toggle("on", x.title.startsWith(`#${r.id} `)));
  };
  const pickerHolder = robotPicker(setChosen);
  const free = p.inven_max - p.robots;
  const content = el("div", {}, head,
    el("div", { class: "row", style: { marginBottom: "14px" } }, lvL, skL, cnL, hpL, atL, reL),
    free < 1 ? el("div", { class: "note", style: { marginBottom: "12px" } }, "The hangar is full. Robots are still added, but the player can't get new drops until they make room; consider raising the hangar size.") : null,
    pickerHolder);
  modal(`Add robots to ${p.nick}`, content, (close) => [
    el("button", { class: "btn", onclick: close }, "Cancel"),
    el("button", { class: "btn primary", onclick: async () => {
      if (!chosen) return toast("Pick a robot first.", true);
      const ok = await act(() => api("POST", `/api/players/${p.uid}/robots`, { id: chosen.id, level: lv.value, count: cn.value, skill: sk.value, hp: hp.value, atk: at.value, rec: re.value }),
        `Added ${cn.value}× ${chosen.name}.`);
      if (ok) { close(); rerender(); }
    } }, "Add"),
  ]);
}

function tabPilots(p) {
  const set = (body, msg) => act(() => api("POST", `/api/players/${p.uid}/pilots`, body), msg).then((ok) => ok && rerender());
  return el("div", { class: "grid pilots" }, S.meta.pilots.map((pl) => {
    const owned = p.pilots_owned.includes(pl.id), sel = p.pilot === pl.id;
    return el("div", { class: "pilot" + (sel ? " sel" : "") + (owned ? "" : " off") },
      el("div", { class: "pic", style: { backgroundImage: `url(pilots/${pl.id}.png)` } },
        el("span", { class: "pill" + (sel ? " acc" : owned ? " ok" : "") }, sel ? "Selected" : owned ? "Owned" : "Not owned")),
      el("div", { class: "body" }, el("b", {}, pl.name),
        el("span", { class: "muted small" }, `${pl.skill || "—"} · ${pl.price ? pl.price + " gems" : "free"}`),
        el("div", { class: "row", style: { gap: "6px" } },
          !owned ? el("button", { class: "btn sm", onclick: () => set({ pilot: pl.id, owned: true }, `${pl.name} given.`) }, "Give") : null,
          owned && !sel && pl.id !== 1 ? el("button", { class: "btn sm danger", onclick: () => set({ pilot: pl.id, owned: false }, `${pl.name} removed.`) }, "Remove") : null,
          !sel ? el("button", { class: "btn sm", onclick: () => set({ pilot: pl.id, select: true }, `${pl.name} selected.`) }, "Select") : null)));
  }));
}

function tabMail(p) {
  const typeName = { 1: "Friend message", 2: "Friend request", 4: "Login bonus", 10: "Reward", 12: "Newcomer bonus" };
  return el("div", {},
    el("div", { class: "row", style: { marginBottom: "12px" } }, el("span", { class: "muted" }, "Mail waiting in the player's in-game mailbox. Claimed mail is deleted by the game."),
      el("span", { class: "spacer" }), el("button", { class: "btn primary", onclick: () => { S.mailTo = p.uid; location.hash = "#/mail"; } }, "Send mail to this player")),
    el("div", { class: "card" }, p.mail.length ? p.mail.map((m) => el("div", { class: "mail-item" },
      el("div", { style: { width: "150px", flex: "none" } }, el("b", {}, m.from), el("div", { class: "muted small" }, typeName[m.type] || `type ${m.type}`), el("div", { class: "muted small" }, when(m.sent))),
      el("div", { class: "txt" }, m.text, m.attach ? el("div", { style: { marginTop: "6px" } }, el("span", { class: "pill" }, "Attached: " + rewardText(m.attach))) : null),
      el("span", { class: "pill" + (m.read ? "" : " ok") }, m.read ? "claimed" : "unread"),
      el("button", { class: "btn sm danger", onclick: () => confirmBox("Delete mail?", "Remove this mail from the player's mailbox?", "Delete", async () => {
        if (await act(() => api("DELETE", `/api/mail/${m.id}`), "Mail deleted.")) rerender();
      }) }, "Delete"))) : el("div", { class: "empty" }, "The mailbox is empty.")));
}

const timeText = (cs) => `${Math.floor(cs / 6000)}:${pad(Math.floor(cs / 100) % 60)}.${pad(cs % 100)}`;
const playerLink = (x) => el("a", { href: `#/players/${x.uid}` }, `${x.nick || "?"} (${x.uid})`);

function tabMore(p) {
  const now = Date.now();
  const left = (end) => (end > now ? `ends ${when(end)}` : "off");
  const [dL, days] = numField("Days", 7, 1, 3650);
  const vip = (type, d, msg) => act(() => api("POST", `/api/players/${p.uid}/vip`, { type, days: d }), msg).then((ok) => ok && rerender());
  const line = (label, value) => el("div", { class: "item" }, el("b", { style: { width: "190px", flex: "none" } }, label), el("div", {}, value));
  const list = (xs, empty) => (xs.length ? xs.reduce((a, x, i) => a.concat(i ? [", ", x] : [x]), []) : el("span", { class: "muted" }, empty));
  return el("div", {},
    el("div", { class: "card" }, el("h2", {}, "VIP service"),
      line("VIP", left(p.vip_end)),
      line("VVIP", left(p.vvip_end)),
      el("div", { class: "row", style: { marginTop: "12px" } }, dL,
        el("button", { class: "btn", style: { alignSelf: "flex-end" }, onclick: () => vip(1, days.value, `VIP +${days.value} days.`) }, "Add VIP days"),
        el("button", { class: "btn", style: { alignSelf: "flex-end" }, onclick: () => vip(2, days.value, `VVIP +${days.value} days.`) }, "Add VVIP days"),
        el("span", { class: "spacer" }),
        p.vip_end > now ? el("button", { class: "btn danger", style: { alignSelf: "flex-end" }, onclick: () => vip(1, 0, "VIP ended.") }, "End VIP") : null,
        p.vvip_end > now ? el("button", { class: "btn danger", style: { alignSelf: "flex-end" }, onclick: () => vip(2, 0, "VVIP ended.") }, "End VVIP") : null),
      el("div", { class: "note", style: { marginTop: "10px" } }, "VIP time waits while VVIP runs. The game shows the change after its next refresh.")),
    el("div", { class: "card" }, el("h2", {}, "Referral"),
      line("Referred by", p.referred_by ? playerLink(p.referred_by) : el("span", { class: "muted" }, "nobody")),
      line(`Players referred (${p.referrals.length})`, list(p.referrals.map(playerLink), "none")),
      line("Count rewards claimed", list(p.referral_rewards.map(String), "none"))),
    el("div", { class: "card" }, el("h2", {}, "Rankings this week"),
      line("League", p.league.rank ? `rank ${p.league.rank}, ${fmt(p.league.points)} points` : el("span", { class: "muted" }, "no points")),
      Object.entries(p.time_attack).map(([t, x]) => line(`Time attack ${["", "Rank 50", "Rank 100", "no limit"][t]}`,
        x.rank ? `rank ${x.rank}, ${timeText(x.time_cs)}` : el("span", { class: "muted" }, "no record")))),
    el("div", { class: "card" }, el("h2", {}, "Other"),
      line("Coupons used", list(p.coupons.map((c) => `${c.code} (${when(c.ts)})`), "none")),
      line("Shop rewards claimed", list(p.social, "none")),
      line("Game data transfer", p.transfer_open ? "open: the player can move to a new device" : "closed")));
}

// ---------------------------------------------------------------- mail
async function pageMail() {
  const p = await api("GET", "/api/players");
  const players = p.players.filter((x) => x.initialized);
  const preset = S.mailTo;
  S.mailTo = null;
  const allBox = el("input", { type: "radio", name: "to", checked: !preset });
  const someBox = el("input", { type: "radio", name: "to", checked: !!preset });
  const checks = players.map((x) => [x.uid, el("input", { type: "checkbox", checked: x.uid === preset })]);
  const list = el("div", { class: "row", style: { marginTop: "10px", gap: "8px 18px" } },
    checks.map(([uid, c]) => { const x = players.find((y) => y.uid === uid); return el("label", { class: "check" }, c, `${x.nick} `, el("span", { class: "muted small" }, uid)); }));
  const syncList = () => { list.style.display = someBox.checked ? "" : "none"; };
  [allBox, someBox].forEach((b) => b.addEventListener("change", syncList));
  checks.forEach(([, c]) => c.addEventListener("change", () => { someBox.checked = true; syncList(); }));
  syncList();

  const from = el("input", { value: "GM", maxlength: 16 });
  const text = el("textarea", { rows: 5, style: { width: "100%" }, placeholder: "Message shown in the in-game mailbox" });
  const type = el("select", {}, el("option", { value: "" }, "No attachment"),
    Object.entries(S.meta.reward_types).map(([k, v]) => el("option", { value: k }, v)));
  const [amL, amount] = numField("Amount", 100, 1);
  const [lvL, level] = numField("Level", 1, 1, 99);
  const [cpL, copies] = numField("Copies", 1, 1, 50);
  let robot = null;
  const robotBtn = el("button", { class: "btn", onclick: () => {
    const close = modal("Choose a robot", robotPicker((r) => { robot = r; level.max = r.max_lv; if (+level.value > r.max_lv) level.value = r.max_lv; close(); syncAttach(); }, robot && robot.id));
  } }, "Choose robot…");
  const robotShow = el("div", { class: "row" });
  const attachRow = el("div", { class: "row", style: { marginTop: "12px" } });
  const syncAttach = () => {
    attachRow.innerHTML = "";
    if (!type.value) return;
    if (type.value === "5") {
      robotShow.innerHTML = "";
      if (robot) robotShow.append(robotImg(robot.id, "mini"), el("b", {}, robot.name), stars(robot.rare));
      attachRow.append(robotBtn, robotShow, lvL, cpL);
    } else attachRow.append(amL);
  };
  type.addEventListener("change", syncAttach);

  const send = async () => {
    const body = { text: text.value, from: from.value };
    if (allBox.checked) body.all = true;
    else body.uids = checks.filter(([, c]) => c.checked).map(([uid]) => uid);
    if (type.value === "5") {
      if (!robot) return toast("Choose the robot to attach.", true);
      body.attach = { type: 5, id: robot.id, level: level.value, number: copies.value };
    } else if (type.value) body.attach = { type: +type.value, number: amount.value };
    const n = allBox.checked ? players.length : body.uids.length;
    confirmBox("Send mail?", `Send this mail to ${n} player${n === 1 ? "" : "s"}?` + (body.attach ? ` Each gets the attachment when they open it.` : ""), "Send", async () => {
      const r = await act(() => api("POST", "/api/mail", body));
      if (r) { toast(`Mail sent to ${r.sent} player${r.sent === 1 ? "" : "s"}.`); text.value = ""; }
    });
  };
  return el("div", {}, el("h1", {}, "Send mail"),
    el("p", { class: "sub" }, "Mail arrives in the in-game mailbox. An attachment is granted when the player opens the mail."),
    el("div", { class: "card" }, el("h2", {}, "To"),
      el("div", { class: "row" }, el("label", { class: "check" }, allBox, `All players (${players.length})`), el("label", { class: "check" }, someBox, "Chosen players")),
      list),
    el("div", { class: "card" }, el("h2", {}, "Message"),
      el("div", { class: "row", style: { marginBottom: "12px" } }, el("label", { class: "f" }, "From", from)),
      text,
      el("div", { class: "muted small", style: { marginTop: "6px" } }, "Avoid the | character: the game uses it to separate translations of one mail.")),
    el("div", { class: "card" }, el("h2", {}, "Attachment"), type, attachRow),
    el("button", { class: "btn primary", onclick: send }, "Send mail"));
}

// ---------------------------------------------------------------- events.json, shared
// The Events, Login bonus and News pages all edit server/events.json: they read it, change one part and
// send the whole file back. The server checks it before it writes it.
const EV_KINDS = {
  dungeon_events: "Planet bonus", skillup_events: "Skill-up bonus", gacha_events: "Special capsule",
  gem_events: "Gem-pack bonus", special_dungeons: "Special planets",
};
const BONUS_NAMES = { 1: "Drop rate", 2: "\"+\" robots", 3: "Gold", 4: "Energy cost" };
const WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const GEM_PACKS = [1, 6, 12, 30, 60, 85];
const pad = (n) => String(n).padStart(2, "0");
const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const dateOf = (s) => { const [y, m, d] = s.slice(0, 10).split("-").map(Number); return new Date(y, m - 1, d); };
const isoDay = (d) => ((d.getDay() + 6) % 7) + 1;   // 1 = Monday, as in events.json
const kstNow = () => { const n = new Date(); return new Date(n.getTime() + (n.getTimezoneOffset() + 540) * 60000); };

async function loadEvents() {
  const ev = await api("GET", "/api/events");
  try {
    ev.data = JSON.parse(ev.text || "{}");
  } catch (e) {
    throw new Error("events.json is not valid JSON. Correct it in the file editor (Events, Edit file).");
  }
  return ev;
}

const saveEvents = (data, okMsg) => act(() => api("PUT", "/api/events", { text: JSON.stringify(data, null, 1) + "\n" }), okMsg);

function selectBox(options, value) {
  const s = el("select", {}, options.map(([v, t]) => el("option", { value: v }, t)));
  s.value = String(value);
  return s;
}

function planetName(id) {
  if (id >= 10000) return `All ${(S.meta.planet_categories[id - 10000] || `category ${id - 10000}`).toLowerCase()} planets`;
  const p = S.meta.planets.find((x) => x.id === id);
  return p ? p.name : `Planet ${id}`;
}

function evTitle(kind, e) {
  if (kind === "dungeon_events") return e.type === 4 ? `Energy cost ${e.value}%` : `${BONUS_NAMES[e.type] || "Bonus"} x${e.value / 100}`;
  if (kind === "skillup_events") return `Skill-up x${e.value / 100}`;
  if (kind === "gacha_events") return `${e.event_sub_type === 32 ? "Elemental" : "Madchen"} Armor capsule`;
  if (kind === "gem_events") return "Gem-pack bonus";
  return `Special planets (${(e.planets || [e.planet]).length})`;
}

function evWhere(kind, e) {
  if (kind === "dungeon_events") {
    const names = (e.planets || [e.planet]).map(planetName);
    return names.length > 3 ? `${names.slice(0, 3).join(", ")} and ${names.length - 3} more` : names.join(", ");
  }
  if (kind === "gem_events") return GEM_PACKS.map((p, i) => `${p}: +${(e.bonus || [])[i] || 0}`).join(", ");
  return "";
}

function timingText(e) {
  if (e.always) return "always on";
  if (e.days) return `every ${e.days.map((d) => WEEK[d - 1]).join(", ")}` + (e.from || e.to ? `, ${e.from || "00:00"} to ${e.to || "24:00"}` : "");
  if (e.start) return `${e.start} to ${e.end}`;
  return "no time set";
}

// Is the entry on during some part of this day ("YYYY-MM-DD", local time)?
function onDay(e, day) {
  if (e.always) return true;
  if (e.days) return e.days.includes(isoDay(dateOf(day)));
  if (e.start && e.end) {
    let last = e.end.trim().slice(0, 10);
    if (/ 00:00$/.test(e.end.trim())) last = ymd(new Date(dateOf(last).getTime() - 86400000));   // ends at midnight
    return e.start.slice(0, 10) <= day && day <= last;
  }
  return false;
}

function eventItems(data) {
  const out = [];
  for (const kind of Object.keys(EV_KINDS)) {
    (Array.isArray(data[kind]) ? data[kind] : []).forEach((e, idx) => out.push({ kind, idx, e }));
  }
  return out;
}

// Check boxes for planets, grouped by category. Ids that are selected but not listed are kept.
function planetChecks(selected, withCategories, cats) {
  const boxes = new Map();
  const box = (id, label) => {
    const c = el("input", { type: "checkbox", checked: selected.includes(id) });
    boxes.set(id, c);
    return el("label", { class: "check" }, c, label);
  };
  const groups = [];
  if (withCategories) {
    groups.push(el("div", { class: "checks" }, Object.keys(S.meta.planet_categories).map((k) => box(10000 + +k, planetName(10000 + +k)))));
  }
  for (const cat of cats) {
    // 1250-1290 are the weekday planets the client opens by itself
    const list = S.meta.planets.filter((p) => p.category === cat && !(p.id >= 1250 && p.id <= 1290));
    const on = list.filter((p) => selected.includes(p.id)).length;
    const all = (v) => list.forEach((p) => { boxes.get(p.id).checked = v; });
    groups.push(el("details", { open: cats.length === 1 || on > 0 },
      el("summary", {}, `${S.meta.planet_categories[cat]} planets`),
      el("div", { class: "row", style: { margin: "4px 0" } },
        el("button", { class: "btn sm", onclick: () => all(true) }, "Select all"),
        el("button", { class: "btn sm", onclick: () => all(false) }, "Clear")),
      el("div", { class: "checks" }, list.map((p) => box(p.id, `${p.name} (${p.id})`)))));
  }
  return {
    node: el("div", {}, groups),
    value: () => [...[...boxes].filter(([, c]) => c.checked).map(([id]) => id), ...selected.filter((id) => !boxes.has(id))],
  };
}

function wholeNumber(input, name) {
  const v = +input.value;
  if (!Number.isInteger(v) || v < 0) throw new Error(`${name} must be a whole number.`);
  return v;
}

// "When" fields shared by events, coupons and image notices: on dates, every week or always.
// read() returns the timing keys of events.json or throws an Error with a message for the user.
function timingFields(e0, day) {
  const mode0 = e0.always ? "always" : e0.days ? "weekly" : "dates";
  const radios = {};
  const modeRow = el("div", { class: "row" }, [["dates", "On dates"], ["weekly", "Every week"], ["always", "Always"]].map(([k, t]) => {
    radios[k] = el("input", { type: "radio", name: "when", checked: k === mode0 });
    return el("label", { class: "check" }, radios[k], t);
  }));
  const split = (s) => (s || "").trim().split(/\s+/);
  const [sd0, st0] = e0.start ? split(e0.start) : [day];
  const [ed0, et0] = e0.end ? split(e0.end) : [day];
  const sd = el("input", { type: "date", value: sd0 }), st = el("input", { type: "time", value: st0 || "00:00" });
  const ed = el("input", { type: "date", value: ed0 }), et = el("input", { type: "time", value: et0 || "23:59" });
  const wd = WEEK.map((n, i) => el("input", { type: "checkbox", checked: e0.days ? e0.days.includes(i + 1) : i + 1 === isoDay(dateOf(day)) }));
  const wf = el("input", { type: "time", value: e0.from || "" }), wt = el("input", { type: "time", value: e0.to || "" });
  const datesBox = el("div", { class: "row" },
    el("label", { class: "f" }, "Starts", el("div", { class: "row" }, sd, st)),
    el("label", { class: "f" }, "Ends", el("div", { class: "row" }, ed, et)));
  const weekBox = el("div", {},
    el("div", { class: "row" }, WEEK.map((n, i) => el("label", { class: "check" }, wd[i], n))),
    el("div", { class: "row", style: { marginTop: "8px" } }, el("label", { class: "f" }, "From (empty: all day)", wf), el("label", { class: "f" }, "To", wt)));
  const alwaysBox = el("div", { class: "note" }, "On all the time, until you delete it.");
  const syncMode = () => {
    datesBox.style.display = radios.dates.checked ? "" : "none";
    weekBox.style.display = radios.weekly.checked ? "" : "none";
    alwaysBox.style.display = radios.always.checked ? "" : "none";
  };
  Object.values(radios).forEach((r) => r.addEventListener("change", syncMode));
  syncMode();
  const read = () => {
    if (radios.always.checked) return { always: true };
    if (radios.weekly.checked) {
      const days = wd.map((c, i) => (c.checked ? i + 1 : 0)).filter(Boolean);
      if (!days.length) throw new Error("Choose at least one day of the week.");
      const t = { days };
      if (wf.value) t.from = wf.value;
      if (wt.value) t.to = wt.value;
      return t;
    }
    if (!sd.value || !ed.value) throw new Error("Choose the start and end dates.");
    if (`${ed.value} ${et.value || "23:59"}` <= `${sd.value} ${st.value || "00:00"}`) throw new Error("The end must come after the start.");
    // a bare start date means 00:00, a bare end date means the end of that day
    return { start: st.value && st.value !== "00:00" ? `${sd.value} ${st.value}` : sd.value,
      end: et.value && et.value !== "23:59" ? `${ed.value} ${et.value}` : ed.value };
  };

  return {
    node: el("div", {}, modeRow, el("div", { style: { marginTop: "10px" } }, datesBox, weekBox, alwaysBox),
      el("div", { class: "note", style: { marginTop: "10px" } }, "Times are this computer's local time. Players see changes at their next login.")),
    read,
  };
}

// Add (item null) or change an event. day = "YYYY-MM-DD" that a new event starts on.
function eventForm(data, item, day) {
  const e0 = item ? item.e : {};
  day = day || ymd(new Date());
  const kindSel = selectBox(Object.entries(EV_KINDS), item ? item.kind : "dungeon_events");
  if (item) kindSel.disabled = true;
  const fields = el("div");
  let read = null;
  const drawKind = () => {
    const kind = kindSel.value;
    fields.innerHTML = "";
    if (kind === "dungeon_events") {
      const type = selectBox(Object.entries(BONUS_NAMES), e0.type || 1);
      const [vL, v] = numField("Value (%)", e0.value || 200, 1, 10000);
      type.addEventListener("change", () => {
        if (type.value === "4" && v.value === "200") v.value = 50;
        if (type.value !== "4" && v.value === "50") v.value = 200;
      });
      const where = planetChecks(e0.planets || (e0.planet !== undefined ? [e0.planet] : [10000]), true, [0, 5, 6, 1]);
      fields.append(el("div", { class: "row" }, el("label", { class: "f" }, "Bonus", type), vL),
        el("div", { class: "note", style: { margin: "6px 0 12px" } }, "200 = two times (x2). For the energy cost, 50 = half the energy."),
        el("h3", {}, "Planets"), where.node);
      read = () => {
        const planets = where.value();
        if (!planets.length) throw new Error("Choose at least one planet.");
        if (wholeNumber(v, "The value") < 1) throw new Error("The value must be above 0.");
        return { type: +type.value, value: +v.value, planets };
      };
    } else if (kind === "skillup_events") {
      const [vL, v] = numField("Skill-up chance (%)", e0.value || 200, 1, 10000);
      fields.append(vL, el("div", { class: "note", style: { marginTop: "6px" } }, "200 = two times the usual chance to raise the skill level in a power-up."));
      read = () => {
        if (wholeNumber(v, "The value") < 1) throw new Error("The value must be above 0.");
        return { value: +v.value };
      };
    } else if (kind === "gacha_events") {
      const sub = selectBox([[31, "Madchen Armor"], [32, "Elemental Armor"]], e0.event_sub_type || 31);
      fields.append(el("label", { class: "f" }, "Capsule", sub),
        el("div", { class: "note", style: { marginTop: "6px" } }, "Shows the special capsule in the capsule shop."));
      read = () => ({ gacha_type: 3, event_type: e0.event_type || 0, event_sub_type: +sub.value });
    } else if (kind === "gem_events") {
      const inputs = GEM_PACKS.map((p, i) => numField(`Pack of ${p}: extra gems`, (e0.bonus || [])[i] || 0, 0, 1000));
      fields.append(el("div", { class: "row" }, inputs.map(([l]) => l)));
      read = () => ({ bonus: inputs.map(([, x]) => wholeNumber(x, "Each bonus")) });
    } else {
      const where = planetChecks(e0.planets || (e0.planet !== undefined ? [e0.planet] : []), false, [1]);
      fields.append(where.node);
      read = () => {
        const planets = where.value();
        if (!planets.length) throw new Error("Choose at least one planet.");
        return { planets };
      };
    }
  };
  kindSel.addEventListener("change", drawKind);
  drawKind();
  const timing = timingFields(e0, day);

  const save = async (close) => {
    const kind = kindSel.value;
    const out = Object.assign({}, e0);
    for (const k of ["always", "start", "end", "days", "from", "to", "planet"]) delete out[k];
    try {
      Object.assign(out, read(), timing.read());
    } catch (err) {
      return toast(err.message, true);
    }
    const d = structuredClone(data);
    if (!Array.isArray(d[kind])) d[kind] = [];
    if (item) d[kind][item.idx] = out;
    else d[kind].push(out);
    if (await saveEvents(d, item ? "Event saved." : "Event added.")) { close(); rerender(); }
  };
  modal(item ? "Change event" : "Add event", el("div", {},
    el("label", { class: "f", style: { marginBottom: "12px" } }, "Kind of event", kindSel),
    fields,
    el("h3", { style: { marginTop: "16px" } }, "When"), timing.node),
  (close) => [
    el("button", { class: "btn", onclick: close }, "Cancel"),
    el("button", { class: "btn primary", onclick: () => save(close) }, item ? "Save" : "Add"),
  ]);
}

function deleteEvent(data, item) {
  confirmBox("Delete event?", `Delete "${evTitle(item.kind, item.e)}" (${timingText(item.e)})?` +
    (item.e.days ? " This removes it from every week." : ""), "Delete", async () => {
    const d = structuredClone(data);
    d[item.kind].splice(item.idx, 1);
    if (await saveEvents(d, "Event deleted.")) rerender();
  });
}

function eventLine(data, item) {
  return el("div", { class: "item" },
    el("div", { style: { flex: 1 } }, el("b", {}, evTitle(item.kind, item.e)),
      el("div", { class: "muted small" }, [evWhere(item.kind, item.e), timingText(item.e)].filter(Boolean).join(" · "))),
    el("button", { class: "btn sm", onclick: () => eventForm(data, item) }, "Change"),
    el("button", { class: "btn sm danger", onclick: () => deleteEvent(data, item) }, "Delete"));
}

function dayModal(data, day) {
  const list = eventItems(data).filter((x) => onDay(x.e, day));
  const title = dateOf(day).toLocaleDateString("en-US", { weekday: "long", year: "numeric", month: "long", day: "numeric" });
  modal(title, el("div", {},
    list.length ? list.map((x) => eventLine(data, x)) : el("div", { class: "empty" }, "No event on this day."),
    list.some((x) => x.e.days || x.e.always) ? el("div", { class: "note", style: { marginTop: "8px" } },
      "A change to a weekly or always-on event changes it on every day.") : null),
  (close) => [
    el("button", { class: "btn", onclick: close }, "Close"),
    el("button", { class: "btn primary", onclick: () => eventForm(data, null, day) }, "Add event on this day"),
  ]);
}

// ---------------------------------------------------------------- events: calendar
async function pageEvents(month) {
  const ev = await loadEvents();
  const data = ev.data;
  const now = new Date();
  const [y, m] = /^\d{4}-\d{2}$/.test(month || "") ? month.split("-").map(Number) : [now.getFullYear(), now.getMonth() + 1];
  const go = (dm) => { const d = new Date(y, m - 1 + dm, 1); location.hash = `#/events/${d.getFullYear()}-${pad(d.getMonth() + 1)}`; };
  const items = eventItems(data);
  const always = items.filter((x) => x.e.always);
  const timed = items.filter((x) => !x.e.always);
  const today = ymd(now);

  const cal = el("div", { class: "cal" }, WEEK.map((w) => el("div", { class: "wd" }, w)));
  const first = new Date(y, m - 1, 1);
  for (let i = 1; i < isoDay(first); i++) cal.appendChild(el("div", { class: "blank" }));
  const last = new Date(y, m, 0).getDate();
  for (let d = 1; d <= last; d++) {
    const day = `${y}-${pad(m)}-${pad(d)}`;
    const on = timed.filter((x) => onDay(x.e, day));
    cal.appendChild(el("div", { class: "day" + (day === today ? " today" : "") + (day < today ? " past" : ""), onclick: () => dayModal(data, day) },
      el("span", { class: "dn" }, d),
      on.slice(0, 4).map((x) => el("span", { class: "chip" + (x.e.days ? " rep" : ""), title: `${evTitle(x.kind, x.e)}: ${timingText(x.e)}` }, evTitle(x.kind, x.e))),
      on.length > 4 ? el("span", { class: "muted small" }, `and ${on.length - 4} more`) : null));
  }

  return el("div", {},
    el("h1", {}, "Events"),
    el("p", { class: "sub" }, "Click a day to see, add or change its events. Players see changes at their next login."),
    el("div", { class: "row", style: { marginBottom: "12px" } },
      el("button", { class: "btn", onclick: () => go(-1) }, "Previous"),
      el("h2", { style: { margin: "0 8px", minWidth: "150px", textAlign: "center" } }, first.toLocaleDateString("en-US", { month: "long", year: "numeric" })),
      el("button", { class: "btn", onclick: () => go(1) }, "Next"),
      el("button", { class: "btn", onclick: () => { location.hash = "#/events"; } }, "Today"),
      el("span", { class: "spacer" }),
      el("span", { class: "muted small" }, el("span", { class: "chip inline" }, "on dates"), " ", el("span", { class: "chip inline rep" }, "every week")),
      el("button", { class: "btn", onclick: () => { location.hash = "#/events/file"; } }, "Edit file"),
      el("button", { class: "btn primary", onclick: () => eventForm(data, null, today) }, "Add event")),
    cal,
    el("div", { class: "card", style: { marginTop: "16px" } }, el("h2", {}, "Always on"),
      always.length ? always.map((x) => eventLine(data, x)) : el("div", { class: "muted" }, "None.")));
}

// ---------------------------------------------------------------- login bonus calendar
async function pageLogin(key) {
  const ev = await loadEvents();
  const data = ev.data;
  const cal = data.login_calendar || {};
  const k = kstNow();
  const cur = `${k.getFullYear()}-${pad(k.getMonth() + 1)}`;
  key = key === "default" || /^\d{4}-\d{2}$/.test(key || "") ? key : "default";
  const months = new Set(Object.keys(cal).filter((x) => x !== "default"));
  for (let i = 0; i < 12; i++) {
    const d = new Date(k.getFullYear(), k.getMonth() + i, 1);
    months.add(`${d.getFullYear()}-${pad(d.getMonth() + 1)}`);
  }
  if (key !== "default") months.add(key);
  const monthName = (mk) => { const [yy, mm] = mk.split("-").map(Number); return new Date(yy, mm - 1, 1).toLocaleDateString("en-US", { month: "long", year: "numeric" }); };
  const sel = selectBox([["default", "Every month (default stamps)"],
    ...[...months].sort().map((mk) => [mk, monthName(mk) + (mk === cur ? " (this month)" : "") + (cal[mk] ? ", own stamps" : "")])], key);
  sel.addEventListener("change", () => { location.hash = `#/login/${sel.value}`; });

  const own = cal[key];
  const days = own || cal.default || {};
  const stamps = el("div", { class: "grid stamps" });
  for (let n = 1; n <= 30; n++) {
    const r = days[n];
    stamps.appendChild(el("div", { class: "stamp" + (r ? "" : " none"), onclick: () => stampForm(data, key, n, r) },
      el("div", { class: "muted small" }, `Day ${n}`),
      r && r[0] === 5 ? robotImg(r[2], "mini") : null,
      el("div", {}, r ? rewardText(r) : "No reward")));
  }
  let info;
  if (key === "default") info = "These stamps are used in every month that has no stamps of its own.";
  else if (!own) info = "This month uses the default stamps. If you change a stamp here, this month gets its own copy of all 30 stamps.";
  else info = "This month has its own stamps.";
  const reset = key !== "default" && own ? el("button", { class: "btn", onclick: () => confirmBox("Use the default stamps?",
    `Delete the own stamps of ${monthName(key)}? The month then uses the default stamps.`, "Use default", async () => {
      const d = structuredClone(data);
      delete d.login_calendar[key];
      if (await saveEvents(d, "The month now uses the default stamps.")) rerender();
    }) }, "Use the default stamps") : null;

  return el("div", {},
    el("h1", {}, "Login bonus"),
    el("p", { class: "sub" }, "Stamp N is given on the player's Nth login day of the month, not on date N. Months and days follow Korean time, as in the game."),
    el("div", { class: "row", style: { marginBottom: "12px" } }, sel, reset),
    el("p", { class: "muted" }, info),
    stamps);
}

function stampForm(data, key, n, r) {
  const type = selectBox([["0", "No reward"], ...Object.entries(S.meta.reward_types)], r ? r[0] : 1);
  const [amL, amount] = numField("Amount", r && r[0] !== 5 ? r[1] : 1000, 1);
  const isRobot = r && r[0] === 5;
  let robot = isRobot ? S.robots[r[2]] || null : null;
  const [lvL, level] = numField("Level", isRobot ? r[3] || 1 : 1, 1, robot ? robot.max_lv : 99);
  const head = el("div", { class: "chosen", style: { marginBottom: "10px" } });
  const drawHead = () => {
    head.innerHTML = "";
    if (robot) head.append(robotImg(robot.id), el("div", {}, el("b", {}, robot.name), el("div", {}, stars(robot.rare)), el("div", { class: "muted small" }, `max Lv ${robot.max_lv}`)));
    else head.append(el("span", { class: "muted" }, "Pick a robot below."));
  };
  drawHead();
  const picker = robotPicker((x) => {
    robot = x;
    level.max = x.max_lv;
    if (+level.value > x.max_lv) level.value = x.max_lv;
    drawHead();
    picker.querySelectorAll(".pick").forEach((p) => p.classList.toggle("on", p.title.startsWith(`#${x.id} `)));
  }, robot && robot.id);
  const robotBox = el("div", { style: { marginTop: "12px" } }, head, el("div", { class: "row", style: { marginBottom: "10px" } }, lvL), picker);
  const amountBox = el("div", { style: { marginTop: "12px" } }, amL);
  const sync = () => {
    amountBox.style.display = type.value !== "0" && type.value !== "5" ? "" : "none";
    robotBox.style.display = type.value === "5" ? "" : "none";
  };
  type.addEventListener("change", sync);
  sync();
  const save = async (close) => {
    let val = null;
    try {
      if (type.value === "5") {
        if (!robot) throw new Error("Pick a robot.");
        const lv = wholeNumber(level, "The level");
        if (lv < 1 || lv > robot.max_lv) throw new Error(`The level must be between 1 and ${robot.max_lv}.`);
        val = [5, 1, robot.id, lv];
      } else if (type.value !== "0") {
        const a = wholeNumber(amount, "The amount");
        if (a < 1) throw new Error("The amount must be above 0.");
        val = [+type.value, a];
      }
    } catch (err) {
      return toast(err.message, true);
    }
    const d = structuredClone(data);
    const cal = d.login_calendar = d.login_calendar || {};
    if (!cal[key]) cal[key] = structuredClone(cal.default || {});
    if (val) cal[key][String(n)] = val;
    else delete cal[key][String(n)];
    if (await saveEvents(d, `Day ${n} saved.`)) { close(); rerender(); }
  };
  modal(`Day ${n} stamp` + (key === "default" ? " (every month)" : ""), el("div", {}, el("label", { class: "f" }, "Reward", type), amountBox, robotBox),
    (close) => [
      el("button", { class: "btn", onclick: close }, "Cancel"),
      el("button", { class: "btn primary", onclick: () => save(close) }, "Save"),
    ]);
}

// ---------------------------------------------------------------- news
// NGUI color codes: [RRGGBB] colors the text after it.
function newsPreview(text) {
  const box = el("div", { class: "news-preview" });
  const parts = text.split(/\[([0-9a-fA-F]{6})\]/);
  let color = null;
  parts.forEach((p, i) => {
    if (i % 2) color = "#" + p;
    else if (p) box.appendChild(el("span", { style: color ? { color } : {} }, p));
  });
  return box;
}

async function pageNews() {
  const ev = await loadEvents();
  const saved = ev.data.news || "";
  const text = el("textarea", { rows: 10, style: { width: "100%" }, value: saved, placeholder: "Empty: the game shows \"Welcome to the ZETA server.\"" });
  const holder = el("div", {}, newsPreview(saved));
  text.addEventListener("input", () => { holder.innerHTML = ""; holder.appendChild(newsPreview(text.value)); });
  const save = async () => {
    if (text.value.includes("|")) return toast("Remove the | character: the game cuts the text there.", true);
    const d = structuredClone(ev.data);
    d.news = text.value.replace(/\r\n/g, "\n");
    if (await saveEvents(d, "News saved.")) rerender();
  };
  return el("div", {},
    el("h1", {}, "News"),
    el("p", { class: "sub" }, "The text of the NEWS window that the game shows when it starts. Players get new text at their next login."),
    el("div", { class: "two" },
      el("div", { class: "card" }, el("h2", {}, "Text"), text,
        el("div", { class: "row", style: { marginTop: "10px" } },
          el("button", { class: "btn primary", onclick: save }, "Save"),
          el("button", { class: "btn", onclick: rerender }, "Discard"))),
      el("div", { class: "card" }, el("h2", {}, "Preview"), holder,
        el("ul", { class: "help", style: { paddingLeft: "18px", margin: "12px 0 0" } },
          el("li", {}, "New lines are kept."),
          el("li", {}, "A color code such as [FF0000] colors the text after it. [FFFFFF] sets it back to white."),
          el("li", {}, "The | character is not allowed."),
          el("li", {}, "The game font and window size are different from this preview: keep the text short.")))));
}

// ---------------------------------------------------------------- events.json file editor
async function pageEventsFile() {
  const ev = await api("GET", "/api/events");
  const editor = el("textarea", { class: "editor", spellcheck: "false", value: ev.text });
  const msg = el("div", { style: { minHeight: "20px", marginTop: "10px" } });
  const live = el("div", {}, eventSummary(ev.active));
  let saved = ev.text;
  editor.addEventListener("keydown", (e) => {
    if (e.key === "Tab") { e.preventDefault(); document.execCommand("insertText", false, "  "); }
    if ((e.ctrlKey || e.metaKey) && e.key === "s") { e.preventDefault(); save(); }
  });
  const check = () => {
    try { JSON.parse(editor.value); return true; } catch (e) { msg.className = "err"; msg.textContent = "Not valid JSON: " + e.message; return false; }
  };
  const save = async () => {
    if (!check()) return;
    try {
      const r = await api("PUT", "/api/events", { text: editor.value });
      saved = editor.value;
      msg.className = "muted"; msg.textContent = `Saved ${new Date().toLocaleTimeString()}. Players get the change at their next login.`;
      live.innerHTML = ""; live.appendChild(eventSummary(r.active));
      toast("Events saved.");
    } catch (e) { msg.className = "err"; msg.textContent = e.message; }
  };
  const format = () => { if (check()) { editor.value = JSON.stringify(JSON.parse(editor.value), null, 1); msg.textContent = ""; } };
  let help = [];
  try { help = JSON.parse(ev.text)._help || []; } catch (e) { /* shown on save */ }
  window.onbeforeunload = () => (editor.isConnected && editor.value !== saved ? true : undefined);
  return el("div", {},
    el("div", { class: "small", style: { marginBottom: "12px" } }, el("a", { href: "#/events" }, "Back to the calendar")),
    el("h1", {}, "Events file"),
    el("p", { class: "sub" }, ev.path ? `Editing ${ev.path}. The server checks the file before saving and re-reads it right away.` : "The server runs without an events file."),
    el("div", { class: "two" },
      el("div", { class: "card" },
        el("div", { class: "row", style: { marginBottom: "10px" } }, el("h2", { style: { margin: 0 } }, "events.json"), el("span", { class: "spacer" }),
          el("button", { class: "btn", onclick: format }, "Format"),
          el("button", { class: "btn", onclick: () => { editor.value = saved; msg.textContent = ""; } }, "Revert"),
          el("button", { class: "btn primary", onclick: save, disabled: !ev.path }, "Save (Ctrl+S)")),
        editor, msg),
      el("div", {},
        el("div", { class: "card" }, el("h2", {}, "Live now"), live),
        help.length ? el("div", { class: "card" }, el("h2", {}, "How the file works"), el("ul", { class: "help", style: { paddingLeft: "18px", margin: 0 } }, help.map((h) => el("li", {}, h)))) : null)));
}

// ---------------------------------------------------------------- reward fields (coupons)
// A reward as in events.json: [type, number] or [5, copies, robot id, level].
function rewardFields(r0) {
  r0 = r0 || [3, 10];
  const type = selectBox(Object.entries(S.meta.reward_types), r0[0]);
  const isRobot = r0[0] === 5;
  const [amL, amount] = numField("Amount", isRobot ? 100 : r0[1], 1);
  let robot = isRobot ? S.robots[r0[2]] || null : null;
  const [lvL, level] = numField("Level", isRobot ? r0[3] || 1 : 1, 1, robot ? robot.max_lv : 99);
  const [cpL, copies] = numField("Copies", isRobot ? r0[1] : 1, 1, 50);
  const head = el("div", { class: "chosen", style: { margin: "10px 0" } });
  const drawHead = () => {
    head.innerHTML = "";
    if (robot) head.append(robotImg(robot.id), el("div", {}, el("b", {}, robot.name), el("div", {}, stars(robot.rare)), el("div", { class: "muted small" }, `max Lv ${robot.max_lv}`)));
    else head.append(el("span", { class: "muted" }, "Pick a robot below."));
  };
  drawHead();
  const picker = robotPicker((x) => {
    robot = x;
    level.max = x.max_lv;
    if (+level.value > x.max_lv) level.value = x.max_lv;
    drawHead();
    picker.querySelectorAll(".pick").forEach((q) => q.classList.toggle("on", q.title.startsWith(`#${x.id} `)));
  }, robot && robot.id);
  const robotBox = el("div", {}, head, el("div", { class: "row", style: { marginBottom: "10px" } }, lvL, cpL), picker);
  const amountBox = el("div", { style: { marginTop: "10px" } }, amL);
  const sync = () => {
    amountBox.style.display = type.value === "5" ? "none" : "";
    robotBox.style.display = type.value === "5" ? "" : "none";
  };
  type.addEventListener("change", sync);
  sync();
  return {
    node: el("div", {}, el("label", { class: "f" }, "Reward", type), amountBox, robotBox),
    read: () => {
      if (type.value === "5") {
        if (!robot) throw new Error("Pick a robot.");
        const lv = wholeNumber(level, "The level"), n = wholeNumber(copies, "The copies");
        if (lv < 1 || lv > robot.max_lv) throw new Error(`The level must be between 1 and ${robot.max_lv}.`);
        if (n < 1 || n > 50) throw new Error("The copies must be between 1 and 50.");
        return [5, n, robot.id, lv];
      }
      const a = wholeNumber(amount, "The amount");
      if (a < 1) throw new Error("The amount must be above 0.");
      return [+type.value, a];
    },
  };
}

// A list page for one events.json list (coupons, image notices): rows, plus a form to add or change one.
function listCard(data, key, rows, emptyText) {
  return el("div", { class: "card" }, (data[key] || []).length ? (data[key] || []).map((e, idx) => rows(e, idx))
    : el("div", { class: "empty" }, emptyText));
}

async function saveListItem(data, key, idx, value, msg) {
  const d = structuredClone(data);
  if (!Array.isArray(d[key])) d[key] = [];
  if (idx === null) d[key].push(value);
  else if (value === null) d[key].splice(idx, 1);
  else d[key][idx] = value;
  return saveEvents(d, msg);
}

// ---------------------------------------------------------------- coupons
async function pageCoupons() {
  const ev = await loadEvents();
  const data = ev.data;
  const live = new Set((ev.active.coupons || []).map((c) => c.code));
  const row = (e, idx) => {
    const code = String(e.code || "").toUpperCase();
    const used = ev.coupon_uses[code] || 0;
    return el("div", { class: "item" },
      el("div", { style: { flex: 1 } },
        el("b", {}, code, " "), el("span", { class: "pill" + (live.has(code) ? " ok" : "") }, live.has(code) ? "open now" : "closed"),
        el("div", { class: "muted small" }, [rewardText(e.reward), `used ${used}${e.uses ? " of " + e.uses : ""} times`, timingText(e)].join(" · "))),
      el("button", { class: "btn sm", onclick: () => couponForm(data, e, idx) }, "Change"),
      el("button", { class: "btn sm danger", onclick: () => confirmBox("Delete coupon?", `Delete the coupon ${code}? Players can no longer redeem it.`, "Delete",
        async () => { if (await saveListItem(data, "coupons", idx, null, "Coupon deleted.")) rerender(); }) }, "Delete"));
  };
  return el("div", {},
    el("h1", {}, "Coupons"),
    el("p", { class: "sub" }, "Codes that players type in Shop > Coupon. Each player can redeem a code once. The shop shows the coupon menu only while a coupon is open."),
    el("div", { class: "row", style: { marginBottom: "12px" } }, el("span", { class: "spacer" }),
      el("button", { class: "btn primary", onclick: () => couponForm(data, null, null) }, "Add coupon")),
    listCard(data, "coupons", row, "No coupon yet."));
}

function couponForm(data, e0, idx) {
  e0 = e0 || {};
  const code = el("input", { value: e0.code ? String(e0.code).toUpperCase() : "", maxlength: 10, placeholder: "e.g. WELCOME26", style: { textTransform: "uppercase" } });
  const [usL, uses] = numField("Redemptions allowed in total (0 = no limit)", e0.uses || 0, 0);
  const reward = rewardFields(e0.reward);
  const timing = timingFields(e0, ymd(new Date()));
  const save = async (close) => {
    const out = Object.assign({}, e0);
    for (const k of ["always", "start", "end", "days", "from", "to"]) delete out[k];
    try {
      const c = code.value.trim().toUpperCase();
      if (!/^[A-Z0-9]{9,10}$/.test(c)) throw new Error("The code must have 9 or 10 letters and digits (the game needs at least 9).");
      const others = (data.coupons || []).filter((x, i) => i !== idx).map((x) => String(x.code).toUpperCase());
      if (others.includes(c)) throw new Error(`The code ${c} is already used.`);
      Object.assign(out, { code: c, reward: reward.read(), uses: wholeNumber(uses, "The redemptions") }, timing.read());
      if (!out.uses) delete out.uses;
    } catch (err) {
      return toast(err.message, true);
    }
    if (await saveListItem(data, "coupons", idx, out, idx === null ? "Coupon added." : "Coupon saved.")) { close(); rerender(); }
  };
  modal(idx === null ? "Add coupon" : "Change coupon", el("div", {},
    el("div", { class: "row", style: { marginBottom: "12px" } }, el("label", { class: "f" }, "Code", code), usL),
    reward.node,
    el("h3", { style: { marginTop: "16px" } }, "Open"), timing.node),
  (close) => [
    el("button", { class: "btn", onclick: close }, "Cancel"),
    el("button", { class: "btn primary", onclick: () => save(close) }, idx === null ? "Add" : "Save"),
  ]);
}

// ---------------------------------------------------------------- image notices
async function pageNotices() {
  const ev = await loadEvents();
  const data = ev.data;
  const row = (e, idx) => el("div", { class: "item" },
    el("img", { src: e.image, alt: "", style: { width: "48px", height: "72px", objectFit: "cover", flex: "none", border: "1px solid #ccc" } }),
    el("div", { style: { flex: 1, minWidth: 0 } }, el("b", { style: { wordBreak: "break-all" } }, e.image),
      el("div", { class: "muted small", style: { wordBreak: "break-all" } }, [e.link ? `opens ${e.link}` : "a tap opens the picture", timingText(e)].join(" · "))),
    el("button", { class: "btn sm", onclick: () => noticeForm(data, e, idx) }, "Change"),
    el("button", { class: "btn sm danger", onclick: () => confirmBox("Delete picture?", "Remove this picture from the lobby popup?", "Delete",
      async () => { if (await saveListItem(data, "image_notices", idx, null, "Picture deleted.")) rerender(); }) }, "Delete"));
  return el("div", {},
    el("h1", {}, "Image notices"),
    el("p", { class: "sub" }, "Pictures shown in a popup when the lobby opens, at most once a day per player (the player can also hide them for the day)."),
    el("div", { class: "row", style: { marginBottom: "12px" } }, el("span", { class: "spacer" }),
      el("button", { class: "btn primary", onclick: () => noticeForm(data, null, null) }, "Add picture")),
    listCard(data, "image_notices", row, "No picture. The game skips the popup."));
}

function noticeForm(data, e0, idx) {
  e0 = e0 || {};
  const image = el("input", { value: e0.image || "", placeholder: "http://HOST/notice/1.png", style: { width: "100%" } });
  const link = el("input", { value: e0.link || "", placeholder: "Empty: a tap opens the picture", style: { width: "100%" } });
  const timing = timingFields(e0, ymd(new Date()));
  const save = async (close) => {
    const out = Object.assign({}, e0);
    for (const k of ["always", "start", "end", "days", "from", "to", "link"]) delete out[k];
    try {
      const img = image.value.trim(), ln = link.value.trim();
      if (!/^https?:\/\//.test(img)) throw new Error("The picture address must start with http://.");
      if (ln && !ln.startsWith("http://")) throw new Error("The link must start with http:// (the game breaks https:// links).");
      out.image = img;
      if (ln) out.link = ln;
      Object.assign(out, timing.read());
    } catch (err) {
      return toast(err.message, true);
    }
    if (await saveListItem(data, "image_notices", idx, out, idx === null ? "Picture added." : "Picture saved.")) { close(); rerender(); }
  };
  modal(idx === null ? "Add picture" : "Change picture", el("div", {},
    el("label", { class: "f", style: { marginBottom: "10px" } }, "Picture address (576 x 864 pixels)", image),
    el("div", { class: "note", style: { marginBottom: "12px" } }, "A picture can go in server/cdn/, for example server/cdn/notice/1.png is http://HOST/notice/1.png."),
    el("label", { class: "f" }, "Link opened by a tap", link),
    el("h3", { style: { marginTop: "16px" } }, "Shown"), timing.node),
  (close) => [
    el("button", { class: "btn", onclick: close }, "Cancel"),
    el("button", { class: "btn primary", onclick: () => save(close) }, idx === null ? "Add" : "Save"),
  ]);
}

// ---------------------------------------------------------------- rankings
async function pageRankings() {
  const r = await api("GET", "/api/rankings");
  const span = (x) => `${when(x.start)} to ${when(x.end)}`;
  const table = (x, head, show) => (x.top.length ? el("table", {},
    el("thead", {}, el("tr", {}, el("th", { class: "num" }, "Rank"), el("th", {}, "Player"), el("th", { class: "num" }, head))),
    el("tbody", {}, x.top.map((t) => el("tr", { class: "click", onclick: () => { location.hash = `#/players/${t.uid}`; } },
      el("td", { class: "num" }, t.rank), el("td", {}, `${t.nick} `, el("span", { class: "muted small" }, t.uid)), el("td", { class: "num" }, show(t.value))))))
    : el("div", { class: "empty" }, "Nobody yet."));
  const league = (x, title) => el("div", { class: "card" }, el("h2", {}, title), el("p", { class: "muted small" }, span(x)), table(x, "Points", fmt));
  const taName = { 1: `Rank ${r.ta_limits[1]} limit`, 2: `Rank ${r.ta_limits[2]} limit`, 3: "No limit" };
  const ta = (x, title) => el("div", { class: "card" }, el("h2", {}, `${title}: ${x.planet}`),
    el("p", { class: "muted small" }, span(x.types[1])),
    el("div", { class: "grid", style: { gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))" } },
      Object.entries(x.types).map(([t, y]) => el("div", {}, el("h3", {}, taName[t]), table(y, "Time", timeText)))));
  return el("div", {},
    el("h1", {}, "Rankings"),
    el("p", { class: "sub" }, "Weekly seasons in Korean time: the league ends on Monday at 17:00, time attack on Tuesday at 17:00. The rank of the last season decides the reward that players claim in game. Dates below are this computer's local time."),
    el("div", { class: "two" }, league(r.league[0], "League, this season"), league(r.league[1], "League, last season")),
    ta(r.time_attack[0], "Time attack, this season"),
    ta(r.time_attack[1], "Time attack, last season"));
}

// ---------------------------------------------------------------- chat
async function pageChat() {
  const c = await api("GET", "/api/chat");
  if (!c.running) return el("div", {}, el("h1", {}, "Chat"), el("div", { class: "card" }, "The chat server is not running."));
  const from = el("input", { value: "GM", maxlength: 16 });
  const text = el("input", { maxlength: 255, placeholder: "Message to every channel", style: { flex: 1 } });
  const send = async () => {
    if (!text.value.trim()) return toast("Write a message.", true);
    const r = await act(() => api("POST", "/api/chat", { text: text.value, from: from.value }));
    if (r) { toast(`Sent to ${r.sent} connected player${r.sent === 1 ? "" : "s"}.`); rerender(); }
  };
  text.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
  const channels = Object.entries(c.channels);
  const online = channels.reduce((a, [, n]) => a + n, 0);
  return el("div", {},
    el("h1", {}, "Chat"),
    el("p", { class: "sub" }, `${online} player${online === 1 ? "" : "s"} connected` + (channels.length ? `: ${channels.map(([ch, n]) => `channel ${ch} (${n})`).join(", ")}` : ".")),
    el("div", { class: "card" }, el("h2", {}, "Send to all channels"),
      el("div", { class: "row" }, el("label", { class: "f" }, "From", from), el("label", { class: "f", style: { flex: 1 } }, "Message", text),
        el("button", { class: "btn primary", style: { alignSelf: "flex-end" }, onclick: send }, "Send")),
      el("div", { class: "note", style: { marginTop: "8px" } }, "Only players with the game open get the message. It is not kept for players who connect later.")),
    el("div", { class: "card" }, el("div", { class: "row" }, el("h2", {}, "Recent messages"), el("span", { class: "spacer" }),
      el("button", { class: "btn sm", onclick: rerender }, "Refresh")),
      c.recent.length ? c.recent.map((m) => el("div", { class: "item" },
        el("span", { class: "muted small", style: { width: "150px", flex: "none" } }, when(m.ts)),
        el("span", { class: "pill" }, m.channel ? `ch ${m.channel}` : "all"),
        el("b", {}, m.uid ? el("a", { href: `#/players/${m.uid}` }, m.nick) : m.nick),
        el("span", { style: { flex: 1 } }, m.text)))
        : el("div", { class: "empty" }, "No message since the server started.")));
}

// ---------------------------------------------------------------- start
function tick() {
  const now = new Date();
  const kst = kstNow();
  $("#clock").textContent = "";
  $("#clock").append(el("div", {}, "Local " + now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })),
    el("div", {}, "Game (KST) " + kst.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })));
}

(async function start() {
  try {
    S.meta = await api("GET", "/api/meta");
  } catch (e) {
    $("#main").textContent = "Can't reach the admin API: " + e.message;
    return;
  }
  S.meta.robots.forEach((r) => { S.robots[r.id] = r; });
  S.meta.pilots.forEach((p) => { S.pilots[p.id] = p; });
  window.addEventListener("hashchange", () => { window.onbeforeunload = null; route(); });
  tick();
  setInterval(tick, 30000);
  route();
})();
