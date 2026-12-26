const base=(import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/,"");
export const token=()=>sessionStorage.getItem("netscope.token");
export async function request(path,opts={}){
  const headers={...(opts.body instanceof FormData?{}:{"Content-Type":"application/json"}),...opts.headers};
  if(token() && !path.startsWith("/api/status/")) headers.Authorization="Bearer "+token();
  const res=await fetch(base+path,{...opts,headers,signal:opts.signal||AbortSignal.timeout(path.endsWith("/wake")?75000:25000)});
  const data=await res.json().catch(()=>({}));
  if(res.status===401 && path!=="/api/auth/login"){sessionStorage.removeItem("netscope.token");window.location.assign("/login");}
  if(!res.ok) throw new Error(typeof data.detail==="string"?data.detail:("Request failed ("+res.status+")"));
  return data;
}
export function liveSocket(){return new WebSocket(base.replace(/^http/,"ws")+"/ws");}
