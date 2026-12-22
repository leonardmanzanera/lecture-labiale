/* Lecture labiale : logique de l'interface (sans dépendance). */
(() => {
  "use strict";

  // Résultats mesurés pendant la mise au point (voir README, section « Taux de réussite mesurés »).
  const MESURES = window.MESURES_LECTURE_LABIALE || [];

  // Seuils de fiabilité sur le score moyen par unité du décodeur (log-probabilité).
  // Anglais : unités = sous-mots ; français : unités = caractères (scores plus proches de 0).
  const SEUILS = { en: { haute: -0.35, moyenne: -0.6 }, fr: { haute: -0.15, moyenne: -0.3 } };
  const LANGUES = { en: "Anglais", fr: "Français" };
  const QUALITES = { rapide: "Rapide", approfondi: "Approfondie" };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const pct = new Intl.NumberFormat("fr-FR", { style: "percent", maximumFractionDigits: 0 });
  const pct1 = new Intl.NumberFormat("fr-FR", { style: "percent", minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const num1 = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });
  const NBSP = "\u00a0";

  const state = { file: null, duration: 0, jobId: null, job: null, timer: null, etat: null, raf: null };

  // ------------------------------------------------------------------ utilitaires
  function escapeHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function duree(s) {
    s = Math.max(0, Math.round(s));
    if (s < 60) return `${s}${NBSP}s`;
    const m = Math.floor(s / 60), r = s % 60;
    return r ? `${m}${NBSP}min${NBSP}${String(r).padStart(2, "0")}${NBSP}s` : `${m}${NBSP}min`;
  }
  function horodatage(s) {
    const m = Math.floor(s / 60), r = Math.floor(s % 60);
    return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  }
  function taille(octets) {
    return `${num1.format(octets / 1048576)}${NBSP}Mo`;
  }
  function phrase(text, langue) {
    if (!text) return "";
    let t = text.toLowerCase();
    if (langue === "en") t = t.replace(/\bi\b/g, "I").replace(/\bi'(m|ve|ll|d)\b/g, "I'$1");
    return t.charAt(0).toUpperCase() + t.slice(1);
  }
  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toast.t);
    toast.t = setTimeout(() => (el.hidden = true), 2600);
  }
  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    let data = null;
    try { data = await res.json(); } catch { /* corps vide */ }
    if (!res.ok) throw new Error((data && (data.erreur || data.detail)) || `Erreur ${res.status}`);
    return data;
  }
  function show(view) {
    $$(".view").forEach((v) => (v.hidden = v.id !== view));
    window.scrollTo({ top: 0 });
  }
  function fiabilite(seg, langue) {
    if (!seg.text) return "vide";
    if (seg.score_per_token == null) return "moyenne";
    const s = SEUILS[langue] || SEUILS.en;
    if (seg.score_per_token >= s.haute) return "haute";
    if (seg.score_per_token >= s.moyenne) return "moyenne";
    return "faible";
  }

  // ------------------------------------------------------------------ accueil
  function choix(name) {
    return $(`input[name="${name}"]:checked`).value;
  }

  function majIndications() {
    const langue = choix("langue");
    const qualite = choix("qualite");
    const l = (state.etat?.langues || []).find((x) => x.code === langue);
    $("#hint-langue").innerHTML = langue === "en"
      ? `Modèle Auto-AVSR · erreur publiée <span class="mono">${l ? num1.format(l.wer_publie) : "19,1"}${NBSP}%</span> sur ${escapeHtml(l?.jeu_reference || "LRS3")}. Le plus fiable des deux.`
      : `Modèle CMU-MOSEAS · erreur publiée <span class="mono">${l ? num1.format(l.wer_publie) : "58,6"}${NBSP}%</span>. En français, attendez-vous à des fragments justes plutôt qu’à un texte fidèle.`;
    $("#hint-qualite").textContent = qualite === "rapide"
      ? "Explore 8 hypothèses à chaque pas. 2 à 4 fois plus court, pour une précision mesurée quasi identique."
      : "Explore 30 à 40 hypothèses, comme les auteurs du modèle. 2 à 4 fois plus long, gain faible mesuré.";
    // Minutes de calcul par minute de vidéo, mesurées sur un processeur 4 cœurs.
    // Le français est plus lent : son modèle écrit caractère par caractère.
    const FACTEURS = { en: { rapide: 1.0, approfondi: 2.5 }, fr: { rapide: 3.0, approfondi: 6.0 } };
    const facteur = FACTEURS[langue][qualite];
    $("#estimation").textContent = state.duration
      ? `Durée estimée : environ ${duree(state.duration * facteur + 15)} sur un processeur 4 cœurs.`
      : "";
  }

  function majOptionsReference() {
    const on = $("#mesurer").checked;
    $("#options-reference").classList.toggle("is-off", !on);
    $("#reference").hidden = !(on && choix("source_ref") === "texte");
  }

  function erreurFichier(msg) {
    const el = $("#erreur-fichier");
    el.textContent = msg || "";
    el.hidden = !msg;
  }

  function choisirFichier(file) {
    erreurFichier("");
    if (!file) return;
    const okExt = /\.(mp4|mov|m4v|webm|mkv|avi)$/i.test(file.name);
    if (!okExt && !(file.type || "").startsWith("video/")) {
      erreurFichier("Ce fichier n’est pas une vidéo. Formats acceptés : MP4, MOV, WebM, MKV, AVI.");
      return;
    }
    const maxMo = state.etat?.max_mo ?? 500;
    if (file.size > maxMo * 1048576) {
      erreurFichier(`Fichier trop lourd (plus de ${maxMo} Mo). Raccourcissez ou compressez la vidéo.`);
      return;
    }
    state.file = file;
    state.duration = 0;
    const v = $("#apercu");
    if (v.dataset.url) URL.revokeObjectURL(v.dataset.url);
    v.dataset.url = URL.createObjectURL(file);
    v.src = v.dataset.url;
    $(".dropzone__empty").hidden = true;
    $(".dropzone__file").hidden = false;
    $("#fichier-nom").textContent = file.name;
    $("#fichier-infos").textContent = taille(file.size);
    $("#btn-lancer").disabled = false;
    v.onloadedmetadata = () => {
      state.duration = v.duration || 0;
      v.currentTime = Math.min(1, state.duration / 2);
      const dims = v.videoWidth ? ` · ${v.videoWidth}${NBSP}×${NBSP}${v.videoHeight}` : "";
      $("#fichier-infos").textContent = `${duree(state.duration)} · ${taille(file.size)}${dims}`;
      const maxS = state.etat?.max_s ?? 300;
      if (state.duration > maxS) {
        erreurFichier(`Vidéo trop longue : ${Math.floor(maxS / 60)} minutes maximum. Coupez-la en plusieurs morceaux.`);
        $("#btn-lancer").disabled = true;
      } else if (state.duration > 0 && state.duration < 1) {
        erreurFichier("Vidéo trop courte pour être lue.");
        $("#btn-lancer").disabled = true;
      }
      majIndications();
    };
    v.onerror = () => {
      // Le navigateur ne sait pas toujours lire le format (ex. MKV) : le serveur, lui, saura.
      $("#fichier-infos").textContent = `${taille(file.size)} · aperçu indisponible dans le navigateur`;
    };
  }

  function rendreAttentes() {
    const box = $("#attentes");
    if (!MESURES.length) {
      box.innerHTML = `<p class="mute small">Aucune mesure enregistrée.</p>`;
      return;
    }
    box.innerHTML = MESURES.map((m) => `
      <div class="expect__row">
        <span class="expect__lang">${escapeHtml(m.titre)}</span>
        <span class="expect__val">${pct.format(m.mots_retrouves)}</span>
        <span class="meter"><i style="width:${Math.round(m.mots_retrouves * 100)}%"></i></span>
        <span class="expect__detail">${escapeHtml(m.detail)}</span>
      </div>`).join("");
  }

  function recentes() {
    try { return JSON.parse(localStorage.getItem("lecture-labiale:recentes") || "[]"); } catch { return []; }
  }
  function memoriser(job) {
    const liste = recentes().filter((r) => r.id !== job.id);
    liste.unshift({
      id: job.id,
      nom: job.fichier,
      langue: job.langue,
      score: job.evaluation ? job.evaluation.word_accuracy : null,
      date: Date.now(),
    });
    localStorage.setItem("lecture-labiale:recentes", JSON.stringify(liste.slice(0, 6)));
  }
  function rendreRecentes() {
    const liste = recentes();
    $("#carte-recentes").hidden = !liste.length;
    $("#recentes").innerHTML = liste.map((r) => `
      <li><button type="button" data-id="${escapeHtml(r.id)}">
        <span class="recent__nom">${escapeHtml(r.nom)}</span>
        <span class="mono mute">${escapeHtml(r.langue.toUpperCase())}${r.score != null ? " · " + pct.format(r.score) : ""}</span>
      </button></li>`).join("");
  }

  async function lancer(ev) {
    ev.preventDefault();
    if (!state.file) return;
    const fd = new FormData();
    fd.append("video", state.file);
    fd.append("langue", choix("langue"));
    fd.append("qualite", choix("qualite"));
    const mesurer = $("#mesurer").checked;
    const source = choix("source_ref");
    fd.append("reference_auto", String(mesurer && source === "auto"));
    fd.append("reference", mesurer && source === "texte" ? $("#reference").value : "");

    $("#btn-lancer").disabled = true;
    preparerTraitement(state.file.name, choix("langue"), choix("qualite"));
    $("#trt-video").src = $("#apercu").dataset.url || "";
    $("#trt-message").textContent = state.etat?.en_ligne ? "Envoi de la vidéo au serveur…" : "Envoi de la vidéo au moteur local…";
    try {
      const { id } = await api("/api/analyses", { method: "POST", body: fd });
      location.hash = `analyse/${id}`;
    } catch (e) {
      erreur(e.message);
    } finally {
      $("#btn-lancer").disabled = false;
    }
  }

  // ------------------------------------------------------------------ traitement
  function preparerTraitement(nom, langue, qualite) {
    $("#trt-contexte").textContent = `${nom} · ${LANGUES[langue] || langue} · ${QUALITES[qualite] || qualite}`;
    $("#titre-traitement").textContent = "Lecture en cours.";
    $("#barre-remplie").style.width = "0%";
    $("#pourcent").textContent = `0${NBSP}%`;
    $("#temps").textContent = "";
    $$("#etapes li").forEach((li) => li.classList.remove("is-active", "is-done"));
    show("vue-traitement");
  }

  function majTraitement(job) {
    const p = job.progression || 0;
    $("#barre-remplie").style.width = `${(p * 100).toFixed(1)}%`;
    $("#barre").setAttribute("aria-valuenow", String(Math.round(p * 100)));
    $("#pourcent").textContent = pct.format(p);
    const ordre = $$("#etapes li").map((li) => li.dataset.step);
    const idx = ordre.indexOf(job.etape);
    $$("#etapes li").forEach((li, i) => {
      li.classList.toggle("is-done", i < idx || job.statut === "termine");
      li.classList.toggle("is-active", i === idx && job.statut !== "termine");
    });
    // pas d'étape « référence » si aucune mesure demandée : on la marque faite à la fin
    if (job.statut === "en_attente") {
      $("#trt-message").textContent = job.position_file > 1
        ? `${job.position_file - 1} analyse(s) avant la vôtre.`
        : "Démarrage imminent…";
    } else {
      $("#trt-message").textContent = job.message || "";
    }
    if (job.debut) {
      const ecoule = job.maintenant - job.debut;
      let txt = `${duree(ecoule)} écoulées`;
      if (p > 0.1 && p < 0.99) txt += ` · reste environ ${duree((ecoule * (1 - p)) / p)}`;
      $("#temps").textContent = txt;
    }
  }

  async function suivre(id) {
    clearTimeout(state.timer);
    state.jobId = id;
    let job;
    try {
      job = await api(`/api/analyses/${id}`);
    } catch (e) {
      if (state.jobId === id) erreur(`${e.message} Relancez l’analyse.`);
      return;
    }
    if (state.jobId !== id) return;
    state.job = job;
    if (job.statut === "termine") {
      memoriser(job);
      rendreResultat(job);
      return;
    }
    if (job.statut === "erreur") {
      erreur(job.erreur || "Erreur inconnue.");
      return;
    }
    if ($("#vue-traitement").hidden) {
      preparerTraitement(job.fichier, job.langue, job.qualite);
      $("#trt-video").src = `/api/analyses/${id}/video`;
    }
    majTraitement(job);
    if (job.statut === "a_lire") demanderLecture(id);
    state.timer = setTimeout(() => suivre(id), 1000);
  }

  // Hugging Face gratuit : passer par le client Gradio impute le calcul au quota du visiteur.
  // Connexion dès l'ouverture : la page Hugging Face a le temps d'annoncer qui est le visiteur.
  let clientGpu = null;
  function connecterGpu() {
    clientGpu ??= import("./vendor/gradio-client.js").then(({ Client }) => Client.connect(location.origin));
    clientGpu.catch(() => { clientGpu = null; });
    return clientGpu;
  }
  async function demanderLecture(id) {
    if (state.lectureDemandee === id) return;
    state.lectureDemandee = id;
    try {
      const client = await connecterGpu();
      await client.predict("/lire", { job_id: id });
    } catch (e) {
      console.error(e);
      if (state.jobId === id && state.job?.statut === "a_lire") erreur("Le processeur graphique partagé n’a pas pu être joint. Réessayez dans quelques minutes.");
    }
  }

  function erreur(msg) {
    clearTimeout(state.timer);
    $("#erreur-message").textContent = msg;
    show("vue-erreur");
  }

  // ------------------------------------------------------------------ résultat
  function rendreResultat(job) {
    const r = job.resultat;
    show("vue-resultat");
    $("#res-contexte").textContent = `${LANGUES[job.langue]} · qualité ${QUALITES[job.qualite].toLowerCase()}`;
    $("#titre-resultat").textContent = job.fichier;
    const visage = r.face_ratio;
    $("#res-badges").innerHTML = [
      `${duree(r.duration)} de vidéo`,
      `calcul ${duree(r.timings.total)}`,
      `visage détecté sur ${pct.format(visage)} des images`,
      `${r.segments.length} passage${r.segments.length > 1 ? "s" : ""}`,
      r.device === "cpu" ? "processeur" : "GPU",
    ].map((b) => `<span class="badge badge--mono">${escapeHtml(b)}</span>`).join("");

    const alertes = [...(r.warnings || [])];
    if (visage < 0.8) alertes.unshift("Le visage n’a pas été détecté sur une partie importante de la vidéo : les passages concernés sont moins fiables.");
    $("#res-alertes").hidden = !alertes.length;
    $("#res-alertes").innerHTML = alertes.length ? `<ul>${alertes.map((a) => `<li>${escapeHtml(a)}</li>`).join("")}</ul>` : "";

    $("#lien-srt").href = `/api/analyses/${job.id}/export.srt`;
    $("#lien-txt").href = `/api/analyses/${job.id}/export.txt`;

    // Segments
    $("#segments").innerHTML = r.segments.map((s) => {
      const f = fiabilite(s, job.langue);
      const titre = { haute: "fiable", moyenne: "à vérifier", faible: "douteux", vide: "rien de lu" }[f];
      return `<li><button type="button" class="segment" data-start="${s.start}" data-end="${s.end}">
        <span class="segment__t">${horodatage(s.start)}</span>
        <span class="segment__txt${s.text ? "" : " is-vide"}">${s.text ? escapeHtml(phrase(s.text, job.langue)) : "Aucun texte lu sur ce passage."}</span>
        <i class="dot dot--${f}" title="Fiabilité : ${titre}"></i>
      </button></li>`;
    }).join("");

    // Lecteurs
    const v = $("#res-video"), b = $("#res-bouche");
    if (v.dataset.job !== job.id) {
      v.dataset.job = job.id;
      v.src = `/api/analyses/${job.id}/video`;
      b.src = `/api/analyses/${job.id}/bouche`;
    }
    rendreEvaluation(job);
  }

  function rendreEvaluation(job) {
    const ev = job.evaluation, ref = job.reference;
    const box = $("#eval-contenu");
    $("#btn-eval-audio").hidden = !job.audio_present;
    $("#eval-source").textContent = ref
      ? `référence : ${ref.source === "saisie" ? "texte saisi" : ref.source}`
      : "";
    if (!ev) {
      $("#ref-edit").open = true;
      $("#ref-edit-titre").textContent = "Indiquer le texte de référence";
      box.innerHTML = `<div class="empty-eval">
        Pour mesurer le taux de réussite, il faut savoir ce qui a vraiment été dit.
        ${job.audio_present ? "Cette vidéo a une piste audio : Whisper peut la transcrire pour servir de référence." : "Cette vidéo n’a pas de son : collez le texte prononcé."}
      </div>`;
      return;
    }
    $("#ref-edit").open = false;
    $("#ref-edit-titre").textContent = "Comparer à un autre texte de référence";
    const acc = ev.word_accuracy;
    const sur10 = Math.round(acc * 10);
    let verdict;
    if (acc >= 0.8) verdict = `<strong>Très bonne lecture.</strong> Environ ${sur10} mots sur 10 sont retrouvés : le texte est exploitable presque tel quel.`;
    else if (acc >= 0.6) verdict = `<strong>Bonne lecture.</strong> Environ ${sur10} mots sur 10 : le sens général passe, avec des erreurs de détail à corriger.`;
    else if (acc >= 0.4) verdict = `<strong>Lecture partielle.</strong> Environ ${sur10} mots sur 10 : des fragments justes, mais le sens n’est pas toujours conservé.`;
    else verdict = `<strong>Lecture faible.</strong> ${sur10 <= 1 ? "Moins de 2 mots" : `Environ ${sur10} mots`} sur 10 : seuls des mots isolés sont justes, ne pas se fier au texte.`;

    const n = Math.max(1, ev.ref_words);
    const w = (x) => `${((x / n) * 100).toFixed(2)}%`;
    box.innerHTML = `
      <div class="kpis">
        <div class="kpi kpi--main"><div class="kpi__val">${pct.format(acc)}</div><div class="kpi__lbl">mots retrouvés</div></div>
        <div class="kpi"><div class="kpi__val">${pct.format(ev.wer)}</div><div class="kpi__lbl">taux d’erreur de mots (WER)</div></div>
        <div class="kpi"><div class="kpi__val">${pct.format(ev.cer)}</div><div class="kpi__lbl">taux d’erreur de caractères</div></div>
      </div>
      <p class="verdict">${verdict}</p>
      <div class="stackbar" aria-hidden="true"><i class="ok" style="width:${w(ev.hits)}"></i><i class="sub" style="width:${w(ev.substitutions)}"></i><i class="del" style="width:${w(ev.deletions)}"></i></div>
      <div class="stackbar-legend">
        <span><i class="dot dot--haute"></i>${ev.hits} corrects</span>
        <span><i class="dot dot--moyenne"></i>${ev.substitutions} remplacés</span>
        <span><i class="dot dot--faible"></i>${ev.deletions} oubliés</span>
        <span><i class="dot dot--vide"></i>${ev.insertions} ajoutés en trop</span>
        <span class="mono mute">sur ${ev.ref_words} mots prononcés</span>
      </div>
      <div class="diff-legend">
        <span>mot juste</span>
        <span><span class="w sub" style="background:var(--warning-soft);color:var(--warning-deep)"><s style="color:var(--mute)">dit</s> lu</span> remplacé</span>
        <span><span class="w" style="background:var(--error-soft);color:var(--error-deep);text-decoration:line-through">dit</span> oublié</span>
        <span><span style="color:var(--mute);text-decoration:underline dashed;text-underline-offset:4px">lu</span> ajouté</span>
      </div>
      <div class="diff">${rendreDiff(ev.alignment)}</div>
      <details class="ref-text"><summary>Texte de référence complet</summary><p style="margin-top:8px">${escapeHtml(ref.text)}</p></details>`;
  }

  function rendreDiff(ops) {
    const out = [];
    for (const op of ops) {
      if (op.type === "ok") out.push(escapeHtml(op.ref.join(" ")));
      else if (op.type === "sub") {
        op.ref.forEach((r, i) => out.push(`<span class="w sub"><s>${escapeHtml(r)}</s>${escapeHtml(op.hyp[i] ?? "")}</span>`));
      } else if (op.type === "del") out.push(`<span class="w del">${escapeHtml(op.ref.join(" "))}</span>`);
      else if (op.type === "ins") out.push(`<span class="w ins">${escapeHtml(op.hyp.join(" "))}</span>`);
    }
    return out.join(" ");
  }

  async function evaluer(auto) {
    const job = state.job;
    if (!job) return;
    const body = auto ? { auto: true } : { reference: $("#ref-nouvelle").value };
    if (!auto && !body.reference.trim()) {
      $("#eval-etat").textContent = "Collez d’abord un texte.";
      return;
    }
    $("#eval-etat").textContent = auto ? "Transcription de l’audio par Whisper…" : "Calcul…";
    $$("#ref-edit button").forEach((b) => (b.disabled = true));
    try {
      const maj = await api(`/api/analyses/${job.id}/evaluation`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      state.job = maj;
      memoriser(maj);
      rendreEvaluation(maj);
      $("#eval-etat").textContent = "";
      toast("Taux de réussite recalculé");
    } catch (e) {
      $("#eval-etat").textContent = e.message;
    } finally {
      $$("#ref-edit button").forEach((b) => (b.disabled = false));
    }
  }

  // Synchronisation lecteur / bouche / transcription
  function synchro() {
    const v = $("#res-video"), b = $("#res-bouche");
    const t = v.currentTime;
    const job = state.job;
    if (job && job.resultat) {
      const segs = $$("#segments .segment");
      let actif = null;
      segs.forEach((el) => {
        const on = t >= +el.dataset.start && t < +el.dataset.end;
        el.classList.toggle("is-active", on);
        if (on) actif = el;
      });
      const seg = job.resultat.segments.find((s) => t >= s.start && t < s.end);
      $("#sous-titre").textContent = seg && seg.text ? phrase(seg.text, job.langue) : "";
      if (actif && actif !== synchro.dernier && !v.paused) {
        const box = actif.getBoundingClientRect();
        if (box.top < 80 || box.bottom > window.innerHeight) actif.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
      synchro.dernier = actif;
    }
    if (b.readyState >= 1 && Math.abs(b.currentTime - t) > 0.15) b.currentTime = Math.min(t, b.duration || t);
    if (!v.paused) state.raf = requestAnimationFrame(synchro);
  }

  // ------------------------------------------------------------------ routage
  function route() {
    const m = location.hash.match(/^#analyse\/([a-f0-9]+)/);
    if (m) {
      suivre(m[1]);
    } else {
      clearTimeout(state.timer);
      state.jobId = null;
      state.job = null;
      $("#res-video").pause();
      rendreRecentes();
      show("vue-depot");
    }
  }

  // ------------------------------------------------------------------ événements
  function brancher() {
    const input = $("#input-video"), dz = $("#dropzone");
    input.addEventListener("change", () => choisirFichier(input.files[0]));
    ["dragenter", "dragover"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.add("is-over"); }));
    ["dragleave", "drop"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.remove("is-over"); }));
    dz.addEventListener("drop", (e) => choisirFichier(e.dataTransfer.files[0]));
    // dépôt possible n'importe où sur la page d'accueil
    document.addEventListener("dragover", (e) => e.preventDefault());
    document.addEventListener("drop", (e) => {
      e.preventDefault();
      if (!$("#vue-depot").hidden && e.dataTransfer.files[0]) choisirFichier(e.dataTransfer.files[0]);
    });

    $$('input[name="langue"], input[name="qualite"]').forEach((i) => i.addEventListener("change", majIndications));
    $("#mesurer").addEventListener("change", majOptionsReference);
    $$('input[name="source_ref"]').forEach((i) => i.addEventListener("change", majOptionsReference));
    $("#form-analyse").addEventListener("submit", lancer);

    document.addEventListener("click", (e) => {
      const a = e.target.closest("[data-action]");
      if (a) {
        const act = a.dataset.action;
        if (act === "methode") { e.preventDefault(); $("#methode").showModal(); }
        else if (act === "fermer") $("#methode").close();
        else if (act === "accueil" || act === "nouvelle") { e.preventDefault(); location.hash = ""; }
        else if (act === "copier") {
          const job = state.job;
          const texte = job.resultat.segments.filter((s) => s.text).map((s) => phrase(s.text, job.langue)).join("\n");
          navigator.clipboard.writeText(texte).then(() => toast("Texte copié"), () => toast("Copie impossible"));
        } else if (act === "evaluer-texte") evaluer(false);
        else if (act === "evaluer-audio") evaluer(true);
        return;
      }
      const seg = e.target.closest(".segment");
      if (seg) {
        const v = $("#res-video");
        v.currentTime = +seg.dataset.start + 0.01;
        v.play();
        return;
      }
      const rec = e.target.closest("#recentes button");
      if (rec) location.hash = `analyse/${rec.dataset.id}`;
    });
    $("#methode").addEventListener("click", (e) => { if (e.target.id === "methode") e.target.close(); });

    const v = $("#res-video"), b = $("#res-bouche");
    v.addEventListener("play", () => { b.currentTime = v.currentTime; b.play().catch(() => {}); cancelAnimationFrame(state.raf); state.raf = requestAnimationFrame(synchro); });
    v.addEventListener("pause", () => { b.pause(); synchro(); });
    v.addEventListener("seeked", synchro);
    v.addEventListener("ratechange", () => (b.playbackRate = v.playbackRate));
    v.addEventListener("loadedmetadata", synchro);

    window.addEventListener("hashchange", route);
  }

  // La version hébergée reçoit réellement les vidéos : l'interface doit le dire.
  function mentionsEnLigne(minutes) {
    const effacement = minutes ? ` Elle est effacée ${minutes} minutes après la fin de l’analyse.` : "";
    const badge = $("#badge-lieu");
    badge.textContent = "démo en ligne";
    badge.title = `Votre vidéo est envoyée au serveur pour être analysée.${effacement}`;
    $("#note-lieu").textContent = `Vous pouvez laisser cette page ouverte. Votre vidéo est analysée sur le serveur.${effacement}`;
    const avis = document.createElement("p");
    avis.className = "mute small";
    avis.textContent = `Votre vidéo est envoyée au serveur.${effacement} N’envoyez que des vidéos dont vous avez le droit d’utiliser le contenu. Démonstration non commerciale.`;
    $("#form-analyse").append(avis);
  }

  async function init() {
    brancher();
    rendreAttentes();
    majOptionsReference();
    try {
      state.etat = await api("/api/etat");
      $("#nav-device").textContent = state.etat.processeur;
      $("#duree-max").textContent = `${Math.floor(state.etat.max_s / 60)}${NBSP}min`;
      if (state.etat.gpu_partage) connecterGpu();
      if (state.etat.en_ligne) mentionsEnLigne(state.etat.conservation_min);
      state.etat.langues.forEach((l) => {
        const input = $(`input[name="langue"][value="${l.code}"]`);
        if (input && !l.disponible) {
          input.disabled = true;
          input.closest("label").title = "Modèle non installé : lancez scripts/telecharger_modeles.py";
        }
      });
    } catch {
      $("#nav-device").textContent = "moteur injoignable";
    }
    majIndications();
    route();
  }

  init();
})();
