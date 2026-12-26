"""Run only against an ephemeral test PostgreSQL database."""
import os,time,unittest
from storage import db
from monitoring import claim,record,uid,dashboard
class PostgresSmoke(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('DATABASE_URL','').startswith('postgresql://'),'requires disposable PostgreSQL')
    def test_postgres_lease_and_history(self):
        db.init()
        mid=uid()
        with db.transaction() as t:
            t.execute('INSERT INTO ns_monitors (id,name,url,interval_s,next_due) VALUES (?,?,?,?,?)',(mid,'Smoke','https://example.com/'+mid,300,time.time()-1))
        try:
            first=claim(mid)
            self.assertIsNotNone(first)
            self.assertIsNone(claim(mid))
            record(first,{'ok':True,'status':200,'latency':42,'reason':'healthy'})
            data=next(m for m in dashboard()['monitors'] if m['id']==mid)
            self.assertEqual(data['checks_24h'],1)
            self.assertEqual(data['uptime'],100)
        finally:
            with db.transaction() as t:t.execute('DELETE FROM ns_monitors WHERE id=?',(mid,))
if __name__=='__main__':unittest.main()
