"""Integration tests start an isolated server and real SQLite database."""
import contextlib, copy, http.cookiejar, json, os, pathlib, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request
ROOT=pathlib.Path(__file__).resolve().parents[1]
class Client:
    def __init__(self,base):self.base=base;self.csrf='';self.opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def req(self,path,method='GET',data=None,expect=200,raw=False,skip_csrf=False):
        headers={}
        if data is not None:headers['Content-Type']='application/octet-stream' if raw else 'application/json';data=data if raw else json.dumps(data).encode()
        if not skip_csrf and self.csrf:headers['X-CSRF-Token']=self.csrf
        request=urllib.request.Request(self.base+path,data=data,headers=headers,method=method)
        try:r=self.opener.open(request,timeout=10)
        except urllib.error.HTTPError as e:r=e
        with r:status=r.status;body=r.read();ctype=r.headers.get('Content-Type','')
        assert status==expect,(method,path,status,expect,body[:600])
        return json.loads(body) if 'application/json' in ctype else body
    def login(self,user,pw):self.csrf=self.req('/api/login','POST',{'username':user,'password':pw})['csrf']

def run():
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        env=os.environ|{'DIPOWER_DB':str(pathlib.Path(tmp)/'test.sqlite3'),'DIPOWER_ADMIN_USER':'admin','DIPOWER_ADMIN_PASSWORD':'Test-admin-password!','DIPOWER_SECURE_COOKIE':'0'}
        def launch():return subprocess.Popen([sys.executable,str(ROOT/'server.py'),'--port',str(port)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        proc=launch();base='http://127.0.0.1:'+str(port)
        try:
            for i in range(80):
                try:Client(base).req('/api/health');break
                except Exception:time.sleep(.1)
            else:raise AssertionError('Server did not start')
            admin=Client(base);admin.req('/api/workspace',expect=401);assert b'loginCover' in admin.req('/');admin.req('/seed/workspace.json',expect=404);admin.req('/api/login','POST',{'username':'admin','password':'bad'},expect=401);admin.login('admin','Test-admin-password!');w=admin.req('/api/workspace');s=w['state'];assert len(s['accounts'])==118 and len(s['contacts'])==472 and sum(x['target'] for x in s['accounts'])==1000000
            # Save one account and add a genuine test RFQ, validate revenue and revision.
            d={'id':'test-deal','accountId':'1','title':'Test order','reference':'TEST-001','product':'Mechanical seal','supplier':'Test supplier','stage':'Won','rfqDate':'2027-01-03','dueDate':'2027-01-05','closeDate':'2027-01-10','amount':10000,'cost':5000,'probability':100,'collected':1000,'owner':'Admin','nextAction':'Deliver','notes':'TEST ONLY','source':''}
            s['accounts'][0]['notes']='Integration test';s['deals'].append(d);admin.req('/api/workspace','PUT',{'state':s,'revision':w['revision']},expect=403,skip_csrf=True);new=admin.req('/api/workspace','PUT',{'state':s,'revision':w['revision']});assert new['revision']==w['revision']+1;assert new['state']['deals'][0]['amount']-new['state']['deals'][0]['cost']==5000
            stale=admin.req('/api/workspace','PUT',{'state':s,'revision':w['revision']},expect=409);assert stale['revision']==new['revision'];print('PASS authentication, CSRF, initial data, persistence, optimistic concurrency')
            for role in ('sales','finance','viewer'):admin.req('/api/users','POST',{'username':role,'display_name':role.title(),'role':role,'password':'Test-password-2027!'},expect=201)
            sales=Client(base);sales.login('sales','Test-password-2027!');sales.req('/api/users',expect=403);sales.req('/api/audit',expect=403);w=sales.req('/api/workspace');bad=copy.deepcopy(w['state']);bad['settings']['margin']=80;sales.req('/api/workspace','PUT',{'state':bad,'revision':w['revision']},expect=403);ss=w['state'];ss['contacts'][0]['nextStep']='Sales test';w=sales.req('/api/workspace','PUT',{'state':ss,'revision':w['revision']});assert w['state']['contacts'][0]['nextStep']=='Sales test'
            fin=Client(base);fin.login('finance','Test-password-2027!');w=fin.req('/api/workspace');bad=copy.deepcopy(w['state']);bad['deals'][0]['amount']=20000;fin.req('/api/workspace','PUT',{'state':bad,'revision':w['revision']},expect=403);ss=w['state'];ss['deals'][0]['collected']=2000;ss['months'][0]['opex']=9000;w=fin.req('/api/workspace','PUT',{'state':ss,'revision':w['revision']});assert w['state']['deals'][0]['collected']==2000
            viewer=Client(base);viewer.login('viewer','Test-password-2027!');w=viewer.req('/api/workspace');w['state']['accounts'][0]['notes']='no';viewer.req('/api/workspace','PUT',w,expect=403);print('PASS sales, finance, and viewer permission enforcement')
            data=b'%PDF-1.4\nTEST DATA\n';doc=sales.req('/api/documents?accountId=1&dealId=test-deal&name=quote.pdf','POST',data,expect=201,raw=True);path='/api/documents/'+doc['id'];assert viewer.req(path)==data;viewer.req(path,'DELETE',expect=403);sales.req('/api/documents?accountId=2&dealId=test-deal&name=quote.pdf','POST',data,expect=400,raw=True);sales.req('/api/documents?accountId=1&name=malicious.html','POST',data,expect=400,raw=True);assert len(admin.req('/api/documents')['documents'])==1;admin.req(path,'DELETE');admin.req(path,expect=404);print('PASS document upload, download and access validation')
            a=admin.req('/api/audit')['entries'];assert any(x['action']=='workspace.update' for x in a);assert any(x['action']=='document.upload' for x in a)
            users=admin.req('/api/users')['users'];viewer_id=next(x['id'] for x in users if x['role']=='viewer');admin.req('/api/users/'+str(viewer_id),'PATCH',{'active':False});viewer.req('/api/workspace',expect=401);fin.req('/api/password','POST',{'current_password':'Test-password-2027!','new_password':'New-test-password-2027!'});print('PASS audit logs, user disabling and password rotation')
            # Restart server; all changes remain, not browser-local.
            proc.terminate();proc.wait(10);proc=launch();time.sleep(.8);admin2=Client(base);admin2.login('admin','Test-admin-password!');w=admin2.req('/api/workspace');assert w['state']['deals'][0]['collected']==2000 and w['state']['months'][0]['opex']==9000 and w['state']['accounts'][0]['notes']=='Integration test';print('PASS server restart preserves database')
            backup=pathlib.Path(tmp)/'backup.sqlite3';subprocess.run([sys.executable,str(ROOT/'server.py'),'--backup',str(backup)],env=env,check=True,capture_output=True);assert backup.exists() and backup.stat().st_size>0;print('PASS database backup')
        finally:
            if proc.poll() is None:proc.terminate();proc.wait(10)
    print('ALL BACKEND INTEGRATION TESTS PASSED')
if __name__=='__main__':run()
