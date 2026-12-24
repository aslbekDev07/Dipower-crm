"""Marketing and Gmail modules. Credentials remain server-side; no external calls occur until an authorized user requests them."""
import os, json, time, re, base64, hashlib, hmac, secrets, urllib.request, urllib.error, urllib.parse, email.utils, email.policy
from email.message import EmailMessage
from html.parser import HTMLParser
from datetime import datetime,timezone
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
E=None; audit=None

def bind(error,aud):
    global E,audit; E=error;audit=aud

def env(k,d=''):return os.environ.get('DIPOWER_'+k,d)
def now():return datetime.now(timezone.utc).isoformat(timespec='seconds')
def uid():return uuid4().hex
def dump(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def fail(s,m):raise E(s,m)
def txt(v,n=250):return str(v or '')[:n].strip()
def address(v):
    a=email.utils.parseaddr(txt(v,400))[1].lower()
    if not re.fullmatch(r'[^\s@<>;,]+@[^\s@<>;,]+\.[^\s@<>;,]+',a):fail(400,'Enter a valid email address.')
    return a

def init(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS marketing_items(kind TEXT NOT NULL,id TEXT NOT NULL,payload TEXT NOT NULL,updated TEXT NOT NULL,PRIMARY KEY(kind,id));
    CREATE TABLE IF NOT EXISTS marketing_events(id TEXT PRIMARY KEY,payload TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS marketing_deliveries(campaign_id TEXT NOT NULL,email TEXT NOT NULL,status TEXT NOT NULL,detail TEXT NOT NULL,updated TEXT NOT NULL,PRIMARY KEY(campaign_id,email));
    CREATE TABLE IF NOT EXISTS marketing_suppressions(email TEXT PRIMARY KEY,token TEXT UNIQUE NOT NULL,unsubscribed INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS marketing_hook_ids(id TEXT PRIMARY KEY,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS marketing_rate(k TEXT NOT NULL,at INTEGER NOT NULL);CREATE INDEX IF NOT EXISTS marketing_rate_ix ON marketing_rate(k,at);''')
def list_items(db,k):return [json.loads(r[0]) for r in db.execute('SELECT payload FROM marketing_items WHERE kind=? ORDER BY updated DESC',(k,))]
def get_item(db,k,i):
    r=db.execute('SELECT payload FROM marketing_items WHERE kind=? AND id=?',(k,i)).fetchone()
    if not r:fail(404,'Record not found.')
    return json.loads(r[0])
def put(db,k,x):
    x['updated']=now();db.execute('INSERT INTO marketing_items VALUES(?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET payload=excluded.payload,updated=excluded.updated',(k,x['id'],dump(x),x['updated']));return x

def cfg(prefix):return bool(env(prefix+'_ACCESS_TOKEN') or all(env(prefix+'_'+q) for q in ('CLIENT_ID','CLIENT_SECRET','REFRESH_TOKEN')))
_token_cache={}
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
opener=urllib.request.build_opener(NoRedirect())
def request(url,method='GET',data=None,headers=None,form=False):
    h=dict(headers or {});body=None
    if data is not None:
        if form:body=urllib.parse.urlencode(data).encode();h['Content-Type']='application/x-www-form-urlencoded'
        else:body=dump(data).encode();h['Content-Type']='application/json'
    try:
        with opener.open(urllib.request.Request(url,data=body,headers=h,method=method),timeout=15) as r:
            raw=r.read(14*1024*1024);return (json.loads(raw) if raw else {},dict(r.headers))
    except urllib.error.HTTPError as e:fail(502,f'Provider returned HTTP {e.code}. Verify authorization, permissions and account configuration.')
    except (urllib.error.URLError,TimeoutError,ValueError):fail(502,'Provider unavailable or response invalid. Check the connection.')
def token(prefix):
    t=env(prefix+'_ACCESS_TOKEN');ref=env(prefix+'_REFRESH_TOKEN')
    if ref and env(prefix+'_CLIENT_ID') and env(prefix+'_CLIENT_SECRET'):
        cached=_token_cache.get(prefix)
        if cached and cached[1]>time.time()+60:return cached[0]
        x,_=request('https://oauth2.googleapis.com/token','POST',{'client_id':env(prefix+'_CLIENT_ID'),'client_secret':env(prefix+'_CLIENT_SECRET'),'refresh_token':ref,'grant_type':'refresh_token'},form=True)
        t=x.get('access_token');_token_cache[prefix]=(t,time.time()+int(x.get('expires_in',3600)))
    if not t:fail(503,prefix+' credentials are not configured on the server.')
    return t

def gmail(path,method='GET',data=None):return request('https://gmail.googleapis.com/gmail/v1/users/me/'+path,method,data,{'Authorization':'Bearer '+token('GMAIL')})[0]
def pathseg(x):return urllib.parse.quote(str(x),safe='')
def b64decode(v):return base64.urlsafe_b64decode(v+'='*((4-len(v)%4)%4))
class Plain(HTMLParser):
    def __init__(self):super().__init__();self.parts=[];self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style'):self.skip+=1
        if tag in ('p','br','div','li'):self.parts.append('\n')
    def handle_endtag(self,tag):
        if tag in ('script','style') and self.skip:self.skip-=1
    def handle_data(self,data):
        if not self.skip:self.parts.append(data)
def header_map(m):return {h['name'].lower():h['value'] for h in m.get('payload',{}).get('headers',[])}
def summarize(m,full=False):
    h=header_map(m);d={'id':m.get('id'),'threadId':m.get('threadId'),'sender':h.get('from',''),'to':h.get('to',''),'cc':h.get('cc',''),'subject':h.get('subject','(no subject)'),'date':h.get('date',''),'snippet':m.get('snippet',''),'unread':'UNREAD' in m.get('labelIds',[]),'starred':'STARRED' in m.get('labelIds',[]),'messageId':h.get('message-id',''),'references':h.get('references',''),'replyTo':h.get('reply-to',''),'labels':m.get('labelIds',[])}
    if full:
        plain=[];html=[];attachments=[]
        def walk(p):
            body=p.get('body',{});fn=p.get('filename');mime=p.get('mimeType','')
            if fn:attachments.append({'filename':fn,'mime':mime,'id':body.get('attachmentId',''),'part':p.get('partId',''),'size':body.get('size',0),'inline':bool(body.get('data'))})
            elif body.get('data') and mime in ('text/plain','text/html'):
                try:t=b64decode(body['data']).decode('utf-8',errors='replace');(plain if mime=='text/plain' else html).append(t)
                except Exception:pass
            for q in p.get('parts',[]):walk(q)
        walk(m.get('payload',{}));parser=Plain();parser.feed('\n'.join(html));d['body']=('\n'.join(plain) if plain else ''.join(parser.parts))[:200000];d['attachments']=attachments
    return d

def recipients(s):
    if not s:return []
    if isinstance(s,list):s=','.join(s)
    if '\n' in str(s) or '\r' in str(s):fail(400,'Invalid recipient header.')
    out=[address(a) for _,a in email.utils.getaddresses([str(s)]) if a]
    if len(out)>25:fail(400,'At most 25 recipients per direct message.')
    return out

def make_message(b,sign='',unsubscribe=''):
    tos=recipients(b.get('to'));cc=recipients(b.get('cc'));bcc=recipients(b.get('bcc'))
    if not tos or len(tos+cc+bcc)>25:fail(400,'Provide 1–25 recipients.')
    subject=txt(b.get('subject'),400)
    if not subject or '\r' in subject or '\n' in subject:fail(400,'Enter a valid subject.')
    msg=EmailMessage();msg['To']=', '.join(tos);msg['Subject']=subject
    if cc:msg['Cc']=', '.join(cc)
    if bcc:msg['Bcc']=', '.join(bcc)
    for src,dst in [('inReplyTo','In-Reply-To'),('references','References')]:
        v=txt(b.get(src),1500)
        if v and '\n' not in v and '\r' not in v:msg[dst]=v
    msg['Message-ID']=email.utils.make_msgid();msg['Date']=email.utils.formatdate(localtime=False)
    body=str(b.get('body',''))[:200000]
    if sign:body+='\n\n'+sign
    if unsubscribe:body+='\n\nUnsubscribe: '+unsubscribe;msg['List-Unsubscribe']='<'+unsubscribe+'>'
    msg.set_content(body)
    total=0
    for a in b.get('attachments',[]):
        try:raw=base64.b64decode(a['data'],validate=True)
        except Exception:fail(400,'Attachment encoding invalid.')
        total+=len(raw)
        if total>3*1024*1024:fail(413,'Attachment total exceeds 3 MB.')
        name=txt(a.get('name'),150);name=name.replace('/','_').replace('\\','_')
        if not name:fail(400,'Attachment name required.')
        msg.add_attachment(raw,maintype='application',subtype='octet-stream',filename=name)
    return msg

def send_mail(b,signature='',unsub=''):
    msg=make_message(b,signature,unsub);from_addr=env('GMAIL_MAILBOX') or gmail('profile').get('emailAddress','');msg['From']=address(from_addr);payload={'raw':base64.urlsafe_b64encode(msg.as_bytes(policy=email.policy.SMTP)).decode()}
    if b.get('threadId'):payload['threadId']=txt(b['threadId'],100)
    return gmail('messages/send','POST',payload)

def statuses():
    return [{'name':'Gmail','key':'gmail','configured':cfg('GMAIL'),'detail':'OAuth Gmail API — shared authorized mailbox'}, {'name':'Google Analytics 4','key':'ga4','configured':cfg('GA4') and bool(re.fullmatch(r'\d+',env('GA4_PROPERTY'))),'detail':'Data API / numeric property ID'}, {'name':'LinkedIn','key':'linkedin','configured':bool(env('LINKEDIN_ACCESS_TOKEN') and re.fullmatch(r'urn:li:organization:\d+',env('LINKEDIN_AUTHOR')) and re.fullmatch(r'\d{6}',env('LINKEDIN_VERSION'))),'detail':'Company page text publishing'}, {'name':'Instagram','key':'instagram','configured':bool(env('INSTAGRAM_ACCESS_TOKEN') and re.fullmatch(r'\d+',env('INSTAGRAM_USER_ID')) and re.fullmatch(r'v\d+\.\d+',env('INSTAGRAM_VERSION'))),'detail':'Professional account image publishing'}, {'name':'Website tracking & lead forms','key':'website','configured':bool(env('WEB_ORIGINS')),'detail':'Consent-gated browser events and explicit inquiries'}, {'name':'External webhook','key':'webhook','configured':len(env('WEBHOOK_SECRET'))>=24,'detail':'Authenticated generic lead ingestion'}]
def connected(key):return next(x['configured'] for x in statuses() if x['key']==key)
def lead(db,b,source,external=''):
    em=address(b.get('email'));name=txt(b.get('name'),120);company=txt(b.get('company'),180);consent=b.get('marketingConsent') is True
    # Preserve consent provenance; an inquiry by itself is not permission for campaigns.
    item={'id':uid(),'name':name,'email':em,'company':company,'phone':txt(b.get('phone'),60),'message':txt(b.get('message'),3000),'source':source,'campaign':txt(b.get('campaign'),150),'session':txt(b.get('session'),100),'status':'New','owner':'','marketingConsent':consent,'consentAt':now() if consent else '', 'consentSource':source if consent else '', 'created':now(),'externalId':external,'accountId':''}
    return put(db,'lead',item)
def allow_origin(h):
    origin=h.headers.get('Origin','');origins=[x.strip().rstrip('/') for x in env('WEB_ORIGINS').split(',') if x.strip()]
    if not origin or origin not in origins:fail(403,'Website origin not authorized.')
    return origin

def rate(db,k,limit):
    t=int(time.time());db.execute('DELETE FROM marketing_rate WHERE at<?',(t-60,));count=db.execute('SELECT count(*) FROM marketing_rate WHERE k=?',(k,)).fetchone()[0]
    if count>=limit:fail(429,'Too many requests.')
    db.execute('INSERT INTO marketing_rate VALUES(?,?)',(k,t))

def public(h,db,path,method,q):
    if path in ('/api/public/event','/api/public/lead'):
        origin=allow_origin(h);headers={'Access-Control-Allow-Origin':origin,'Vary':'Origin'}
        if method=='OPTIONS':h.json(200,{'ok':True},headers|{'Access-Control-Allow-Methods':'POST, OPTIONS','Access-Control-Allow-Headers':'Content-Type','Access-Control-Max-Age':'300'});return True
        if method!='POST':fail(405,'POST required.')
        b=h.body();rate(db,'web:'+h.client_address[0]+':'+path,60 if path.endswith('event') else 8)
        if path.endswith('event'):
            if b.get('consent') is not True:fail(400,'Analytics consent required.')
            kind=txt(b.get('event'),40)
            if kind not in ('page_view','product_click','contact_click','form_submit'):fail(400,'Unsupported event.')
            item={'event':kind,'page':txt(urllib.parse.urlsplit(txt(b.get('page'),1000)).path,300),'session':txt(b.get('session'),100),'source':txt(b.get('source'),80),'medium':txt(b.get('medium'),80),'campaign':txt(b.get('campaign'),120),'created':now()};db.execute('INSERT INTO marketing_events VALUES(?,?,?)',(uid(),dump(item),now()));h.json(201,{'ok':True},headers)
        else:
            if b.get('contactConsent') is not True:fail(400,'Permission to respond to inquiry required.')
            x=lead(db,b,'Website');h.json(201,{'id':x['id']},headers)
        return True
    if path=='/api/public/webhook' and method=='POST':
        secret=env('WEBHOOK_SECRET');provided=h.headers.get('X-Dipower-Key','')
        if len(secret)<24 or not hmac.compare_digest(secret,provided):fail(403,'Invalid integration key.')
        rate(db,'hook:'+h.client_address[0],30);b=h.body();event=txt(b.get('eventId'),200);src=txt(b.get('source'),80)
        if not event or not src:fail(400,'Provide source and unique eventId.')
        if b.get('contactConsent') is not True:fail(400,'Contact permission required.')
        key=src+':'+event;db.execute('BEGIN IMMEDIATE')
        try:
            if db.execute('SELECT 1 FROM marketing_hook_ids WHERE id=?',(key,)).fetchone():db.rollback();h.json(200,{'duplicate':True});return True
            x=lead(db,b,src,event);db.execute('INSERT INTO marketing_hook_ids VALUES(?,?)',(key,now()));db.commit();h.json(201,{'id':x['id']});return True
        except Exception:db.rollback();raise
    if path=='/api/public/unsubscribe' and method in ('GET','POST'):
        tok=q.get('token',[''])[0];r=db.execute('SELECT email FROM marketing_suppressions WHERE token=?',(tok,)).fetchone()
        if not r:fail(404,'Invalid unsubscribe link.')
        if method=='GET':
            body=('<!doctype html><meta charset="utf-8"><title>DIPOWER unsubscribe</title><h1>Unsubscribe from DIPOWER marketing</h1><p>Confirm below to stop marketing emails.</p><form method="post" action="/api/public/unsubscribe?token='+pathseg(tok)+'"><button>Confirm unsubscribe</button></form>').encode();h.send_response(200);h.security();h.send_header('Content-Type','text/html; charset=utf-8');h.send_header('Content-Length',str(len(body)));h.end_headers();h.wfile.write(body);return True
        db.execute('UPDATE marketing_suppressions SET unsubscribed=1 WHERE token=?',(tok,));h.json(200,{'message':'You have been unsubscribed from DIPOWER marketing emails.'});return True
    return False

def marketing_data(db):
    events=[json.loads(r[0]) for r in db.execute('SELECT payload FROM marketing_events ORDER BY created DESC LIMIT 10000')]; leads=list_items(db,'lead');campaigns=list_items(db,'campaign');social=list_items(db,'social');ext=list_items(db,'integration');suppressed={r[0] for r in db.execute('SELECT email FROM marketing_suppressions WHERE unsubscribed=1')}
    for l in leads:l['suppressed']=l['email'] in suppressed
    for c in campaigns:c['delivery']={r[0]:r[1] for r in db.execute('SELECT status,count(*) FROM marketing_deliveries WHERE campaign_id=? GROUP BY status',(c['id'],))}
    return {'leads':leads,'campaigns':campaigns,'social':social,'integrations':ext,'events':events[:200],'eventCount':len(events),'sessions':len({e['session'] for e in events if e['session']}),'channels':statuses(),'mailLinks':list_items(db,'mail_link'),'signature':None}

def handler(h,db,u,path,method,q):
    if not path.startswith('/api/marketing/') and not path.startswith('/api/mail/'):return False
    if u['role'] not in ('admin','sales'):fail(403,'Marketing and shared mailbox access require Sales or Administrator role.')
    if path=='/api/marketing/data' and method=='GET':h.json(200,marketing_data(db));return True
    if path=='/api/mail/signature' and method=='GET':
        row=db.execute('SELECT payload FROM marketing_items WHERE kind=? AND id=?',('signature',str(u['id']))).fetchone();h.json(200,{'signature':json.loads(row[0])['signature'] if row else ''});return True
    if path=='/api/mail/signature' and method=='PUT':
        b=h.body();put(db,'signature',{'id':str(u['id']),'signature':txt(b.get('signature'),4000)});h.json(200,{'ok':True});return True
    if path=='/api/mail/drafts' and method=='GET':
        h.json(200,{'drafts':[x for x in list_items(db,'draft') if x['user']==u['id']]});return True
    if path=='/api/mail/drafts' and method=='POST':
        b=h.body();i=txt(b.get('id'),100) or uid();row=db.execute('SELECT payload FROM marketing_items WHERE kind=? AND id=?',('draft',i)).fetchone()
        if row and json.loads(row[0])['user']!=u['id']:fail(403,'Draft belongs to another user.')
        # Attachments kept in the current compose window only, not persisted in drafts.
        x={'id':i,'user':u['id'],**{k:txt(b.get(k),200000 if k=='body' else 1500) for k in ('to','cc','bcc','subject','body','threadId','inReplyTo','references','accountId')}};h.json(200,put(db,'draft',x));return True
    if path=='/api/mail/drafts' and method=='DELETE':
        i=q.get('id',[''])[0];x=get_item(db,'draft',i)
        if x['user']!=u['id']:fail(403,'Draft belongs to another user.')
        db.execute('DELETE FROM marketing_items WHERE kind=? AND id=?',('draft',i));h.json(200,{'ok':True});return True
    if path=='/api/mail/list' and method=='GET':
        folder=q.get('folder',['INBOX'])[0];folders={'INBOX','SENT','TRASH','STARRED','UNREAD','SPAM','ALL'}
        if folder not in folders:fail(400,'Invalid folder.')
        args={'maxResults':'25'}
        if folder!='ALL':args['labelIds']=folder
        search=txt(q.get('q',[''])[0],500);page=txt(q.get('page',[''])[0],1000)
        if search:args['q']=search
        if page:args['pageToken']=page
        if folder in ('TRASH','SPAM'):args['includeSpamTrash']='true'
        x=gmail('messages?'+urllib.parse.urlencode(args));ids=x.get('messages',[])
        def retrieve(m):return summarize(gmail('messages/'+pathseg(m['id'])+'?format=metadata'))
        with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(retrieve,ids))
        h.json(200,{'messages':rows,'nextPageToken':x.get('nextPageToken',''),'account':env('GMAIL_MAILBOX','Authorized Gmail mailbox')});return True
    if path=='/api/mail/message' and method=='GET':
        i=q.get('id',[''])[0];h.json(200,summarize(gmail('messages/'+pathseg(i)+'?format=full'),True));return True
    if path=='/api/mail/attachment' and method=='GET':
        i=q.get('id',[''])[0];aid=q.get('attachment',[''])[0];part=q.get('part',[''])[0];m=gmail('messages/'+pathseg(i)+'?format=full');found=None
        def find(p):
            nonlocal found
            if p.get('filename') and ((aid and p.get('body',{}).get('attachmentId')==aid) or (not aid and p.get('partId')==part)):found=p
            for z in p.get('parts',[]):find(z)
        find(m.get('payload',{}))
        if not found:fail(404,'Attachment not found.')
        body=found['body'];data=gmail('messages/'+pathseg(i)+'/attachments/'+pathseg(aid)) if aid else body;raw=b64decode(data.get('data',''))
        if len(raw)>10*1024*1024:fail(413,'Attachment exceeds 10 MB download limit.')
        h.send_response(200);h.security();h.send_header('Content-Type','application/octet-stream');h.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+pathseg(found['filename']));h.send_header('Content-Length',str(len(raw)));h.end_headers();h.wfile.write(raw);return True
    if path=='/api/mail/link' and method=='POST':
        b=h.body();aid=txt(b.get('accountId'),100);i=txt(b.get('id'),100)
        if not db.execute("SELECT 1 FROM records WHERE collection='accounts' AND record_id=?",(aid,)).fetchone():fail(400,'Invalid CRM account.')
        m=summarize(gmail('messages/'+pathseg(i)+'?format=metadata'));x=put(db,'mail_link',{'id':i,'accountId':aid,'subject':txt(m['subject'],300),'to':txt(m['sender'],300),'direction':'Received / linked','date':now()});h.json(200,x);return True
    if path=='/api/mail/modify' and method=='POST':
        b=h.body();act=b.get('action');i=pathseg(b.get('id',''));mapping={'read':{'removeLabelIds':['UNREAD']},'unread':{'addLabelIds':['UNREAD']},'star':{'addLabelIds':['STARRED']},'unstar':{'removeLabelIds':['STARRED']},'archive':{'removeLabelIds':['INBOX']},'inbox':{'addLabelIds':['INBOX']}}
        if act=='trash':x=gmail('messages/'+i+'/trash','POST',{})
        elif act=='untrash':x=gmail('messages/'+i+'/untrash','POST',{})
        elif act in mapping:x=gmail('messages/'+i+'/modify','POST',mapping[act])
        else:fail(400,'Invalid mail action.')
        h.json(200,{'ok':True});return True
    if path=='/api/mail/send' and method=='POST':
        b=h.body()
        if b.get('confirmed') is not True:fail(400,'Explicit send confirmation required.')
        aid=txt(b.get('accountId'),100)
        if aid and not db.execute("SELECT 1 FROM records WHERE collection='accounts' AND record_id=?",(aid,)).fetchone():fail(400,'Invalid CRM account.')
        result=send_mail(b);audit(db,u['id'],'mail.send',{'gmail_id':result.get('id'),'accountId':aid});
        if aid and result.get('id'):put(db,'mail_link',{'id':str(result['id']),'accountId':aid,'subject':txt(b.get('subject'),300),'to':txt(b.get('to'),300),'direction':'Sent','date':now()})
        h.json(200,result);return True
    if path=='/api/marketing/lead' and method=='POST':
        b=h.body();i=txt(b.get('id'),100)
        if i:
            x=get_item(db,'lead',i);st=b.get('status',x['status'])
            if st not in ('New','Contacted','Qualified','Converted','Closed'):fail(400,'Invalid lead status.')
            x.update(status=st,owner=txt(b.get('owner'),100),accountId=txt(b.get('accountId'),100))
            if b.get('marketingConsent') is False:x['marketingConsent']=False
            if b.get('marketingConsent') is True and not x['marketingConsent']:
                evidence=txt(b.get('consentEvidence'),300)
                if not evidence:fail(400,'Consent evidence is required.')
                x.update(marketingConsent=True,consentAt=now(),consentSource=evidence)
            x=put(db,'lead',x)
        else:
            if b.get('marketingConsent') is True and not txt(b.get('consentEvidence'),300):fail(400,'Consent evidence is required.')
            x=lead(db,b,txt(b.get('source'),80) or 'Manual')
            if x['marketingConsent']:x['consentSource']=txt(b.get('consentEvidence'),300);put(db,'lead',x)
        audit(db,u['id'],'marketing.lead',{'id':x['id']});h.json(200,x);return True
    if path=='/api/marketing/campaign' and method=='POST':
        b=h.body();i=txt(b.get('id'),100) or uid();old=db.execute('SELECT 1 FROM marketing_deliveries WHERE campaign_id=?',(i,)).fetchone()
        if old:fail(409,'A campaign with delivery attempts is locked. Create a new campaign.')
        x={'id':i,'name':txt(b.get('name'),150),'subject':txt(b.get('subject'),300),'body':txt(b.get('body'),20000),'scheduled':txt(b.get('scheduled'),30),'sourceFilter':txt(b.get('sourceFilter'),80),'status':'Draft'}
        if not all(x[k] for k in ('name','subject','body')):fail(400,'Name, subject and body are required.')
        h.json(200,put(db,'campaign',x));return True
    if path=='/api/marketing/campaign/send' and method=='POST':
        b=h.body();c=get_item(db,'campaign',txt(b.get('id'),100));base=env('PUBLIC_CRM_URL').rstrip('/')
        if b.get('confirmed') is not True:fail(400,'Explicit campaign send confirmation required.')
        if not base.startswith('https://'):fail(503,'Configure HTTPS PUBLIC_CRM_URL for unsubscribe links before emailing.')
        if not cfg('GMAIL'):fail(503,'Gmail not configured.')
        eligible={l['email']:l for l in list_items(db,'lead') if l.get('marketingConsent') and l.get('consentAt') and (not c['sourceFilter'] or l['source']==c['sourceFilter'])};sent=0;failed=0
        for em,l in eligible.items():
            if sent+failed>=10:break
            db.execute('BEGIN IMMEDIATE')
            try:
                db.execute('INSERT OR IGNORE INTO marketing_suppressions(email,token) VALUES(?,?)',(em,secrets.token_urlsafe(30)));r=db.execute('SELECT token,unsubscribed FROM marketing_suppressions WHERE email=?',(em,)).fetchone()
                if r['unsubscribed']:db.rollback();continue
                if db.execute('SELECT 1 FROM marketing_deliveries WHERE campaign_id=? AND email=?',(c['id'],em)).fetchone():db.rollback();continue
                db.execute('INSERT INTO marketing_deliveries VALUES(?,?,?,?,?)',(c['id'],em,'Sending','',now()));db.commit()
            except Exception:db.rollback();raise
            try:
                result=send_mail({'to':em,'subject':c['subject'],'body':c['body'].replace('{{name}}',l['name'] or 'there').replace('{{company}}',l['company'] or 'your company')},unsub=base+'/api/public/unsubscribe?token='+r['token']);status='Accepted';detail=txt(result.get('id'),100);sent+=1
            except E as exc:status='Failed/uncertain';detail=txt(exc.message,200);failed+=1
            db.execute('UPDATE marketing_deliveries SET status=?,detail=?,updated=? WHERE campaign_id=? AND email=?',(status,detail,now(),c['id'],em))
        c['status']='Delivery attempted';put(db,'campaign',c);audit(db,u['id'],'marketing.campaign.send',{'id':c['id'],'accepted':sent,'failed':failed});h.json(200,{'accepted':sent,'failed':failed,'eligible':len(eligible)});return True
    if path=='/api/marketing/social' and method=='POST':
        b=h.body();i=txt(b.get('id'),100) or uid();old=db.execute('SELECT payload FROM marketing_items WHERE kind=? AND id=?',('social',i)).fetchone()
        if old and json.loads(old[0]).get('status') not in ('Draft','Failed/uncertain'):fail(409,'Published or publishing social records cannot be edited.')
        x={'id':i,'channel':b.get('channel'),'text':txt(b.get('text'),3000),'image':txt(b.get('image'),1200),'date':txt(b.get('date'),30),'status':'Draft','providerId':''}
        if x['channel'] not in ('LinkedIn','Instagram') or not x['text']:fail(400,'Select a channel and enter post text.')
        if x['channel']=='Instagram' and not x['image'].startswith('https://'):fail(400,'Instagram requires a public HTTPS image URL.')
        h.json(200,put(db,'social',x));return True
    if path=='/api/marketing/social/publish' and method=='POST':
        b=h.body();x=get_item(db,'social',txt(b.get('id'),100));key=x['channel'].lower()
        if b.get('confirmed') is not True:fail(400,'Confirm public publishing.')
        if not connected(key):fail(503,'Configure provider credentials first.')
        db.execute('BEGIN IMMEDIATE')
        try:
            x=get_item(db,'social',x['id'])
            if x['status']!='Draft':fail(409,'Only draft posts may be published; reconcile previous attempts manually.')
            x['status']='Publishing';put(db,'social',x);db.commit()
        except Exception:db.rollback();raise
        try:
            if key=='linkedin':
                res,headers=request('https://api.linkedin.com/rest/posts','POST',{'author':env('LINKEDIN_AUTHOR'),'commentary':x['text'],'visibility':'PUBLIC','distribution':{'feedDistribution':'MAIN_FEED','targetEntities':[],'thirdPartyDistributionChannels':[]},'lifecycleState':'PUBLISHED','isReshareDisabledByAuthor':False},{'Authorization':'Bearer '+env('LINKEDIN_ACCESS_TOKEN'),'LinkedIn-Version':env('LINKEDIN_VERSION'),'X-Restli-Protocol-Version':'2.0.0'});x['providerId']=next((v for k,v in headers.items() if k.lower()=='x-restli-id'),res.get('id',''))
            else:
                root='https://graph.instagram.com/'+env('INSTAGRAM_VERSION')+'/'+env('INSTAGRAM_USER_ID');headers={'Authorization':'Bearer '+env('INSTAGRAM_ACCESS_TOKEN')};container,_=request(root+'/media','POST',{'image_url':x['image'],'caption':x['text']},headers,form=True);res,_=request(root+'/media_publish','POST',{'creation_id':container['id']},headers,form=True);x['providerId']=res.get('id','')
            x['status']='Published';put(db,'social',x);audit(db,u['id'],'marketing.social.publish',{'id':x['id'],'channel':x['channel']});h.json(200,x);return True
        except Exception:x['status']='Failed/uncertain';put(db,'social',x);raise
    if path=='/api/marketing/ga4' and method=='GET':
        if not connected('ga4'):fail(503,'GA4 property and OAuth credentials not configured.')
        report,_=request('https://analyticsdata.googleapis.com/v1beta/properties/'+env('GA4_PROPERTY')+':runReport','POST',{'dateRanges':[{'startDate':'30daysAgo','endDate':'today'}],'dimensions':[{'name':'sessionDefaultChannelGroup'}],'metrics':[{'name':'sessions'},{'name':'activeUsers'},{'name':'screenPageViews'},{'name':'keyEvents'}],'limit':'30'},{'Authorization':'Bearer '+token('GA4')});h.json(200,{'rows':[{'channel':r['dimensionValues'][0]['value'],'sessions':r['metricValues'][0]['value'],'users':r['metricValues'][1]['value'],'views':r['metricValues'][2]['value'],'keyEvents':r['metricValues'][3]['value']} for r in report.get('rows',[])]});return True
    if path=='/api/marketing/integration' and method=='POST':
        if u['role']!='admin':fail(403,'Administrator role required.')
        b=h.body();x={'id':txt(b.get('id'),100) or uid(),'name':txt(b.get('name'),150),'purpose':txt(b.get('purpose'),300),'owner':txt(b.get('owner'),100),'status':txt(b.get('status'),60),'notes':txt(b.get('notes'),500)}
        if not x['name']:fail(400,'Integration name required.')
        h.json(200,put(db,'integration',x));return True
    fail(404,'Unknown marketing endpoint.')
