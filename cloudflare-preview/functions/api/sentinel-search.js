export async function onRequest({ request }) {
  const cors = { "access-control-allow-origin":"*", "access-control-allow-methods":"GET, OPTIONS", "access-control-allow-headers":"content-type" };
  if (request.method === "OPTIONS") return new Response(null,{headers:cors});
  if (request.method !== "GET") return Response.json({error:"Méthode non autorisée."},{status:405,headers:cors});
  try {
    const u=new URL(request.url);
    const bbox=(u.searchParams.get("bbox")||"").split(",").map(Number);
    const start=u.searchParams.get("start"), stop=u.searchParams.get("stop");
    const rawLimit=u.searchParams.get("limit")||"10";
    const limit=Number(rawLimit);
    if(bbox.length!==4||!bbox.every(Number.isFinite)||bbox[0]<-180||bbox[2]>180||bbox[1]<-90||bbox[3]>90||bbox[0]>=bbox[2]||bbox[1]>=bbox[3]||bbox[2]-bbox[0]>1||bbox[3]-bbox[1]>1)
      return Response.json({error:"Emprise invalide : coordonnées WGS84 requises et maximum 1°."},{status:400,headers:cors});
    const startMs=Date.parse(start||""),stopMs=Date.parse(stop||"");
    if(!start||!stop||!Number.isFinite(startMs)||!Number.isFinite(stopMs)||stopMs<=startMs||stopMs-startMs>180*86400000)
      return Response.json({error:"Dates invalides : période positive de 180 jours maximum requise."},{status:400,headers:cors});
    if(!/^(5|10|20)$/.test(rawLimit)||!Number.isInteger(limit))
      return Response.json({error:"La limite doit être 5, 10 ou 20 scènes."},{status:400,headers:cors});

    const endpoint="https://planetarycomputer.microsoft.com/api/stac/v1/search";
    const searchBody={collections:["sentinel-1-rtc"],bbox,datetime:start+"/"+stop,limit,sortby:[{"field":"properties.datetime","direction":"desc"}]};
    const upstream=await fetch(endpoint,{method:"POST",headers:{"content-type":"application/json","accept":"application/geo+json"},body:JSON.stringify(searchBody)});
    if(!upstream.ok){const details=(await upstream.text()).slice(0,900);return Response.json({error:"Catalogue Sentinel-1 indisponible : HTTP "+upstream.status,upstreamStatus:upstream.status,requested:{bbox,start,stop,limit},details},{status:502,headers:cors});}
    let data;
    try { data=await upstream.json(); } catch(e) { return Response.json({error:"Réponse JSON STAC illisible.",requested:{bbox,start,stop,limit},details:e.message},{status:502,headers:cors}); }

    const unique=new Map();
    const addFeatures=page=>{for(const f of (Array.isArray(page?.features)?page.features:[])){const id=f?.id;if(id&&!unique.has(id))unique.set(id,f);}};
    addFeatures(data);
    let pageData=data,pagesFetched=1,hasNextPage=false;
    const maxPages=5;
    while(unique.size<limit&&pagesFetched<maxPages){
      const next=Array.isArray(pageData.links)?pageData.links.find(link=>link.rel==="next"):null;
      if(!next?.href){hasNextPage=false;break;}
      hasNextPage=true;
      let nextUrl;
      try{nextUrl=new URL(next.href,endpoint);}catch{break;}
      if(nextUrl.hostname!=="planetarycomputer.microsoft.com"||!nextUrl.pathname.startsWith("/api/stac/v1/"))break;
      const method=(next.method||"GET").toUpperCase();
      if(method!=="GET"&&method!=="POST")break;
      const opts={method,headers:{"accept":"application/geo+json"}};
      if(method==="POST"){opts.headers["content-type"]="application/json";opts.body=JSON.stringify(next.body||{});}
      const pageResponse=await fetch(nextUrl.toString(),opts);
      if(!pageResponse.ok)break;
      try{pageData=await pageResponse.json();}catch{break;}
      addFeatures(pageData);
      pagesFetched++;
      hasNextPage=Array.isArray(pageData.links)&&pageData.links.some(link=>link.rel==="next");
      if(!hasNextPage)break;
    }
    const allUnique=[...unique.values()];
    const rawFeatureCount=allUnique.length;
    const scenesSource=allUnique.slice(0,limit);
    hasNextPage=hasNextPage||allUnique.length>limit;
    const tokenResponse=await fetch("https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc");
    const tokenData=tokenResponse.ok?await tokenResponse.json():null;
    const sas=tokenData?.token||"";
    const signHref=href=>{if(!href)return href;const clean=href.split("?")[0];return sas&&clean.includes(".blob.core.windows.net/")?clean+"?"+sas:href;};
    const scenes=scenesSource.map(f=>{const p=f.properties||{};const rawIncidence=p["sar:incidence_angle"];const incidence=rawIncidence===null||rawIncidence===undefined||rawIncidence===""?NaN:Number(rawIncidence);return {id:f.id,datetime:p.datetime||null,platform:p.platform||p.constellation||"Sentinel-1",instrument:p.instruments?.join(", ")||"SAR",orbit:p["sat:orbit_state"]||null,relativeOrbit:p["sat:relative_orbit"]??p["sat:relative_orbit_number"]??null,instrumentMode:p["sar:instrument_mode"]||null,productType:p["sar:product_type"]||null,incidenceAngle:Number.isFinite(incidence)?incidence:null,polarizations:p["sar:polarizations"]||[],geometry:f.geometry,assets:Object.fromEntries(["rendered_preview","thumbnail","vv","vh"].filter(k=>f.assets?.[k]).map(k=>[k,{href:signHref(f.assets[k].href),title:f.assets[k].title||k}]))};});
    return Response.json({source:"Microsoft Planetary Computer STAC",collection:"sentinel-1-rtc",bbox,datetime:start+"/"+stop,requestedLimit:limit,maxPages,pagesFetched,rawFeatureCount,count:scenes.length,hasNextPage,diagnostic:rawFeatureCount===0?"Le catalogue STAC n'a retourné aucune scène pour cette emprise et cette période.":"Scènes uniques agrégées : "+rawFeatureCount+" ; "+scenes.length+" affichée(s), limite globale "+limit+" ; pagination parcourue : "+pagesFetched+" page(s).",scenes,notice:"Les polarisations VV/VH sont des observations radar de surface, pas une mesure magnétique et ne prouvent pas la présence de conduites enterrées."},{headers:{...cors,"cache-control":"public, max-age=300"}});
  } catch(e){return Response.json({error:e.message||"Erreur Sentinel-1."},{status:500,headers:cors});}
}