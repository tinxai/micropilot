"""Generates index.html + compositions/*.html from the scene list below (real app screenshots in assets/shots)."""
import json, textwrap
VW, VH = 1720, 730
SC = [
 dict(id="s1", dur=8, kind="title"),
 dict(id="s0", dur=9, head="First launch: a 4-step guide", sub="Pick a scenario, watch the agents, decide, check the proof.", shot="n0", h=705,
      views=[(0.0,None)], chips=[(0.6,4.2,"Everything runs locally on a simulated microscope"),(4.4,8.6,"Reopen this guide any time with the ? button")]),
 dict(id="s2", dur=16, head="One screen, four zones", sub="Everything the agents do is visible here, live.", shot="n1", h=705,
      views=[(0.0,None),(1.6,[0,50,302,430]),(4.6,[302,50,874,436]),(7.6,[1176,45,392,440]),(10.6,[0,488,1568,217]),(13.6,None)],
      chips=[(0.4,1.5,"Plan · chat · demos · approvals · controls"),(1.8,4.5,"1  LEFT: experiment plan and chat with the agents"),(4.8,7.5,"2  CENTER: viewer, evidence overlays, sample map"),
             (7.8,10.5,"3  RIGHT: agent status, decisions, timeline, claims"),(10.8,13.5,"4  BOTTOM: instrument, plots, history, audit, report"),(13.8,15.6,"Pause and Stop are always one click away")]),
 dict(id="s3", dur=11, head="Start an experiment", sub="Click a scenario, or type an objective in plain language.", shot="n1", h=705,
      views=[(0.0,None),(0.8,[0,130,302,190]),(5.0,[1000,0,568,45])],
      rings=[(1.2,[8,150,285,170]),(5.3,[1005,8,335,30])],
      chips=[(1.2,4.8,"A  Blurry image   B  Scan & investigate   C  Clearest image   D  Exposure sweep"),(5.3,10.6,"Choose an execution mode, and use Pause or Stop at any time")]),
 dict(id="s4", dur=16, head="The agents propose. Nothing runs unseen.", sub="Flagship demo: “Acquire the clearest possible image.”", shot="n2", h=705,
      views=[(0.0,None),(1.2,[1180,190,385,295]),(8.0,[549,95,380,380])],
      rings=[(8.3,[766,206,50,52])],
      chips=[(1.6,4.8,"The Optimizer wants illumination 4% → 90%, citing low SNR in ROI-001"),(4.9,7.8,"Every proposal shows evidence, a labelled prediction and the risks"),(8.4,12.0,"The highlighted region is exactly what the evidence refers to"),(12.2,15.6,"Safety gateway verdict: BLOCKED before execution")]),
 dict(id="s5", dur=14, head="Hard limits no AI can override", sub="Deterministic checks run in the backend, independent of any LLM.", shot="n2", h=705,
      views=[(0.0,[1180,190,385,295]),(1.0,[1180,330,385,155])],
      rings=[],
      chips=[(1.4,5.5,"Projected dose for the plan exceeds budget minus reserve"),(5.7,9.5,"Approve is refused for a blocked action; the instrument is untouched"),(9.7,13.6,"You can Reject, Request a safer alternative, or Modify the value")]),
 dict(id="s6", dur=14, head="The plan adapts, and says why", sub="Planner and Optimizer revise the strategy after the block.", shot="n3", h=705,
      views=[(0.0,None),(1.0,[0,140,302,95]),(6.0,[0,225,302,85]),(9.0,[1180,190,385,295])],
      rings=[(1.3,[8,148,285,80]),(6.2,[0,232,302,70])],
      chips=[(1.3,5.6,"Plan v2: step S5 marked blocked, a safer 38% step added"),(6.2,8.8,"The safer step is medium risk, so it waits for your approval"),(9.2,13.6,"Approve, Reject or Modify, here or in the decision panel")]),
 dict(id="s7", dur=14, head="Verify with a before / after slider", sub="Same field, same sample, new settings.", shot="n4", h=705,
      views=[(0.0,None),(1.0,[558,112,362,362]),(8.0,[1180,190,385,295])],
      rings=[],
      chips=[(1.3,5.2,"Drag the slider: IMG-001 (baseline) vs IMG-002 (safer settings)"),(5.4,7.8,"Contrast SNR 6.1 → 37.8, saturation stays at 0%"),(8.2,13.6,"The unsafe 90% change never executed; the audit log proves it")]),
 dict(id="s8", dur=12, head="Every claim links to its evidence", sub="Observation · hypothesis · prediction · measurement · confirmed finding.", shot="n6", h=705,
      views=[(0.0,None),(0.9,[1180,90,385,395])],
      rings=[],
      chips=[(1.2,4.4,"Click a claim to highlight its regions and images"),(4.6,8.0,"Uncertainty is measured (replicate SNR differs by 0.32) or labelled qualitative"),(8.2,11.6,"Unsupported claims are downgraded to hypotheses")]),
 dict(id="s9", dur=10, head="Replay exactly what happened", sub="Timeline and audit log.", shot="n5", h=705,
      views=[(0.0,None),(0.9,[1180,130,385,355])],
      rings=[],
      chips=[(1.2,5.0,"Expand any event: inputs, evidence, tool call, result, safety decision"),(5.2,9.6,"The audit log is hash-chained and append-only")]),
 dict(id="s10", dur=14, kind="intervene"),
 dict(id="s11", dur=10, head="Scenario D: how does exposure change quality?", sub="A controlled one-parameter sweep, with plots.", shot="n7", h=705,
      views=[(0.0,None),(0.9,[0,520,785,185]),(5.0,[785,520,783,185])],
      rings=[],
      chips=[(1.2,4.4,"Only exposure varies; a repeat of the first setting measures drift"),(4.6,9.6,"Brightness, noise/SNR, saturation and time; click a point to open that frame")]),
 dict(id="s12", dur=11, head="Scenario B: scan, find outliers, verify", sub="Unusual structures are defined by measurement, not by eye.", shot="n8", h=705,
      views=[(0.0,None),(0.9,[549,95,380,380]),(6.0,[1180,90,385,300])],
      rings=[],
      chips=[(1.2,5.6,"Flagged by robust z-scores, then re-measured at 40× on the candidate"),(6.2,10.6,"Reproduced → “confirmed finding”. Never a diagnosis.")]),
 dict(id="s13", dur=8, kind="outro"),
]
t0=0
for s in SC: s["start"]=t0; t0+=s["dur"]
TOTAL=t0

COMMON_CSS = """
#root{position:absolute;inset:0;font-family:'Inter',sans-serif;color:#e6edf3;overflow:hidden}
.head{position:absolute;left:100px;top:104px;font-size:54px;font-weight:700;letter-spacing:-0.02em;line-height:1.05;white-space:nowrap}
.sub{position:absolute;left:100px;top:170px;font-size:28px;color:#8b98a8;white-space:nowrap}
.vp{position:absolute;left:100px;top:232px;width:1720px;height:730px;overflow:hidden;border-radius:16px;border:1px solid #2a3544;background:#070a0e;box-shadow:0 30px 80px rgba(0,0,0,.6),0 0 0 1px rgba(34,211,238,.08)}
.zoom{position:absolute;left:0;top:0;transform-origin:0 0}
.zoom img{display:block}
.ring{position:absolute;border:3px solid #22d3ee;border-radius:8px;box-shadow:0 0 18px rgba(34,211,238,.7);opacity:0}
.chipw{position:absolute;left:40px;bottom:34px}
.chip{display:inline-block;max-width:1380px;padding:16px 26px;font-size:32px;font-weight:600;line-height:1.25;background:rgba(7,10,14,.92);border:1px solid #22d3ee66;border-left:6px solid #22d3ee;border-radius:12px;color:#fff;opacity:0}
.bar{position:absolute;left:100px;top:104px;width:6px;height:50px;background:#22d3ee;border-radius:3px;display:none}
"""

def scene_html(s):
    sid=s["id"]; dur=s["dur"]
    if s.get("kind")=="title":
        body=f'''<div id="{sid}-bg" style="position:absolute;inset:0;background:radial-gradient(1200px 700px at 70% 40%,rgba(34,211,238,.16),transparent 60%)"></div>
<div id="{sid}-ring" style="position:absolute;left:1180px;top:240px;width:520px;height:520px;border-radius:50%;border:2px solid rgba(34,211,238,.5)"></div>
<div id="{sid}-dot" style="position:absolute;left:1380px;top:440px;width:120px;height:120px;border-radius:50%;background:#22d3ee"></div>
<div id="{sid}-t" style="position:absolute;left:120px;top:330px;font-size:150px;font-weight:900;letter-spacing:-0.04em">Micro<span style="color:#22d3ee">Pilot</span></div>
<div id="{sid}-s" style="position:absolute;left:124px;top:520px;font-size:44px;font-weight:600;line-height:1.25;width:1000px">AI agents run the microscope.<br>You stay in control.</div>
<div id="{sid}-g" style="position:absolute;left:124px;top:700px;font-size:28px;color:#8b98a8">A 2½-minute walkthrough · simulated instrument · demo mode</div>'''
        js=f'''tl.fromTo("#{sid}-t",{{opacity:.4,y:30}},{{opacity:1,y:0,duration:.9,ease:"power3.out"}},0);
tl.fromTo("#{sid}-s",{{opacity:0,y:24}},{{opacity:1,y:0,duration:.8,ease:"power3.out"}},1.2);
tl.fromTo("#{sid}-g",{{opacity:0}},{{opacity:1,duration:.8}},2.4);
tl.fromTo("#{sid}-ring",{{scale:.6,opacity:.4}},{{scale:1,opacity:1,duration:1.2,ease:"power2.out"}},0);
tl.fromTo("#{sid}-dot",{{scale:0}},{{scale:1,duration:.8,ease:"back.out(2)"}},.9);
tl.to("#{sid}-ring",{{scale:1.08,duration:3,ease:"sine.inOut",yoyo:true,repeat:1}},2);'''
    elif s.get("kind")=="intervene":
        lines=["Do not increase illumination.","Use a lower exposure.","Investigate the region on the left instead.","Skip segmentation and acquire another image.","Stop the experiment and explain the findings so far."]
        rows="".join(f'<div id="{sid}-l{i}" style="position:absolute;left:0;top:{i*92}px;padding:18px 30px;font-size:34px;font-weight:600;background:rgba(34,211,238,.13);border:1px solid #22d3ee55;border-radius:30px 30px 30px 6px;opacity:0">{t}</div>' for i,t in enumerate(lines))
        body=f'''<div class="head" id="{sid}-h">Redirect it in plain language, any time</div>
<div class="sub" id="{sid}-sb">The planner re-evaluates the remaining plan; the gateway enforces constraints independently.</div>
<div style="position:absolute;left:100px;top:290px;width:1000px;height:520px">{rows}</div>
<div id="{sid}-ctl" style="position:absolute;left:1190px;top:290px;width:630px;opacity:0">
<div style="font-size:28px;letter-spacing:.14em;color:#8b98a8;font-weight:700;margin-bottom:18px">ALWAYS AVAILABLE</div>
<div style="font-size:34px;font-weight:600;line-height:1.6">Pause · Resume · Stop<br>Approve · Reject · Modify<br>Request safer alternative<br>Manual microscope control<br>ROI selection</div>
<div style="margin-top:22px;font-size:28px;color:#8b98a8">Manual commands still pass the safety gateway.</div></div>'''
        js=f'''tl.fromTo("#{sid}-h",{{opacity:0,y:20}},{{opacity:1,y:0,duration:.6}},.2);tl.fromTo("#{sid}-sb",{{opacity:0}},{{opacity:1,duration:.6}},.5);
'''+"".join(f'tl.fromTo("#{sid}-l{i}",{{opacity:0,x:-30}},{{opacity:1,x:0,duration:.5,ease:"power2.out"}},{1.0+i*1.7});' for i in range(5))+f'''
tl.fromTo("#{sid}-ctl",{{opacity:0,x:30}},{{opacity:1,x:0,duration:.7}},9.4);'''
    elif s.get("kind")=="outro":
        body=f'''<div class="head" id="{sid}-h" style="top:150px;font-size:80px">Try it in two minutes</div>
<div id="{sid}-c" style="position:absolute;left:100px;top:300px;padding:28px 40px;font-family:'JetBrains Mono',monospace;font-size:44px;background:#0f141b;border:1px solid #2a3544;border-radius:14px;opacity:0"><span style="color:#8b98a8">$</span> ./start.sh <span style="color:#8b98a8"># → http://localhost:8000</span></div>
<div id="{sid}-l" style="position:absolute;left:100px;top:470px;font-size:34px;line-height:1.7;opacity:0">① Click scenario <b style="color:#22d3ee">C</b> — watch the unsafe action get blocked<br>② Approve the safer alternative, then open the <b style="color:#22d3ee">Claims</b> tab<br>③ Type “Do not increase illumination.” mid-run<br>④ Docs: <span style="font-family:'JetBrains Mono',monospace;font-size:28px">README.md · docs/DEMO.md · docs/ARCHITECTURE.md</span></div>
<div id="{sid}-f" style="position:absolute;left:100px;top:880px;font-size:28px;color:#8b98a8;opacity:0">Simulated instrument and sample · deterministic demo mode (no API key) · 39 automated tests</div>'''
        js=f'''tl.fromTo("#{sid}-h",{{opacity:0,y:20}},{{opacity:1,y:0,duration:.7}},.2);tl.fromTo("#{sid}-c",{{opacity:0,y:20}},{{opacity:1,y:0,duration:.7}},1);
tl.fromTo("#{sid}-l",{{opacity:0}},{{opacity:1,duration:.8}},2.2);tl.fromTo("#{sid}-f",{{opacity:0}},{{opacity:1,duration:.8}},3.6);'''
    else:
        h=s["h"]; dh=VH; dw=round(VH/h*1568)
        dw=min(dw,VW:=1720) if False else min(dw,1720); dh=round(dw*h/1568); sc=dw/1568; off=(1720-dw)/2
        rings="".join(f'<div class="ring" id="{sid}-r{i}" style="left:{r[0]*sc:.1f}px;top:{r[1]*sc:.1f}px;width:{r[2]*sc:.1f}px;height:{r[3]*sc:.1f}px"></div>' for i,(t,r) in enumerate(s.get("rings",[])))
        chips="".join(f'<div class="chipw clip" id="{sid}-cw{i}" data-start="{a}" data-duration="{b-a:.2f}"><div class="chip" id="{sid}-c{i}">{t}</div></div>' for i,(a,b,t) in enumerate(s["chips"]))
        body=f'''<div class="head clip" id="{sid}-h" data-start="0.1" data-duration="{dur-0.3:.2f}">{s["head"]}</div>
<div class="sub clip" id="{sid}-sb" data-start="0.1" data-duration="{dur-0.3:.2f}">{s["sub"]}</div>
<div class="vp clip" id="{sid}-vp" data-start="0" data-duration="{dur}">
 <div class="zoom" id="{sid}-z" style="width:{dw}px;height:{dh}px"><img src="assets/shots/{s['shot']}.jpg" style="width:{dw}px;height:{dh}px">{rings}</div>
 {chips}
</div>'''
        js=f'tl.fromTo("#{sid}-h",{{opacity:0,y:18}},{{opacity:1,y:0,duration:.6,ease:"power3.out"}},.1);tl.fromTo("#{sid}-sb",{{opacity:0}},{{opacity:1,duration:.6}},.3);\n'
        js+=f'tl.set("#{sid}-z",{{x:{off},y:0,scale:1,transformOrigin:"0 0"}},0);\n'
        cur=(off,0,1)
        for (t,reg) in s["views"]:
            if reg is None: x,y,k=off,0,1
            else:
                rw,rh=reg[2]*sc,reg[3]*sc; k=min(1720/rw,(VH-140)/rh)*0.9; k=max(1.0,min(k,2.4))
                cx,cy=(reg[0]+reg[2]/2)*sc,(reg[1]+reg[3]/2)*sc
                x,y=1720/2-cx*k,(VH-120)/2-cy*k
                x=min(0,max(1720-dw*k,x)) if dw*k>1720 else x; y=min(0,max(VH-dh*k,y)) if dh*k>VH else y
            if t==0: js+=f'tl.set("#{sid}-z",{{x:{x:.1f},y:{y:.1f},scale:{k:.3f}}},0);\n'
            else: js+=f'tl.to("#{sid}-z",{{x:{x:.1f},y:{y:.1f},scale:{k:.3f},duration:1.4,ease:"power2.inOut"}},{t});\n'
        for i,(t,r) in enumerate(s.get("rings",[])):
            nxt=next((c[1] for c in s["chips"] if c[0]>=t-0.5),t+3)
            js+=f'tl.fromTo("#{sid}-r{i}",{{opacity:0}},{{opacity:1,duration:.4}},{t});tl.to("#{sid}-r{i}",{{opacity:0,duration:.4}},{nxt-0.4:.2f});\n'
        for i,(a,b,t) in enumerate(s["chips"]):
            js+=f'tl.fromTo("#{sid}-c{i}",{{opacity:0,y:16}},{{opacity:1,y:0,duration:.4,ease:"power2.out"}},{a});tl.to("#{sid}-c{i}",{{opacity:0,duration:.3}},{b-0.3:.2f});\n'
    js+=f'tl.to("#{sid}-root-fade",{{opacity:0}},{dur-0.4});' if False else ''
    return f'''<template>
<style>{COMMON_CSS}</style>
<div id="root" data-composition-id="{sid}" data-width="1920" data-height="1080">
{body}
</div>
<script>
const tl=gsap.timeline({{paused:true}});
{js}
window.__timelines["{sid}"]=tl;
</script>
</template>'''

hosts=""
for i,s in enumerate(SC):
    open(f"compositions/{s['id']}.html","w").write(scene_html(s))
    hosts+=f'  <div id="{s["id"]}" data-composition-id="{s["id"]}" data-composition-src="compositions/{s["id"]}.html" data-start="{s["start"]}" data-duration="{s["dur"]}" data-track-index="1" data-track-kind="graphics" data-width="1920" data-height="1080"></div>\n'
index=f'''<!doctype html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=1920, height=1080">
<script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
<style>*{{margin:0;padding:0;box-sizing:border-box}}html,body{{width:1920px;height:1080px;overflow:hidden;background:#0a0d12}}
#bg{{position:absolute;left:0;top:0;width:1920px;height:1080px;background:linear-gradient(180deg,#0a0d12,#0d131b)}}</style>
</head>
<body>
<div id="root" data-composition-id="main" data-start="0" data-duration="{TOTAL}" data-width="1920" data-height="1080">
  <div id="bg"></div>
{hosts}  <audio id="bgm" src="assets/audio/bed.mp3" data-start="0" data-duration="{TOTAL}" data-track-index="3" data-volume="0.5" data-fade-in="2" data-fade-out="4"></audio>
</div>
<script>window.__timelines=window.__timelines||{{}};const m=gsap.timeline({{paused:true}});window.__timelines["main"]=m;</script>
</body></html>'''
open("index.html","w").write(index)
print("total",TOTAL)
