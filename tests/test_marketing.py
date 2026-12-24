"""HTTP integration tests; provider calls are explicitly mocked, never send real mail/posts."""
import sys, pathlib, subprocess,tempfile,os,time,socket,json,base64,urllib.request,urllib.error,sqlite3
from test_backend import Client
ROOT=pathlib.Path(__file__).resolve().parents[1]
MOCK='''import server, marketing, base64
payload={'id':'gmail-test','threadId':'thread-test','labelIds':['INBOX','UNREAD'],'snippet':'Test inquiry','payload':{'headers':[{'name':'From','value':'Client <client@example.com>'},{'name':'To','value':'sales@example.com'},{'name':'Subject','value':'Test enquiry'},{'name':'Message-ID','value':'<test@example.com>'}],'mimeType':'multipart/mixed','parts':[{'mimeType':'text/plain','body':{'data':'VGVzdCBtZXNzYWdl'}},{'partId':'1','filename':'sample.txt','mimeType':'text/plain','body':{'data':'YWJj','size':3}}]}}
def fake(path,method='GET',data=None):
    if path.startswith('messages?'):return {'messages':[{'id':'gmail-test'}]}
    if path.startswith('messages/gmail-test?'):return payload
    if path=='profile':return {'emailAddress':'sales@example.com'}
    if path=='messages/send':
        raw=base64.urlsafe_b64decode(data['raw']);assert b'To:' in raw and b'From:' in raw and b'Subject:' in raw
        return {'id':'mock-sent-id','threadId':'thread-test'}
    if path.endswith('/modify') or path.endswith('/trash') or path.endswith('/untrash'):return {'id':'gmail-test'}
    raise AssertionError(path)
marketing.gmail=fake
orig=marketing.request
def fake_request(url,method='GET',data=None,headers=None,form=False):
    if 'analyticsdata.googleapis.com' in url:return ({'rows':[{'dimensionValues':[{'value':'Organic Search'}],'metricValues':[{'value':'12'},{'value':'10'},{'value':'20'},{'value':'2'}]}]}, {})
    if 'api.linkedin.com/rest/posts' in url:return ({},{'x-restli-id':'urn:li:share:test'})
    if 'graph.instagram.com' in url:return ({'id':'container' if url.endswith('/media') else 'ig-post'}, {})
    return orig(url,method,data,headers,form)
marketing.request=fake_request
server.main()
'''
def web(base,path,data=None,origin=None,key=None,method='POST',expect=201):
 h={'Content-Type':'application/json'}
 if origin:h['Origin']=origin
 if key:h['X-Dipower-Key']=key
 req=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,headers=h,method=method)
 try:r=urllib.request.urlopen(req,timeout=10)
 except urllib.error.HTTPError as e:r=e
 with r:body=r.read();assert r.status==expect,(r.status,expect,body);return json.loads(body)
def run():
 with tempfile.TemporaryDirectory() as d:
  with socket.socket() as sk:sk.bind(('127.0.0.1',0));port=sk.getsockname()[1]
  env=os.environ|{'DIPOWER_DB':str(pathlib.Path(d)/'test.db'),'DIPOWER_ADMIN_PASSWORD':'Test-admin-password!','DIPOWER_GMAIL_ACCESS_TOKEN':'fake','DIPOWER_GMAIL_MAILBOX':'sales@example.com','DIPOWER_GA4_ACCESS_TOKEN':'fake','DIPOWER_GA4_PROPERTY':'123','DIPOWER_LINKEDIN_ACCESS_TOKEN':'fake','DIPOWER_LINKEDIN_AUTHOR':'urn:li:organization:1','DIPOWER_LINKEDIN_VERSION':'202611','DIPOWER_INSTAGRAM_ACCESS_TOKEN':'fake','DIPOWER_INSTAGRAM_USER_ID':'123','DIPOWER_INSTAGRAM_VERSION':'v99.0','DIPOWER_WEB_ORIGINS':'https://www.example.com','DIPOWER_WEBHOOK_SECRET':'test-key-long-enough-123456789','DIPOWER_PUBLIC_CRM_URL':'https://crm.example.com'}
  proc=subprocess.Popen([sys.executable,'-c',MOCK,'--port',str(port)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);base='http://127.0.0.1:'+str(port)
  try:
   a=Client(base)
   for j in range(100):
    try:a.req('/api/health');break
    except Exception:time.sleep(.1)
   else:raise AssertionError('Startup failed')
   a.req('/api/marketing/data',expect=401);a.login('admin','Test-admin-password!');assert len(a.req('/api/marketing/data')['channels'])==6
   origin='https://www.example.com';web(base,'/api/public/event',{'event':'product_click','page':'https://www.example.com/seals?email=private','session':'test','consent':True},origin);web(base,'/api/public/event',{'event':'page_view','consent':False},origin,expect=400);web(base,'/api/public/event',{'event':'page_view','consent':True},'https://untrusted.example',expect=403)
   web(base,'/api/public/lead',{'name':'Web lead','email':'client@example.com','company':'Test','contactConsent':True,'marketingConsent':False},origin);web(base,'/api/public/lead',{'email':'reject@example.com','contactConsent':False},origin,expect=400)
   hd={'source':'LinkedIn authorized feed','eventId':'event1','email':'opted@example.com','name':'Opted','contactConsent':True,'marketingConsent':True};web(base,'/api/public/webhook',hd,key=env['DIPOWER_WEBHOOK_SECRET']);assert web(base,'/api/public/webhook',hd,key=env['DIPOWER_WEBHOOK_SECRET'],expect=200)['duplicate'];web(base,'/api/public/webhook',hd,key='bad',expect=403)
   m=a.req('/api/marketing/data');assert m['eventCount']==1 and m['events'][0]['page']=='/seals' and len(m['leads'])==2;print('PASS website consent and origin gates, privacy-minimized events, inquiry leads, webhook authentication and deduplication')
   a.req('/api/mail/signature','PUT',{'signature':'Regards, DIPOWER'});assert a.req('/api/mail/signature')['signature']=='Regards, DIPOWER';draft=a.req('/api/mail/drafts','POST',{'to':'client@example.com','subject':'Draft','body':'Text'});assert a.req('/api/mail/drafts')['drafts'][0]['id']==draft['id'];a.req('/api/mail/drafts?id='+draft['id'],'DELETE');assert not a.req('/api/mail/drafts')['drafts'];print('PASS signatures and persistent private drafts')
   assert a.req('/api/mail/list?folder=INBOX')['messages'][0]['subject']=='Test enquiry';assert a.req('/api/mail/message?id=gmail-test')['body']=='Test message';assert a.req('/api/mail/attachment?id=gmail-test&part=1')==b'abc';a.req('/api/mail/modify','POST',{'id':'gmail-test','action':'archive'});a.req('/api/mail/send','POST',{'to':'client@example.com','subject':'Test','body':'Hello','confirmed':False},expect=400);a.req('/api/mail/send','POST',{'to':'client@example.com','subject':'Test','body':'Hello','confirmed':True,'accountId':'1'});a.req('/api/mail/link','POST',{'id':'gmail-test','accountId':'1'});assert len(a.req('/api/marketing/data')['mailLinks'])==2;print('PASS Gmail API adapter with mocked provider (list, read, attachments, labels, send confirmation, account links)')
   c=a.req('/api/marketing/campaign','POST',{'name':'Opt-in test','subject':'Hello','body':'Hi {{name}}'});r=a.req('/api/marketing/campaign/send','POST',{'id':c['id'],'confirmed':True});assert r['accepted']==1;r=a.req('/api/marketing/campaign/send','POST',{'id':c['id'],'confirmed':True});assert r['accepted']==0;
   with sqlite3.connect(env['DIPOWER_DB']) as db:tok=db.execute('SELECT token FROM marketing_suppressions WHERE email=?',('opted@example.com',)).fetchone()[0]
   assert b'Confirm unsubscribe' in a.req('/api/public/unsubscribe?token='+tok);a.req('/api/public/unsubscribe?token='+tok,'POST',{});c2=a.req('/api/marketing/campaign','POST',{'name':'Second test','subject':'Hello','body':'Hi'});assert a.req('/api/marketing/campaign/send','POST',{'id':c2['id'],'confirmed':True})['accepted']==0;print('PASS campaign consent filtering, unsubscribe suppression and duplicate send prevention (mocked Gmail)')
   for ch in ('LinkedIn','Instagram'):
    x=a.req('/api/marketing/social','POST',{'channel':ch,'text':'Test post','image':'https://example.com/image.jpg'});a.req('/api/marketing/social/publish','POST',{'id':x['id'],'confirmed':False},expect=400);r=a.req('/api/marketing/social/publish','POST',{'id':x['id'],'confirmed':True});assert r['status']=='Published';a.req('/api/marketing/social/publish','POST',{'id':x['id'],'confirmed':True},expect=409)
   assert a.req('/api/marketing/ga4')['rows'][0]['sessions']=='12';print('PASS social publish adapters and GA4 data report mapping (mocked providers)')
   a.req('/api/marketing/integration','POST',{'name':'Future WhatsApp','status':'Planned'});assert a.req('/api/marketing/data')['integrations'][0]['name']=='Future WhatsApp';a.req('/api/users','POST',{'username':'viewer','display_name':'Viewer','role':'viewer','password':'Viewer-password-123!'},expect=201);v=Client(base);v.login('viewer','Viewer-password-123!');v.req('/api/marketing/data',expect=403);v.req('/api/mail/list',expect=403);print('PASS future integration register and restricted mailbox access')
  finally:proc.terminate();proc.wait(10)
 print('ALL MARKETING TESTS PASSED (external providers mocked)')
if __name__=='__main__':run()
