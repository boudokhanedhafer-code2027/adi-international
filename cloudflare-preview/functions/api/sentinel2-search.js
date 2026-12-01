export async function onRequest({ request }) {
  const cors = { "access-control-allow-origin":"*", "access-control-allow-methods":"GET, OPTIONS", "access-control-allow-headers":"content-type" };
  if (request.method === "OPTIONS") return new Response(null,{headers:cors});
  if (request.method !== "GET") return Response.json({error:"Méthode non autorisée."},{status:405,headers:cors});
  try {
    const u=new URL(request.url);
    const bbox=(u.searchParams.get("bbox")||"").split(",").map(Number);
    const start=u.searchParams.get("start"), stop=u.searchParams.get("stop");
    const rawLimit=u.searchParams.get("limit")||"10", limit=Number(rawLimit);
    if(bbox.length!==4||!bbox.every(Number.isFinite)||bbox[0]<-180||bbox[2]>180||bbox[1]<-90||bbox[3]>90||bbox[0]>=bbox[2]||bbox[1]>=bbox[3]||bbox[2]-bbox[0]>1||bbox[3]-bbox[1]>1)
      return Response.json({error:"Emprise invalide : coordonnées WGS84 requises et maximum 1°."},{status:400,headers:cors});
    const startMs=Date.parse(start||""),stopMs=Date.parse(stop||"");
    if(!start||!stop||!Number.isFinite(startMs)||!Number.isFinite(stopMs)||stopMs<=startMs||stopMs-startMs>180*86400000)
      return Response.json({error:"Dates invalides : période positive de 180 jours maximum requise."},{status:400,headers:cors});
    if(!/^(5|10|20)$/.test(rawLimit)||!Number.isInteger(limit))
      return Response.json({error:"La limite doit être 5, 10 ou 20 scènes."},{status:400,headers:cors});
    const endpoint="https://planetarycomputer.microsoft.com/api/stac/v1/search";
    const searchBody={collections:["sentinel-2-l2a"],bbox,datetime:start+"/"+stop,limit,sortby:[{"field":"properties.datetime","direction":"desc"}]};
    const upstream=await fetch(endpoint,{method:"POST",headers:{"content-type":"application/json","accept":"application/geo+json"},body:JSON.stringify(searchBody)});
    if(!upstream.ok){const details=(await upstream.text()).slice(0,700);return Response.json({error:"Catalogue Sentinel-2 indisponible : HTTP "+upstream.status,upstreamStatus:upstream.status,details},{status:502,headers:cors});}
    const data=await upstream.json();
    const features=Array.isArray(data.features)?data.features:[];
    const tokenResponse=await fetch("https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-2-l2a");
    const tokenData=tokenResponse.ok?await tokenResponse.json():null;
    const sas=tokenData?.token||"";
    const signHref=href=>{if(!href)return href;const clean=href.split("?")[0];return sas&&clean.includes(".blob.core.windows.net/")?clean+"?"+sas:href;};
    const wanted=["visual","B02","B03","B04","B08","B11","B12","SCL"];
    const scenes=features.slice(0,limit).map(f=>{
      const p=f.properties||{};
      const assets=Object.fromEntries(wanted.filter(k=>f.assets?.[k]?.href).map(k=>[k,{href:signHref(f.assets[k].href),title:f.assets[k].title||k}]));
      const sa=f.assets?.SCL||{};const pp=sa.proj||{};const sclMetadata={epsg:sa["proj:epsg"]??pp.epsg??p["proj:epsg"]??null,shape:sa["proj:shape"]??pp.shape??p["proj:shape"]??null,transform:sa["proj:transform"]??pp.transform??p["proj:transform"]??null,bbox:sa["proj:bbox"]??pp.bbox??p["proj:bbox"]??null,assetType:sa.type??null,assetRoles:sa.roles??null};
      const cloud=Number(p["eo:cloud_cover"]);
      return {id:f.id||"scène sans identifiant",datetime:p.datetime||null,platform:p.platform||p.constellation||"Sentinel-2",cloudCover:Number.isFinite(cloud)?cloud:null,geometry:f.geometry,sclMetadata,assets};
    });
    return Response.json({source:"Microsoft Planetary Computer STAC",collection:"sentinel-2-l2a",bbox,datetime:start+"/"+stop,requestedLimit:limit,count:scenes.length,rawFeatureCount:features.length,diagnostic:features.length?"Scènes L2A retournées par le catalogue ; chaque bande garde son nom et sa résolution native.":"Aucune scène Sentinel-2 L2A pour cette emprise et cette période.",scenes,notice:"Sentinel-2 est optique multispectral. B02/B03/B04/B08 sont généralement à 10 m ; B11/B12 et SCL à 20 m. Les scènes nuageuses ou masquées doivent être contrôlées avant toute interprétation. Aucune détection de fuite n'est établie."},{headers:{...cors,"cache-control":"public, max-age=300"}});
  } catch(e){return Response.json({error:e.message||"Erreur Sentinel-2."},{status:500,headers:cors});}
}