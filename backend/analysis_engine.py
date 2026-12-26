"""Bounded offline parsing; no payload retention and no live packet capture."""
import json, re, struct
from collections import Counter
MAX_BYTES=5*1024*1024

def parse_logs(data):
    text=data.decode('utf-8',errors='replace')
    counts=Counter(); total=0
    try:
        parsed=json.loads(text)
        lines=parsed if isinstance(parsed,list) else [parsed]
    except (ValueError,RecursionError):
        lines=text.splitlines()
    for entry in lines:
        if total>=100000: break
        line=json.dumps(entry) if isinstance(entry,dict) else str(entry)
        if not line.strip(): continue
        total+=1
        if re.search(r'\b(error|fatal|exception|critical)\b',line,re.I): counts['errors']+=1
        if re.search(r'\b(timeout|timed out|connection refused)\b',line,re.I): counts['connection_failures']+=1
        if re.search(r'\b(401|403|429)\b|failed login|authentication failed',line,re.I): counts['auth_or_rate_limit_signals']+=1
        if re.search(r'\b5\d\d\b',line): counts['possible_http_5xx']+=1
    return {'records':total,'signals':dict(counts),'method':'keyword and status-pattern indicators; not confirmed attacks'}

def parse_pcap(data):
    if len(data)<24: raise ValueError('Invalid PCAP header')
    magic=data[:4]
    endian={b'\xd4\xc3\xb2\xa1':'<',b'\xa1\xb2\xc3\xd4':'>',b'\x4d\x3c\xb2\xa1':'<',b'\xa1\xb2\x3c\x4d':'>'}.get(magic)
    if not endian: raise ValueError('Only classic PCAP supported')
    link=struct.unpack_from(endian+'I',data,20)[0]
    if link!=1: raise ValueError('Only Ethernet capture supported')
    pos=24; total=0; size=0; counts=Counter(); truncated=0
    while pos<len(data):
        if pos+16>len(data): raise ValueError('Truncated packet header')
        _,_,cap,wire=struct.unpack_from(endian+'IIII',data,pos); pos+=16
        if cap>len(data)-pos or cap>wire: raise ValueError('Invalid packet length')
        payload=data[pos:pos+cap]; pos+=cap
        total+=1; size+=wire; truncated+=int(cap<wire)
        if len(payload)<14: counts['Other']+=1; continue
        eth=int.from_bytes(payload[12:14],'big'); off=14
        if eth in (0x8100,0x88a8) and len(payload)>=18:
            eth=int.from_bytes(payload[16:18],'big');off=18
        proto=None; trans=None
        if eth==0x0800 and len(payload)>=off+20:
            ihl=(payload[off]&15)*4
            if ihl>=20 and len(payload)>=off+ihl:
                proto=payload[off+9];trans=off+ihl
                if int.from_bytes(payload[off+6:off+8],'big')&0x1fff: trans=None
        elif eth==0x86dd and len(payload)>=off+40:
            proto=payload[off+6];trans=off+40
        name={6:'TCP',17:'UDP',1:'ICMP',58:'ICMPv6'}.get(proto,'Other')
        if trans is not None and proto in (6,17) and len(payload)>=trans+4:
            a,b=struct.unpack_from('!HH',payload,trans)
            if 53 in (a,b): name='DNS'
            elif proto==6 and 443 in (a,b): name='TCP/443'
            elif proto==6 and 80 in (a,b): name='TCP/80'
        counts[name]+=1
    return {'packets':total,'wire_bytes':size,'protocols':dict(counts),'truncated_packets':truncated,'packet_loss':None,'method':'Ethernet IPv4/IPv6 base headers; port-based classification; no inferred loss'}
