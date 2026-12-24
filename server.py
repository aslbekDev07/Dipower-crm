#!/usr/bin/env python3
"""DIPOWER CRM: dependency-free Python HTTP + SQLite application."""
from __future__ import annotations
import argparse, contextlib, datetime as dt, getpass, hashlib, hmac, json, logging, mimetypes, os, re, secrets, sqlite3, sys, time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, quote
from uuid import uuid4

import marketing, turso
ROOT=Path(__file__).resolve().parent
DB=Path(os.environ.get('DIPOWER_DB', str(ROOT/'data'/'dipower.sqlite3')))
VERCEL=bool(os.environ.get('VERCEL'))
SECURE=os.environ.get('DIPOWER_SECURE_COOKIE','1' if VERCEL else '0')=='1'
# Vercel rejects request bodies over 4.5 MB.
MAX_JSON=(4 if VERCEL else 5)*1024*1024; MAX_UPLOAD=(4 if VERCEL else 10)*1024*1024; SESSION_TTL=12*3600
COLLECTIONS=('accounts','contacts','months','playbook','market','deals','activities','tasks')
ROLES=('admin','sales','finance','viewer')
SALES_COLLECTIONS={'accounts','contacts','playbook','market','deals','activities','tasks'}
ACCOUNT_STAGES={'Unqualified','Contacted','Qualified','RFQ','Quoted','Negotiation','Won','Lost','Hold'}
DEAL_STAGES={'Identified','Qualified','RFQ received','Quoted','Negotiation','Won','Lost','On hold'}
TASK_STAGES={'Not started','In progress','Done'}
LOG=logging.getLogger('dipower')

def now(): return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
def jdump(obj): return json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False)
def token_hash(t): return hashlib.sha256(t.encode()).hexdigest()
def password_hash(p,salt=None):
    salt=salt or secrets.token_hex(16)
    return salt,hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),600_000).hex()
def valid_password(p): return isinstance(p,str) and 12<=len(p)<=256
class APIError(Exception):
    def __init__(self,status,msg,**extra): self.status=status; self.message=msg; self.extra=extra
@contextlib.contextmanager
def connection():
    if turso.configured():
        db=turso.Connection()
        try: yield db
        finally: db.close()
        return
    db=sqlite3.connect(DB,timeout=15,isolation_level=None);db.row_factory=sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON'); db.execute('PRAGMA busy_timeout=15000')
    try: yield db
    finally: db.close()
@contextlib.contextmanager
def transaction(db):
    db.execute('BEGIN IMMEDIATE')
    try: yield
    except BaseException: db.rollback();raise
    else: db.commit()

def record_id(collection,row,i):
    if collection=='months': return str(row.get('month',''))
    if collection=='market': return str(row.get('id') or ('market-'+str(i+1)))
    return str(row.get('id',''))
def initial_state():
    x=json.loads((ROOT/'seed/workspace.json').read_text(encoding='utf-8'))
    for i,row in enumerate(x['market']): row['id']=row.get('id') or f'market-{i+1}'
    return x

def write_workspace(db,state):
    db.execute('DELETE FROM records')
    for coll in COLLECTIONS:
        db.executemany('INSERT INTO records(collection,record_id,position,payload) VALUES(?,?,?,?)',[(coll,record_id(coll,r,i),i,jdump(r)) for i,r in enumerate(state[coll])])
    meta={k:state[k] for k in ('version','workspaceId','settings','updated')}
    db.execute('UPDATE workspace SET meta=? WHERE id=1',(jdump(meta),))
def read_workspace(db):
    meta=db.execute('SELECT revision,meta FROM workspace WHERE id=1').fetchone()
    x=json.loads(meta['meta'])
    for coll in COLLECTIONS: x[coll]=[json.loads(r['payload']) for r in db.execute('SELECT payload FROM records WHERE collection=? ORDER BY position',(coll,))]
    return x,meta['revision']
def audit(db,user_id,action,detail):
    db.execute('INSERT INTO audit_log(user_id,action,detail,created_at) VALUES(?,?,?,?)',(user_id,action,jdump(detail),now()))
def init_db():
    marketing.bind(APIError,audit)
    if not turso.configured():DB.parent.mkdir(parents=True,exist_ok=True)
    with connection() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT UNIQUE COLLATE NOCASE NOT NULL,display_name TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('admin','sales','finance','viewer')),salt TEXT NOT NULL,password_hash TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,csrf TEXT NOT NULL,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS workspace(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL,meta TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS records(collection TEXT NOT NULL,record_id TEXT NOT NULL,position INTEGER NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(collection,record_id));
        CREATE INDEX IF NOT EXISTS records_order ON records(collection,position);
        CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),action TEXT NOT NULL,detail TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,account_id TEXT NOT NULL,deal_id TEXT NOT NULL DEFAULT '',filename TEXT NOT NULL,mime TEXT NOT NULL,size INTEGER NOT NULL,data BLOB NOT NULL,uploaded_by INTEGER NOT NULL REFERENCES users(id),created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS login_attempts(key TEXT NOT NULL,at INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS login_attempts_key ON login_attempts(key,at);
        ''')
        marketing.init(db)
        with transaction(db):
            if not db.execute('SELECT 1 FROM workspace').fetchone():
                db.execute('INSERT INTO workspace(id,revision,meta) VALUES(1,1,?)',('{}',));write_workspace(db,initial_state())
    if turso.configured():return
    try: os.chmod(DB,0o600)
    except OSError: pass

def create_user(db,username,display_name,role,pw):
    if not isinstance(username,str) or not re.fullmatch(r'[A-Za-z0-9_.@-]{3,64}',username): raise APIError(400,'Username must be 3–64 letters, digits or ._@-.')
    if not isinstance(display_name,str) or not display_name.strip() or len(display_name)>100: raise APIError(400,'Enter a display name (1–100 characters).')
    if role not in ROLES: raise APIError(400,'Invalid role.')
    if not valid_password(pw): raise APIError(400,'Password must contain 12–256 characters.')
    salt,hashed=password_hash(pw)
    try: cur=db.execute('INSERT INTO users(username,display_name,role,salt,password_hash,created_at) VALUES(?,?,?,?,?,?)',(username,display_name.strip(),role,salt,hashed,now()))
    except sqlite3.IntegrityError: raise APIError(409,'Username already exists.')
    return cur.lastrowid

def has_admin(db):return db.execute("SELECT 1 FROM users WHERE role='admin' AND active=1").fetchone() is not None
def add_first_admin(db,username,pw):
    with transaction(db):
        if has_admin(db):return
        uid=create_user(db,username,'DIPOWER Administrator','admin',pw);audit(db,uid,'admin.initialize',{})

_ready=False
def setup_hosted():
    """Prepare the database on a serverless host, where main() never runs."""
    global _ready
    if _ready:return
    if not turso.configured():raise APIError(503,'Database is not configured. Set TURSO_DATABASE_URL and TURSO_AUTH_TOKEN.')
    init_db()
    with connection() as db:
        if not has_admin(db):add_first_admin(db,os.environ.get('DIPOWER_ADMIN_USER') or 'admin',os.environ.get('DIPOWER_ADMIN_PASSWORD') or 'superadmin123')
    _ready=True

def user_info(row): return {k:row[k] for k in ('id','username','display_name','role','active')}

def validate_workspace(x):
    if not isinstance(x,dict) or x.get('version')!=1 or not isinstance(x.get('settings'),dict): raise APIError(400,'Invalid workspace format.')
    for coll in COLLECTIONS:
        rows=x.get(coll)
        if not isinstance(rows,list) or len(rows)>15000 or any(not isinstance(r,dict) for r in rows): raise APIError(400,f'Invalid {coll} collection.')
        if coll=='market':
            for r in rows:
                if not r.get('id'):r['id']='market-'+uuid4().hex
        ids=[record_id(coll,r,i) for i,r in enumerate(rows)]
        if any(not i or len(i)>140 for i in ids) or len(set(ids))!=len(ids): raise APIError(400,f'Missing/duplicate record IDs in {coll}.')
        for r in rows:
            if any(not isinstance(v,(str,int,float,bool,type(None))) or (isinstance(v,str) and len(v)>24000) for v in r.values()):raise APIError(400,f'Invalid record field in {coll}.')
    def number(v,label,hi=10**12):
        if type(v) not in (int,float) or not 0<=v<=hi:raise APIError(400,f'Invalid numeric field: {label}.')
    def date(v,label,required=False):
        if not v and not required:return
        if not isinstance(v,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',v):raise APIError(400,f'Invalid date: {label}.')
        try:dt.date.fromisoformat(v)
        except ValueError:raise APIError(400,f'Invalid date: {label}.')
    def title(v,label):
        if not isinstance(v,str) or not v.strip() or len(v)>500:raise APIError(400,f'Enter {label}.')
    s=x['settings'];
    if s.get('year')!=2027:raise APIError(400,'Planning year must remain 2027.')
    for k in ('revenueTarget','profitTarget','avgQuote','coverage','margin'):number(s.get(k),k,100 if k in ('margin','coverage') else 10**12)
    if s['revenueTarget']<=0 or s['avgQuote']<=0 or s['coverage']<1:raise APIError(400,'Invalid financial assumptions.')
    if [r.get('month') for r in x['months']]!=[f'{m} 2027' for m in ('Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec')]: raise APIError(400,'The 12 planning months must remain in order.')
    for m in x['months']:
        for k in ('target','opex','meetings','visits'):number(m.get(k),k)
    accounts={str(r['id']) for r in x['accounts']}
    for a in x['accounts']:
        title(a.get('name'),'company name');number(a.get('target'),'account target')
        if a.get('priority') not in ('A','B','C') or a.get('stage') not in ACCOUNT_STAGES:raise APIError(400,'Invalid account priority/stage.')
        for k in ('nextFollowup','lastContact'):date(a.get(k),k)
        if a.get('importValue') not in ('',None):number(a['importValue'],'import value')
    for coll in ('contacts','deals','activities','tasks'):
        for r in x[coll]:
            aid=str(r.get('accountId',''))
            if (aid or coll in ('contacts','deals')) and aid not in accounts:raise APIError(400,f'Unknown account in {coll}.')
            if coll=='contacts':
                title(r.get('role'),'contact role');date(r.get('followup'),'contact follow-up')
                if r.get('status')=='Verified' and (not r.get('name') or not (r.get('phone') or r.get('email'))):raise APIError(400,'Verified contact needs a name and a phone or email.')
            if coll=='deals':
                title(r.get('title'),'opportunity title');stage=r.get('stage');
                if stage not in DEAL_STAGES:raise APIError(400,'Invalid opportunity stage.')
                for k in ('amount','cost','collected','probability'):number(r.get(k),k,100 if k=='probability' else 10**12)
                for k in ('rfqDate','dueDate','closeDate'):date(r.get(k),k,stage=='Won' and k=='closeDate')
                if r['collected']>r['amount']:raise APIError(400,'Collected cash exceeds order value.')
                if stage=='Won' and (not r.get('reference') or r['amount']<=0 or r['probability']!=100):raise APIError(400,'Won orders require a reference, positive amount and 100% probability.')
                if stage=='Lost' and r['probability']!=0:raise APIError(400,'Lost orders must have zero probability.')
            if coll=='activities':title(r.get('title'),'activity title');date(r.get('date'),'activity date',True)
            if coll=='tasks':
                title(r.get('title'),'task');date(r.get('due'),'task due date')
                if r.get('status') not in TASK_STAGES:raise APIError(400,'Invalid task status.')
    for r in x['playbook']:
        if r.get('status') not in TASK_STAGES:raise APIError(400,'Invalid playbook status.')
        date(r.get('due'),'playbook due date')
    for r in x['market']:title(r.get('brand'),'market insight')

def changes(old,new):
    out={}
    for coll in COLLECTIONS:
        before={record_id(coll,r,i):r for i,r in enumerate(old[coll])};after={record_id(coll,r,i):r for i,r in enumerate(new[coll])}
        added=sorted(after.keys()-before.keys());deleted=sorted(before.keys()-after.keys());changed=sorted(k for k in before.keys()&after.keys() if before[k]!=after[k])
        if added or deleted or changed:out[coll]={'added':added,'deleted':deleted,'changed':changed}
    if old['settings']!=new['settings']:out['settings']={'changed':sorted(k for k in set(old['settings'])|set(new['settings']) if old['settings'].get(k)!=new['settings'].get(k))}
    return out

def enforce_role(role,old,new,diff):
    if role=='admin':return
    if role=='viewer':raise APIError(403,'Viewer accounts cannot edit records.')
    if role=='sales':
        if set(diff)-SALES_COLLECTIONS:raise APIError(403,'Only an administrator may change the plan or financial assumptions.')
        return
    if role=='finance':
        if set(diff)-{'deals','months'}:raise APIError(403,'Finance may edit order costs, collections and operating expense budgets only.')
        for coll,fields in [('deals',{'cost','collected'}),('months',{'opex'})]:
            if coll not in diff:continue
            if diff[coll]['added'] or diff[coll]['deleted']:raise APIError(403,'Finance cannot add or delete these records.')
            before={record_id(coll,r,i):r for i,r in enumerate(old[coll])};after={record_id(coll,r,i):r for i,r in enumerate(new[coll])}
            for k in diff[coll]['changed']:
                if any(before[k].get(f)!=after[k].get(f) for f in set(before[k])|set(after[k]) if f not in fields):raise APIError(403,'Finance may only edit landed cost, collected cash or operating expense budgets.')

class Handler(BaseHTTPRequestHandler):
    server_version='DIPOWER/1.0';sys_version=''
    def log_message(self,fmt,*args):LOG.info('%s %s',self.client_address[0],fmt%args)
    def security(self):
        self.send_header('X-Content-Type-Options','nosniff');self.send_header('X-Frame-Options','DENY');self.send_header('Referrer-Policy','same-origin');self.send_header('Cache-Control','no-store');self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if SECURE:self.send_header('Strict-Transport-Security','max-age=31536000')
    def json(self,status,obj,headers=None):
        body=jdump(obj).encode();self.send_response(status);self.security();self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(body)))
        for k,v in (headers or {}).items():self.send_header(k,v)
        self.end_headers();self.wfile.write(body)
    def raw(self,limit=MAX_JSON):
        try:size=int(self.headers.get('Content-Length','0'))
        except ValueError:raise APIError(400,'Invalid body length.')
        if size<0 or size>limit:raise APIError(413,'Request exceeds allowed size.')
        body=self.rfile.read(size)
        if len(body)!=size:raise APIError(400,'Incomplete request.')
        return body
    def body(self):
        if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise APIError(415,'JSON body required.')
        try:b=json.loads(self.raw())
        except (UnicodeError,ValueError):raise APIError(400,'Invalid JSON.')
        if not isinstance(b,dict):raise APIError(400,'JSON object required.')
        return b
    def cookie(self,token='',max_age=SESSION_TTL):
        return f'dipower_session={token}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Strict'+('; Secure' if SECURE else '')
    def session(self,db,mutate=False):
        c=cookies.SimpleCookie()
        try:c.load(self.headers.get('Cookie',''))
        except cookies.CookieError:raise APIError(401,'Sign in required.')
        token=c['dipower_session'].value if 'dipower_session' in c else ''
        if not token or len(token)>128:raise APIError(401,'Sign in required.')
        row=db.execute('SELECT u.*,s.csrf,s.token_hash FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires>? AND u.active=1',(token_hash(token),int(time.time()))).fetchone()
        if not row:raise APIError(401,'Session expired. Please sign in again.')
        if mutate and not hmac.compare_digest(str(self.headers.get('X-CSRF-Token','')),row['csrf']):raise APIError(403,'Invalid CSRF token.')
        return row
    def same_origin(self):
        if self.headers.get('Sec-Fetch-Site')=='cross-site':raise APIError(403,'Cross-site request rejected.')
        origin=self.headers.get('Origin')
        if origin:
            p=urlsplit(origin)
            if p.netloc.lower()!=self.headers.get('Host','').lower() or p.scheme not in ('http','https'):raise APIError(403,'Cross-origin request rejected.')
    def admin(self,u):
        if u['role']!='admin':raise APIError(403,'Administrator permission required.')
    def dispatch(self,method):
        p=urlsplit(self.path);path=p.path
        if path=='/marketing-tracker.js' and method=='GET':
            body=(ROOT/'public/marketing-tracker.js').read_bytes();self.send_response(200);self.security();self.send_header('Content-Type','application/javascript; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
        if path.startswith('/api/public/'):
            with connection() as db:
                if marketing.public(self,db,path,method,parse_qs(p.query)):return
            raise APIError(404,'Unknown public endpoint.')
        if not path.startswith('/api/'):
            if method!='GET' or path not in ('/','/index.html'):raise APIError(404,'Not found.')
            body=(ROOT/'public/index.html').read_bytes();self.send_response(200);self.security();self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
        if method!='GET':self.same_origin()
        if path=='/api/health' and method=='GET':self.json(200,{'ok':True});return
        with connection() as db:
            if path=='/api/login' and method=='POST':
                b=self.body();username=b.get('username','');pw=b.get('password','')
                if not isinstance(username,str) or not isinstance(pw,str) or len(username)>64 or len(pw)>256:raise APIError(400,'Invalid login.')
                k='ip:'+self.client_address[0]+':'+username.lower();t=int(time.time())
                with transaction(db):
                    db.execute('DELETE FROM login_attempts WHERE at<?',(t-900,));attempts=db.execute('SELECT count(*) FROM login_attempts WHERE key=?',(k,)).fetchone()[0]
                    if attempts>=8:raise APIError(429,'Too many login attempts. Try again in 15 minutes.')
                    db.execute('INSERT INTO login_attempts VALUES(?,?)',(k,t))
                u=db.execute('SELECT * FROM users WHERE username=? COLLATE NOCASE AND active=1',(username,)).fetchone()
                salt=u['salt'] if u else '00'*16;_,hashed=password_hash(pw,salt)
                if not u or not hmac.compare_digest(hashed,u['password_hash']):raise APIError(401,'Incorrect username or password.')
                token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32)
                with transaction(db):
                    db.execute('DELETE FROM sessions WHERE expires<?',(t,));db.execute('DELETE FROM login_attempts WHERE key=?',(k,));db.execute('INSERT INTO sessions VALUES(?,?,?,?)',(token_hash(token),u['id'],csrf,t+SESSION_TTL));audit(db,u['id'],'login',{})
                self.json(200,{'user':user_info(u),'csrf':csrf},{'Set-Cookie':self.cookie(token)});return
            u=self.session(db,method!='GET')
            if marketing.handler(self,db,u,path,method,parse_qs(p.query)):return
            if path=='/api/session' and method=='GET':self.json(200,{'user':user_info(u),'csrf':u['csrf']});return
            if path=='/api/logout' and method=='POST':
                db.execute('DELETE FROM sessions WHERE token_hash=?',(u['token_hash'],));self.json(200,{'ok':True},{'Set-Cookie':self.cookie('',0)});return
            if path=='/api/workspace' and method=='GET':
                db.execute('BEGIN');x,rev=read_workspace(db);db.commit();self.json(200,{'state':x,'revision':rev});return
            if path=='/api/workspace' and method=='PUT':
                b=self.body();new=b.get('state');validate_workspace(new)
                with transaction(db):
                    old,rev=read_workspace(db)
                    if b.get('revision')!=rev:raise APIError(409,'Another user saved changes. Reload or reconcile your draft.',revision=rev)
                    diff=changes(old,new);enforce_role(u['role'],old,new,diff)
                    # Preserve document links when restoring or deleting business records.
                    aid={str(r['id']) for r in new['accounts']};did={str(r['id']):str(r['accountId']) for r in new['deals']}
                    for doc in db.execute('SELECT account_id,deal_id FROM documents'):
                        if doc['account_id'] not in aid or (doc['deal_id'] and did.get(doc['deal_id'])!=doc['account_id']):raise APIError(422,'This change would remove or break an uploaded document link. Reconcile the linked documents before saving.')
                    if diff:
                        new['workspaceId']=old['workspaceId'];new['updated']=now();write_workspace(db,new);rev+=1;db.execute('UPDATE workspace SET revision=? WHERE id=1',(rev,));audit(db,u['id'],'workspace.update',diff)
                    else:new=old
                self.json(200,{'state':new,'revision':rev});return
            if path=='/api/users' and method=='GET':
                self.admin(u);self.json(200,{'users':[user_info(r) for r in db.execute('SELECT * FROM users ORDER BY id')]});return
            if path=='/api/users' and method=='POST':
                self.admin(u);b=self.body()
                with transaction(db):
                    uid=create_user(db,b.get('username'),b.get('display_name'),b.get('role'),b.get('password'));audit(db,u['id'],'user.create',{'id':uid,'role':b.get('role')})
                self.json(201,{'id':uid});return
            if re.fullmatch(r'/api/users/\d+',path) and method=='PATCH':
                self.admin(u);uid=int(path.rsplit('/',1)[-1]);b=self.body()
                with transaction(db):
                    target=db.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
                    if not target:raise APIError(404,'User not found.')
                    role=b.get('role',target['role']);active=b.get('active',bool(target['active']));display=b.get('display_name',target['display_name']);pw=b.get('password','')
                    if role not in ROLES or type(active) is not bool or not isinstance(display,str) or not display.strip() or len(display)>100:raise APIError(400,'Invalid user settings.')
                    if uid==u['id'] and (role!='admin' or not active):raise APIError(400,'You cannot disable or demote your own administrator account.')
                    db.execute('UPDATE users SET role=?,active=?,display_name=? WHERE id=?',(role,int(active),display.strip(),uid))
                    if pw:
                        if not valid_password(pw):raise APIError(400,'Password must contain 12–256 characters.')
                        salt,hashed=password_hash(pw);db.execute('UPDATE users SET salt=?,password_hash=? WHERE id=?',(salt,hashed,uid))
                    if pw or role!=target['role'] or not active:db.execute('DELETE FROM sessions WHERE user_id=?',(uid,))
                    audit(db,u['id'],'user.update',{'id':uid,'role':role,'active':active,'password_reset':bool(pw)})
                self.json(200,{'ok':True});return
            if path=='/api/password' and method=='POST':
                b=self.body();old=b.get('current_password','');new=b.get('new_password','')
                if not isinstance(old,str) or len(old)>256 or not valid_password(new):raise APIError(400,'New password must contain 12–256 characters.')
                if not hmac.compare_digest(password_hash(old,u['salt'])[1],u['password_hash']):raise APIError(400,'Current password is incorrect.')
                salt,hashed=password_hash(new)
                with transaction(db):db.execute('UPDATE users SET salt=?,password_hash=? WHERE id=?',(salt,hashed,u['id']));db.execute('DELETE FROM sessions WHERE user_id=? AND token_hash!=?',(u['id'],u['token_hash']));audit(db,u['id'],'password.change',{})
                self.json(200,{'ok':True});return
            if path=='/api/audit' and method=='GET':
                self.admin(u);rows=db.execute('SELECT a.id,a.action,a.detail,a.created_at,u.display_name,u.username FROM audit_log a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 300').fetchall();self.json(200,{'entries':[dict(r)|{'detail':json.loads(r['detail'])} for r in rows]});return
            if path=='/api/documents' and method=='GET':
                rows=db.execute('SELECT d.id,d.account_id,d.deal_id,d.filename,d.mime,d.size,d.uploaded_by,d.created_at,u.display_name FROM documents d JOIN users u ON u.id=d.uploaded_by ORDER BY d.created_at DESC').fetchall();self.json(200,{'documents':[dict(r) for r in rows]});return
            if path=='/api/documents' and method=='POST':
                if u['role']=='viewer':raise APIError(403,'Viewer accounts cannot upload files.')
                q=parse_qs(p.query);aid=q.get('accountId',[''])[0];did=q.get('dealId',[''])[0];name=q.get('name',[''])[0]
                if not name or len(name)>200 or '/' in name or '\\' in name or any(ord(ch)<32 for ch in name):raise APIError(400,'Invalid filename.')
                allowed={'.pdf','.docx','.xlsx','.xls','.csv','.txt','.png','.jpg','.jpeg','.zip','.dwg','.dxf','.step','.stp','.iges','.igs'}
                if Path(name).suffix.lower() not in allowed:raise APIError(400,'Unsupported document format.')
                data=self.raw(MAX_UPLOAD)
                if not data:raise APIError(400,'Empty document.')
                docid=uuid4().hex
                with transaction(db):
                    acc=db.execute('SELECT 1 FROM records WHERE collection=? AND record_id=?',('accounts',aid)).fetchone()
                    if not acc:raise APIError(400,'Choose a valid company.')
                    if did:
                        deal=db.execute('SELECT payload FROM records WHERE collection=? AND record_id=?',('deals',did)).fetchone()
                        if not deal or str(json.loads(deal['payload']).get('accountId'))!=aid:raise APIError(400,'The selected opportunity does not belong to that company.')
                    db.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?,?,?)',(docid,aid,did,name,'application/octet-stream',len(data),data,u['id'],now()));audit(db,u['id'],'document.upload',{'id':docid,'account_id':aid,'filename':name})
                self.json(201,{'id':docid});return
            if re.fullmatch(r'/api/documents/[a-f0-9]{32}',path):
                docid=path.rsplit('/',1)[-1];row=db.execute('SELECT * FROM documents WHERE id=?',(docid,)).fetchone()
                if not row:raise APIError(404,'Document not found.')
                if method=='GET':
                    self.send_response(200);self.security();self.send_header('Content-Type','application/octet-stream');self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(row['filename'],safe=''));self.send_header('Content-Length',str(row['size']));self.end_headers();self.wfile.write(row['data']);return
                if method=='DELETE':
                    if u['role']!='admin' and (u['role']=='viewer' or u['id']!=row['uploaded_by']):raise APIError(403,'Only the uploader or an administrator may delete this file.')
                    with transaction(db):db.execute('DELETE FROM documents WHERE id=?',(docid,));audit(db,u['id'],'document.delete',{'id':docid,'filename':row['filename']})
                    self.json(200,{'ok':True});return
            raise APIError(404,'Unknown endpoint.')
    def handle_method(self,method):
        try:self.dispatch(method)
        except APIError as e:self.json(e.status,{'error':e.message,**e.extra})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception:
            LOG.exception('Request failed');self.json(500,{'error':'Server error. Review server logs.'})
    def do_OPTIONS(self):self.handle_method('OPTIONS')
    def do_GET(self):self.handle_method('GET')
    def do_POST(self):self.handle_method('POST')
    def do_PUT(self):self.handle_method('PUT')
    def do_PATCH(self):self.handle_method('PATCH')
    def do_DELETE(self):self.handle_method('DELETE')

def main():
    parser=argparse.ArgumentParser(description='DIPOWER CRM server');parser.add_argument('--host',default=os.environ.get('DIPOWER_HOST','127.0.0.1'));parser.add_argument('--port',type=int,default=int(os.environ.get('DIPOWER_PORT','8765')));parser.add_argument('--init-admin',action='store_true');parser.add_argument('--backup',metavar='DESTINATION');args=parser.parse_args()
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s');init_db()
    if args.backup:
        dest=Path(args.backup);dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.exists():sys.exit('Backup destination already exists; choose new filename.')
        if turso.configured():turso.backup(dest)
        else:
            if dest.resolve()==DB.resolve():sys.exit('Backup must use a different path.')
            with connection() as src,sqlite3.connect(dest) as dst:src.backup(dst)
        try:os.chmod(dest,0o600)
        except OSError:pass
        print('Database backup created:',dest);return
    with connection() as db:
        admin_exists=has_admin(db)
        if not admin_exists:
            username=os.environ.get('DIPOWER_ADMIN_USER','admin');pw=os.environ.get('DIPOWER_ADMIN_PASSWORD')
            if not pw:
                if not sys.stdin.isatty():sys.exit('No admin configured. Run python server.py --init-admin in a terminal or provide DIPOWER_ADMIN_PASSWORD securely.')
                print('Create the initial administrator (minimum 12-character password).');username=input('Username [admin]: ').strip() or 'admin';pw=getpass.getpass('Password: ')
                if pw!=getpass.getpass('Confirm password: '):sys.exit('Passwords do not match.')
            try:add_first_admin(db,username,pw)
            except APIError as e:sys.exit(e.message)
            print('Administrator created:',username)
        elif args.init_admin:print('An active administrator already exists. Use the Users panel to create additional users.')
    if args.init_admin:return
    if args.host not in ('127.0.0.1','localhost','::1') and not SECURE:LOG.warning('Binding beyond localhost without Secure cookies. Use only on a trusted private network for testing; for deployment use an HTTPS reverse proxy and DIPOWER_SECURE_COOKIE=1.')
    httpd=ThreadingHTTPServer((args.host,args.port),Handler);print(f'DIPOWER CRM: http://{args.host}:{args.port}  |  Database: {DB}',flush=True)
    try:httpd.serve_forever()
    except KeyboardInterrupt:pass
    finally:httpd.server_close()
if __name__=='__main__':main()
