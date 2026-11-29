// Cloudflare Pages Function — relais HTTP Range borné pour les GeoTIFF Landsat signés Planetary Computer.
const MAX_RANGE_BYTES=3*1024*1024;
const TIMEOUT_MS=25000;
const ACCOUNT="landsateuwest.blob.core.windows.net";
const PREFIX="/landsat-c2/level-2/standard/oli-tirs/";
const common={
  "Accept-Ranges":"bytes","Cache-Control":"no-store",
  "Access-Control-Allow-Origin":"*",
  "Access-Control-Allow-Headers":"Range, Content-Type",
  "Access-Control-Expose-Headers":"Accept-Ranges, Content-Range, Content-Length, Content-Type, ETag, Last-Modified, X-Landsat-Upstream-Status, X-Landsat-Upstream-Content-Range, X-Landsat-Upstream-Length, X-Landsat-Relay-Error, X-Landsat-TIFF-Signature",
  "Access-Control-Allow-Methods":"GET, HEAD, OPTIONS"
};
function reply(body,status=200,extra={}){return new Response(body,{status,headers:{...common,...extra}})}
function validAsset(value){
  try{
    const u=new URL(value||"");
    if(u.protocol!=="https:"||u.hostname!==ACCOUNT||u.port||u.username||u.password||
       !u.pathname.startsWith(PREFIX)||!u.pathname.toUpperCase().endsWith(".TIF")||
       !u.searchParams.has("sig")||!u.searchParams.has("se")) return null;
    return u;
  }catch{return null}
}
function parseRange(value){
  const m=/^bytes=(\\d+)-(\\d*)$/.exec(value||"");if(!m)return null;
  const start=Number(m[1]),end=m[2]===""?start+MAX_RANGE_BYTES-1:Number(m[2]);
  if(!Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start<0||end<start)return null;
  if(end-start+1>MAX_RANGE_BYTES)return {tooLarge:true};
  return {start,end};
}
async function readBounded(body,limit){
  if(!body)return new Uint8Array();
  const reader=body.getReader(),chunks=[];let total=0;
  try{while(true){const {done,value}=await reader.read();if(done)break;total+=value.byteLength;
    if(total>limit){await reader.cancel("Range response too large");throw new Error("Range response exceeds 3 MiB");}
    chunks.push(value);
  }}finally{reader.releaseLock()}
  const out=new Uint8Array(total);let offset=0;for(const chunk of chunks){out.set(chunk,offset);offset+=chunk.byteLength}return out;
}
function signature(bytes){
  if(!bytes||bytes.length<4)return false;
  return (bytes[0]===0x49&&bytes[1]===0x49&&((bytes[2]===0x2a&&bytes[3]===0)||(bytes[2]===0x2b&&bytes[3]===0)))||
    (bytes[0]===0x4d&&bytes[1]===0x4d&&((bytes[2]===0&&bytes[3]===0x2a)||(bytes[2]===0&&bytes[3]===0x2b)));
}
function hex(bytes){return Array.from(bytes||[]).slice(0,8).map(v=>v.toString(16).padStart(2,"0")).join(" ")}
async function getRange(asset,start,end){
  return fetch(asset.toString(),{method:"GET",headers:{Range:"bytes="+start+"-"+end,"Accept-Encoding":"identity"},signal:AbortSignal.timeout(TIMEOUT_MS)});
}
export async function onRequest({request}){
  if(request.method==="OPTIONS")return reply(null,204);
  if(!["GET","HEAD"].includes(request.method))return reply("Method not allowed",405);
  const asset=validAsset(new URL(request.url).searchParams.get("url"));
  if(!asset)return reply("Asset URL not allowed",403);
  try{
    if(request.method==="HEAD"){
      const upstream=await getRange(asset,0,15);
      const cr=upstream.headers.get("content-range")||"";
      const match=/^bytes 0-15\\/(\\d+)$/i.exec(cr);
      const bytes=await readBounded(upstream.body,16);
      const total=match?Number(match[1]):NaN;
      const valid=upstream.status===206&&Number.isSafeInteger(total)&&total>0&&bytes.length===16&&signature(bytes);
      const headers={
        "X-Landsat-Upstream-Status":String(upstream.status),
        "X-Landsat-Upstream-Content-Range":cr||"absent",
        "X-Landsat-Upstream-Length":upstream.headers.get("content-length")||"absent",
        "X-Landsat-TIFF-Signature":hex(bytes)
      };
      if(!valid){
        const detail="Planetary Computer Azure Blob n'a pas renvoyé un GeoTIFF partiel valide (HTTP "+upstream.status+", Content-Range="+(cr||"absent")+", Content-Type="+(upstream.headers.get("content-type")||"absent")+", début="+hex(bytes)+").";
        headers["X-Landsat-Relay-Error"]=detail;
        return reply(detail,502,headers);
      }
      headers["Content-Length"]=String(total);
      headers["Content-Type"]="image/tiff";
      return reply(null,200,headers);
    }
    const range=parseRange(request.headers.get("Range"));
    if(!range)return reply("A single valid byte Range header is required",416);
    if(range.tooLarge)return reply("Requested byte range exceeds 3 MiB",413);
    const upstream=await getRange(asset,range.start,range.end);
    const cr=upstream.headers.get("content-range")||"";
    const match=/^bytes (\\d+)-(\\d+)\\/(\\d+)$/i.exec(cr);
    if(upstream.status!==206||!match){
      await upstream.body?.cancel();
      return reply("Azure Blob did not return valid partial content (HTTP "+upstream.status+", Content-Range="+(cr||"absent")+", Content-Type="+(upstream.headers.get("content-type")||"absent")+")",502,{
        "X-Landsat-Upstream-Status":String(upstream.status),
        "X-Landsat-Upstream-Content-Range":cr||"absent"
      });
    }
    const actualStart=Number(match[1]),actualEnd=Number(match[2]),total=Number(match[3]);
    const expectedEnd=Math.min(range.end,total-1);
    if(actualStart!==range.start||actualEnd!==expectedEnd||!Number.isSafeInteger(total)||total<=0){
      await upstream.body?.cancel();return reply("Azure Blob Content-Range does not match the requested range.",502);
    }
    const body=await readBounded(upstream.body,MAX_RANGE_BYTES);
    if(body.length!==actualEnd-actualStart+1)return reply("Azure Blob response length does not match Content-Range.",502);
    return reply(body,206,{"Content-Range":cr,"Content-Length":String(body.length),"Content-Type":"image/tiff","X-Landsat-Upstream-Status":"206","X-Landsat-Upstream-Content-Range":cr});
  }catch(error){
    const message=error?.name==="TimeoutError"?"Planetary Computer request timed out.":String(error?.message||error).replace(/[\\r\\n]+/g," ").slice(0,220);
    return reply("Unable to retrieve Landsat raster range: "+message,502,{"X-Landsat-Upstream-Status":"unavailable","X-Landsat-Relay-Error":message});
  }
}
