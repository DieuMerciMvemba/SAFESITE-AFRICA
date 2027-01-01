"use strict";
const app = document.getElementById("app");
let code = localStorage.getItem("safesite_code") || "";
let task = null, shown = "";

const headers = () => ({"X-Task-Code": code});

function render(force) {
  const signature = JSON.stringify(task);
  if (!force && signature === shown) return;      // ne pas effacer une saisie en cours
  shown = signature;
  app.replaceChildren(...(task ? screen() : login()));
}

function login() {
  const input = h("input", {type: "text", id: "code", autocapitalize: "characters", autocomplete: "off", maxlength: 8});
  const button = h("button", {id: "open", onclick: () => run(button, async () => {
    code = input.value.trim().toUpperCase();
    task = (await api("/mine", headers())).task;
    localStorage.setItem("safesite_code", code);
    render();
  })}, "Ouvrir ma tâche");
  return [h("div", {class: "card"}, h("h2", {}, "Ma tâche"),
            h("label", {for: "code"}, "Code donné par ton superviseur"), input, button)];
}

async function send(path, options) {
  task = (await api(`/tasks/${task.id}${path}`, headers(), options)).task;
  render();
}

function photoForm(id, text, path, extra) {
  const file = h("input", {type: "file", id, accept: "image/*", capture: "environment"});
  const button = h("button", {id: id + "-send", onclick: () => run(button, async () => {
    if (!file.files.length) throw new Error("Prends d'abord la photo.");
    const form = new FormData();
    form.append("photo", await shrink(file.files[0]), "photo.jpg");
    for (const [name, input] of Object.entries(extra || {})) form.append(name, input.value);
    await send(path, {method: "POST", body: form});
  })}, text);
  return [h("label", {for: id}, "Photo"), file, button];
}

function screen() {
  const out = [h("div", {class: "card"}, h("h2", {}, task.titre),
    h("p", {}, `${task.site} · ${task.technicien} (${task.matricule})`),
    h("span", {class: "badge"}, STATES[task.etat]),
    task.validation_procedure !== "valide" && h("p", {class: "muted"}, "Procédure pas encore validée par le HSE."))];
  if (task.epi_manquants.length)
    out.push(h("div", {class: "alert"}, "EPI manquant : " + task.epi_manquants.join(", ") + ". Appelle ton superviseur."));
  if (task.etat === "securite") out.push(...safety());
  if (task.etat === "travail") out.push(...work());
  if (task.etat === "depart") out.push(departure());
  if (task.etat === "a_valider") out.push(h("div", {class: "alert wait"}, "Intervention envoyée. Le superviseur doit la valider."));
  if (task.etat === "cloturee") out.push(h("div", {class: "card"}, h("h2", {}, "Intervention clôturée"),
    h("p", {}, task.cloture.resultat === "conforme" ? "Résultat : conforme" : "Résultat : non conforme")));
  if (task.etat === "interrompue") out.push(h("div", {class: "alert"}, "Le superviseur a interrompu cette tâche."));
  out.push(h("button", {class: "light", onclick: () => {
    localStorage.removeItem("safesite_code"); code = ""; task = null; render(true);
  }}, "Changer de tâche"));
  return out;
}

function safety() {
  const out = [];
  if (!task.risques) {
    const boxes = Object.entries(task.questions).map(([key, text]) => [key, h("input", {type: "checkbox", "data-risk": key}), text]);
    const button = h("button", {id: "risks", onclick: () => run(button, () =>
      send("/risks", json({answers: Object.fromEntries(boxes.map(([k, box]) => [k, box.checked]))})))}, "Confirmer les risques");
    out.push(h("div", {class: "card"}, h("h2", {}, "1. Évaluation des risques"),
      boxes.map(([, box, text]) => h("label", {class: "check"}, box, h("span", {}, text))), button));
  }
  if (task.consignes.length && task.preconditions.consignes_prealables === null)
    out.push(h("div", {class: "card"}, h("h2", {}, "Consignes"), h("ul", {}, task.consignes.map(c => h("li", {}, c)))));
  const names = Object.keys(task.preconditions);
  const manual = names.filter(n => !["epi:casque", "epi:gilet_haute_visibilite"].includes(n));
  out.push(h("div", {class: "card"}, h("h2", {}, "2. Confirmations"), manual.map(name => {
    const done = task.preconditions[name] !== null;
    const box = h("input", {type: "checkbox", "data-pre": name, checked: done, disabled: done, onchange: () =>
      run(box, () => send("/preconditions", json({name})))});
    return h("label", {class: "check"}, box, h("span", {}, label(name)));
  })));
  if (names.some(n => ["epi:casque", "epi:gilet_haute_visibilite"].includes(n)))
    out.push(h("div", {class: "card"}, h("h2", {}, "3. Photo des EPI"),
      h("p", {class: "muted"}, "Photo de toute l'équipe, de la tête aux pieds, avec casque et gilet."),
      task.photo_epi && h("p", {}, aiBadge(task.photo_epi.ia)),
      task.photo_epi && photo(task.id, task.photo_epi.id, headers()),
      ["epi:casque", "epi:gilet_haute_visibilite"].every(n => !(n in task.preconditions) || task.preconditions[n] !== null)
        ? h("p", {}, h("span", {class: "badge ok"}, "Casque et gilet confirmés"))
        : photoForm("ppe", "Envoyer la photo des EPI", "/ppe-photo")));
  return out;
}

function work() {
  return task.etapes.map(step => {
    const done = step.state === "done" || step.state === "waived";
    const card = h("div", {class: "card", "data-step": step.id},
      h("h3", {}, `Étape ${step.ordre}` + (step.point_arret ? " · point d'arrêt" : "")),
      h("p", {class: done ? "muted" : ""}, step.texte));
    if (done) card.append(h("span", {class: "badge ok"}, step.state === "waived" ? "Dispensée" : "Faite"));
    if (step.id !== task.etape_courante) return card;
    if (step.refus) card.append(h("div", {class: "alert"}, "Refusée par le superviseur : " + step.refus));
    if (step.state === "active") {
      const comment = h("textarea", {id: "comment", rows: 2});
      card.append(h("label", {for: "comment"}, "Commentaire (facultatif)"), comment,
                  ...photoForm("step", "Valider l'étape", `/steps/${step.id}`, {comment}));
    } else {
      card.append(h("div", {class: "alert wait"}, "Point d'arrêt : attends l'accord du superviseur."),
                  step.photo ? photo(task.id, step.photo, headers()) : "");
    }
    return card;
  });
}

function departure() {
  const signature = h("input", {type: "text", id: "signature", value: task.technicien});
  const remarks = h("textarea", {id: "remarks", rows: 3});
  return h("div", {class: "card"}, h("h2", {}, "Départ du site"),
    h("p", {class: "muted"}, "Photo de l'état final, puis signature."),
    h("label", {for: "remarks"}, "Remarques"), remarks,
    h("label", {for: "signature"}, "Nom du signataire"), signature,
    photoForm("final", "Terminer l'intervention", "/departure", {signature, remarks}));
}

async function refresh() {
  if (!code) return;
  try { task = (await api("/mine", headers())).task; render(); }
  catch (e) { if (!task) { code = ""; render(true); } }
}

render(true);
refresh();
setInterval(refresh, 5000);
