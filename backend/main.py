"""NetScope X reliability API; authenticated operator workspace."""
import asyncio, hmac, json, os, time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from fastapi import FastAPI, Depends, Header, HTTPException, File, UploadFile, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import jwt
from storage import db
from probe import normalize_url, probe, TargetError, dns_comparison
from monitoring import dashboard, uid, claim, run_claimed
from analysis_engine import parse_logs, parse_pcap, MAX_BYTES

def secret():
    value=os.environ.get('JWT_SECRET','')
    if len(value)<32: raise HTTPException(503,'Configure JWT_SECRET (32+ characters)')
    return value

def verify(token):
    try:
        return jwt.decode(token,secret(),algorithms=['HS256'],issuer='netscope',audience='operator')
    except jwt.PyJWTError: raise HTTPException(401,'Invalid or expired session')

def auth(authorization: str=Header(default='')):
    if not authorization.startswith('Bearer '): raise HTTPException(401,'Sign in required')
    return verify(authorization[7:])

login_limits={}
probe_limits={}
def limit(bucket,key,seconds,max_count):
    now=time.monotonic()
    # Single API process limiter; production ingress must also rate limit.
    for k in list(bucket):
        if bucket[k][-1]<now-seconds: bucket.pop(k,None)
    hits=[x for x in bucket.get(key,[]) if x>now-seconds]
    if len(hits)>=max_count: raise HTTPException(429,'Too many requests')
    bucket[key]=hits+[now]

@asynccontextmanager
async def lifespan(app):
    db.init()
    yield

app=FastAPI(title='NetScope X Reliability API',version='3.0.0',lifespan=lifespan)
origins=[x.strip() for x in os.environ.get('CORS_ORIGINS','http://localhost:5173,http://127.0.0.1:5173').split(',') if x.strip()]
app.add_middleware(CORSMiddleware,allow_origins=origins,allow_methods=['GET','POST','DELETE','PATCH'],allow_headers=['Authorization','Content-Type'])

class Login(BaseModel):
    email:str=Field(max_length=254)
    password:str=Field(max_length=256)

@app.get('/')
def root(): return {'service':'NetScope X','version':'3.0.0','docs':'/docs'}

@app.get('/health')
def health():
    with db.transaction() as t: t.one('SELECT 1 AS healthy')
    return {'status':'ok'}

@app.post('/api/auth/login')
def login(body:Login,request:Request):
    limit(login_limits,request.client.host,300,12)
    email=os.environ.get('OPERATOR_EMAIL','');password=os.environ.get('OPERATOR_PASSWORD','')
    if not email or len(password)<12: raise HTTPException(503,'Configure operator credentials')
    if not (hmac.compare_digest(body.email.lower().encode(),email.lower().encode()) & hmac.compare_digest(body.password.encode(),password.encode())):
        raise HTTPException(401,'Invalid credentials')
    now=datetime.now(timezone.utc)
    token=jwt.encode({'sub':email,'iss':'netscope','aud':'operator','iat':now,'exp':now+timedelta(hours=1)},secret(),algorithm='HS256')
    return {'token':token,'expires_in':3600}

class Monitor(BaseModel):
    name:str=Field(min_length=1,max_length=80)
    url:str=Field(min_length=1,max_length=2048)
    interval_s:int=Field(default=300,ge=300,le=86400)
    public:bool=False

@app.get('/api/dashboard')
def get_dashboard(_=Depends(auth)): return dashboard()

@app.post('/api/monitors',status_code=201)
def create_monitor(body:Monitor,_=Depends(auth)):
    try: url=normalize_url(body.url)
    except TargetError as e: raise HTTPException(400,str(e))
    mid=uid()
    with db.transaction() as t:
        if t.one('SELECT COUNT(*) AS n FROM ns_monitors')['n']>=50: raise HTTPException(409,'Monitor limit reached')
        if t.one('SELECT id FROM ns_monitors WHERE url=?',(url,)): raise HTTPException(409,'Already monitored')
        t.execute('INSERT INTO ns_monitors (id,name,url,interval_s,public,next_due) VALUES (?,?,?,?,?,?)',(mid,body.name,url,body.interval_s,int(body.public),time.time()))
    return {'id':mid}

@app.delete('/api/monitors/{mid}')
def delete_monitor(mid:str,_=Depends(auth)):
    with db.transaction() as t:
        if not t.execute('DELETE FROM ns_monitors WHERE id=?',(mid,)).rowcount: raise HTTPException(404,'Monitor not found')
    return {'deleted':True}

@app.get('/api/monitors/{mid}/history')
def history(mid:str,_=Depends(auth)):
    with db.transaction() as t:
        if not t.one('SELECT id FROM ns_monitors WHERE id=?',(mid,)): raise HTTPException(404,'Monitor not found')
        rows=t.all('SELECT * FROM ns_checks WHERE monitor_id=? ORDER BY checked_at DESC LIMIT 500',(mid,))
    return [{**r,'details':json.loads(r['details'])} for r in rows]

@app.post('/api/monitors/{mid}/wake')
def wake(mid:str,_=Depends(auth)):
    row=claim(mid,wake=True)
    if not row: raise HTTPException(409,'Unavailable, in progress, or five-minute cooldown')
    return run_claimed(row,wake=True)

@app.get('/api/status/{mid}')
def public_status(mid:str):
    with db.transaction() as t:
        m=t.one('SELECT name FROM ns_monitors WHERE id=? AND public=1',(mid,))
        if not m: raise HTTPException(404,'Status page not found')
        latest=t.one('SELECT checked_at,ok FROM ns_checks WHERE monitor_id=? ORDER BY checked_at DESC LIMIT 1',(mid,))
        return {**m,'latest':latest}

@app.get('/analyze')
def analyze(domain:str,_=Depends(auth)):
    limit(probe_limits,'operator',60,6)
    try: result=probe(domain)
    except TargetError as e: raise HTTPException(400,str(e))
    score=(40 if result['dns'] else 0)+(20 if result['tcp_connected'] else 0)+(30 if result['ok'] else 0)+(10 if result['ok'] and result['latency']<1000 else 0)
    return {**result,'connectivity_score':score,'verdict':'Healthy' if result['ok'] else 'Unavailable / degraded'}

@app.get('/api/dns-comparison')
def compare_dns(domain:str,_=Depends(auth)):
    limit(probe_limits,'operator',60,6)
    try: return dns_comparison(domain)
    except TargetError as e: raise HTTPException(400,str(e))

@app.post('/api/uploads/{kind}')
async def upload(kind:str,file:UploadFile=File(...),_=Depends(auth)):
    if kind not in ('logs','pcap'): raise HTTPException(404,'Unsupported analysis')
    try:
        data=await file.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES: raise HTTPException(413,'Maximum upload is 5 MB')
        summary=await asyncio.to_thread(parse_logs if kind=='logs' else parse_pcap,data)
    except ValueError as e: raise HTTPException(400,str(e))
    finally: await file.close()
    filename=(file.filename or 'upload').replace('\\','/').split('/')[-1][:120]
    iid=uid()
    with db.transaction() as t:
        t.execute('INSERT INTO ns_uploads VALUES (?,?,?,?,?)',(iid,kind,filename,time.time(),json.dumps(summary)))
    return {'id':iid,'summary':summary}

@app.get('/api/uploads')
def uploads(_=Depends(auth)):
    with db.transaction() as t:
        return [{**r,'summary':json.loads(r['summary'])} for r in t.all('SELECT * FROM ns_uploads ORDER BY created DESC LIMIT 50')]

@app.get('/api/alerts')
def alerts(_=Depends(auth)):
    with db.transaction() as t: return t.all('SELECT id,message,created,sent FROM ns_alerts ORDER BY created DESC LIMIT 100')

@app.websocket('/ws')
async def ws(websocket:WebSocket):
    if websocket.headers.get('origin') not in origins:
        await websocket.close(code=1008);return
    await websocket.accept()
    try:
        token=await asyncio.wait_for(websocket.receive_text(),timeout=5)
        verify(token)
        while True:
            verify(token)
            await websocket.send_json(await asyncio.to_thread(dashboard))
            await asyncio.sleep(10)
    except (HTTPException,asyncio.TimeoutError,WebSocketDisconnect,RuntimeError):
        try: await websocket.close(code=1008)
        except (RuntimeError,WebSocketDisconnect): pass
