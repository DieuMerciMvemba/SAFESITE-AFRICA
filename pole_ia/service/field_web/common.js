"use strict";
const API = "/api/v1/ia/field";
const STATES = {securite: "Sécurité avant travail", travail: "Travail en cours", depart: "À terminer (départ)",
                a_valider: "À valider", cloturee: "Clôturée", interrompue: "Interrompue"};
const PPE_STATE = {present: "porté", missing: "manquant", unknown: "non visible"};

// Les textes sont toujours insérés comme texte, jamais comme HTML.
function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== false && value != null) node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter(c => c != null && c !== false));
  return node;
}

async function api(path, headers, options = {}) {
  let response;
  try {
    response = await fetch(API + path, {...options, headers: {...headers, ...options.headers}});
  } catch (e) {
    throw new Error("Pas de connexion avec le serveur SafeSite.");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.message || (body.error && body.error.message) || "Erreur " + response.status);
  return body;
}

const json = data => ({method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)});

// Réduit la photo du téléphone avant envoi (et respecte son orientation).
async function shrink(file) {
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const scale = Math.min(1, 1600 / Math.max(image.width, image.height));
    const canvas = h("canvas", {width: Math.round(image.width * scale), height: Math.round(image.height * scale)});
    canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
    return await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.85));
  } catch (e) {
    return file;
  } finally {
    URL.revokeObjectURL(url);
  }
}

const photos = new Map();
function photo(taskId, photoId, headers) {
  const img = h("img", {alt: "Photo"});
  const key = taskId + "/" + photoId;
  if (!photos.has(key)) {
    photos.set(key, fetch(`${API}/tasks/${taskId}/photos/${photoId}`, {headers})
      .then(r => r.ok ? r.blob() : Promise.reject(r.status)).then(b => URL.createObjectURL(b))
      .catch(e => { photos.delete(key); throw e; }));
  }
  photos.get(key).then(url => img.src = url).catch(() => img.alt = "Photo indisponible");
  return img;
}

function aiBadge(ia) {
  if (!ia) return null;
  if (ia.erreur) return h("span", {class: "badge warn"}, "IA : analyse impossible");
  const missing = ia.helmet === "missing" || ia.safety_vest === "missing";
  const both = ia.helmet === "present" && ia.safety_vest === "present";
  return h("span", {class: "badge " + (missing ? "bad" : both ? "ok" : "warn")},
           `IA : casque ${PPE_STATE[ia.helmet]}, gilet ${PPE_STATE[ia.safety_vest]}`);
}

const label = name => name === "toolbox_meeting" ? "J'ai suivi le toolbox meeting"
  : name === "consignes_prealables" ? "J'ai lu les consignes"
  : "Je porte : " + name.slice(4).replaceAll("_", " ");

// Désactive le bouton pendant l'envoi et affiche l'erreur.
async function run(button, action) {
  button.disabled = true;
  try { await action(); }
  catch (e) { alert(e.message); }
  finally { button.disabled = false; }
}
