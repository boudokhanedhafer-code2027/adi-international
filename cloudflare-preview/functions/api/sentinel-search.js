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
    if(!upstream.ok){const details=(await upstream.text()).slice(0,900);return Response.json({error:"Catalogue Sentinel-1 indisponible : HTTP "+upstream.status,upstreamStatus:upstream.status,requested:{bbox,start,stop,limit},details},{status:502,headers:cors});}
    let data;
    try { data=await upstream.json(); } catch(e) { return Response.json({error:"Réponse JSON STAC illisible.",requested:{bbox,start,stop,limit},details:e.message},{status:502,headers:cors}); }
    const features=[...(Array.isArray(data.features)?data.features:[])];
    let pageData=data,pagesFetched=1,hasNextPage=false;
    const maxPages=5;
    while(pagesFetched<maxPages){
      const next=Array.isArray(pageData.links)?pageData.links.find(link=>link.rel==="next"):null;
      if(!next?.href){hasNextPage=false;break;}
      hasNextPage=true;
      let nextUrl;
      try{nextUrl=new URL(next.href,endpoint);}catch{break;}
      if(nextUrl.hostname!=="planetarycomputer.microsoft.com"||!nextUrl.pathname.startsWith("/api/stac/v1/"))break;
      const method=(next.method||"GET").toUpperCase();
      const opts={method,headers:{"accept":"application/geo+json"}};
      if(method==="POST"){opts.headers["content-type"]="application/json";opts.body=JSON.stringify(next.body||{});}
      const pageResponse=await fetch(nextUrl.toString(),opts);
      if(!pageResponse.ok)break;
      pageData=await pageResponse.json();
      const pageFeatures=Array.isArray(pageData.features)?pageData.features:[];
      features.push(...pageFeatures);
      pagesFetched++;
      hasNextPage=Array.isArray(pageData.links)&&pageData.links.some(link=>link.rel==="next");
      if(!hasNextPage)break;
    }
    const rawFeatureCount=features.length;
    const tokenResponse=await fetch("https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc");
    const tokenData=tokenResponse.ok?await tokenResponse.json():null;
    const sas=tokenData?.token||"";
    const signHref=href=>{if(!href)return href;const clean=href.split("?")[0];return sas&&clean.includes(".blob.core.windows.net/")?clean+"?"+sas:href;};
    const scenes=features.map(f=>({id:f.id,datetime:f.properties?.datetime||null,platform:f.properties?.platform||f.properties?.constellation||"Sentinel-1",instrument:f.properties?.instruments?.join(", ")||"SAR",orbit:f.properties?.["sat:orbit_state"]||null,polarizations:f.properties?.["sar:polarizations"]||[],geometry:f.geometry,assets:Object.fromEntries(["rendered_preview","thumbnail","vv","vh"].filter(k=>f.assets?.[k]).map(k=>[k,{href:signHref(f.assets[k].href),title:f.assets[k].title||k}]))})); 
    return Response.json({source:"Microsoft Planetary Computer STAC",collection:"sentinel-1-rtc",bbox,datetime:start+"/"+stop,requestedLimit:limit,maxPages,pagesFetched,rawFeatureCount,count:scenes.length,hasNextPage,diagnostic:rawFeatureCount===0?"Le catalogue STAC n'a retourné aucune scène pour cette emprise et cette période.": "Le catalogue STAC a retourné des scènes ; pagination parcourue : " + pagesFetched + " pages (maximum " + maxPages + " ).",scenes,notice:"Les empreintes et métadonnées radar sont affichées. Les polarisations VV/VH ne sont pas une mesure magnétique et ne prouvent pas la présence de conduites enterrées."},{headers:{...cors,"cache-control":"public, max-age=300"}});
  } catch(e){return Response.json({error:e.message||"Erreur Sentinel-1."},{status:500,headers:cors});}
}