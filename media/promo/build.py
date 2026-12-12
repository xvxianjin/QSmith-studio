"""Build editable HyperFrames scenes and original instrumental audio.

Run after record_real.py with a Python environment providing numpy. This generator owns index.html,
compositions/*.html and assets/soundtrack.wav; edit this file for reproducible changes.
The local Miniforge Python provides numpy; the application venv need not install it.
"""
from pathlib import Path
import json
import wave
import numpy as np

ROOT = Path(__file__).resolve().parent
SCENES = ROOT / "compositions"
SCENES.mkdir(exist_ok=True)
FONT = """@font-face{font-family:Promo;src:url('assets/fonts/NotoSansCJKsc-Regular.otf')}
*{box-sizing:border-box} #root{position:absolute;inset:0;font-family:Promo;color:#0f172a}
.label{position:absolute;left:192px;top:116px;background:#fff;padding:14px 26px;
border-left:6px solid #4f46e5;font-size:32px;box-shadow:0 4px 20px #0f172a12}
"""
BEATS = [
    (0,3,"intro","QSmith Studio","一份物理试卷，从导入到交付"),
    (3,5,"input","01 / 导入试卷","实际上传重庆 2025 物理真题，解析前 2 页"),
    (8,4,"review","02 / 逐题核对","无人机、绝热气袋、轻轨汽车"),
    (12,4,"save","03 / 确认入库","对照原卷核对题干、图示与选项，再入库"),
    (16,5,"bank","04 / 查找题目","输入关键词，找回需要的物理题"),
    (21,4,"select","05 / 开始组卷","选取原卷前 3 题，组成真题精选"),
    (25,6,"paper","06 / 实时排版","依次加入前 3 题，A4 卷面同步呈现"),
    (31,5,"layout","07 / 调整卷面","调整解答留白，保存这份真题精选"),
    (36,4,"export","08 / 预览交付","导出真实 PDF，检查最终卷面"),
    (40,3,"home","一个本地工作台","导入、整理、组卷、交付"),
    (43,2,"end","QSmith Studio","开源 · 本地运行"),
]

hosts, caption_nodes, caption_motion = [], [], []
for start, duration, key, label, caption in BEATS:
    hosts.append(f'<div id="{key}" class="clip" data-composition-id="{key}" '
                 f'data-composition-src="compositions/{key}.html" data-start="{start}" '
                 f'data-duration="{duration}" data-track-index="1" data-track-kind="graphics" '
                 'data-width="1920" data-height="1080"></div>')
    if key == "intro":
        body = """<div class="ground"></div><div class="title"><div class="eyebrow">真实来源 · 2025 年重庆高考物理（解析卷）</div>
          <h1 data-var-text="brand">QSmith Studio</h1><p>一份物理试卷<br>从导入到交付</p></div>"""
        style = """.ground{position:absolute;inset:0;background:#f8fafc}.title{position:absolute;left:192px;top:300px;background:#fff;padding:32px 46px;
          border-left:8px solid #4f46e5;box-shadow:0 4px 24px #0f172a18}
          .eyebrow{font-size:28px;color:#4f46e5}h1{font-size:64px;margin:10px 0}
          p{font-size:38px;margin:0;line-height:1.4}"""
        motion = "tl.fromTo('.title',{x:-32,opacity:0},{x:0,opacity:1,duration:.45,ease:'power3.out'},0);"
    elif key == "end":
        body = """<div class="ground"></div><div class="closing">
          <div class="rule"></div><h1 data-var-text="brand">QSmith Studio</h1>
          <p>开源 · 本地运行</p><div class="repo">github.com/xvxianjin/QSmith-studio</div></div>"""
        style = """.ground{position:absolute;inset:0;background:#f8fafc}.closing{position:absolute;
          left:192px;top:310px}.rule{width:112px;height:8px;background:#4f46e5}
          h1{font-size:108px;letter-spacing:-4px;margin:26px 0}p{font-size:40px;color:#4f46e5;margin:0 0 30px}
          .repo{font-size:34px;color:#475569}"""
        motion = "tl.fromTo('.rule',{scaleX:0,transformOrigin:'left'},{scaleX:1,duration:.3,ease:'power3.out'},0);"
    else:
        body = f'<div class="label">{label}</div>'
        style = ".label{left:192px;top:930px;padding:4px 16px;font-size:26px}"
        motion = "tl.fromTo('.label',{x:-20,opacity:0},{x:0,opacity:1,duration:.35,ease:'power3.out'},0);"
        if key in ("input","review"):
            body += '<div class="disclosure">实际 AI/OCR 解析 · 等待过程剪辑压缩</div>'
            style += ".disclosure{position:absolute;right:192px;top:934px;color:#4338ca;font-size:24px}"
        if key == "export":
            body += """<div id="pdf-reveal" class="clip" data-start="1.2" data-duration="2.8">
              <div class="pdf-ground"></div><div class="pdf-copy"><span>从编辑到成品</span>
              <h2>重庆高考物理<br>真题精选</h2><p>真实导出的 PDF<br>保留公式与原题配图</p></div>
              <img id="pdf-page" src="assets/exported-page.png" alt="实际导出的物理练习卷面"></div>"""
            style += """.label{z-index:2}.pdf-ground{position:absolute;inset:0;background:#eef2ff}.pdf-copy{position:absolute;left:220px;top:330px}
              .pdf-copy span{font-size:30px;color:#4f46e5}.pdf-copy h2{font-size:62px;margin:25px 0}
              .pdf-copy p{font-size:34px;line-height:1.8;color:#475569}
              #pdf-page{position:absolute;height:790px;width:auto;right:250px;top:110px;box-shadow:0 8px 30px #0f172a20}"""
            motion += "tl.fromTo('#pdf-page',{y:25,opacity:0},{y:0,opacity:1,duration:.45,ease:'power3.out'},1.2);"
    scene = f"""<template><style>{FONT}{style}</style>
<div id="root" data-composition-id="{key}" data-width="1920" data-height="1080" data-duration="{duration}">{body}</div>
<script>const tl=gsap.timeline({{paused:true}});{motion}
window.__timelines["{key}"]=tl;</script></template>"""
    (SCENES / f"{key}.html").write_text(scene, encoding="utf-8")
    if key not in ("intro","end"):
        caption_nodes.append(f'<div id="cap-{key}" class="clip" data-start="{start}" data-duration="{duration}">'
                             f'<div class="caption">{caption}</div></div>')
        caption_motion.append(f"tl.fromTo('#cap-{key} .caption',{{y:10,opacity:0}},"
                              f"{{y:0,opacity:1,duration:.25}}, {start});")

(SCENES/"captions.html").write_text(f"""<template><style>{FONT}
.caption{{position:absolute;left:192px;right:192px;top:984px;min-height:48px;display:flex;
align-items:center;justify-content:flex-start;color:#0f172a;font-size:32px;line-height:1.35;text-align:left}}
</style><div id="root" data-composition-id="captions" data-duration="45" data-width="1920" data-height="1080">
{''.join(caption_nodes)}</div><script>const tl=gsap.timeline({{paused:true}});
{''.join(caption_motion)}window.__timelines.captions=tl;</script></template>""",encoding="utf-8")
hosts.append('<div id="captions" class="clip" data-composition-id="captions" data-composition-src="compositions/captions.html" data-start="0" data-duration="45" data-track-index="2" data-track-kind="captions" data-width="1920" data-height="1080"></div>')

(ROOT/"index.html").write_text(f"""<!doctype html>
<html lang="zh-CN" data-composition-variables='[{{"id":"brand","type":"string","label":"产品名称","default":"QSmith Studio"}}]'>
<head><meta charset="utf-8"><script src="assets/gsap.min.js"></script><style>
*{{box-sizing:border-box}}html,body{{margin:0;width:1920px;height:1080px;overflow:hidden;background:#f8fafc}}
#root{{position:absolute;inset:0}}#footage{{position:absolute;left:192px;top:54px;width:1536px;height:864px;object-fit:contain}}
</style></head><body><div id="root" data-composition-id="main" data-start="0" data-duration="45"
data-width="1920" data-height="1080" data-fps="60">
<video id="footage" class="clip" data-start="0" data-duration="43" data-track-index="0" muted playsinline src="assets/operations.mp4"></video>
{''.join(hosts)}
<audio id="soundtrack" class="clip" data-start="0" data-duration="45" data-track-index="3" data-volume="1" src="assets/soundtrack.wav"></audio>
</div><script>const tl=gsap.timeline({{paused:true}});
window.__timelines.main=tl;</script></body></html>""", encoding="utf-8")

# Original, deterministic instrumental: soft plucks, bass, restrained percussion.
rate = 48000
audio = np.zeros(rate*45, dtype=np.float64)
rng = np.random.default_rng(761)
beat = 60/112
def add(at, sound, gain=1):
    start = round(at*rate)
    n = min(len(sound),len(audio)-start)
    if n > 0:
        audio[start:start+n] += sound[:n]*gain
def tone(hz, duration, decay):
    t=np.arange(round(rate*duration))/rate
    return (np.sin(2*np.pi*hz*t)+.22*np.sin(4*np.pi*hz*t))*np.exp(-t/decay)*np.minimum(t/.009,1)
chords = [(261.63,329.63,392),(220,261.63,329.63),(174.61,220,261.63),(196,246.94,293.66)]
for n in range(82):
    at=n*beat
    chord=chords[(n//8)%4]
    add(at,tone(chord[n%3]*2,.65,.19),.075)
    if n%2 == 0:
        add(at,tone(chord[0]/2,.7,.28),.10)
        t=np.arange(int(rate*.15))/rate
        add(at,np.sin(2*np.pi*(58*t+3*(1-np.exp(-t*30))))*np.exp(-t*32),.09)
    t=np.arange(int(rate*.055))/rate
    add(at+beat/2,rng.normal(0,1,len(t))*np.exp(-t*110),.013)
for at in json.loads((ROOT/"assets/clicks.json").read_text()):
    add(at,tone(1250,.08,.015),.12)
for at in (16,36,43):
    add(at,tone(659.25,.55,.18),.08)
    add(at+.12,tone(783.99,.65,.24),.08)
audio *= np.minimum(np.arange(len(audio))/(rate*.4),1)
audio *= np.minimum((len(audio)-np.arange(len(audio)))/(rate*1.3),1)
stereo=np.column_stack((audio,audio*.98))
with wave.open(str(ROOT/"assets/soundtrack.wav"),"wb") as output:
    output.setparams((2,2,rate,0,"NONE","not compressed"))
    output.writeframes((np.clip(stereo,-1,1)*32767).astype("<i2").tobytes())
print("Built 11 scenes, one caption track and 45-second original soundtrack.")
