export async function onRequest({ request }) {
  const cors = { "access-control-allow-origin":"*", "access-control-allow-methods":"GET, OPTIONS", "access-control-allow-headers":"content-type" };
  if (request.method === "OPTIONS") return new Response(null,{headers:cors});
  try {
    const u=new URL(request.url), bbox=(u.searchParams.get("bbox")||"").split(",").map(Number);
    const start=u.searchParams.get("start"), stop=u.searchParams.get("stop"), limit=Math.min(20,Math.max(1,Number(u.searchParams.get("limit")||10)));
    if(bbox.length!==4||!bbox.every(Number.isFinite)||bbox[0]>=bbox[2]||bbox[1]>=bbox[3]||bbox[2]-bbox[0]>1||bbox[3]-bbox[1]>1) return Response.json({error:"Emprise invalide ou trop grande (maximum 1°)."}, {status:400,headers:cors});
    if(!start||!stop||!Number.isFinite(Date.parse(start))||!Number.isFinite(Date.parse(stop))||Date.parse(stop)<=Date.parse(start)) return Response.json({error:"Dates invalides."},{status:400,headers:cors});
    const endpoint="https://planetarycomputer.microsoft.com/api/stac/v1/search";
    const upstream=await fetch(endpoint,{method:"POST",headers:{"content-type":"application/json","accept":"application/geo+json"},body:JSON.stringify({collections:["sentinel-1-rtc"],bbox,datetime:start+"/"+stop,limit,sortby:[{"field":"properties.datetime","direction":"desc"}]})});
    if(!upstream.ok)return Response.json({error:"Catalogue Sentinel-1 indisponible : HTTP "+upstream.status},{status:502,headers:cors});
    const data=await upstream.json();
    const tokenResponse=await fetch("https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc");
    const tokenData=tokenResponse.ok?await tokenResponse.json():null;
    const sas=tokenData?.token||"";
    const signHref=href=>{if(!href)return href;const clean=href.split("?")[0];return sas&&clean.includes(".blob.core.windows.net/")?clean+"?"+sas:href;};
    const scenes=(data.features||[]).map(f=>({id:f.id,datetime:f.properties?.datetime||null,platform:f.properties?.platform||f.properties?.constellation||"Sentinel-1",instrument:f.properties?.instruments?.join(", ")||"SAR",orbit:f.properties?.["sat:orbit_state"]||null,polarizations:f.properties?.["sar:polarizations"]||[],geometry:f.geometry,assets:Object.fromEntries(["rendered_preview","thumbnail","vv","vh"].filter(k=>f.assets?.[k]).map(k=>[k,{href:signHref(f.assets[k].href),title:f.assets[k].title||k}]))})); 
    return Response.json({source:"Microsoft Planetary Computer STAC",collection:"sentinel-1-rtc",bbox,datetime:start+"/"+stop,count:scenes.length,scenes,notice:"Les empreintes et métadonnées radar sont affichées. Les polarisations VV/VH ne sont pas une mesure magnétique et ne prouvent pas la présence de conduites enterrées."},{headers:{...cors,"cache-control":"public, max-age=300"}});
  } catch(e){return Response.json({error:e.message||"Erreur Sentinel-1."},{status:500,headers:cors});}
}