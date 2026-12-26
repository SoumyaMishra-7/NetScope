"""Only exact operator-approved HTTPS/HTTP hosts; pin validated DNS answers.
No redirects or arbitrary TCP ports; no response body retained."""
import os, socket, ssl, ipaddress, http.client, time, re
from urllib.parse import urlsplit, urlunsplit

HOST_RE = re.compile(r'^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$')
class TargetError(ValueError): pass

def normalize_url(raw):
    if not isinstance(raw, str) or len(raw) > 2048 or any(ord(c)<33 or ord(c)==127 for c in raw):
        raise TargetError('Invalid URL')
    try:
        u=urlsplit(raw if '://' in raw else 'https://' + raw)
        host=(u.hostname or '').encode('idna').decode().lower().rstrip('.')
        port=u.port or (443 if u.scheme=='https' else 80)
    except (ValueError, UnicodeError):
        raise TargetError('Invalid URL')
    allow={h.strip().lower().rstrip('.') for h in os.environ.get('ALLOWED_HOSTS','').split(',') if h.strip()}
    if u.scheme not in ('http','https') or u.username or u.password or u.fragment or u.query or not HOST_RE.fullmatch(host):
        raise TargetError('Use HTTP(S), no credentials, query, or fragment')
    if host not in allow or port != (443 if u.scheme=='https' else 80):
        raise TargetError('Host must be explicitly authorized; standard ports only')
    return urlunsplit((u.scheme,host,u.path or '/', '', ''))

def public_ips(host, port):
    ips=list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    if not ips or any(not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast for ip in ips):
        raise TargetError('Non-public DNS address blocked')
    return ips

def connect(host, ip, port, tls):
    class Pinned(http.client.HTTPConnection):
        def connect(self):
            self.sock=socket.create_connection((ip,port), timeout=5)
            if tls:
                try:
                    self.sock=ssl.create_default_context().wrap_socket(self.sock, server_hostname=host)
                except BaseException:
                    self.sock.close()
                    raise
    return Pinned(host,port,timeout=5)

def probe(raw):
    url=normalize_url(raw); u=urlsplit(url); host=u.hostname
    tls=u.scheme=='https'; port=443 if tls else 80
    start=time.monotonic()
    result={'ok':False,'status':None,'latency':None,'reason':'dns_failure','dns':[],'tls_expires':None,
            'tcp_connected':False,'dns_ms':None,'http_headers':{}}
    connection=None
    try:
        ips=public_ips(host,port)
        result.update(dns=ips,dns_ms=round((time.monotonic()-start)*1000,2),reason='connection_failure')
        connection=connect(host,ips[0],port,tls)
        connection.connect()
        result['tcp_connected']=True
        if tls:
            cert=connection.sock.getpeercert()
            result['tls_expires']=cert.get('notAfter')
        result['reason']='http_failure'
        connection.request('GET',u.path or '/',headers={'User-Agent':'NetScopeX/3.0 (authorized monitoring)','Accept':'*/*','Connection':'close'})
        response=connection.getresponse()
        result['status']=response.status
        result['http_headers']={h:response.getheader(h) for h in ('Content-Type','Cache-Control','Strict-Transport-Security') if response.getheader(h)}
        result['ok']=200 <= response.status < 400
        result['reason']='healthy' if result['ok'] else 'http_'+str(response.status)
    except TargetError:
        result['reason']='blocked_target'
    except ssl.SSLError:
        result['reason']='tls_failure'
    except socket.gaierror:
        result['reason']='dns_failure'
    except (TimeoutError, socket.timeout):
        result['reason']='timeout'
    except (OSError,http.client.HTTPException,ValueError):
        pass
    finally:
        if connection: connection.close()
        result['latency']=round((time.monotonic()-start)*1000,2)
    return result

def dns_comparison(raw):
    """Compare explicitly configured recursive resolvers; not global propagation."""
    from concurrent.futures import ThreadPoolExecutor
    host=urlsplit(normalize_url(raw)).hostname
    servers=list(dict.fromkeys(s.strip() for s in os.environ.get('DNS_RESOLVERS','').split(',') if s.strip()))[:4]
    if not servers:
        return {'host':host,'observations':[],'note':'Configure DNS_RESOLVERS for independent recursive resolver comparison.'}
    import dns.resolver
    def query(server):
        try:
            addr=ipaddress.ip_address(server)
            if not addr.is_global or addr.is_multicast: raise ValueError()
            resolver=dns.resolver.Resolver(configure=False)
            resolver.nameservers=[server];resolver.timeout=2;resolver.lifetime=3
            records={}
            for kind in ('A','AAAA'):
                try:
                    response=resolver.resolve(host,kind,raise_on_no_answer=False)
                    records[kind]={'answers':sorted(str(r) for r in response),'ttl':response.rrset.ttl if response.rrset else None}
                except Exception as e:
                    records[kind]={'error':type(e).__name__}
            return {'resolver':server,'records':records}
        except ValueError:
            return {'resolver':server,'error':'invalid public resolver'}
    with ThreadPoolExecutor(max_workers=4) as pool:
        observations=list(pool.map(query,servers))
    return {'host':host,'observations':observations,'note':'Resolver snapshots may differ due to cache, CDN or geo-routing; not proof of worldwide propagation.'}
