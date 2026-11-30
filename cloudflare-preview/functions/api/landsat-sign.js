// Cloudflare Pages Function — signature temporaire en lecture seule des assets Landsat Planetary Computer.
const ACCOUNT = "landsateuwest.blob.core.windows.net";
const PREFIX = "/landsat-c2/level-2/standard/oli-tirs/";
const REQUIRED = ["red","nir08","swir16","qa_pixel","qa_radsat","lwir11"];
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
function retryDelay(response,attempt){
  const header=response.headers.get("Retry-After");
  if(header){
    const seconds=Number(header);
    if(Number.isFinite(seconds)) return Math.min(8000,Math.max(500,seconds*1000));
    const date=Date.parse(header);
    if(Number.isFinite(date)) return Math.min(8000,Math.max(500,date-Date.now()));
  }
  return [800,1800][attempt] || 1800;
}
async function signWithRetry(href,key){
  const endpoint=new URL("https://planetarycomputer.microsoft.com/api/sas/v1/sign");
  endpoint.searchParams.set("href",href);
  let response;
  for(let attempt=0;attempt<3;attempt++){
    response=await fetch(endpoint.toString(),{
      headers:{Accept:"application/json"},
      signal:AbortSignal.timeout(20000)
    });
    if(response.status!==429 || attempt===2) break;
    await new Promise(resolve=>setTimeout(resolve,retryDelay(response,attempt)));
  }
  if(!response.ok){
    const status=response.status===429?429:502;
    const message=response.status===429
      ? "Limite de débit Planetary Computer atteinte pour "+key+" après trois tentatives. Attends un peu avant de réessayer."
      : "Signature Planetary Computer impossible pour "+key+" (HTTP "+response.status+").";
    return {error:message,status};
  }
  const signed=await response.json();
  let signedUrl;
  try{signedUrl=new URL(signed.href||"")}catch{return {error:"URL signée invalide pour "+key+".",status:502}}
  if(signedUrl.protocol!=="https:" || signedUrl.hostname!==ACCOUNT || signedUrl.pathname!==new URL(href).pathname ||
     !signedUrl.searchParams.has("sig") || !signedUrl.searchParams.has("se")){
    return {error:"La signature retournée pour "+key+" n'a pas passé le contrôle de sécurité.",status:502};
  }
  return {asset:{href:signedUrl.toString(),expires:signed["msft:expiry"]||null}};
}
export async function onRequestPost({request}){
  try{
    const input=await request.json(),assets=input?.assets;
    if(!assets || typeof assets!=="object" || Array.isArray(assets)) return json({error:"Ressources raster absentes ou invalides."},400);
    const keys=Object.keys(assets);
    if(!keys.length || keys.some(key=>!REQUIRED.includes(key))) return json({error:"La demande doit contenir au moins une ressource Landsat autorisée."},400);
    const output={},errors={};
    for(const key of keys){
      const href=assets[key];
      if(!validUnsignedHref(href)){errors[key]="URL Azure Landsat non autorisée.";continue}
      const result=await signWithRetry(href,key);
      if(result.error) errors[key]=result.error;
      else output[key]=result.asset;
    }
    return json({assets:output,errors},200);
  }catch(error){
    return json({error:error?.name==="TimeoutError"?"Délai dépassé pendant la signature des ressources.":"Signature des ressources Landsat impossible."},502);
  }
}
export async function onRequest({request}){
  if(request.method==="OPTIONS") return new Response(null,{status:204,headers:{"Access-Control-Allow-Origin":"*","Access-Control-Allow-Methods":"POST, OPTIONS","Access-Control-Allow-Headers":"Content-Type"}});
  return json({error:"Méthode non autorisée. Utilise POST."},405);
}
