"""Record the already completed real import without another model request.

Run with --session pointing to import_real.py's isolated directory. Each take
copies that isolated app so saving questions never affects a previous take.
Only the first three complete questions are selected. The cross-page train
figure is manually reassigned after checking the original PDF.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import pymupdf
from PIL import Image
from playwright.sync_api import sync_playwright
import record


def run(session, inspect):
    session=Path(session).resolve()
    state=json.loads((session/"task-state.json").read_text(encoding="utf-8"))
    assert state["status"]=="completed" and not state.get("partial")
    assert len(state["data"])>=3
    record.WORK=record.REPO/".工作区"/("promo-real-take-"+time.strftime("%Y%m%d-%H%M%S"))
    record.APP=record.WORK/"app"
    shutil.copytree(session/"app",record.APP)
    # The system TeX installation can take precedence over the bundled class.
    # Set the physics footer explicitly in this recording copy's generated TeX.
    helper=record.APP/"qsmith/rendering/paper_helper.py"
    source=helper.read_text(encoding="utf-8")
    marker='    lines.append(r"\\documentclass[fontset=fandol]{exam-zh}")'
    source=source.replace(marker,marker+'\n    lines.append(r"\\examsetup{page/foot-content={物理试题第;页（共;页）}}")')
    helper.write_text(source,encoding="utf-8")
    # The detector's third-question figure also includes two option lines.
    # Crop only that figure, retaining the original PDF unmodified.
    figure=state["data"][3]["pdf_source_figures"][0]["image_path"]
    original=record.APP/figure.lstrip("/")
    corrected=record.APP/"static/uploads/tmp/promo-train-diagram.png"
    image=Image.open(original)
    image.crop((0,0,image.width,365)).save(corrected)
    drone_path=record.APP/state["data"][0]["pdf_source_figures"][0]["image_path"].lstrip("/")
    drone=Image.open(drone_path)
    drone.crop((0,0,drone.width,415)).save(drone_path)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    url=f"http://127.0.0.1:{port}"
    env={k:v for k,v in os.environ.items() if not any(s in k.upper() for s in ("API_KEY","API_TOKEN","PYTHONPATH"))}
    env.update(PYTHONUTF8="1",QSMITH_NO_BROWSER="1",QSMITH_NO_PAUSE="1")
    env["PATH"]=str(record.FFBIN)+os.pathsep+env.get("PATH","")
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    print("Recording copy:",record.WORK,flush=True)
    # PDF tasks are intentionally memory-only in this app version. Restore the
    # exact captured server response for filming; this is not a product feature.
    shutil.copy2(session/"task-state.json",record.APP/"recorded-task.json")
    bootstrap="""import json
import qsmith.app as backend
import uvicorn
state=json.load(open('recorded-task.json',encoding='utf-8'))
task_id=state.pop('task_id')
backend.DOCUMENT_TASKS.create(task_id,**state)
uvicorn.run(backend.app,host='127.0.0.1',port=PORT)
""".replace("PORT",str(port))
    (record.APP/"promo_bootstrap.py").write_text(bootstrap,encoding="utf-8")
    with (record.WORK/"server.log").open("w",encoding="utf-8") as log:
        server=subprocess.Popen([sys.executable,"-B","promo_bootstrap.py"],
                                cwd=record.APP,env=env,stdout=log,stderr=subprocess.STDOUT)
        try:
            for _ in range(240):
                try:
                    with opener.open(url+"/healthz",timeout=1) as response:
                        if json.load(response).get("ready"):break
                except OSError:time.sleep(.25)
            else:raise RuntimeError("Service did not become ready")
            with sync_playwright() as p:
                browser=p.chromium.launch(headless=True)
                context=browser.new_context(viewport={"width":1920,"height":1080},locale="zh-CN")
                page=context.new_page()
                page.on("dialog",lambda d:d.accept())
                errors=[]
                page.on("pageerror",lambda e:errors.append(str(e)))
                page.goto(url,wait_until="networkidle")
                page.wait_for_function("window.QSmithCourse?.active?.writable === true")
                page.locator("#appCourseSelect").select_option("cn_hs_physics")
                page.wait_for_function("window.QSmithCourse.active?.courseId === 'cn_hs_physics'")
                page.locator("#appNavImport").click()
                page.locator("#importPaperTitle").fill("2025年重庆高考物理 · 真题精选")
                # Reconnect to the actual retained task through the application's
                # own polling path. No fabricated result and no upload request.
                page.evaluate("""id=>{
                    const g=beginDocumentImportTask({skipCancellation:true});
                    window.currentDocumentType='pdf';
                    pollPdfTaskStatus(id,g);
                }""",state["task_id"])
                page.wait_for_function("parsedQuestionsData.length >= 3",timeout=30000)
                page.wait_for_timeout(1500)
                card=page.locator("#parsed-card-2 .card-content-textarea")
                text=card.input_value()
                text=text.replace("\\begin{choices}","![交通示意图](/static/uploads/tmp/promo-train-diagram.png)\n\n\\begin{choices}",1)
                card.fill(text)
                card.dispatch_event("input")
                # The source Q1 has its single answer blank before the parenthetical
                # condition. Move that blank to the renderer's expected end position
                # so the recording copy does not append a second blank.
                q1=page.locator("#parsed-card-0 .card-content-textarea")
                q1_text=q1.input_value().replace("（　　）（重力加速度为 $g$）", "（重力加速度为 $g$）（　　）")
                q1.fill(q1_text)
                q1.dispatch_event("input")
                page.evaluate("""()=>Object.assign(PaperStore.meta,{
                    title:'重庆高考物理 · 真题精选',subtitle:'2025年 · 前三题',
                    paper_type:'quiz',subject_label:'物理',show_notice:false,
                    show_secret:false,solution_space_default:'1.0'
                })""")
                page.locator("#parsed-card-0").scroll_into_view_if_needed()
                cap=record.Capture(page,inspect,record.WORK/"continuation.mp4")
                if not inspect:page.clock.install()
                cap.frame=480
                cap.hold_until(10)
                cap.shot("review")
                cap.hold_until(12)
                for i in range(3):
                    cap.click(page.locator(f"#parsed-card-{i} .card-save-btn"))
                    page.wait_for_function("i=>parsedQuestionsData[i].saved === true",arg=i,timeout=30000)
                cap.hold_until(16)
                cap.click(page.locator("#appNavBank"))
                page.locator("#searchInput").fill("无人机")
                page.wait_for_timeout(700)
                cap.shot("bank")
                cap.hold_until(21)
                cap.click(page.locator("#appNavPaper"))
                page.wait_for_timeout(700)
                cap.hold_until(25)
                # The bank view is newest-first; adding its final visible item
                # first preserves the source paper's Q1→Q3 reading order.
                for i in range(3):
                    cap.click(page.locator("button.paper-cart-action").filter(has_text="加入试卷").last)
                    page.wait_for_function("n=>PaperStore.cart.length===n",arg=i+1)
                cap.hold_until(31)
                cap.shot("paper")
                cap.click(page.locator(".paper-global-solution-input"),
                          lambda:page.locator(".paper-global-solution-input").fill("2"))
                page.locator(".paper-global-solution-input").press("Tab")
                cap.hold_until(34)
                cap.click(page.locator('button[onclick="savePaperToDb()"]'))
                page.wait_for_timeout(1500)
                cap.hold_until(36)
                with page.expect_response("**/api/paper/export/pdf",timeout=180000) as pending:
                    cap.click(page.locator('button[onclick="exportPaperPdf(\\\'paper\\\')"]'))
                response=pending.value
                if not response.ok or "application/pdf" not in response.headers.get("content-type",""):
                    raise RuntimeError("PDF export failed: "+response.text()[:1000])
                (record.ASSETS/"exported-paper.pdf").write_bytes(response.body())
                doc=pymupdf.open(record.ASSETS/"exported-paper.pdf")
                doc[0].get_pixmap(matrix=pymupdf.Matrix(2,2)).save(record.ASSETS/"exported-page.png")
                doc.close()
                cap.hold_until(40)
                cap.click(page.locator("#appNavDashboard"))
                cap.hold_until(43)
                cap.shot("dashboard")
                cap.finish()
                (record.WORK/"browser-errors.json").write_text(json.dumps(errors,ensure_ascii=False),encoding="utf-8")
                assert not errors,errors
                if not inspect:page.clock.resume()
                page.get_by_role("button",name="关闭题库",exact=True).click()
                browser.close()
            server.wait(timeout=20)
            if not inspect:
                listing=record.WORK/"concat.txt"
                listing.write_text("file '"+(session/"upload.mp4").as_posix()+"'\nfile '"+(record.WORK/"continuation.mp4").as_posix()+"'\n",encoding="utf-8")
                subprocess.run([str(record.FFBIN/"ffmpeg.exe"),"-y","-loglevel","error","-f","concat","-safe","0","-i",str(listing),"-c","copy",str(record.ASSETS/"operations.mp4")],check=True)
                clicks=json.loads((session/"upload.clicks.json").read_text())+cap.events
                (record.ASSETS/"clicks.json").write_text(json.dumps(clicks),encoding="utf-8")
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=20)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session",required=True)
    parser.add_argument("--inspect",action="store_true")
    args=parser.parse_args()
    run(args.session,args.inspect)
