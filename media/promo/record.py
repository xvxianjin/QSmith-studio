"""Reproduce the promo against an isolated app copy; never reads production data.

Run with the repository venv Python. --inspect makes only diagnostic screenshots.
Frames are sampled offline at 60 Hz, without duplication or optical interpolation.
Temporary app data/logs live under .工作区/promo-record-<timestamp>.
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

from playwright.sync_api import sync_playwright
import pymupdf

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
WORK = REPO / ".工作区" / ("promo-record-" + time.strftime("%Y%m%d-%H%M%S"))
APP = WORK / "app"
ASSETS = HERE / "assets"
FFBIN = Path(os.environ["LOCALAPPDATA"]) / "Programs/FFmpeg/ffmpeg-8.1.1-essentials_build/bin"


def prepare(synthetic=True):
    if APP.exists():
        raise RuntimeError(f"Isolated app already exists: {APP}. Start a new run.")
    APP.mkdir(parents=True)
    for name in ("main.py", "requirements.txt"):
        shutil.copy2(REPO / name, APP / name)
    for name in ("qsmith", "scripts", "static", "templates"):
        shutil.copytree(REPO / name, APP / name, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "uploads", "test_uploads", ".env*", "*.db*", "*.sqlite*"))
    # The bundled class hard-codes a mathematics footer; this physics-only demo
    # overrides it in the disposable copy, leaving the product source untouched.
    template = APP / "templates/exam-zh/exam-zh.cls"
    template.write_text(template.read_text(encoding="utf-8").replace(
        "foot-content = {数学试题第;页（共;页）}",
        "foot-content = {物理试题第;页（共;页）}"), encoding="utf-8")
    ASSETS.mkdir(exist_ok=True)
    if not synthetic:
        return
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_font(fontname="china-s")
    page.insert_text((45, 65), "QSmith Studio · 力学专题练习", fontname="china-s", fontsize=22)
    for y, text in [(105, "合成演示试卷 · 不含真实考试资料"),
                    (175, "1. 物体从静止开始，以 2 m/s² 匀加速运动，求 3 s 内的位移。"),
                    (280, "2. 光滑水平面上，2 kg 物体受 6 N 水平恒力，求加速度。"),
                    (385, "3. 物体从 5 m 高处由静止下落，忽略空气阻力，取 g=10 m/s²。"),
                    (415, "   求物体落地前瞬间的速度大小。")]:
        page.insert_text((45, y), text, fontname="china-s", fontsize=13)
    page.draw_line((70, 650), (280, 650), color=(.25, .28, .75), width=1)
    page.draw_rect((120, 590, 200, 650), color=(.3,.27,.9), fill=(.92,.92,1), width=2)
    page.draw_line((200, 620), (300, 620), color=(.3,.27,.9), width=2)
    page.draw_polyline([(290,614),(300,620),(290,626)], color=(.3,.27,.9), width=2)
    page.insert_text((228,605), "F = 6 N", fontsize=15)
    page.insert_text((132,625), "2 kg", fontsize=15)
    doc.save(ASSETS / "demo-physics.pdf")
    page.get_pixmap(matrix=pymupdf.Matrix(2,2)).save(ASSETS / "demo-source.png")
    doc.close()


class Capture:
    def __init__(self, page, inspect, output=None):
        self.page, self.inspect, self.frame = page, inspect, 0
        self.xy = (160, 850)
        self.proc = None
        self.events = []
        self.output = Path(output) if output else ASSETS / "operations.mp4"
        if not inspect:
            self.proc = subprocess.Popen([
                str(FFBIN / "ffmpeg.exe"), "-y", "-loglevel", "error",
                "-f", "image2pipe", "-vcodec", "mjpeg", "-framerate", "60", "-i", "-",
                "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "17",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                str(self.output)], stdin=subprocess.PIPE)
        page.add_style_tag(content="""
          * { scrollbar-width:none!important; cursor:none!important; }
          *::-webkit-scrollbar { display:none!important; }
          #promoCursor {position:fixed;width:28px;height:36px;z-index:2147483647;
            pointer-events:none;left:0;top:0;filter:drop-shadow(0 2px 3px #0007);}
          #promoRing {position:fixed;width:64px;height:64px;border:3px solid #4f46e5;
            border-radius:50%;z-index:2147483646;pointer-events:none;opacity:0;}
        """)
        page.evaluate("""() => {
          let c=document.createElement('div');c.id='promoCursor';
          c.innerHTML='<svg viewBox="0 0 28 36"><path d="M2 2L24 21L14 22L10 32Z" fill="white" stroke="#172033" stroke-width="2"/></svg>';
          document.body.append(c);
          let r=document.createElement('div');r.id='promoRing';document.body.append(r);
        }""")

    def frames(self, count, target=None, click=False):
        start = self.xy
        for i in range(count):
            u = (i+1)/count
            smooth = u*u*(3-2*u)
            xy = tuple(start[j]+(target[j]-start[j])*smooth for j in (0,1)) if target else self.xy
            self.page.evaluate("""([x,y,u,click])=>{
              document.getElementById('promoCursor').style.transform=`translate(${x}px,${y}px)`;
              let r=document.getElementById('promoRing');
              r.style.left=(x-32)+'px';r.style.top=(y-32)+'px';
              r.style.transform=`scale(${.35+u*.8})`;r.style.opacity=click?1-u:0;
            }""", [*xy, u, click])
            if self.inspect:
                self.frame += count
                break
            self.page.clock.run_for(1000/60)
            self.proc.stdin.write(self.page.screenshot(type="jpeg", quality=92, animations="allow"))
            self.frame += 1
        if target:
            self.xy = target

    def hold_until(self, seconds):
        remaining = round(seconds*60)-self.frame
        if remaining < 0:
            raise ValueError(f"Shot exceeded {seconds}: {self.frame/60}")
        if remaining:
            self.frames(remaining)
        print(f"timeline {self.frame/60:.2f}s", flush=True)

    def click(self, locator, action=None):
        locator.scroll_into_view_if_needed()
        b = locator.bounding_box()
        self.frames(26, (b["x"]+b["width"]/2, b["y"]+b["height"]/2))
        self.page.mouse.move(*self.xy)
        if action:
            action()
        else:
            locator.click()
        self.events.append(round(self.frame/60, 3))
        self.frames(18, click=True)

    def shot(self, name):
        self.page.screenshot(path=str(WORK / f"{name}.png"))

    def finish(self):
        if self.proc:
            self.proc.stdin.close()
            if self.proc.wait() != 0:
                raise RuntimeError("Video encoding failed")
        self.output.with_suffix(".clicks.json").write_text(json.dumps(self.events), encoding="utf-8")
        if self.output == ASSETS / "operations.mp4":
            (ASSETS / "clicks.json").write_text(json.dumps(self.events), encoding="utf-8")


def run(inspect=False):
    prepare()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = {k:v for k,v in os.environ.items()
           if not any(s in k.upper() for s in ("API_KEY", "API_TOKEN", "PYTHONPATH"))}
    env.update(PYTHONUTF8="1", QSMITH_NO_BROWSER="1", QSMITH_NO_PAUSE="1")
    env["PATH"] = str(FFBIN)+os.pathsep+env.get("PATH","")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with (WORK / "server.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen([sys.executable, "-B", "-m", "uvicorn", "main:app",
                                   "--host", "127.0.0.1", "--port", str(port)],
                                  cwd=APP, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(200):
                try:
                    with opener.open(url+"/healthz", timeout=1) as response:
                        if json.load(response).get("ready"):
                            break
                except OSError:
                    time.sleep(.15)
            else:
                raise RuntimeError((WORK/"server.log").read_text(encoding="utf-8")[-5000:])
            with opener.open(url+"/api/version") as response:
                (WORK/"version.json").write_bytes(response.read())
            with sync_playwright() as driver:
                browser = driver.chromium.launch(headless=True)
                context = browser.new_context(viewport={"width":1920,"height":1080},
                                              device_scale_factor=1, locale="zh-CN", color_scheme="light")
                context.route("**/*", lambda route: route.continue_()
                              if route.request.url.startswith((url, "data:", "blob:"))
                              else route.abort())
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("dialog", lambda d: d.accept())
                page.goto(url, wait_until="networkidle")
                page.wait_for_function("window.QSmithCourse?.active?.writable === true")
                page.locator("#appCourseSelect").select_option("cn_hs_physics")
                page.wait_for_function("window.QSmithCourse.active?.courseId === 'cn_hs_physics'")
                page.evaluate("""()=>Object.assign(PaperStore.meta, {
                    title:'力学专题练习', subtitle:'合成演示 · 高中物理',
                    paper_type:'quiz', subject_label:'物理', show_notice:false,
                    show_secret:false, solution_space_default:'1.0'
                })""")
                page.locator("#appNavImport").click()
                page.locator("#importPaperTitle").fill("力学专题练习 · 合成演示")
                cap = Capture(page, inspect)
                # Offline sampling excludes unpredictable I/O waits from the timeline.
                if not inspect:
                    page.clock.install()
                cap.hold_until(1)
                cap.click(page.locator("#texDropzone"),
                          lambda: page.locator("#texFileInput").set_input_files(ASSETS/"demo-physics.pdf"))
                cap.hold_until(3)
                cap.shot("01-upload")
                cap.hold_until(8)
                # Reproduce a prepared parsing result; no model request is made.
                questions = [{
                    "content": content, "answer_markdown": answer,
                    "question_type":"detailed_answer", "difficulty":"normal",
                    "source":"力学专题练习 · 合成演示", "exam_type":"practice",
                    "category_compulsory":"", "category_chapter":"",
                    "category_knowledge":"", "sub_knowledge":[],
                } for content, answer in [
                    (r"物体从静止开始做匀加速直线运动，加速度 $a=2\,\mathrm{m/s^2}$。求物体在 $3\,\mathrm{s}$ 内的位移。",
                     r"由 $s=\frac12at^2$，得 $s=\frac12\times2\times3^2=9\,\mathrm{m}$。"),
                    (r"质量 $m=2\,\mathrm{kg}$ 的物体放在光滑水平面上，受到水平恒力 $F=6\,\mathrm{N}$。求物体的加速度。",
                     r"由牛顿第二定律 $F=ma$，得 $a=F/m=3\,\mathrm{m/s^2}$，方向与水平恒力相同。"),
                    (r"物体从距地面 $h=5\,\mathrm{m}$ 高处由静止下落，忽略空气阻力，取 $g=10\,\mathrm{m/s^2}$。求物体落地前瞬间的速度大小。",
                     r"由机械能守恒 $mgh=\frac12mv^2$，得 $v=\sqrt{2gh}=10\,\mathrm{m/s}$。")]]
                page.evaluate("""qs=>{
                    replaceParsedQuestions(qs);renderParsedQuestionsList(parsedQuestionsData);
                    document.getElementById('importPlaceholder').classList.add('hidden');
                    document.getElementById('parsedQuestionsWrapper').classList.remove('hidden');
                }""", questions)
                for i in range(3):
                    card = page.locator(f"#parsed-card-{i}")
                    book = "必修第二册" if i == 2 else "必修第一册"
                    chapter = ["匀变速直线运动的研究","运动和力的关系","机械能守恒定律"][i]
                    for selector, text in [(".card-compulsory",book),(".card-chapter",chapter)]:
                        option = card.locator(selector+" option").filter(has_text=text).first
                        card.locator(selector).select_option(option.get_attribute("value"))
                page.locator("#parsed-card-0").scroll_into_view_if_needed()
                cap.hold_until(10)
                cap.shot("03-review")
                cap.hold_until(12)
                for i in range(3):
                    cap.click(page.locator(f"#parsed-card-{i} .card-save-btn"))
                    page.wait_for_function("i=>parsedQuestionsData[i].saved === true", arg=i)
                cap.hold_until(16)
                cap.click(page.locator("#appNavBank"))
                page.locator("#searchInput").fill("物体")
                page.wait_for_timeout(700)
                cap.shot("05-bank")
                cap.hold_until(21)
                cap.click(page.locator("#appNavPaper"))
                page.wait_for_timeout(400)
                cap.hold_until(25)
                for i in range(3):
                    cap.click(page.locator("button.paper-cart-action").filter(has_text="加入试卷").first)
                    page.wait_for_function("n=>window.PaperStore.cart.length === n", arg=i+1)
                cap.hold_until(31)
                cap.shot("07-paper")
                cap.click(page.locator(".paper-global-solution-input"),
                          lambda: page.locator(".paper-global-solution-input").fill("3"))
                page.locator(".paper-global-solution-input").press("Tab")
                cap.hold_until(34)
                cap.shot("08-before-save")
                cap.click(page.locator('button[onclick="savePaperToDb()"]'))
                cap.hold_until(36)
                cap.shot("08-layout")
                with page.expect_response("**/api/paper/export/pdf", timeout=180000) as pending:
                    cap.click(page.locator('button[onclick="exportPaperPdf(\\\'paper\\\')"]'))
                response = pending.value
                if response.ok and "application/pdf" in response.headers.get("content-type",""):
                    (ASSETS/"exported-paper.pdf").write_bytes(response.body())
                    exported = pymupdf.open(ASSETS/"exported-paper.pdf")
                    exported[0].get_pixmap(matrix=pymupdf.Matrix(2,2)).save(ASSETS/"exported-page.png")
                    exported.close()
                else:
                    raise RuntimeError("Real PDF export failed: "+response.text()[:1800])
                cap.hold_until(40)
                cap.click(page.locator("#appNavDashboard"))
                cap.hold_until(43)
                cap.shot("10-dashboard")
                cap.finish()
                (WORK/"browser-errors.json").write_text(json.dumps(errors,ensure_ascii=False),encoding="utf-8")
                assert not errors, errors
                if not inspect:
                    page.clock.resume()
                page.get_by_role("button",name="关闭题库",exact=True).click()
                browser.close()
            server.wait(timeout=20)
        finally:
            if server.poll() is None:
                # Only the isolated child created above, never another user's service.
                server.terminate()
                server.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inspect", action="store_true")
    args = parser.parse_args()
    run(args.inspect)
