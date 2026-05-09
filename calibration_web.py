"""
Web 標定工具
啟動後瀏覽器訪問 http://<樹莓派IP>:8001
在畫面上點擊兩點，輸入實際距離完成標定
"""

import cv2, base64, json, time, yaml
from http.server import HTTPServer, BaseHTTPRequestHandler
from modules.camera import USBCamera

CONFIG_PATH = "config.yaml"

def load_config():
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)

def save_config(cfg):
    with open(CONFIG_PATH, "w") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)

cfg = load_config()
cam = USBCamera(
    device=cfg["cameras"]["side"]["device_id"],
    width=cfg["cameras"]["side"]["width"],
    height=cfg["cameras"]["side"]["height"],
    fps=cfg["cameras"]["side"]["fps"]
)
cam.open()
time.sleep(1)

HTML = """<!DOCTYPE html>
<html><head><meta charset="UTF-8">
<title>FishCutter 標定</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0f172a;color:#e2e8f0;font-family:system-ui;padding:20px}
h1{color:#60a5fa;margin-bottom:16px;font-size:20px}
.wrap{display:grid;grid-template-columns:1fr 320px;gap:16px}
.cam-box{position:relative;background:#1e293b;border-radius:8px;overflow:hidden}
canvas{display:block;width:100%;cursor:crosshair}
.panel{background:#1e293b;border-radius:8px;padding:16px;display:flex;flex-direction:column;gap:12px}
.step{background:#0f172a;border-radius:6px;padding:12px;font-size:13px}
.step h3{color:#60a5fa;margin-bottom:8px;font-size:14px}
.pts{font-family:monospace;font-size:12px;color:#94a3b8;min-height:40px}
input{width:100%;padding:8px;background:#0f172a;border:1px solid #334155;
      border-radius:6px;color:#e2e8f0;font-size:14px;margin-top:4px}
button{width:100%;padding:10px;border:none;border-radius:6px;font-size:14px;
       font-weight:600;cursor:pointer;margin-top:4px}
.btn-p{background:#2563eb;color:white}
.btn-p:hover{background:#1d4ed8}
.btn-r{background:#475569;color:white}
.btn-s{background:#059669;color:white}
.btn-s:hover{background:#047857}
.result{padding:12px;border-radius:6px;font-size:13px;line-height:1.8}
.ok{background:#052e16;border:1px solid #059669;color:#6ee7b7}
.err{background:#450a0a;border:1px solid #dc2626;color:#fca5a5}
label{font-size:12px;color:#94a3b8}
.hint{font-size:11px;color:#64748b;margin-top:4px}
</style></head>
<body>
<h1>🐟 FishCutter 標定工具</h1>
<div class="wrap">
  <div class="cam-box">
    <canvas id="cv"></canvas>
  </div>
  <div class="panel">
    <div class="step">
      <h3>步驟 1：點選兩點</h3>
      <p class="hint">在畫面中點擊已知長度物體的兩端</p>
      <div class="pts" id="pts-info">尚未選點</div>
      <button class="btn-r" onclick="resetPts()">重置選點</button>
    </div>
    <div class="step">
      <h3>步驟 2：輸入實際長度</h3>
      <label>兩點間的實際距離</label>
      <input type="number" id="real-mm" placeholder="例如：200" step="0.1" />
      <span class="hint">單位：毫米 (mm)</span>
    </div>
    <div class="step">
      <h3>步驟 3：輸入刀口距離</h3>
      <label>畫面右邊緣 → 刀口的物理距離</label>
      <input type="number" id="knife-mm" placeholder="例如：150" step="0.1" />
      <span class="hint">沿傳送帶方向量測，單位：mm</span>
    </div>
    <button class="btn-s" onclick="doCalib()">✓ 完成標定並保存</button>
    <div id="result"></div>
  </div>
</div>
<script>
const cv = document.getElementById('cv');
const ctx = cv.getContext('2d');
let pts = [], imgW = 1280, imgH = 720, scale = 1;
let img = new Image();

function fetchFrame() {
  fetch('/frame').then(r=>r.json()).then(d=>{
    imgW = d.w; imgH = d.h;
    img.onload = () => {
      cv.width  = cv.parentElement.clientWidth;
      cv.height = cv.width * imgH / imgW;
      scale = cv.width / imgW;
      ctx.drawImage(img, 0, 0, cv.width, cv.height);
      drawPts();
    };
    img.src = 'data:image/jpeg;base64,' + d.frame;
  }).catch(()=>{}).finally(()=>setTimeout(fetchFrame, 200));
}

function drawPts() {
  pts.forEach((p, i) => {
    ctx.beginPath();
    ctx.arc(p[0]*scale, p[1]*scale, 8, 0, Math.PI*2);
    ctx.fillStyle = '#ef4444';
    ctx.fill();
    ctx.fillStyle = 'white';
    ctx.font = 'bold 14px system-ui';
    ctx.fillText('P'+(i+1), p[0]*scale+12, p[1]*scale-8);
  });
  if (pts.length === 2) {
    ctx.beginPath();
    ctx.moveTo(pts[0][0]*scale, pts[0][1]*scale);
    ctx.lineTo(pts[1][0]*scale, pts[1][1]*scale);
    ctx.strokeStyle = '#22c55e';
    ctx.lineWidth = 2;
    ctx.stroke();
    const dx = pts[1][0]-pts[0][0], dy = pts[1][1]-pts[0][1];
    const pxDist = Math.hypot(dx, dy).toFixed(1);
    document.getElementById('pts-info').innerHTML =
      `P1: (${pts[0][0]}, ${pts[0][1]})<br>` +
      `P2: (${pts[1][0]}, ${pts[1][1]})<br>` +
      `像素距離: <b>${pxDist} px</b>`;
  } else {
    document.getElementById('pts-info').textContent =
      pts.length === 0 ? '尚未選點' : `已選 P1: (${pts[0][0]}, ${pts[0][1]})，請選 P2`;
  }
}

cv.onclick = e => {
  if (pts.length >= 2) return;
  const rect = cv.getBoundingClientRect();
  const x = Math.round((e.clientX - rect.left) / scale);
  const y = Math.round((e.clientY - rect.top)  / scale);
  pts.push([x, y]);
  drawPts();
};

function resetPts() {
  pts = [];
  document.getElementById('pts-info').textContent = '尚未選點';
}

function doCalib() {
  if (pts.length < 2) { alert('請先在畫面上選擇兩個點'); return; }
  const realMm   = parseFloat(document.getElementById('real-mm').value);
  const knifeMm  = parseFloat(document.getElementById('knife-mm').value);
  if (!realMm || realMm <= 0) { alert('請輸入有效的實際距離'); return; }
  if (!knifeMm || knifeMm <= 0) { alert('請輸入有效的刀口距離'); return; }
  fetch('/calibrate', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({pts, real_mm: realMm, knife_mm: knifeMm})
  }).then(r=>r.json()).then(d=>{
    const el = document.getElementById('result');
    if (d.ok) {
      el.className = 'result ok';
      el.innerHTML = `✓ 標定完成！<br>` +
        `mm/pixel = ${d.mm_per_pixel}<br>` +
        `刀口距離 = ${d.knife_mm} mm<br>` +
        `已保存到 config.yaml`;
    } else {
      el.className = 'result err';
      el.textContent = '✗ 失敗: ' + d.msg;
    }
  });
}

fetchFrame();
</script>
</body></html>"""

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        if self.path == '/':
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(HTML.encode())
        elif self.path == '/frame':
            frame = cam.read()
            if frame is None:
                self.send_response(503); self.end_headers(); return
            ok, buf = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if not ok:
                self.send_response(503); self.end_headers(); return
            h, w = frame.shape[:2]
            data = json.dumps({
                'frame': base64.b64encode(buf.tobytes()).decode(),
                'w': w, 'h': h
            })
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(data.encode())

    def do_POST(self):
        if self.path == '/calibrate':
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            try:
                p1, p2 = body['pts']
                real_mm = float(body['real_mm'])
                knife_mm = float(body['knife_mm'])
                import math
                px_dist = math.hypot(p2[0]-p1[0], p2[1]-p1[1])
                mm_per_pixel = round(real_mm / px_dist, 6)
                cfg = load_config()
                cfg['calibration']['mm_per_pixel'] = mm_per_pixel
                cfg['calibration']['camera_to_knife_mm'] = float(knife_mm)
                cfg['calibration']['calibrated'] = True
                save_config(cfg)
                result = json.dumps({
                    'ok': True,
                    'mm_per_pixel': mm_per_pixel,
                    'knife_mm': knife_mm
                })
            except Exception as e:
                result = json.dumps({'ok': False, 'msg': str(e)})
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(result.encode())

print("標定服務啟動: http://0.0.0.0:8001")
print(f"瀏覽器訪問: http://100.82.113.24:8001")
print("Ctrl+C 退出")
HTTPServer(('0.0.0.0', 8001), Handler).serve_forever()
