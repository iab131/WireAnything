"""python -m wire_anything animate project.json [out_dir]: write animate.html in the routed project's out folder
(default: out/ beside the project): the parts in 3D and every wire growing from its first pin at the same speed,
for a video or a look. Route the project first. If it was routed with "together", the page can also play the
rounds in which the wires settled who gets which room (from rounds.json). The page loads three.js from the web."""
import base64
import json
import os

import numpy as np
import trimesh

from . import COLOURS, load_project
from .model import part_mesh


def main(argv):
    args = argv[1:]
    if not 1 <= len(args) <= 2 or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if args[:1] in (["-h"], ["--help"]) else 2
    project = args[0]
    out = args[1] if len(args) > 1 else os.path.join(os.path.dirname(os.path.abspath(project)), "out")
    if not os.path.exists(os.path.join(out, "result.json")):
        print(f"no {out}/result.json: route the project first (python -m wire_anything {project})")
        return 2
    path = write_page(project, out)
    print(f"wrote {path}")
    return 0


def write_page(project, out):
    """Write out/animate.html for a routed project; returns its path."""
    p = load_project(project)
    scene, lid = trimesh.Scene(), []
    for k, part in enumerate(p["parts"]):
        name = f"part{k}"
        scene.add_geometry(part_mesh(part), node_name=name, geom_name=name)
        if part.get("side") == "lid":
            lid.append(name)
    result = json.load(open(os.path.join(out, "result.json")))
    wires = [{"id": w["id"], "colour": COLOURS.get(w.get("colour", ""), "#888"), "d": w["diameter_mm"],
              "path": [[round(float(c), 3) for c in q] for q in w["path"]]} for w in result["wires"]]
    rounds = []
    if os.path.exists(os.path.join(out, "rounds.json")):
        look = {w["id"]: w for w in wires}
        rounds = [[{**look[wid], "path": pts} for wid, pts in rd.items() if wid in look]
                  for rd in json.load(open(os.path.join(out, "rounds.json")))]
    lo, hi = scene.bounds
    n = np.asarray(p.get("base_normal", (0, 0, 1)), float)
    data = {"parts": base64.b64encode(scene.export(file_type="glb")).decode(), "lid": lid, "wires": wires,
            "rounds": rounds, "centre": ((lo + hi) / 2).round(2).tolist(), "size": float(np.linalg.norm(hi - lo)),
            "normal": (n / np.linalg.norm(n)).tolist()}
    path = os.path.join(out, "animate.html")
    with open(path, "w") as f:
        f.write(PAGE.replace("/*DATA*/null", json.dumps(data)))
    return path


PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Wires growing</title>
<style>
body{margin:0;font:14px system-ui;background:#1c1c20;color:#eee;overflow:hidden}
#bar{position:fixed;top:10px;left:10px;display:flex;gap:6px;align-items:center;flex-wrap:wrap}
button{background:#333;color:#eee;border:1px solid #555;border-radius:6px;padding:6px 12px;cursor:pointer}
button.on{background:#6a4bd6;border-color:#8a6bf6}
#note{position:fixed;bottom:10px;left:10px;opacity:.8}
</style>
<script type="importmap">{"imports":{"three":"https://unpkg.com/three@0.160.0/build/three.module.js",
"three/addons/":"https://unpkg.com/three@0.160.0/examples/jsm/"}}</script>
</head><body>
<div id="bar">
  <button id="grow" class="on">Grow</button>
  <button id="rounds">Watch rounds</button>
  <button id="lid">Lid: hidden</button>
  <label>Speed <input id="speed" type="range" min="5" max="80" value="20"></label>
  <span id="say"></span>
</div>
<div id="note">Every wire starts at its first pin and grows at the same speed (mm per second). Drag to turn, scroll to
zoom, right-drag to pan.</div>
<script type="module">
import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
const D = /*DATA*/null;
const r = new THREE.WebGLRenderer({antialias: true, preserveDrawingBuffer: true});
r.setPixelRatio(devicePixelRatio); r.setSize(innerWidth, innerHeight); document.body.appendChild(r.domElement);
const scene = new THREE.Scene(); scene.background = new THREE.Color(0x1c1c20);
const C = new THREE.Vector3(...D.centre), N = new THREE.Vector3(...D.normal);
// look from the side the wires lie on (along the base's normal), a little tilted
const side = new THREE.Vector3(1, 0, 0).cross(N).lengthSq() > 0.1 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0);
const cam = new THREE.PerspectiveCamera(40, innerWidth / innerHeight, D.size / 200, D.size * 20);
cam.up.copy(N.clone().cross(side).normalize());
cam.position.copy(C).addScaledVector(N, D.size * 0.9).addScaledVector(side, D.size * 0.35).addScaledVector(cam.up, -D.size * 0.5);
const ctl = new OrbitControls(cam, r.domElement); ctl.target.copy(C);
scene.add(new THREE.HemisphereLight(0xffffff, 0x444455, 1.5));
for (const s of [1, -1]) { const d = new THREE.DirectionalLight(0xffffff, 1.2); d.position.copy(N).multiplyScalar(s * 100).add(side.clone().multiplyScalar(40)); scene.add(d); }
const bin = s => Uint8Array.from(atob(s), c => c.charCodeAt(0)).buffer;
const parts = await new Promise(ok => new GLTFLoader().parse(bin(D.parts), '', g => ok(g.scene)));
const lid = [];
parts.traverse(o => {
  if (!o.isMesh) return;
  o.geometry.computeVertexNormals();
  const isLid = D.lid.includes(o.name);
  o.material = new THREE.MeshStandardMaterial({color: isLid ? 0xdddde6 : 0x9a86c8, roughness: .7, side: THREE.DoubleSide,
    transparent: isLid, opacity: isLid ? .2 : 1, depthWrite: !isLid});
  if (isLid) { lid.push(o); o.visible = false; }
});
scene.add(parts);

const group = new THREE.Group(); scene.add(group);
let wires = [], t0 = performance.now(), round = -1, roundAt = 0;
function build(list) {
  group.clear();
  wires = list.map(w => {
    const pts = w.path.map(p => new THREE.Vector3(...p));
    const cum = [0]; for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + pts[i].distanceTo(pts[i - 1]));
    const head = new THREE.Mesh(new THREE.SphereGeometry(w.d * 0.9, 12, 8), new THREE.MeshBasicMaterial({color: 0xffffff}));
    group.add(head);
    return {pts, cum, len: cum[cum.length - 1], r: w.d / 2, mesh: null, head,
            mat: new THREE.MeshStandardMaterial({color: w.colour, roughness: .5})};
  });
}
function upto(w, s) {                                   // the path up to length s along it
  const out = [w.pts[0]];
  for (let i = 1; i < w.pts.length; i++) {
    if (w.cum[i] <= s) { out.push(w.pts[i]); continue; }
    out.push(w.pts[i - 1].clone().lerp(w.pts[i], (s - w.cum[i - 1]) / (w.cum[i] - w.cum[i - 1]))); break;
  }
  return out;
}
function draw(s) {
  for (const w of wires) {
    const pts = upto(w, Math.min(s, w.len));
    if (w.mesh) { group.remove(w.mesh); w.mesh.geometry.dispose(); w.mesh = null; }
    const path = new THREE.CurvePath();
    for (let i = 1; i < pts.length; i++) if (pts[i].distanceTo(pts[i - 1]) > 1e-4) path.add(new THREE.LineCurve3(pts[i - 1], pts[i]));
    if (path.curves.length) {
      w.mesh = new THREE.Mesh(new THREE.TubeGeometry(path, Math.max(8, path.curves.length * 4), w.r, 6, false), w.mat);
      group.add(w.mesh);
    }
    w.head.position.copy(pts[pts.length - 1]);
    w.head.visible = s < w.len;
  }
}
const $ = id => document.getElementById(id), speed = $('speed'), say = $('say');
const mark = k => { $('grow').classList.toggle('on', k === 'grow'); $('rounds').classList.toggle('on', k === 'rounds'); };
$('grow').onclick = () => { round = -1; mark('grow'); build(D.wires); t0 = performance.now(); };
$('rounds').style.display = D.rounds.length ? '' : 'none';
$('rounds').onclick = () => { round = 0; roundAt = performance.now(); mark('rounds'); build(D.rounds[0]); draw(1e9); };
$('lid').onclick = e => { const v = !lid[0]?.visible; lid.forEach(o => o.visible = v); e.target.textContent = 'Lid: ' + (v ? 'shown' : 'hidden'); };
addEventListener('resize', () => { cam.aspect = innerWidth / innerHeight; cam.updateProjectionMatrix(); r.setSize(innerWidth, innerHeight); });
build(D.wires);
let drawn = -1;
(function loop() {
  requestAnimationFrame(loop);
  if (round >= 0) {
    if (performance.now() - roundAt > 900 && round < D.rounds.length - 1) {
      round++; roundAt = performance.now(); build(D.rounds[round]); draw(1e9);
    }
    say.textContent = `round ${round + 1} of ${D.rounds.length}` + (round < D.rounds.length - 1 ? ' (wires may still overlap)' : ' (none in another\\'s way)');
  } else {
    const s = (performance.now() - t0) / 1000 * +speed.value, longest = Math.max(...wires.map(w => w.len));
    if (s <= longest + 1 || drawn <= longest) { draw(s); drawn = s; }
    say.textContent = `${Math.min(s, longest).toFixed(0)} mm grown, ${wires.filter(w => s >= w.len).length} of ${wires.length} wires at their end`;
  }
  ctl.update(); r.render(scene, cam);
})();
</script></body></html>
"""
