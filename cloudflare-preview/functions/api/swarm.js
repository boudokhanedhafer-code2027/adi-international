export async function onRequest({ request }) {
  const cors = { "access-control-allow-origin": "*", "access-control-allow-methods": "GET, OPTIONS", "access-control-allow-headers": "content-type" };
  if (request.method === "OPTIONS") return new Response(null, { headers: cors });
  try {
    const u = new URL(request.url);
    const lat = Number(u.searchParams.get("lat")), lon = Number(u.searchParams.get("lon"));
    const start = u.searchParams.get("start"), stop = u.searchParams.get("stop");
    if (!Number.isFinite(lat) || lat < -90 || lat > 90 || !Number.isFinite(lon) || lon < -180 || lon > 180) return Response.json({ error: "Coordonnées invalides." }, { status: 400, headers: cors });
    const a = Date.parse(start), b = Date.parse(stop);
    if (!Number.isFinite(a) || !Number.isFinite(b) || b <= a || b-a > 48*3600*1000) return Response.json({ error: "Période invalide : maximum 48 heures." }, { status: 400, headers: cors });
    const base = "https://vires.services/hapi/data";
    const q = new URLSearchParams({ dataset: "SW_OPER_MAGA_LR_1B", parameters: "Timestamp,Latitude,Longitude,F,F_res_Model", start, stop, format: "json" });
    const upstream = await fetch(base + "?" + q.toString(), { headers: { "accept": "application/json" } });
    if (!upstream.ok) return Response.json({ error: "Service Swarm indisponible : HTTP " + upstream.status }, { status: 502, headers: cors });
    const payload = await upstream.json();
    const names = (payload.parameters || []).map(p => p.name);
    const idx = Object.fromEntries(["Timestamp","Latitude","Longitude","F","F_res_Model"].map(k => [k, names.indexOf(k)]));
    if (idx.Timestamp < 0 || idx.Latitude < 0 || idx.Longitude < 0) return Response.json({ error: "Format HAPI inattendu.", details: names }, { status: 502, headers: cors });
    const radius = Number(u.searchParams.get("radius") || 3);
    const rad = d => d * Math.PI / 180;
    const distance = (la,lo) => { const d1=rad(la-lat),d2=rad(lo-lon),x=Math.sin(d1/2)**2+Math.cos(rad(lat))*Math.cos(rad(la))*Math.sin(d2/2)**2; return 6371*2*Math.atan2(Math.sqrt(x),Math.sqrt(1-x)); };
    const rows = (payload.data || []).map(row => ({
      time: row[idx.Timestamp], latitude: Number(row[idx.Latitude]), longitude: Number(row[idx.Longitude]),
      field_nT: idx.F>=0 && row[idx.F]!==null && row[idx.F]!=="" ? Number(row[idx.F]) : null, residual_nT: idx.F_res_Model>=0 && row[idx.F_res_Model]!==null && row[idx.F_res_Model]!=="" ? Number(row[idx.F_res_Model]) : null
    })).filter(p => Number.isFinite(p.latitude) && Number.isFinite(p.longitude) && distance(p.latitude,p.longitude) <= radius)
      .filter((p,i) => i % 10 === 0);
    return Response.json({ source:"ESA VirES Swarm HAPI", dataset:"SW_OPER_MAGA_LR_1B", satellite:"Swarm A", center:{lat,lon}, radius_km:radius, start, stop, count:rows.length, records:rows, notice:"Mesures magnétiques en orbite à l'échelle régionale. Elles ne localisent pas des objets enterrés." }, { headers: { ...cors, "cache-control":"public, max-age=300" } });
  } catch (e) { return Response.json({ error: e.message || "Erreur Swarm." }, { status:500, headers:cors }); }
}