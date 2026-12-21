"""Start an isolated app and Chromium for end-to-end tests."""
from pathlib import Path
import os, socket, subprocess, sys, tempfile, time, urllib.request
from contextlib import contextmanager
from playwright.sync_api import sync_playwright
@contextmanager
def browser_session(db_var,viewport):
    root=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as folder:
        with socket.socket() as s:
            s.bind(("127.0.0.1",0));port=s.getsockname()[1]
        url=f"http://127.0.0.1:{port}"
        env={**os.environ,db_var:str(Path(folder)/"test.sqlite")}
        process=subprocess.Popen([sys.executable,"-m","uvicorn","app:app","--host","127.0.0.1","--port",str(port)],cwd=root,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(80):
                if process.poll() is not None: raise RuntimeError("Application process stopped.")
                try: urllib.request.urlopen(url,timeout=1).close();break
                except OSError:time.sleep(.25)
            else:raise RuntimeError("Timed out waiting for application.")
            with sync_playwright() as p:
                browser=p.chromium.launch(headless=True)
                context=browser.new_context(viewport=viewport)
                page=context.new_page();errors=[]
                page.on("pageerror",lambda e:errors.append(str(e)))
                try:
                    yield page,url,errors
                finally:
                    context.close();browser.close()
        finally:
            process.terminate()
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait()
