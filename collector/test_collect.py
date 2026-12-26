"""在本机假网站上测收集器，不连外网，用临时数据库。"""
import sys,tempfile,threading,http.server,json,subprocess,datetime as dt
from pathlib import Path
C=str(Path(__file__).resolve().parent); S=Path(tempfile.gettempdir())
sys.path.insert(0,C); import collect as k
k.DB=S/"t2.sqlite"
def fake(port): k.SITES["fake"]=dict(book=f"http://127.0.0.1:{port}/book/{{}}.html",ids=r"/book/(\d+)\.html",need="clicks",delay=0.05,lists=[f"http://127.0.0.1:{port}/list"],fields={"clicks":r"总点击[：:]\s*<n>","first_date":r"min:html:(20\d\d-\d\d-\d\d)"})
if len(sys.argv)>1: fake(sys.argv[1]); k.crawl_site("fake",json.loads(sys.argv[2]),int(sys.argv[3])); sys.exit()
log=[]
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(s):
        log.append((s.path,s.headers["User-Agent"])); code,b=200,"总点击：185.7万 收藏：1,234 <i d='2026-12-20'></i><i d='2026-12-01'></i>"
        if s.path=="/robots.txt": b="User-agent: *\nDisallow: /secret/"
        elif "list" in s.path: b="".join(f'<a href="/book/{i}.html">x</a>' for i in range(1,8))
        elif s.path in("/book/2.html","/book/4.html","/book/5.html"): code,b=403,"no"
        b=b.encode(); s.send_response(code); s.send_header("Content-Type","text/html; charset=utf-8"); s.send_header("Content-Length",str(len(b))); s.end_headers(); s.wfile.write(b)
    def log_message(*a): pass
k.DB.unlink(missing_ok=True); sv=http.server.ThreadingHTTPServer(("127.0.0.1",0),H); threading.Thread(target=sv.serve_forever,daemon=True).start(); P=sv.server_port; B=f"http://127.0.0.1:{P}"; fake(P); q=lambda s:k.db().execute(s).fetchall()
def go(urls,n):
    r=subprocess.run([sys.executable,"-B",__file__,str(P),json.dumps(urls),str(n)],capture_output=True,text=True,timeout=40)
    if r.returncode or "Traceback" in r.stderr: print(r.stderr[-1500:])
go([B+"/secret/list"],0); assert not q("select * from books") and not any("secret" in p for p,_ in log); print("robots ok")
c=k.db(); c.execute("insert into paused values('fake')"); c.commit(); n=len(log); go([B+"/list"],3); assert not [p for p,_ in log[n:] if p!="/robots.txt"]; c.execute("delete from paused"); c.commit(); print("pause ok")
go([B+"/list"],7); st=dict(q("select book_id,state from snaps")); assert st=={"1":"ok","2":"http_403","3":"ok","4":"http_403","5":"http_403"},st; assert all("webnovel-stats" in u for _,u in log); print("hard stop + name ok")
d=json.loads(q("select data from snaps where book_id='1'")[0][0]); assert d["clicks"]==1857000 and d["first_date"]=="2026-12-01" and d["raw"] if "raw" in d else d["nums"]; assert d["clicks"]==1857000 and d["first_date"]=="2026-12-01"; print("fields ok",d)
assert k.due(k.db(),"fake",9)[-2:]==["6","7"]; print("resume ok")
c=k.db(); c.execute("delete from snaps"); c.execute("delete from books"); k.add(c,"fake",["9"],"t"); c.execute("insert into snaps values('fake','9','2026-12-05','', 'ok', ?)",(json.dumps({"first_date":"2026-12-01"}),)); c.commit()
D=lambda s:k.due(c,"fake",9,dt.date.fromisoformat(s)); assert D("2026-12-07")==[] and D("2026-12-08")==["9"] and D("2026-12-31")==["9"]; print("milestones ok")
