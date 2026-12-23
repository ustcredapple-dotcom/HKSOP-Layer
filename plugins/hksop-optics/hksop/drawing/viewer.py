"""Portable, offline WebGL assembly preview. The packed display mesh is never CAD."""

import base64
import json
import math
import re
import sys
import zlib
from array import array


def _numbers(row, count):
    values = [float(x) for x in row]
    if len(values) != count or not all(math.isfinite(x) for x in values):
        raise ValueError("Expected a finite coordinate vector")
    return values


def _part(part):
    """Pack world-space vertices as normalized uint16 triples within each part's box."""
    vertices = array("d")
    for triangle in part["triangles"]:
        if len(triangle) != 3:
            raise ValueError("Expected triangle vertices")
        for point in triangle:
            vertices.extend(_numbers(point, 3))
    if not vertices:
        raise ValueError("Empty display mesh")
    low = [min(vertices[i::3]) for i in range(3)]
    span = [max(vertices[i::3]) - low[i] for i in range(3)]
    scale = [65535 / length if length else 0 for length in span]
    packed = array("H", (round((x - low[i % 3]) * scale[i % 3]) for i, x in enumerate(vertices)))
    if sys.byteorder != "little":
        packed.byteswap()
    color = part.get("color")
    if not isinstance(color, str) or not re.fullmatch("#[a-fA-F0-9]{6}", color):
        color = "#96aab8"
    return {
        **{k: str(part.get(k) or "") for k in ("id", "station", "title", "label")},
        "rgb": [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)],
        "lo": low,
        "span": span,
        "count": len(vertices) // 3,
        "mesh": base64.b64encode(zlib.compress(packed, 6)).decode("ascii"),
    }


def render(board, parts, beams, report) -> str:
    """Return a self-contained review sheet with no external assets or executable input."""
    state = report.get("state")
    data = {
        "size": _numbers(board["size_mm"], 3),
        "pitch": float(board["pitch_mm"]),
        "origin": _numbers(board["origin_mm"], 2),
        "diameter": float(board["hole_diameter_mm"]),
        "state": state if state in ("pass", "fail", "unknown") else "unknown",
        "parts": [_part(p) for p in parts],
        "beams": [
            [_numbers(b["start_mm"], 3), _numbers(b["end_mm"], 3), float(b["radius_mm"])]
            for b in beams
        ],
    }
    if report.get("world"):
        data["world"] = True
        lower = [min(p["lo"][i] for p in data["parts"]) for i in range(3)]
        upper = [max(p["lo"][i] + p["span"][i] for p in data["parts"]) for i in range(3)]
        data["size"] = [round(b - a, 3) or b - a for a, b in zip(lower, upper, strict=True)]
        data["missing"] = report.get("missing", {})
    if not data["parts"] or min(*data["size"], data["pitch"]) <= 0:
        raise ValueError("Expected a populated scene and positive board dimensions")
    if data["diameter"] < 0 or any(b[2] < 0 for b in data["beams"]):
        raise ValueError("Negative hole diameter or beam radius")
    # No input goes into an executable script, attribute, stylesheet or HTML fragment.
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    payload = payload.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    return _HTML.replace("SCENE_DATA", payload)


_HTML = r"""<!doctype html>
<html lang="zh-Hans"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'">
<title>HKSOP Layer · 3D</title>
<style>
*{box-sizing:border-box}
body{margin:0;height:100vh;height:100dvh;color:#173450;background:#f6f8fb;overflow:hidden;
font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;display:flex;flex-direction:column}
header,footer,nav,.row{display:flex;align-items:center;gap:12px}
header{padding:14px 22px;background:white;border-bottom:1px solid #dbe4eb}
.logo{font-weight:760;letter-spacing:1px}.logo b{color:#117890}
.title{border-left:1px solid #cedbe3;padding-left:15px;font-weight:540}
button{appearance:none;border:1px solid transparent;color:#38536a;font:inherit;
display:flex;align-items:center;justify-content:center;gap:7px;background:none;
padding:9px 12px;border-radius:9px;cursor:pointer;touch-action:manipulation}
button:hover{background:#eff5f8}button:focus-visible{outline:2px solid #117890}
button[aria-pressed=true]{color:#075f79;background:#e2f3f6;font-weight:600}
button svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:1.6;
stroke-linecap:round;stroke-linejoin:round}
button:disabled{opacity:.45;cursor:default}
#lang{border-color:#d4e1e7;padding:6px 10px;font-size:12px}
#state{margin-left:auto;font-size:12px;padding:5px 11px;border-radius:12px;background:#fff3de;color:#845811}
#state.pass{background:#e4f6ef;color:#126b56}#state.fail{background:#feece9;color:#a43831}
main{flex:1;position:relative;min-height:0;background:radial-gradient(ellipse at 50% 49%,white,#edf3f7)}
canvas{width:100%;height:100%;display:block;touch-action:none;cursor:grab}
canvas:active{cursor:grabbing}
.info,#axes,#notice{position:absolute;pointer-events:none}
.info{left:24px;top:20px;color:#496377;max-width:calc(100% - 125px);font-size:13px}
#size{display:block;color:#193951;font:600 16px/1.6 ui-monospace,monospace}
#axes{right:12px;top:10px;width:95px;height:95px;font:600 11px sans-serif}
#notice{left:50%;top:50%;width:min(410px,90%);transform:translate(-50%,-50%);text-align:center;
background:white;padding:18px;border-radius:14px;border:1px solid #dbe4eb;box-shadow:0 6px 30px #253c5010}
nav,.zoom,#part{position:absolute;background:#fffffff5;box-shadow:0 5px 24px #28435314;
border:1px solid #d4e1e9;border-radius:14px;padding:5px}
nav{left:50%;bottom:18px;transform:translateX(-50%);white-space:nowrap;gap:3px}
.zoom{right:18px;bottom:18px}.zoom button{font-size:21px;line-height:1;padding:8px;width:37px}
#part{bottom:86px;left:50%;transform:translateX(-50%);max-width:88%;padding:8px 14px;
white-space:nowrap;overflow:hidden;text-overflow:ellipsis;pointer-events:none}
footer{background:white;color:#5b7386;font-size:12px;justify-content:space-between;
padding:10px 22px max(10px,env(safe-area-inset-bottom));border-top:1px solid #dbe4eb}
@media(max-width:680px){
header{padding:10px 12px;gap:7px}.title{display:none}.logo{font-size:12px}
.info{left:14px;top:12px;font-size:11px}#size{font-size:13px}
#axes{width:72px;height:72px;right:5px;top:6px}
nav{bottom:10px;max-width:97vw;width:380px;justify-content:space-evenly;gap:0}
nav button{flex-direction:column;gap:2px;font-size:12px;min-width:21%;padding:6px}
.zoom{bottom:92px;right:10px}#part{bottom:94px;left:12px;transform:none;max-width:calc(100% - 86px)}
footer{padding:8px 12px max(8px,env(safe-area-inset-bottom));font-size:11px;justify-content:center}
footer span:first-child{display:none}}
#world{position:absolute;left:24px;top:81px;max-width:min(265px,38vw);font-size:12px;line-height:1.7}
#world select{font:inherit;width:100%;padding:7px 8px;color:#14415b;border:1px solid #ccdce6;background:#fff;border-radius:5px}
#world summary{cursor:pointer;font-weight:600;margin-top:6px}
#world small{display:block;max-height:26vh;overflow:auto;font-size:11px;white-space:pre-line;padding:6px;background:#fffffff2;overflow-wrap:anywhere}
@media(max-width:660px){#world{top:70px;left:12px}}
</style></head>
<body>
<header>
<span class="logo">HKSOP <b>LAYER</b></span>
<span class="title" data-zh="装配预览" data-en="Assembly preview"></span>
<span id="state"></span><button id="lang" type="button">EN</button>
</header>
<main>
<canvas id="model" aria-label="3D assembly"></canvas>
<div class="info"><span id="size"></span><span id="counts"></span></div>
<svg id="axes" viewBox="-48 -48 96 96" aria-hidden="true">
<g fill="#ba5853"><path stroke="#ba5853"/><text>X</text></g>
<g fill="#248168"><path stroke="#248168"/><text>Y</text></g>
<g fill="#3866aa"><path stroke="#3866aa"/><text>Z</text></g>
</svg>
<div id="part" hidden></div>
<aside id="world" hidden>
<select id="focus" aria-label="Station"></select>
<details id="open"><summary id="missing"></summary><small id="reasons"></small></details>
</aside>
<nav>
<button id="iso" type="button"><svg viewBox="0 0 24 24"><path d="M12 2 22 7v10l-10 5-10-5V7ZM2 7l10 5 10-5M12 12v10"/></svg><span data-zh="轴测" data-en="Iso"></span></button>
<button id="top" type="button"><svg viewBox="0 0 24 24"><path d="M3 4H21V20H3ZM8 4V20M3 10H21"/></svg><span data-zh="俯视" data-en="Top"></span></button>
<button id="beams" type="button" aria-pressed="true"><svg viewBox="0 0 24 24"><path d="M2 18h6L16 6h6M4 6l16 12"/></svg><span data-zh="光路" data-en="Beams"></span></button>
<button id="reset" type="button"><svg viewBox="0 0 24 24"><path d="M4 11a8 8 0 1 1 2 7M4 5v6h6"/></svg><span data-zh="复位" data-en="Reset"></span></button>
</nav>
<div class="zoom"><button id="in" type="button" aria-label="Zoom in">+</button><button id="out" type="button" aria-label="Zoom out">−</button></div>
<div id="notice" role="status">正在加载模型 · Loading model</div>
</main>
<footer><span data-zh="拖动旋转 · 双指或滚轮缩放 · 按住 Shift 拖动平移 · 点选零件" data-en="Drag to orbit · Pinch or scroll to zoom · Shift-drag to pan · Tap a part"></span>
<span data-zh="仅供审阅 · 孔阵为示意 · 未放行加工" data-en="Review only · Grid is illustrative · Not released for manufacture"></span></footer>
<script type="application/json" id="scene">SCENE_DATA</script>
<script>
'use strict';
const $ = id => document.getElementById(id);
const scene = JSON.parse($('scene').textContent);
$('scene').remove();
const canvas = $('model');
const gl = canvas.getContext('webgl2', {antialias:true,alpha:true});
const count = scene.parts.filter(p=>p.id!=='BOARD').length;
let english = false;
function translate() {
  document.documentElement.lang = english ? 'en' : 'zh-Hans';
  document.querySelectorAll('[data-en]').forEach(e=>e.textContent=english?e.dataset.en:e.dataset.zh);
  $('lang').textContent = english ? '中文' : 'EN';
  $('size').textContent = scene.size.join(' × ')+' mm';
  $('counts').textContent = english ? count+' parts · '+scene.beams.length+' beam segments'
                                  : count+' 个零件 · '+scene.beams.length+' 段光路';
  if(scene.world){
    $('size').textContent=(english?'Model bounds  ':'模型范围  ')+scene.size.join(' × ')+' mm';
    $('counts').textContent=english?count+' instances · '+scene.beams.length+' segments':count+' 个装配对象 · '+scene.beams.length+' 段光路';
    $('missing').textContent=english?'Missing models · '+Object.keys(scene.missing).length:'待建模工位 · '+Object.keys(scene.missing).length;
    if($('focus').options.length)$('focus').options[0].text=english?'All stations':'全部工位';
  }
  const labels={pass:['检查通过','Checks passed'], fail:['检查失败','Checks failed'], unknown:['待核实','Unverified']};
  $('state').className=scene.state;
  $('state').textContent=labels[scene.state][Number(english)];
}
$('lang').onclick=()=>{english=!english;translate()};
translate();
const vs = '#version 300 es\n'+[
'in vec3 position;',
'uniform vec3 lo,span,center,right,up,toward;',
'uniform vec2 scale,pan;',
'uniform float depth;',
'out vec3 world;',
'void main(){',
'  world=lo+span*position;',
'  vec3 d=world-center;',
'  gl_Position=vec4(vec2(dot(d,right),dot(d,up))*scale+pan,-dot(d,toward)/depth,1.0);',
'}'].join('\n');
const fs = '#version 300 es\n'+[
'precision highp float;',
'in vec3 world;',
'uniform vec3 color, toward;',
'uniform vec4 grid;',
'uniform vec2 boardSize;',
'uniform int mode;',
'out vec4 pixel;',
'void main(){',
'  if(mode==2){pixel=vec4(color,1.0);return;}',
'  vec3 n=normalize(cross(dFdx(world),dFdy(world)));',
'  vec3 light=normalize(vec3(-0.4,-0.55,0.85));',
'  float diffuse=0.60+0.38*max(dot(n,light),0.0)+0.13*max(n.z,0.0);',
'  float shine=pow(max(0.0,dot(n,normalize(light+toward))),24.0)*0.18;',
'  vec3 c=color*diffuse+shine;',
'  if(mode==1 && abs(world.z)<0.01 && n.z>0.95 && grid.w>0.0){',
'    vec2 cxy=world.xy-grid.xy;',
'    vec2 nearHole=round(cxy/grid.z);',
'    float dist=length(cxy-nearHole*grid.z);',
'    float aa=max(fwidth(dist),0.003);',
'    vec2 center=nearHole*grid.z+grid.xy;',
'    vec2 clearance=min(center,boardSize-center);',
'    if(min(nearHole.x,nearHole.y)>=0.0 && min(clearance.x,clearance.y)>=grid.w){',
'      float mask=1.0-smoothstep(grid.w-aa,grid.w+aa,dist);',
'      c=mix(c,vec3(0.15,0.22,0.28),mask*0.84);',
'    }',
'  }',
'  pixel=vec4(c,1.0);',
'}'].join('\n');
function shader(type,src){
  const s=gl.createShader(type);
  gl.shaderSource(s,src);gl.compileShader(s);
  if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(s));
  return s;
}
function program(){
  const p=gl.createProgram();
  gl.attachShader(p,shader(gl.VERTEX_SHADER,vs));
  gl.attachShader(p,shader(gl.FRAGMENT_SHADER,fs));
  gl.linkProgram(p);
  if(!gl.getProgramParameter(p,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(p));
  gl.useProgram(p);
  return p;
}
async function unpack(mesh) {
  const raw=atob(mesh), bytes=new Uint8Array(raw.length);
  for(let i=0;i<bytes.length;i++)bytes[i]=raw.charCodeAt(i);
  const decoded=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate'));
  return new Uint16Array(await new Response(decoded).arrayBuffer());
}
function upload(vertices){
  const vbo=gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER,vbo);
  gl.bufferData(gl.ARRAY_BUFFER,vertices,gl.STATIC_DRAW);
  return vbo;
}
const dot=(a,b)=>a.reduce((v,x,i)=>v+x*b[i],0);
const cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
function beamGeometry(){
  const lines=[], faces=[];
  for(const [a,b,r] of scene.beams){
    const delta=b.map((x,i)=>x-a[i]), length=Math.hypot(...delta);
    if(!length)continue;
    lines.push(...a,...b);
    if(!r)continue;
    const d=delta.map(x=>x/length);
    const first=cross(d,Math.abs(d[2])<0.8?[0,0,1]:[1,0,0]);
    const u=first.map(x=>x/Math.hypot(...first)), v=cross(d,u);
    const ring=(base,i)=>base.map((x,j)=>x+r*(u[j]*Math.cos(i*Math.PI/8)+v[j]*Math.sin(i*Math.PI/8)));
    for(let i=0;i<16;i++){
      const p=ring(a,i),q=ring(a,i+1),s=ring(b,i),t=ring(b,i+1);
      faces.push(...p,...q,...s,...q,...s,...t,...a,...p,...q,...b,...s,...t);
    }
  }
  return [faces,lines].map((a,i)=>({buffer:upload(new Float32Array(a)),count:a.length/3,
                                   primitive:i?gl.LINES:gl.TRIANGLES}));
}
async function start(){
  if(!gl || typeof DecompressionStream==='undefined'){
    $('notice').textContent='需要 WebGL 2 和解压支持。请使用新版浏览器并开启硬件加速。 WebGL 2 and local decompression are required. Enable hardware acceleration in a current browser.';
    return;
  }
  const prog=program(), pos=gl.getAttribLocation(prog,'position'), u={};
  for(const key of ['lo','span','center','right','up','toward','scale','pan','depth','mode','color','grid','boardSize']){
    u[key]=gl.getUniformLocation(prog,key);
  }
  gl.enable(gl.DEPTH_TEST);
  gl.enableVertexAttribArray(pos);
  gl.disable(gl.DITHER);
  gl.uniform2f(u.boardSize,scene.size[0],scene.size[1]);
  gl.uniform4f(u.grid,...scene.origin,scene.pitch,scene.diameter/2);
  const lower=scene.world?[Infinity,Infinity,Infinity]:[0,0,-scene.size[2]];
  const upper=scene.world?[-Infinity,-Infinity,-Infinity]:[scene.size[0],scene.size[1],0];
  function extend(p,r=0){
    p.forEach((x,i)=>{lower[i]=Math.min(lower[i],x-r);upper[i]=Math.max(upper[i],x+r)});
  }
  for(const p of scene.parts){
    extend(p.lo);extend(p.lo.map((x,i)=>x+p.span[i]));
    const data=await unpack(p.mesh);
    if(data.length!==3*p.count)throw Error('Invalid mesh size');
    p.buffer=upload(data);delete p.mesh;
  }
  for(const [a,b,r] of scene.beams){extend(a,r);extend(b,r)}
  const paths=beamGeometry();
  const span=upper.map((v,i)=>v-lower[i]);
  const worldCenter=upper.map((v,i)=>(v+lower[i])/2);
  gl.uniform3fv(u.center,worldCenter);
  gl.uniform1f(u.depth,Math.hypot(...span));
  let yaw, pitch, zoom, dx, dy, fit, width, height, selected=-1, visible=true, frame=0, focus=-1;
  const axes=[...$('axes').querySelectorAll('g')];
  const clamp=(x,a,b)=>Math.min(b,Math.max(a,x));
  function basis(){
    const a=Math.cos(yaw), b=Math.sin(yaw), c=Math.cos(pitch), d=Math.sin(pitch);
    return [[a,b,0],[-b*d,a*d,c],[b*c,-a*c,d]];
  }
  function draw(pick=false){
    const [right,up,toward]=basis();
    gl.viewport(0,0,canvas.width,canvas.height);
    gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    gl.uniform3fv(u.right,right);gl.uniform3fv(u.up,up);gl.uniform3fv(u.toward,toward);
    gl.uniform2f(u.scale,2*fit*zoom/width,2*fit*zoom/height);
    gl.uniform2f(u.pan,2*dx/width,-2*dy/height);
    scene.parts.forEach((p,i)=>{
      if(focus>=0&&i!==focus)return;
      gl.bindBuffer(gl.ARRAY_BUFFER,p.buffer);
      gl.vertexAttribPointer(pos,3,gl.UNSIGNED_SHORT,true,0,0);
      gl.uniform3fv(u.lo,p.lo);gl.uniform3fv(u.span,p.span);
      gl.uniform1i(u.mode,pick?2:p.id==='BOARD'?1:0);
      const key=i+1;
      const rgb=pick?[(key&255)/255,((key>>8)&255)/255,((key>>16)&255)/255]:
        selected===i?[0.12,0.72,0.81]:p.rgb;
      gl.uniform3fv(u.color,rgb);
      gl.drawArrays(gl.TRIANGLES,0,p.count);
    });
    if(pick)return;
    if(visible){
      gl.uniform3f(u.lo,0,0,0);gl.uniform3f(u.span,1,1,1);gl.uniform1i(u.mode,2);
      gl.uniform3f(u.color,1,0.32,0.05);
      for(const path of paths){
        gl.bindBuffer(gl.ARRAY_BUFFER,path.buffer);
        gl.vertexAttribPointer(pos,3,gl.FLOAT,false,0,0);
        gl.drawArrays(path.primitive,0,path.count);
      }
    }
    axes.forEach((axis,i)=>{
      const x=right[i],y=-up[i],line=axis.firstElementChild,label=axis.lastElementChild;
      axis.style.opacity=Math.hypot(x,y)<0.14?'0':'1';
      line.setAttribute('d','M0 0L'+x*27+' '+y*27);line.setAttribute('stroke-width',2);
      label.setAttribute('x',x*36-4);label.setAttribute('y',y*36+4);
    });
  }
  function update(){
    if(!frame)frame=requestAnimationFrame(()=>{frame=0;draw()});
  }
  function view(name){
    for(const mode of ['iso','top'])$(mode).setAttribute('aria-pressed',String(mode===name));
  }
  function resize(){
    const ratio=Math.min(2,window.devicePixelRatio||1);
    width=canvas.clientWidth||1;height=canvas.clientHeight||1;
    canvas.width=Math.round(width*ratio);canvas.height=Math.round(height*ratio);
    const [x,y]=basis();
    const box=focus>=0?scene.parts[focus].span:span;
    fit=Math.min(width*0.88/dot(x.map(Math.abs),box),height*(scene.world?0.82:0.68)/dot(y.map(Math.abs),box));
    update();
  }
  function preset(name){
    yaw=name==='top'?0:Math.PI/4;
    pitch=name==='top'?Math.PI/2:Math.asin(1/Math.sqrt(3));
    dx=0;dy=0;zoom=1;
    view(name);resize();
  }
  function select(index){
    selected=index;
    const p=scene.parts[index];
    $('part').hidden=!p;
    $('part').textContent=p?[...new Set([p.station,p.label,p.title,p.id].filter(Boolean))].join(' · '):'';
  }
  function pick(evt){
    const r=canvas.getBoundingClientRect(),rgba=new Uint8Array(4);
    draw(true);
    const x=Math.floor((evt.clientX-r.left)*canvas.width/r.width);
    const y=canvas.height-1-Math.floor((evt.clientY-r.top)*canvas.height/r.height);
    gl.readPixels(x,y,1,1,gl.RGBA,gl.UNSIGNED_BYTE,rgba);
    const index=rgba[0]+rgba[1]*256+rgba[2]*65536-1;
    select(index===selected?-1:index);draw();
  }
  function zoomAt(factor,x=0,y=0){
    const next=clamp(zoom*factor,0.25,24);
    dx=x+(dx-x)*next/zoom;dy=y+(dy-y)*next/zoom;
    zoom=next;update();
  }
  function showBeams(on){
    visible=on&&scene.beams.length>0;
    $('beams').setAttribute('aria-pressed',String(visible));update();
  }
  function isolate(i){
    focus=i;select(-1);const p=scene.parts[i];
    gl.uniform3fv(u.center,p?p.lo.map((a,j)=>a+p.span[j]/2):worldCenter);
    $('focus').value=String(i);
    showBeams(i<0);preset('iso');
  }
  if(scene.world){
    $('world').hidden=false;
    $('focus').add(new Option('全部工位','-1'));
    const entries=scene.parts.map((p,i)=>({p,i})).filter(({p})=>p.title!=='board');
    const chip={review_blocked:'🟠',stock_under_review:'🟡',stock_pose:'🔵'};
    const order={review_blocked:0,stock_under_review:1,stock_pose:2};
    entries.sort((a,b)=>order[a.p.title]-order[b.p.title]);
    for(const {p,i} of entries)$('focus').add(new Option((chip[p.title]||'')+' '+p.station+' · '+p.label,String(i)));
    $('focus').onchange=()=>isolate(Number($('focus').value));
    $('open').hidden=!Object.keys(scene.missing).length;
    $('reasons').textContent=Object.entries(scene.missing).map(([k,v])=>k+'  '+v).join('\n');
    translate();
  }
  function reset(){isolate(-1)}
  $('beams').disabled=!scene.beams.length;
  $('beams').onclick=()=>showBeams(!visible);
  $('top').onclick=()=>preset('top');
  $('iso').onclick=()=>preset('iso');
  $('reset').onclick=reset;
  $('in').onclick=()=>zoomAt(1.35);
  $('out').onclick=()=>zoomAt(1/1.35);
  canvas.ondblclick=reset;
  canvas.oncontextmenu=e=>e.preventDefault();
  canvas.addEventListener('wheel',e=>{
    e.preventDefault();
    const r=canvas.getBoundingClientRect();
    zoomAt(Math.exp(-clamp(e.deltaY*(e.deltaMode?0.05:0.0014),-1,1)),
           e.clientX-r.left-width/2,e.clientY-r.top-height/2);
  },{passive:false});
  const fingers=new Map();
  let tap=false,distance=0;
  function gesture(){
    const [a,b]=[...fingers.values()];
    return b?[(a[0]+b[0])/2,(a[1]+b[1])/2,Math.hypot(a[0]-b[0],a[1]-b[1])]:[...a,0];
  }
  canvas.onpointerdown=e=>{
    canvas.setPointerCapture(e.pointerId);
    fingers.set(e.pointerId,[e.clientX,e.clientY]);
    tap=fingers.size===1;distance=0;
  };
  canvas.onpointermove=e=>{
    if(!fingers.has(e.pointerId))return;
    const [x,y,r]=gesture();
    fingers.set(e.pointerId,[e.clientX,e.clientY]);
    const [nx,ny,nr]=gesture();
    const sx=nx-x,sy=ny-y;
    distance+=Math.hypot(sx,sy);
    if(distance>4)tap=false;
    if(fingers.size>1 || e.shiftKey || e.buttons===2){
      if(r>1&&nr>1){
        const rect=canvas.getBoundingClientRect();
        zoomAt(nr/r,x-rect.left-width/2,y-rect.top-height/2);
      }
      dx+=sx;dy+=sy;
    }else{
      yaw+=sx*0.009;pitch=clamp(pitch+sy*0.008,-Math.PI/2,Math.PI/2);view('');
    }
    update();
  };
  canvas.onpointerup=e=>{
    fingers.delete(e.pointerId);
    if(tap&&fingers.size===0)pick(e);
    tap=false;
  };
  canvas.onpointercancel=canvas.onlostpointercapture=e=>{fingers.delete(e.pointerId);tap=false};
  canvas.addEventListener('webglcontextlost',()=>{
    $('notice').hidden=false;$('notice').textContent='图形上下文已丢失，请刷新。 Graphics context lost. Reload this page.';
  });
  reset();
  new ResizeObserver(resize).observe(canvas);
  $('notice').hidden=true;
}
start().catch(error=>{
  console.error(error);$('notice').hidden=false;
  $('notice').textContent='无法绘制模型，请检查文件及浏览器图形支持。 Unable to draw the model. Check the file and WebGL support.';
});
</script>
</body></html>"""
