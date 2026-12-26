import os, time, json, urllib.request
from celery import Celery
from storage import db
from monitoring import run_due

celery=Celery('netscope',broker=os.environ.get('REDIS_URL','redis://localhost:6379/0'))
celery.conf.update(task_ignore_result=True,task_acks_late=True,worker_prefetch_multiplier=1,
    task_soft_time_limit=120,task_time_limit=150,
    beat_schedule={'checks':{'task':'tasks.monitor_tick','schedule':30.0},
                   'notifications':{'task':'tasks.notify_tick','schedule':60.0}})

@celery.task(name='tasks.monitor_tick')
def monitor_tick():
    db.init()
    return run_due(5)

@celery.task(name='tasks.notify_tick')
def notify_tick():
    key=os.environ.get('RESEND_API_KEY'); to=os.environ.get('ALERT_EMAIL'); sender=os.environ.get('ALERT_FROM')
    if not all((key,to,sender)): return
    db.init()
    now=time.time()
    # Claim outbox entries atomically; retry with 5-minute lease.
    with db.transaction() as t:
        rows=t.all('SELECT * FROM ns_alerts WHERE sent IS NULL AND attempts<8 AND next_try<=? ORDER BY created LIMIT 10',(now,))
        claimed=[]
        for r in rows:
            if t.execute('UPDATE ns_alerts SET next_try=?,attempts=attempts+1 WHERE id=? AND sent IS NULL AND next_try<=?',(now+300,r['id'],now)).rowcount: claimed.append(r)
    for r in claimed:
        req=urllib.request.Request('https://api.resend.com/emails',data=json.dumps({'from':sender,'to':[to],'subject':'NetScope X alert','text':r['message']}).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json','Idempotency-Key':r['id']},method='POST')
        try:
            with urllib.request.urlopen(req,timeout=8) as response:
                if 200<=response.status<300:
                    with db.transaction() as t: t.execute('UPDATE ns_alerts SET sent=? WHERE id=?',(time.time(),r['id']))
        except OSError: pass
