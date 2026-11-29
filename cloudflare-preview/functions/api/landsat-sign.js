// Cloudflare Pages Function — signature temporaire en lecture seule des assets Landsat Planetary Computer.
const ACCOUNT = "landsateuwest.blob.core.windows.net";
const PREFIX = "/landsat-c2/level-2/standard/oli-tirs/";
const REQUIRED = ["red","nir08","swir16","qa_pixel","qa_radsat"];
const json = (body,status=200) => new Response(JSON.stringify(body),{
  status,headers:{"Content-Type":"application/json; charset=utf-8","Cache-Control":"no-store","Access-Control-Allow-Origin":"*","Access-Control-Allow-Headers":"Content-Type","Access-Control-Allow-Methods":"POST, OPTIONS"}
});
function validUnsignedHref(value){
  try{
    const u=new URL(value);
    return u.protocol==="https:" && u.hostname===ACCOUNT && !u.port && !u.username && !u.password &&
      u.pathname.startsWith(PREFIX) && u.pathname.toUpperCase().endsWith(".TIF") && !u.search;
  }catch{return false}
}
export async function onRequestPost({request}){
  try{
    const input=await request.json(),assets=input?.assets;
    if(!assets || typeof assets!=="object") return json({error:"Ressources raster absentes."},400);
    const output={};
    for(const key of REQUIRED){
      const href=assets[key];
      if(!validUnsignedHref(href)) return json({error:"Ressource "+key+" refusée : URL Azure Landsat non autorisée."},400);
      const endpoint=new URL("https://planetarycomputer.microsoft.com/api/sas/v1/sign");
      endpoint.searchParams.set("href",href);
      const response=await fetch(endpoint.toString(),{headers:{Accept:"application/json"},signal:AbortSignal.timeout(20000)});
      if(!response.ok) return json({error:"Signature Planetary Computer impossible pour "+key+" (HTTP "+response.status+")."},502);
      const signed=await response.json();
      let signedUrl;
      try{signedUrl=new URL(signed.href||"")}catch{return json({error:"URL signée invalide pour "+key+"."},502)}
      if(signedUrl.protocol!=="https:" || signedUrl.hostname!==ACCOUNT || signedUrl.pathname!==new URL(href).pathname ||
         !signedUrl.searchParams.has("sig") || !signedUrl.searchParams.has("se")){
        return json({error:"La signature retournée pour "+key+" n'a pas passé le contrôle de sécurité."},502);
      }
      output[key]={href:signedUrl.toString(),expires:signed["msft:expiry"]||null};
    }
    return json({assets:output},200);
  }catch(error){
    return json({error:error?.name==="TimeoutError"?"Délai dépassé pendant la signature des ressources.":"Signature des ressources Landsat impossible."},502);
  }
}
export async function onRequest({request}){
  if(request.method==="OPTIONS") return new Response(null,{status:204,headers:{"Access-Control-Allow-Origin":"*","Access-Control-Allow-Methods":"POST, OPTIONS","Access-Control-Allow-Headers":"Content-Type"}});
  return json({error:"Méthode non autorisée. Utilise POST."},405);
}
