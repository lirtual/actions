#!/usr/bin/env python3
"""Disposable browser cache design spike. No real website, account or secret."""
import http.server
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import urllib.request
import sys

mode = sys.argv[1]
assert mode in ("write", "read")
profile = Path(os.environ["RUNNER_TEMP"]) / "spike-browser-profile"
assert (profile / "Default").exists() == (mode == "read")
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"<!doctype html><title>Synthetic browser fixture</title><input id='entry'>")
    def log_message(self, *args):
        pass
server = http.server.ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
driver = subprocess.Popen(["chromedriver", "--port=9515", "--allowed-ips=127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
sid = None
def call(method, path, data=None):
    payload = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request("http://127.0.0.1:9515" + path, payload, {"Content-Type":"application/json"}, method=method)
    with urllib.request.urlopen(req, timeout=25) as res:
        return json.load(res)["value"]
try:
    for _ in range(50):
        try:
            if call("GET", "/status")["ready"]: break
        except OSError: time.sleep(.2)
    else: raise RuntimeError("ChromeDriver not ready")
    result = call("POST", "/session", {"capabilities":{"alwaysMatch":{"browserName":"chrome","goog:chromeOptions":{"args":["--headless", "--user-data-dir="+str(profile), "--no-first-run", "--no-default-browser-check"]}}}})
    sid = result["sessionId"]
    root = "/session/" + sid
    print("Chrome version:", result["capabilities"]["browserVersion"], flush=True)
    call("POST",root+"/url",{"url":"http://127.0.0.1:8765/"})
    if mode == "write":
        call("POST",root+"/execute/sync",{"script":"document.cookie='spike_cookie=synthetic; Max-Age=86400; Path=/'; localStorage.setItem('spike','synthetic');","args":[]})
    js = """
    const writing=arguments[0], done=arguments[arguments.length-1];
    const r=indexedDB.open('spike',1);
    r.onupgradeneeded=()=>r.result.createObjectStore('data');
    r.onerror=()=>done({error:'open'});
    r.onsuccess=()=>{
      const db=r.result, tx=db.transaction('data',writing?'readwrite':'readonly'), store=tx.objectStore('data');
      let value;
      if(writing){store.put('synthetic','marker');value='synthetic';}
      else {const get=store.get('marker');get.onsuccess=()=>value=get.result;}
      tx.oncomplete=()=>{db.close();done({cookie:document.cookie.includes('spike_cookie=synthetic'),local:localStorage.getItem('spike')==='synthetic',idb:value==='synthetic'});};
      tx.onerror=()=>done({error:'transaction'});
    };
    """
    result=call("POST",root+"/execute/async",{"script":js,"args":[mode=="write"]})
    print("Fixture assertions:",result,flush=True)
    assert result == {"cookie":True,"local":True,"idb":True}
finally:
    if sid:
        try: call("DELETE","/session/"+sid)
        finally: driver.terminate()
    else: driver.terminate()
    driver.wait(timeout=15)
    server.shutdown()
# Wait for actual profile lock to be released before snapshot.
for _ in range(50):
    if not os.path.lexists(profile/"SingletonLock"): break
    time.sleep(.2)
else: raise RuntimeError("Browser profile lock still held")
print("Browser closed; profile lock released",flush=True)
