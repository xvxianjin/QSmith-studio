"""Run the authorized real PDF import once in a persistent, isolated recording copy.

Uses existing API configuration in the child environment without copying .env.
Only pages 1-2 are requested. Keeps the isolated app and real task receipt so later
recordings can reopen it without paying to parse again. Run with repository venv.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from dotenv import dotenv_values
from playwright.sync_api import sync_playwright
import record

SOURCE = Path(r"D:\补课资料\物理\重庆市高考物理真题\2012-2025重庆\2025年高考物理试卷（重庆）（解析卷）.pdf")
record.WORK = record.REPO / ".工作区" / ("promo-real-" + time.strftime("%Y%m%d-%H%M%S"))
record.APP = record.WORK / "app"
record.prepare(synthetic=False)
env = os.environ.copy()
env.update({k:v for k,v in dotenv_values(record.REPO/".env").items() if v is not None})
env.update(PYTHONUTF8="1", QSMITH_NO_BROWSER="1", QSMITH_NO_PAUSE="1")
env["PATH"] = str(record.FFBIN)+os.pathsep+env.get("PATH","")
with socket.socket() as sock:
    sock.bind(("127.0.0.1",0))
    port=sock.getsockname()[1]
url=f"http://127.0.0.1:{port}"
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
with (record.WORK/"server.log").open("w",encoding="utf-8") as log:
    server=subprocess.Popen([sys.executable,"-B","-m","uvicorn","main:app","--host","127.0.0.1","--port",str(port)],
                            cwd=record.APP,env=env,stdout=log,stderr=subprocess.STDOUT)
    (record.WORK/"session.json").write_text(json.dumps({"url":url,"pid":server.pid,"source":str(SOURCE)},ensure_ascii=False),encoding="utf-8")
    print("Isolated session:",record.WORK,flush=True)
    try:
        for _ in range(240):
            try:
                with opener.open(url+"/healthz",timeout=1) as response:
                    if json.load(response).get("ready"): break
            except OSError: time.sleep(.25)
        else: raise RuntimeError("Isolated service did not become ready")
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            context=browser.new_context(viewport={"width":1920,"height":1080},locale="zh-CN")
            page=context.new_page()
            page.on("dialog",lambda d:d.accept())
            page.goto(url,wait_until="networkidle")
            page.wait_for_function("window.QSmithCourse?.active?.writable === true")
            page.locator("#appCourseSelect").select_option("cn_hs_physics")
            page.wait_for_function("window.QSmithCourse.active?.courseId === 'cn_hs_physics'")
            page.locator("#appNavImport").click()
            page.locator("#importPaperTitle").fill("2025年重庆高考物理 · 真题精选")
            cap=record.Capture(page,False,record.WORK/"upload.mp4")
            page.clock.install()
            cap.hold_until(1)
            cap.click(page.locator("#texDropzone"),lambda:page.locator("#texFileInput").set_input_files(SOURCE))
            cap.hold_until(3)
            page.locator("#pdfPageRange").fill("1-2")
            page.locator("#importGenerateAnswers").uncheck()
            cap.hold_until(5)
            page.screenshot(path=str(record.WORK/"before-import.png"))
            with page.expect_response("**/api/upload/pdf-task",timeout=60000) as upload:
                cap.click(page.locator("#runParseBtn"))
            receipt=upload.value.json()
            (record.WORK/"receipt.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
            print("Task created:",json.dumps(receipt,ensure_ascii=False),flush=True)
            task_id=receipt.get("task_id")
            if not task_id: raise RuntimeError("No task ID returned")
            cap.hold_until(8)
            cap.finish()
            page.clock.resume()
            last=""
            for attempt in range(240):
                page.wait_for_timeout(5000)
                state=page.evaluate("""async id => {
                  const r=await fetch('/api/tasks/'+encodeURIComponent(id)+'/status',
                    {headers:{'X-Local-Token':localStorage.getItem('local_token')||''}});
                  return r.json();
                }""",task_id)
                (record.WORK/"task-state.json").write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf-8")
                status=state.get("status","")
                summary=json.dumps({k:state.get(k) for k in ("status","progress","message")},ensure_ascii=False)
                if summary!=last or attempt%6==0:
                    print(summary,flush=True);last=summary
                if status in ("completed","success","failed","error","cancelled","partial","interrupted"):
                    page.wait_for_timeout(2000)
                    page.screenshot(path=str(record.WORK/"after-import.png"))
                    context.storage_state(path=str(record.WORK/"browser-state.json"))
                    print("Terminal status:",status,flush=True)
                    break
            else: raise RuntimeError("Import still running after 20 minutes; task retained")
            browser.close()
    finally:
        # Only this script's server; all task files remain for resuming the recording.
        server.terminate()
        server.wait(timeout=20)
