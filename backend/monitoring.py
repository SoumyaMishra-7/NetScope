import json, os, time, uuid, statistics
from storage import db
from probe import probe, TargetError

def uid(): return uuid.uuid4().hex

def claim(monitor_id=None, wake=False):
    now=time.time(); token=uid()
    with db.transaction() as t:
        if monitor_id:
            row=t.one('SELECT * FROM ns_monitors WHERE id=? AND enabled=1 AND lease_until<=?',(monitor_id,now))
            if row and wake:
                recent=t.one('SELECT id FROM ns_checks WHERE monitor_id=? AND wake=1 AND checked_at>?',(monitor_id,now-300))
                if recent: return None
            elif row and row['next_due']>now: return None
        else:
            row=t.one('SELECT * FROM ns_monitors WHERE enabled=1 AND lease_until<=? AND next_due<=? ORDER BY next_due LIMIT 1',(now,now))
        if not row: return None
        updated=t.execute('UPDATE ns_monitors SET lease_until=?,lease_token=? WHERE id=? AND lease_until<=?',(now+180,token,row['id'],now))
        if updated.rowcount!=1: return None
        return {**row,'lease_token':token}

def record(row, result, wake=False):
    now=time.time(); mid=row['id']
    with db.transaction() as t:
        lock=t.execute('UPDATE ns_monitors SET next_due=?,lease_until=0,lease_token=? WHERE id=? AND lease_token=?',
          (now+row['interval_s'],'',mid,row['lease_token']))
        if lock.rowcount!=1: return None
        previous=t.all('SELECT * FROM ns_checks WHERE monitor_id=? ORDER BY checked_at DESC LIMIT 20',(mid,))
        result=dict(result)
        if wake and result['ok'] and previous and not previous[0]['ok']:
            result['wake_recovery_observed']=True
        good=[r['latency'] for r in previous if r['ok'] and r['latency'] is not None]
        spike=result['ok'] and len(good)>=5 and result['latency']>max(1000,3*statistics.median(good))
        result['suspected_cold_start']=bool(result['ok'] and result['latency']>5000 and previous and (not previous[0]['ok'] or spike))
        cid=uid()
        t.execute('INSERT INTO ns_checks VALUES (?,?,?,?,?,?,?,?,?)',(cid,mid,now,int(result['ok']),result['status'],result['latency'],result['reason'],json.dumps(result),int(wake)))
        active=t.one('SELECT * FROM ns_incidents WHERE monitor_id=? AND closed IS NULL',(mid,))
        # Two consecutive failures, or an observed latency anomaly, opens an incident.
        kind=('availability' if not result['ok'] and previous and not previous[0]['ok'] else 'latency' if spike else None)
        if active and result['ok'] and not spike:
            t.execute('UPDATE ns_incidents SET closed=? WHERE id=?',(now,active['id']))
            alert(t,mid,'Recovered: '+row['name'])
        elif not active and kind:
            iid=uid()
            evidence=json.dumps({'reason':result['reason'],'latency_ms':result['latency'],'baseline_ms':statistics.median(good) if good else None})
            t.execute('INSERT INTO ns_incidents VALUES (?,?,?,?,?,?)',(iid,mid,kind,now,None,evidence))
            alert(t,mid,'Incident: '+row['name']+' — '+kind)
        t.execute('DELETE FROM ns_checks WHERE monitor_id=? AND checked_at<?',(mid,now-90*86400))
        return {'id':cid,'checked_at':now,**result}

def alert(t,mid,message):
    t.execute('INSERT INTO ns_alerts (id,message,created) VALUES (?,?,?)',(uid(),message,time.time()))

def run_claimed(row,wake=False):
    started=time.monotonic()
    attempts=[]
    for attempt in range(3 if wake else 1):
        try: result=probe(row['url'])
        except TargetError:
            result={'ok':False,'status':None,'latency':None,'reason':'blocked_target'}
        attempts.append({'attempt':attempt+1,'ok':result['ok'],'reason':result['reason'],'latency_ms':result['latency']})
        if result['ok'] or result['reason'] in ('blocked_target','tls_failure','dns_failure') or not wake:
            break
        if attempt<2:
            time.sleep(2)
    if wake:
        result['wake_attempts']=attempts
        result['wake_observation_ms']=round((time.monotonic()-started)*1000,2)
        result['wake_recovery_observed']=bool(result['ok'] and len(attempts)>1)
    return record(row,result,wake)

def run_due(max_count=10):
    done=0
    for _ in range(max_count):
        row=claim()
        if not row: break
        run_claimed(row);done+=1
    return done

def dashboard():
    now=time.time()
    with db.transaction() as t:
        monitors=t.all('SELECT * FROM ns_monitors ORDER BY name')
        for m in monitors:
            mid=m['id'];m.pop('lease_token',None);m.pop('lease_until',None)
            m['latest']=t.one('SELECT checked_at,ok,status,latency,reason,wake FROM ns_checks WHERE monitor_id=? ORDER BY checked_at DESC LIMIT 1',(mid,))
            s=t.one('SELECT COUNT(*) AS total, SUM(ok) AS successful, AVG(CASE WHEN ok=1 THEN latency END) AS avg_latency FROM ns_checks WHERE monitor_id=? AND checked_at>=?',(mid,now-86400))
            m['uptime']=round(100*s['successful']/s['total'],2) if s['total'] else None
            m['checks_24h']=s['total'];m['avg_latency']=round(float(s['avg_latency']),2) if s['avg_latency'] is not None else None
        incidents=t.all('SELECT i.*,m.name FROM ns_incidents i JOIN ns_monitors m ON m.id=i.monitor_id ORDER BY opened DESC LIMIT 100')
        return {'monitors':monitors,'incidents':incidents,'source':'measured','updated_at':now}
