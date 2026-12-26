import json, os, struct, tempfile, time, unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from storage import db
from main import app
from monitoring import claim,record,dashboard
from probe import normalize_url,public_ips,TargetError
from analysis_engine import parse_logs,parse_pcap

class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        os.environ.update(SQLITE_PATH=self.temp.name+'/test.db',ALLOWED_HOSTS='example.com',
          JWT_SECRET='test-secret-0123456789-abcdefghijklmnopqrstuvwxyz',
          OPERATOR_EMAIL='operator@example.com',OPERATOR_PASSWORD='test-only-password')
        db.pg=False;db.init()
        self.client=TestClient(app)
        self.token=self.client.post('/api/auth/login',json={'email':'operator@example.com','password':'test-only-password'}).json()['token']
        self.headers={'Authorization':'Bearer '+self.token}
    def tearDown(self): self.temp.cleanup()
    def monitor(self):
        response=self.client.post('/api/monitors',headers=self.headers,json={'name':'Example','url':'https://example.com/health','public':True})
        self.assertEqual(response.status_code,201,response.text)
        return response.json()['id']
    def test_auth(self):
        self.assertEqual(self.client.get('/api/dashboard').status_code,401)
        self.assertEqual(self.client.get('/api/dashboard',headers=self.headers).json()['monitors'],[])
        self.assertEqual(self.client.get('/api/dashboard',headers={'Authorization':'Bearer invalid'}).status_code,401)
    def test_target_validation(self):
        self.assertEqual(normalize_url('example.com'),'https://example.com/')
        for bad in ('http://127.0.0.1','https://example.com:22','https://other.com','https://user@example.com','https://example.com/?secret=x'):
            with self.assertRaises(TargetError): normalize_url(bad)
        with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            with self.assertRaises(TargetError): public_ips('example.com',443)
    def test_monitor_claim_incident_recovery(self):
        mid=self.monitor()
        fail={'ok':False,'status':503,'latency':20,'reason':'http_503'}
        good={'ok':True,'status':200,'latency':20,'reason':'healthy'}
        row=claim(mid);self.assertIsNotNone(row);self.assertIsNone(claim(mid))
        record(row,fail)
        self.assertIsNone(record(row,fail)) # stale lease
        for result in (fail,good):
            with db.transaction() as sql: sql.execute('UPDATE ns_monitors SET next_due=? WHERE id=?',(time.time()-1,mid))
            record(claim(mid),result)
            if not result['ok']: self.assertIsNone(dashboard()['incidents'][0]['closed'])
        d=dashboard()
        self.assertIsNotNone(d['incidents'][0]['closed'])
        self.assertEqual(d['monitors'][0]['checks_24h'],3)
        self.assertAlmostEqual(d['monitors'][0]['uptime'],33.33)
        self.assertEqual(len(self.client.get('/api/alerts',headers=self.headers).json()),2)
        self.assertEqual(self.client.get('/api/status/'+mid).json()['latest']['ok'],1)
    def test_wake_cooldown(self):
        mid=self.monitor()
        with patch('monitoring.probe',return_value={'ok':True,'status':200,'latency':50,'reason':'healthy'}):
            self.assertEqual(self.client.post('/api/monitors/'+mid+'/wake',headers=self.headers).status_code,200)
            self.assertEqual(self.client.post('/api/monitors/'+mid+'/wake',headers=self.headers).status_code,409)
    def test_wake_records_readiness_attempts(self):
        mid=self.monitor()
        fail={'ok':False,'status':503,'latency':10,'reason':'http_503'}
        good={'ok':True,'status':200,'latency':20,'reason':'healthy'}
        with patch('monitoring.probe',side_effect=[fail,good]), patch('monitoring.time.sleep'):
            response=self.client.post('/api/monitors/'+mid+'/wake',headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(len(response.json()['wake_attempts']),2)
        self.assertTrue(response.json()['wake_recovery_observed'])
    def test_logs_and_upload(self):
        data=b'ERROR timeout\n200 OK\n401 failed login'
        result=parse_logs(data)
        self.assertEqual(result['records'],3);self.assertEqual(result['signals']['errors'],1)
        resp=self.client.post('/api/uploads/logs',headers=self.headers,files={'file':('test.log',data)})
        self.assertEqual(resp.status_code,200,resp.text)
        self.assertEqual(len(self.client.get('/api/uploads',headers=self.headers).json()),1)
    def test_pcap(self):
        eth=b'\0'*12+b'\x08\x00'
        ip=bytearray(20);ip[0]=0x45;ip[9]=6
        tcp=struct.pack('!HH',1234,443)+b'\0'*16
        frame=eth+ip+tcp
        capture=struct.pack('<IHHIIII',0xa1b2c3d4,2,4,0,0,65535,1)+struct.pack('<IIII',1,0,len(frame),len(frame))+frame
        result=parse_pcap(capture)
        self.assertEqual(result['protocols'],{'TCP/443':1});self.assertIsNone(result['packet_loss'])
        with self.assertRaises(ValueError): parse_pcap(capture[:-1])
    def test_public_status_opt_in_and_duplicate(self):
        mid=self.monitor()
        self.assertEqual(self.client.post('/api/monitors',headers=self.headers,json={'name':'Dup','url':'https://example.com/health'}).status_code,409)
        with db.transaction() as sql: sql.execute('UPDATE ns_monitors SET public=0 WHERE id=?',(mid,))
        self.assertEqual(self.client.get('/api/status/'+mid).status_code,404)
    def test_dns_comparison_no_resolvers(self):
        with patch.dict(os.environ,{'DNS_RESOLVERS':''}):
            r=self.client.get('/api/dns-comparison?domain=example.com',headers=self.headers)
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.json()['observations'],[])
    def test_probe_api_no_unapproved_host(self):
        self.assertEqual(self.client.get('/analyze?domain=https://unapproved.example',headers=self.headers).status_code,400)

if __name__=='__main__': unittest.main()
