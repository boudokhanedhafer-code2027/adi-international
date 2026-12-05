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
    const sasBase="https://planetarycomputer.microsoft.com/api/sas/v1";
    const tokenCache=new Map();
    const getToken=async path=>{
      if(!tokenCache.has(path)) tokenCache.set(path,(async()=>{
        try{
          const response=await fetch(sasBase+path,{headers:{"accept":"application/json"}});
          if(!response.ok)return "";
          const body=await response.json();
          return typeof body?.token==="string"?body.token:"";
        }catch{return "";}
      })());
      return tokenCache.get(path);
    };
    const signAsset=async href=>{
      if(!href)return {href,method:"missing"};
      let assetUrl;
      try{assetUrl=new URL(href);}catch{return {href,method:"invalid_url"};}
      const host=assetUrl.hostname.toLowerCase();
      if(assetUrl.protocol!=="https:"||!host.endsWith(".blob.core.windows.net"))
        return {href,method:"not_blob_asset"};
      const clean=assetUrl.origin+assetUrl.pathname;
      // 1) Direct per-asset signing, matching the documented fallback test.
      try{
        const signUrl=new URL(sasBase+"/sign");
        signUrl.searchParams.set("href",clean);
        const response=await fetch(signUrl.toString(),{headers:{"accept":"application/json"}});
        if(response.ok){
          const body=await response.json();
          if(typeof body?.href==="string"){
            const signedUrl=new URL(body.href);
            if(signedUrl.protocol==="https:"&&signedUrl.hostname.toLowerCase()===host)
              return {href:body.href,method:"direct_sign"};
          }
        }
      }catch{}
      // 2) Collection token, cached once per request.
      let token=await getToken("/token/sentinel-1-rtc");
      if(token)return {href:clean+"?"+token.replace(/^\?/,""),method:"collection_token"};
      // 3) Storage-account/container token, cached for each container.
      const parts=assetUrl.pathname.split("/").filter(Boolean);
      if(parts.length){
        token=await getToken("/token/"+host.split(".")[0]+"/"+encodeURIComponent(parts[0]));
        if(token)return {href:clean+"?"+token.replace(/^\?/,""),method:"storage_container_token"};
      }
      return {href,method:"signing_unavailable"};
    };
    const scenes=await Promise.all(scenesSource.map(async f=>{
      const p=f.properties||{};
      const rawIncidence=p["sar:incidence_angle"];
      const incidence=rawIncidence===null||rawIncidence===undefined||rawIncidence===""?NaN:Number(rawIncidence);
      const assetEntries=await Promise.all(["rendered_preview","thumbnail","vv","vh"].filter(k=>f.assets?.[k]).map(async k=>{
        const signed=await signAsset(f.assets[k].href);
        return [k,{href:signed.href,title:f.assets[k].title||k,signingMethod:signed.method}];
      }));
      return {id:f.id,datetime:p.datetime||null,platform:p.platform||p.constellation||"Sentinel-1",instrument:p.instruments?.join(", ")||"SAR",orbit:p["sat:orbit_state"]||null,relativeOrbit:p["sat:relative_orbit"]??p["sat:relative_orbit_number"]??null,instrumentMode:p["sar:instrument_mode"]||null,productType:p["sar:product_type"]||null,incidenceAngle:Number.isFinite(incidence)?incidence:null,polarizations:p["sar:polarizations"]||[],geometry:f.geometry,assets:Object.fromEntries(assetEntries)};
    }));
    const signingSummary={direct_sign:0,collection_token:0,storage_container_token:0,signing_unavailable:0,not_blob_asset:0};
    for(const scene of scenes)for(const asset of Object.values(scene.assets)){if(Object.hasOwn(signingSummary,asset.signingMethod))signingSummary[asset.signingMethod]++;}

    return Response.json({source:"Microsoft Planetary Computer STAC",collection:"sentinel-1-rtc",bbox,datetime:start+"/"+stop,requestedLimit:limit,maxPages,pagesFetched,rawFeatureCount,count:scenes.length,hasNextPage,signingSummary,diagnostic:rawFeatureCount===0?"Le catalogue STAC n'a retourné aucune scène pour cette emprise et cette période.":"Scènes uniques agrégées : "+rawFeatureCount+" ; "+scenes.length+" affichée(s), limite globale "+limit+" ; pagination parcourue : "+pagesFetched+" page(s).",scenes,notice:"Les polarisations VV/VH sont des observations radar de surface, pas une mesure magnétique et ne prouvent pas la présence de conduites enterrées."},{headers:{...cors,"cache-control":"public, max-age=300"}});
  } catch(e){return Response.json({error:e.message||"Erreur Sentinel-1."},{status:500,headers:cors});}
}