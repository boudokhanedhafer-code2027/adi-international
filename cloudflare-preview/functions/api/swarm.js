export async function onRequest({ request }) {
  const cors = { "access-control-allow-origin": "*", "access-control-allow-methods": "GET, OPTIONS", "access-control-allow-headers": "content-type" };
  if (request.method === "OPTIONS") return new Response(null, { headers: cors });
  if (request.method !== "GET") return new Response("Method Not Allowed", { status: 405, headers: cors });
  const dataset = "SW_OPER_MAGA_LR_1B";
  const base = "https://vires.services/hapi";
  const json = (body, status=200) => Response.json(body, { status, headers: { ...cors, "cache-control": "public, max-age=300" } });
  try {
    const u = new URL(request.url);
    const infoUrl = base + "/info?" + new URLSearchParams({ dataset });
    const infoRes = await fetch(infoUrl, { headers: { accept: "application/json" } });
    const infoText = await infoRes.text();
    let info;
    try { info = JSON.parse(infoText); } catch { return json({ error: "Réponse HAPI /info illisible.", upstreamStatus: infoRes.status, details: infoText.slice(0, 700) }, 502); }
    if (!infoRes.ok || !info.startDate || !info.stopDate || !Array.isArray(info.parameters)) {
      return json({ error: "Métadonnées Swarm indisponibles.", upstreamStatus: infoRes.status, details: info.status?.message || infoText.slice(0, 500) }, 502);
    }
    if (u.searchParams.get("info") === "1") {
      return json({ source: "ESA VirES HAPI", dataset, startDate: info.startDate, stopDate: info.stopDate, parameters: info.parameters.map(p => p.name), description: info.description || "" });
    }
    const lat = Number(u.searchParams.get("lat")), lon = Number(u.searchParams.get("lon"));
    const start = u.searchParams.get("start"), stop = u.searchParams.get("stop");
    if (!Number.isFinite(lat) || lat < -90 || lat > 90 || !Number.isFinite(lon) || lon < -180 || lon > 180) return json({ error: "Coordonnées invalides." }, 400);
    const a = Date.parse(start), b = Date.parse(stop), availableStart = Date.parse(info.startDate), availableStop = Date.parse(info.stopDate);
    if (!Number.isFinite(a) || !Number.isFinite(b) || b <= a || b-a > 30*60*1000) return json({ error: "Période invalide : maximum 30 minutes pour protéger le service." }, 400);
    if (a < availableStart || b > availableStop) return json({ error: "Période hors disponibilité des données Swarm.", availableStart: info.startDate, availableStop: info.stopDate, requestedStart: start, requestedStop: stop }, 400);
    const radius = Number(u.searchParams.get("radius") || 250);
    if (![100, 250, 500].includes(radius)) return json({ error: "Rayon invalide. Valeurs autorisées : 100, 250 ou 500 km." }, 400);
    const names = info.parameters.map(p => p.name);
    const wanted = ["Timestamp", "Latitude", "Longitude", "F", "F_res_Model"];
    const idx = Object.fromEntries(wanted.map((k, i) => [k, i]));
    if (wanted.some(k => !names.includes(k))) return json({ error: "Paramètres requis absents des métadonnées HAPI.", availableParameters: names }, 502);
    // CSV est le format obligatoire de HAPI ; JSON est optionnel selon le serveur.
    const q = new URLSearchParams({ dataset, parameters: wanted.join(","), start, stop, format: "csv" });
    const upstream = await fetch(base + "/data?" + q.toString(), { headers: { accept: "text/csv, text/plain;q=0.9, application/json;q=0.8" } });
    const raw = await upstream.text();
    if (!upstream.ok) return json({ error: "Service Swarm /data indisponible.", upstreamStatus: upstream.status, contentType: upstream.headers.get("content-type"), details: raw.slice(0, 900) }, 502);
    const parseCsvLine = line => {
      const out = []; let value = "", quoted = false;
      for (let i=0; i<line.length; i++) {
        const ch=line[i];
        if (ch === '"') { if (quoted && line[i+1] === '"') { value += '"'; i++; } else quoted = !quoted; }
        else if (ch === "," && !quoted) { out.push(value); value=""; }
        else value += ch;
      }
      out.push(value); return out;
    };
    let rows = [];
    const trimmed = raw.trim();
    if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
      try {
        const payload = JSON.parse(trimmed);
        rows = Array.isArray(payload) ? payload : (Array.isArray(payload.data) ? payload.data : []);
        if (!rows.length && payload.status?.code && payload.status.code !== 1200) return json({ error: "Le serveur HAPI a signalé une erreur.", hapiStatus: payload.status, details: trimmed.slice(0, 700) }, 502);
      } catch { return json({ error: "Réponse HAPI illisible.", contentType: upstream.headers.get("content-type"), details: trimmed.slice(0, 700) }, 502); }
    } else {
      rows = trimmed.split(/\r?\n/).filter(line => line.trim() && !line.trimStart().startsWith("#")).map(parseCsvLine);
    }
    const rad = d => d * Math.PI / 180;
    const distance = (la,lo) => { const d1=rad(la-lat),d2=rad(lo-lon),x=Math.sin(d1/2)**2+Math.cos(rad(lat))*Math.cos(rad(la))*Math.sin(d2/2)**2; return 6371*2*Math.atan2(Math.sqrt(x),Math.sqrt(1-x)); };
    const numberOrNull = v => v === null || v === undefined || v === "" ? null : (Number.isFinite(Number(v)) ? Number(v) : null);
    const receivedRows = rows.length;
    const parsed = rows.map(row => {
      if (!Array.isArray(row)) return null;
      return { time: row[idx.Timestamp], latitude: numberOrNull(row[idx.Latitude]), longitude: numberOrNull(row[idx.Longitude]), field_nT: numberOrNull(row[idx.F]), residual_nT: idx.F_res_Model >= 0 ? numberOrNull(row[idx.F_res_Model]) : null };
    }).filter(p => p && p.time && Number.isFinite(p.latitude) && Number.isFinite(p.longitude) && Math.abs(p.latitude) <= 90 && Math.abs(p.longitude) <= 180);
    const withinRadius = parsed.filter(p => distance(p.latitude,p.longitude) <= radius);
    const records = withinRadius.filter((p,i) => i % 10 === 0);
    return json({ source: "ESA VirES Swarm HAPI", dataset, satellite: "Swarm A", center: { lat, lon }, radius_km: radius, start, stop, availableStart: info.startDate, availableStop: info.stopDate, receivedRows, validRows: parsed.length, withinRadiusRows: withinRadius.length, count: records.length, records, diagnostic: receivedRows === 0 ? "Le service HAPI a répondu sans ligne pour ce créneau." : parsed.length === 0 ? "Des lignes ont été reçues, mais aucune ne contient les coordonnées attendues." : withinRadius.length === 0 ? "Des mesures ont été reçues, mais aucune ne se trouve dans le rayon sélectionné." : "Mesures reçues et filtrées géographiquement ; un point sur dix est affiché pour alléger la carte.", notice: "Mesures magnétiques en orbite à l'échelle régionale. Elles ne localisent pas des objets enterrés." });
  } catch (e) { return json({ error: e?.message || "Erreur Swarm." }, 500); }
}