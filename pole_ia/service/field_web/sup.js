"use strict";
const app = document.getElementById("app");
let key = sessionStorage.getItem("safesite_sup") || "";
let tasks = [], procedures = [], current = null, shown = "";
const verdicts = {};

const headers = () => ({"X-Supervisor-Key": key});

function render(force) {
  const signature = JSON.stringify([current, current ? null : tasks, !!key]);
  if (!force && signature === shown) return;
  shown = signature;
  app.replaceChildren(...(!key ? login() : current ? detail() : home()));
}

async function connect() {
  procedures = (await api("/procedures", headers())).procedures;
  tasks = (await api("/tasks", headers())).tasks;
}

function login() {
  const input = h("input", {type: "password", id: "key"});
  const button = h("button", {id: "connect", onclick: () => run(button, async () => {
    key = input.value;
    try { await connect(); } catch (e) { key = ""; throw e; }
    sessionStorage.setItem("safesite_sup", key);
    render(true);
  })}, "Se connecter");
  return [h("div", {class: "card"}, h("h2", {}, "Accès superviseur"),
            h("label", {for: "key"}, "Clé superviseur"), input, button)];
}

function home() {
  const select = h("select", {id: "procedure"}, procedures.map(p =>
    h("option", {value: p.id}, `${p.titre} (${p.id}, ${p.etapes} étapes)`)));
  const excavation = procedures.find(p => p.id === "WM-IMS-021-TEL");
  if (excavation) select.value = excavation.id;
  const site = h("input", {type: "text", id: "site"});
  const technicien = h("input", {type: "text", id: "technicien"});
  const matricule = h("input", {type: "text", id: "matricule"});
  const create = h("button", {id: "create", onclick: () => run(create, async () => {
    current = (await api("/tasks", headers(), json({procedure_id: select.value, site: site.value,
      technicien: technicien.value, matricule: matricule.value}))).task;
    render();
  })}, "Créer la tâche");
  return [
    h("div", {class: "card"}, h("h2", {}, "Nouvelle tâche"),
      h("label", {for: "procedure"}, "Procédure"), select, h("label", {for: "site"}, "Site"), site,
      h("label", {for: "technicien"}, "Technicien"), technicien,
      h("label", {for: "matricule"}, "Matricule"), matricule, create),
    h("div", {class: "card"}, h("h2", {}, "Tâches"), tasks.length ? tasks.map(t =>
      h("div", {class: "item click", "data-task": t.id, onclick: async () => { await open(t.id); }},
        h("h3", {}, `${t.titre} · ${t.site}`), h("p", {class: "muted"}, `${t.technicien} · code ${t.code}`),
        h("span", {class: "badge"}, STATES[t.etat]), " ",
        t.attend_accord && h("span", {class: "badge warn"}, "Attend ton accord"))) : h("p", {class: "muted"}, "Aucune tâche."))];
}

async function open(id) {
  current = (await api(`/tasks/${id}`, headers())).task;
  render();
}

async function send(path, data) {
  current = (await api(`/tasks/${current.id}${path}`, headers(), json(data))).task;
  render(true);
}

function detail() {
  const t = current;
  const closed = t.etat === "cloturee";
  const back = h("button", {class: "light", id: "back", onclick: () => run(back, async () => {
    current = null; await connect(); render(true);
  })}, "Retour aux tâches");
  const out = [back, h("div", {class: "card"}, h("h2", {}, closed ? "Rapport d'intervention" : t.titre),
    closed && h("h3", {}, t.titre),
    h("p", {}, `${t.site} · ${t.technicien} (${t.matricule})`),
    h("p", {class: "muted"}, `Créée le ${new Date(t.created_at).toLocaleString("fr-FR")} · code ${t.code}`),
    h("span", {class: "badge " + (closed ? (t.cloture.resultat === "conforme" ? "ok" : "bad") : "")},
      closed ? (t.cloture.resultat === "conforme" ? "Conforme" : "Non conforme") : STATES[t.etat]),
    t.validation_procedure !== "valide" && h("p", {class: "muted"}, "Procédure pas encore validée par le HSE."))];

  out.push(h("div", {class: "card"}, h("h2", {}, "Sécurité avant travail"),
    h("p", {}, "Évaluation des risques : " + (t.risques ? "confirmée" : "en attente")),
    t.photo_epi && h("p", {}, aiBadge(t.photo_epi.ia)),
    t.photo_epi && photo(t.id, t.photo_epi.id, headers()),
    Object.entries(t.preconditions).map(([name, by]) => {
      if (by !== null) return h("p", {}, "✓ " + label(name) + (by === "superviseur" ? " (validé par toi)" : by === "ia-photo" ? " (IA)" : ""));
      const button = h("button", {class: "light", "data-force": name,
        onclick: () => run(button, () => send("/preconditions", {name}))}, "Valider moi-même : " + label(name));
      return ["travail", "securite"].includes(t.etat) && name.startsWith("epi:") ? button : h("p", {class: "muted"}, "○ " + label(name));
    })));

  out.push(...t.etapes.map(step => {
    const card = h("div", {class: "card"},
      h("h3", {}, `Étape ${step.ordre}` + (step.point_arret ? " · point d'arrêt" : "")), h("p", {}, step.texte),
      step.ia && aiBadge(step.ia), step.commentaire && h("p", {}, "Commentaire : " + step.commentaire),
      step.photo && photo(t.id, step.photo, headers()));
    if (step.state.startsWith("awaiting_approval") && step.id === t.etape_courante && !t.depart) {
      const reason = h("input", {type: "text", id: "reason", placeholder: "Motif en cas de refus"});
      const ok = h("button", {class: "ok", id: "approve", onclick: () =>
        run(ok, () => send("/decision", {action: "approve", step_id: step.id}))}, "Autoriser la suite");
      const no = h("button", {class: "bad", id: "reject", onclick: () =>
        run(no, () => send("/decision", {action: "reject", step_id: step.id, reason: reason.value}))}, "Refuser");
      card.append(reason, h("div", {class: "row"}, ok, no));
    }
    if (t.etat === "a_valider") {
      const choice = h("select", {"data-verdict": step.id, onchange: e => verdicts[t.id + step.id] = e.target.value},
        h("option", {value: ""}, "Choisir…"), h("option", {value: "pass"}, "Conforme"),
        h("option", {value: "fail"}, "Non conforme"), h("option", {value: "na"}, "Sans objet"));
      choice.value = verdicts[t.id + step.id] || "";
      card.append(h("label", {}, "Ton avis"), choice);
    }
    if (step.verdict) card.append(h("p", {}, h("span", {class: "badge " + (step.verdict === "pass" ? "ok" : step.verdict === "fail" ? "bad" : "")},
      {pass: "Conforme", fail: "Non conforme", na: "Sans objet"}[step.verdict])));
    return card;
  }));

  if (t.depart) out.push(h("div", {class: "card"}, h("h2", {}, "Départ"), aiBadge(t.depart.ia),
    photo(t.id, t.depart.photo, headers()), t.depart.remarques && h("p", {}, "Remarques : " + t.depart.remarques),
    h("p", {}, `Signé par ${t.depart.signature} le ${new Date(t.depart.quand).toLocaleString("fr-FR")}`)));
  if (t.etat === "a_valider") {
    const button = h("button", {class: "ok", id: "review", onclick: () => run(button, () =>
      send("/review", {verdicts: Object.fromEntries(t.etapes.map(s => [s.id, verdicts[t.id + s.id]]))}))}, "Clôturer l'intervention");
    out.push(button);
  }
  if (closed) out.push(h("div", {class: "card"}, h("h2", {}, "Journal"), t.journal.map(e =>
      h("p", {class: "muted"}, `${new Date(e.quand).toLocaleTimeString("fr-FR")} · ${e.message}`))),
    h("button", {onclick: () => window.print()}, "Imprimer ou enregistrer en PDF"));
  if (["securite", "travail"].includes(t.etat)) out.push(h("button", {class: "light", onclick: async () => {
    const reason = prompt("Motif de l'interruption ?");
    if (reason) try { await send("/decision", {action: "abort", reason}); } catch (e) { alert(e.message); }
  }}, "Interrompre la tâche"));
  return out;
}

async function refresh() {
  if (!key) return;
  try {
    if (current) current = (await api(`/tasks/${current.id}`, headers())).task;
    else tasks = (await api("/tasks", headers())).tasks;
    render();
  } catch (e) { /* nouvel essai au prochain passage */ }
}

render(true);
if (key) connect().then(() => render(true)).catch(() => { key = ""; render(true); });
setInterval(refresh, 5000);
