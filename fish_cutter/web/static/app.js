// ============================================================
// FishCutter 前端 v2 - 三摄像头 + 清洗检测
// ============================================================

const FISH_TYPE_NAMES = {
  bass:         "鲈鱼",
  grass_carp:   "草鱼",
  catfish:      "鲶鱼",
  crucian_carp: "鲫鱼"
};

const STATE_LABELS = {
  idle:           "待机",
  detecting:      "识别中",
  transport:      "传送/切鱼",
  paused:         "已暂停",
  error:          "错误",
  washing_check:  "清洗检测",
  rewashing:      "重新冲洗"
};
const STATE_CLASS = {
  idle:           "state-idle",
  detecting:      "state-detecting",
  transport:      "state-transport",
  paused:         "state-paused",
  error:          "state-error",
  washing_check:  "state-detecting",
  rewashing:      "state-transport"
};

function formatUptime(sec) {
  sec = Math.floor(sec);
  const h = String(Math.floor(sec / 3600)).padStart(2, "0");
  const m = String(Math.floor((sec % 3600) / 60)).padStart(2, "0");
  const s = String(sec % 60).padStart(2, "0");
  return `${h}:${m}:${s}`;
}

function normalizeAddr(addr) {
  addr = addr.trim();
  if (!addr) return null;
  if (!/^https?:\/\//.test(addr)) addr = "http://" + addr;
  return addr.replace(/\/$/, "");
}

function escapeHtml(s) {
  if (s == null) return "";
  return String(s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

// =============== 机器连接封装 ===============
class MachineConnection {
  constructor(addr, onUpdate) {
    this.addr = addr;
    this.onUpdate = onUpdate;
    this.ws = null;
    this.reconnectTimer = null;
    this.status = null;
    this.frames = { side: null, top: null, bottom: null };
    this.online = false;
    this.frameCount = 0;
    this.fpsTimer = 0;
    this.fps = 0;
  }

  connect() {
    const wsUrl = this.addr.replace(/^http/, "ws") + "/ws";
    try { this.ws = new WebSocket(wsUrl); }
    catch (e) { this.scheduleReconnect(); return; }

    this.ws.onopen  = () => { this.online = true;  this.onUpdate(this, "connect"); };
    this.ws.onclose = () => { this.online = false; this.onUpdate(this, "disconnect"); this.scheduleReconnect(); };
    this.ws.onerror = () => { try { this.ws.close(); } catch(e){} };
    this.ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "frames") {
          this.frames = msg.data;
          this.frameCount++;
          const now = Date.now();
          if (now - this.fpsTimer > 1000) {
            this.fps = this.frameCount;
            this.frameCount = 0;
            this.fpsTimer = now;
          }
          this.onUpdate(this, "frames");
        } else if (msg.type === "status") {
          this.status = msg.data;
          this.onUpdate(this, "status");
        }
      } catch(e) {}
    };
  }

  scheduleReconnect() {
    if (this.reconnectTimer) return;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, 3000);
  }

  close() {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    if (this.ws) { this.ws.onclose = null; try { this.ws.close(); } catch(e){} }
  }

  async api(path, body = null, method = "POST") {
    const r = await fetch(this.addr + path, {
      method,
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : null
    });
    return r.json();
  }
}

// =============== 单机模式 ===============
class SingleMode {
  constructor() {
    this.conn = null;
    this.activeCam = "side";
    this.loopEnabled = false;
    this._loopClickTime = 0;
    this._pipelineClickTime = 0;
    this._clientLogs = [];
    this.bindEvents();
  }

  start() {
    this.conn = new MachineConnection(
      window.location.origin,
      (c, kind) => this.onUpdate(c, kind)
    );
    this.conn.connect();
    this._drawChart(new Array(24).fill(0));
    document.getElementById("cam-overlay-box").style.display = "";
  }

  stop() {
    if (this.conn) { this.conn.close(); this.conn = null; }
  }

  bindEvents() {
    document.getElementById("btn-start").onclick = () => this.api("/api/start");
    document.getElementById("btn-pause").onclick = () => this.api("/api/pause");
    document.getElementById("btn-estop").onclick = () => this.api("/api/emergency_stop");
    document.getElementById("btn-reset-counter").onclick = () => {
      if (confirm("确定重置计数？")) this.api("/api/reset_counter");
    };
    document.getElementById("btn-set-offset").onclick = () => {
      const v = parseFloat(document.getElementById("input-offset").value) || 0;
      this.api("/api/set_offset", { offset_mm: v });
    };
    document.getElementById("btn-set-threshold").onclick = () => {
      const v = parseFloat(document.getElementById("input-threshold").value) || 0.05;
      this.api("/api/cleanliness/threshold", { threshold: v });
    };
    document.getElementById("btn-toggle-loop").onclick = async () => {
      const prev = this.loopEnabled;
      const next = !prev;
      this._setLoopUI(next);
      this._loopClickTime = Date.now();
      const r = await this.api("/api/position/toggle");
      if (!r || !r.ok) this._setLoopUI(prev);
    };

    // DC 马达调速滑块
    const REV_COLOR = "#f59e0b", FWD_COLOR = "#2563eb", NEUTRAL = "#e4e8ef";
    const updateSliderTrack = (slider) => {
      const v = parseInt(slider.value);
      const pct = ((v + 65) / 130) * 100; // 0% at -65, 50% at 0, 100% at +65
      const mid = 50;
      const fill = v < 0 ? REV_COLOR : v > 0 ? FWD_COLOR : NEUTRAL;
      const start = Math.min(pct, mid);
      const end   = Math.max(pct, mid);
      slider.style.setProperty('--track-fill',
        `linear-gradient(to right, ${NEUTRAL} 0%, ${NEUTRAL} ${start}%, ${fill} ${start}%, ${fill} ${end}%, ${NEUTRAL} ${end}%, ${NEUTRAL} 100%)`);
    };
    const setupDcSlider = (sliderId, valId, motorId) => {
      const slider = document.getElementById(sliderId);
      const valEl = document.getElementById(valId);
      updateSliderTrack(slider);
      slider.oninput = () => {
        const v = parseInt(slider.value);
        valEl.textContent = (v >= 0 ? "+" : "") + v + "%";
        updateSliderTrack(slider);
        clearTimeout(window["_dcTimer" + motorId]);
        window["_dcTimer" + motorId] = setTimeout(() => {
          this.api("/api/dc_speed", { motor: motorId, speed: v });
          this._addLog("info", `DC 马达 ${motorId} 调速 → ${v >= 0 ? "+" : ""}${v}%`);
        }, 80);
      };
    };
    setupDcSlider("slider-dc1", "val-dc1", 1);
    setupDcSlider("slider-dc2", "val-dc2", 2);

    // 流程模式选择（点击立即更新 UI）
    document.querySelectorAll(".pipeline-btn").forEach(btn => {
      btn.onclick = async () => {
        const mode = btn.dataset.mode;
        const prevActive = document.querySelector(".pipeline-btn.active");
        const prevMode = prevActive ? prevActive.dataset.mode : "full";
        // 乐观更新
        document.querySelectorAll(".pipeline-btn").forEach(b => {
          b.classList.toggle("active", b.dataset.mode === mode);
        });
        this._pipelineClickTime = Date.now();
        const r = await this.api("/api/pipeline_mode", { mode: mode });
        if (!r || !r.ok) {
          // API 失败，还原
          document.querySelectorAll(".pipeline-btn").forEach(b => {
            b.classList.toggle("active", b.dataset.mode === prevMode);
          });
        }
      };
    });

    // 摄像头切换按钮
    document.querySelectorAll(".cam-sel-btn").forEach(btn => {
      btn.onclick = () => this.switchCam(btn.dataset.cam);
    });

    // 缩略图点击切换
    document.querySelectorAll(".thumb-item").forEach(item => {
      item.onclick = () => this.switchCam(item.dataset.cam);
    });
  }

  switchCam(cam) {
    this.activeCam = cam;
    document.querySelectorAll(".cam-sel-btn").forEach(b => {
      b.classList.toggle("active", b.dataset.cam === cam);
    });
    document.querySelectorAll(".thumb-item").forEach(t => {
      t.classList.toggle("active", t.dataset.cam === cam);
    });
    const titles = {
      side:   "侧面摄像头（鱼头识别）",
      top:    "顶部摄像头（位置闭环）",
      bottom: "底部摄像头（清洗检测）"
    };
    document.getElementById("main-cam-title").textContent =
      titles[cam] || cam;
    // 只有侧面摄像头才显示叠加资讯框
    document.getElementById("cam-overlay-box").style.display =
      cam === "side" ? "" : "none";
    if (this.conn?.frames?.[cam]) {
      document.getElementById("main-cam-img").src =
        "data:image/jpeg;base64," + this.conn.frames[cam];
    }
  }

  async _loadFishTypes() {
    try {
      if (!this.conn) return;
      const r = await this.conn.api("/api/fish_types", null, "GET");
      if (r.ok && r.types) {
        // 鱼种名称已在前端 FISH_TYPE_NAMES 定义，此处仅验证后端可用
        console.log("Fish types loaded:", r.types.map(t => t.name).join(", "));
      }
    } catch (e) {
      console.error("loadFishTypes", e);
    }
  }

  async api(path, body) {
    if (!this.conn) return null;
    try { return await this.conn.api(path, body); }
    catch(e) { console.error(e); return null; }
  }

  onUpdate(conn, kind) {
    if (kind === "connect" || kind === "disconnect") {
      const ind = document.getElementById("conn-indicator");
      ind.classList.toggle("online", conn.online);
      ind.querySelector(".text").textContent =
        conn.online ? "已连接" : "未连接";
      if (conn.online) this._loadFishTypes();
    }

    if (kind === "frames" && conn.frames) {
      // 主画面
      const mainFrame = conn.frames[this.activeCam];
      if (mainFrame) {
        document.getElementById("main-cam-img").src =
          "data:image/jpeg;base64," + mainFrame;
      }
      document.getElementById("main-cam-fps").textContent =
        `${conn.fps} FPS`;
      document.getElementById("cam-overlay-box").style.display =
        this.activeCam === "side" ? "" : "none";

      // 缩略图（显示另外两路）
      ["side", "top", "bottom"].forEach(key => {
        const el = document.getElementById(`thumb-img-${key}`);
        if (el && conn.frames[key]) {
          el.src = "data:image/jpeg;base64," + conn.frames[key];
        }
      });
    }

    if (kind === "status" && conn.status) {
      this.renderStatus(conn.status);
    }
  }

  renderStatus(s) {
    // KPI 状态
    const stateEl = document.getElementById("kpi-state");
    stateEl.textContent = STATE_LABELS[s.state] || s.state;
    stateEl.className = "kpi-value " + (STATE_CLASS[s.state] || "");

    document.getElementById("kpi-total").textContent = s.total_processed;
    document.getElementById("kpi-uptime").textContent =
      formatUptime(s.uptime_sec);

    // 鱼种监视 - 显示各鱼种计数
    const countsEl = document.getElementById("kpi-process-counts");
    const counts = s.fish_type_counts || {};
    const currentType = s.fish_type || "bass";
    if (Object.keys(counts).length === 0) {
      countsEl.innerHTML = '<div class="process-count-item">—</div>';
    } else {
      countsEl.innerHTML = Object.entries(counts).map(([id, n]) => {
        const name = FISH_TYPE_NAMES[id] || id;
        const activeClass = id === currentType ? " active-type" : "";
        return `<div class="process-count-item${activeClass}">
          <span class="type-name">${name}</span>
          <span class="type-count">${n}</span>
        </div>`;
      }).join("");
    }

    // 流程模式按钮状态（来自 status 同步，但 1s 内刚点击过则跳过）
    if (s.pipeline_mode && Date.now() - this._pipelineClickTime > 1000) {
      document.querySelectorAll(".pipeline-btn").forEach(b => {
        b.classList.toggle("active", b.dataset.mode === s.pipeline_mode);
      });
    }

    // 闭环开关状态（来自 status 同步，但 1s 内刚点击过则跳过）
    if (Date.now() - this._loopClickTime > 1000) {
      this._setLoopUI(!!s.position_loop_enabled);
    }

    // 清洗状态 KPI
    const cleanEl = document.getElementById("kpi-clean");
    if (s.last_clean === null || s.last_clean === undefined) {
      cleanEl.textContent = "—";
      cleanEl.className = "kpi-value unknown";
    } else if (s.last_clean) {
      cleanEl.textContent = "✓ 清洁";
      cleanEl.className = "kpi-value clean";
    } else {
      const ratio = s.last_dirty_ratio
        ? (s.last_dirty_ratio * 100).toFixed(1) + "%"
        : "";
      cleanEl.textContent = `✗ 未清洁 ${ratio}`;
      cleanEl.className = "kpi-value dirty";
    }

    // 底部缩略图 badge
    const badge = document.getElementById("badge-bottom");
    if (s.last_clean === true) {
      badge.textContent = "✓ 清洁";
      badge.className = "thumb-badge clean";
    } else if (s.last_clean === false) {
      badge.textContent = "✗ 未清洁";
      badge.className = "thumb-badge dirty";
    }

    // 叠加信息
    document.getElementById("ov-cut").textContent =
      s.last_cut_point_px
        ? `${s.last_cut_point_px[0]}, ${s.last_cut_point_px[1]}`
        : "—";
    document.getElementById("ov-dist").textContent =
      s.last_distance_mm != null
        ? `${s.last_distance_mm.toFixed(1)} mm` : "—";
    document.getElementById("ov-conf").textContent =
      s.last_conf != null ? s.last_conf.toFixed(2) : "—";

    // 健康指示
    this._health("health-camera", s.camera_ok);
    this._health("health-serial",  s.serial_ok);
    this._health("health-calib",   s.calibrated);
    this._health("health-loop",    s.position_loop_enabled || false);

    // 日志（合并 server + client 按时间排序）
    const list = document.getElementById("logs-list");
    const serverItems = (s.events || []).slice().reverse().slice(0, 30).map(e => ({
      ts: e.timestamp, msg: e.message, level: e.level
    }));
    const clientItems = this._clientLogs.slice(-10).map(e => ({
      ts: e.ts, msg: e.message, level: e.level
    }));
    const allItems = [...serverItems, ...clientItems]
      .sort((a, b) => b.ts.localeCompare(a.ts))
      .slice(0, 40);
    list.innerHTML = allItems.map(e => `
      <div class="log-entry ${e.level}">
        <span class="ts">${e.ts}</span>
        <span class="msg">${escapeHtml(e.msg)}</span>
      </div>
    `).join("");

    // 图表
    if (s.hourly_counts) this._drawChart(s.hourly_counts);
  }

  _health(id, ok) {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.toggle("ok",  !!ok);
    el.classList.toggle("bad", !ok);
  }

  _addLog(level, message) {
    const list = document.getElementById("logs-list");
    if (!list) return;
    const ts = new Date().toTimeString().slice(0, 8);
    // 存入客户端阵列，避免被 renderStatus 冲掉
    this._clientLogs.push({ level, message, ts });
    if (this._clientLogs.length > 20) this._clientLogs.shift();
    const div = document.createElement("div");
    div.className = `log-entry ${level}`;
    div.innerHTML = `<span class="ts">${ts}</span><span class="msg">${escapeHtml(message)}</span>`;
    list.prepend(div);
    while (list.children.length > 60) list.lastChild.remove();
  }

  _setLoopUI(enabled) {
    this.loopEnabled = enabled;
    const btn = document.getElementById("btn-toggle-loop");
    btn.classList.toggle("on", enabled);
    btn.querySelector(".toggle-label").textContent =
      enabled ? "启用" : "停用";
  }

  _drawChart(data) {
    const canvas = document.getElementById("chart-hourly");
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    canvas.width  = rect.width  * dpr;
    canvas.height = rect.height * dpr;
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    const W = rect.width, H = rect.height;
    const pad = { t: 10, r: 8, b: 24, l: 28 };
    const cW = W - pad.l - pad.r, cH = H - pad.t - pad.b;
    const maxVal = Math.max(...data, 1);
    const niceMax = Math.ceil(maxVal / 5) * 5;
    ctx.clearRect(0, 0, W, H);
    ctx.strokeStyle = "#e4e8ef"; ctx.lineWidth = 1;
    ctx.fillStyle = "#94a3b8";
    ctx.font = "10px -apple-system, sans-serif";
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + cH * (i / 4);
      const val = Math.round(niceMax * (1 - i / 4));
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(pad.l + cW, y); ctx.stroke();
      ctx.textAlign = "right"; ctx.textBaseline = "middle";
      ctx.fillText(val, pad.l - 4, y);
    }
    const barCount = data.length;
    const barGap = 2;
    const barW = (cW - barGap * (barCount - 1)) / barCount;
    const cur = new Date().getHours();
    for (let i = 0; i < barCount; i++) {
      const h = (data[i] / niceMax) * cH;
      const x = pad.l + i * (barW + barGap);
      const y = pad.t + cH - h;
      ctx.fillStyle = i === cur ? "#2563eb" : "#93c5fd";
      const r = Math.min(3, barW / 2, h || 0);
      if (h > 0) {
        ctx.beginPath();
        ctx.moveTo(x + r, y);
        ctx.lineTo(x + barW - r, y);
        ctx.quadraticCurveTo(x + barW, y, x + barW, y + r);
        ctx.lineTo(x + barW, y + h); ctx.lineTo(x, y + h);
        ctx.lineTo(x, y + r);
        ctx.quadraticCurveTo(x, y, x + r, y);
        ctx.closePath(); ctx.fill();
      }
    }
    ctx.fillStyle = "#94a3b8"; ctx.textAlign = "center"; ctx.textBaseline = "top";
    for (let i = 0; i < barCount; i += 3) {
      const x = pad.l + i * (barW + barGap) + barW / 2;
      ctx.fillText(`${i}`, x, pad.t + cH + 6);
    }
  }
}

// =============== 多机模式 ===============
class MultiMode {
  constructor() {
    this.connections = new Map();
    this.addrs = JSON.parse(localStorage.getItem("fc_addrs") || "[]");
    this.bindEvents();
  }

  start() {
    for (const addr of this.addrs) this.addConn(addr);
    this.render();
  }

  stop() {
    for (const c of this.connections.values()) c.close();
    this.connections.clear();
  }

  bindEvents() {
    document.getElementById("btn-add-machine").onclick = () => {
      const addr = normalizeAddr(
        document.getElementById("input-new-addr").value);
      if (!addr || this.addrs.includes(addr)) return;
      this.addrs.push(addr);
      localStorage.setItem("fc_addrs", JSON.stringify(this.addrs));
      this.addConn(addr);
      document.getElementById("input-new-addr").value = "";
      this.render();
    };
  }

  addConn(addr) {
    const c = new MachineConnection(addr, () => this.render());
    c.connect();
    this.connections.set(addr, c);
  }

  removeConn(addr) {
    const c = this.connections.get(addr);
    if (c) { c.close(); this.connections.delete(addr); }
    this.addrs = this.addrs.filter(a => a !== addr);
    localStorage.setItem("fc_addrs", JSON.stringify(this.addrs));
    this.render();
  }

  render() {
    const conns = Array.from(this.connections.values());
    const online = conns.filter(c => c.online).length;
    const total = conns.reduce(
      (s, c) => s + (c.status?.total_processed || 0), 0);
    document.getElementById("sum-total").textContent     = conns.length;
    document.getElementById("sum-online").textContent    = online;
    document.getElementById("sum-offline").textContent   = conns.length - online;
    document.getElementById("sum-processed").textContent = total;

    const grid = document.getElementById("machine-grid");
    grid.innerHTML = "";
    for (const c of conns) grid.appendChild(this.buildCard(c));
  }

  buildCard(c) {
    const el = document.createElement("div");
    el.className = "machine-card" + (c.online ? "" : " offline");
    const name  = c.status?.machine_name || c.addr;
    const state = c.status?.state || "idle";
    const proc  = c.status?.total_processed ?? "—";
    const up    = c.status?.uptime_sec !== undefined
      ? formatUptime(c.status.uptime_sec) : "—";
    const clean = c.status?.last_clean;
    const cleanBadge = clean === true
      ? '<span style="color:#15803d">✓ 清洁</span>'
      : clean === false
        ? '<span style="color:#b91c1c">✗ 未清洁</span>'
        : "—";

    // 显示侧面摄像头
    const frame = c.frames?.side;
    const preview = frame
      ? `<img src="data:image/jpeg;base64,${frame}" alt="side" />`
      : `<div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:#64748b;font-size:12px;">${c.online ? "等待画面..." : "离线"}</div>`;

    el.innerHTML = `
      <div class="machine-head">
        <div class="machine-name">${escapeHtml(name)}</div>
        <span class="machine-status-badge ${c.online ? "online" : "offline"}">
          <span class="dot"></span>
          ${c.online ? (STATE_LABELS[state] || state) : "离线"}
        </span>
      </div>
      <div class="machine-preview">${preview}</div>
      <div class="machine-meta">
        <div class="machine-meta-item">
          <span class="machine-meta-label">处理数</span>
          <span class="machine-meta-value">${proc}</span>
        </div>
        <div class="machine-meta-item">
          <span class="machine-meta-label">运行时间</span>
          <span class="machine-meta-value">${up}</span>
        </div>
        <div class="machine-meta-item">
          <span class="machine-meta-label">清洗状态</span>
          <span class="machine-meta-value">${cleanBadge}</span>
        </div>
        <div class="machine-meta-item">
          <span class="machine-meta-label">重洗次数</span>
          <span class="machine-meta-value">${c.status?.rewash_count ?? "—"}</span>
        </div>
      </div>
      <div class="machine-actions">
        <button class="btn btn-sec"    data-a="start">启动</button>
        <button class="btn btn-warn"   data-a="pause">暂停</button>
        <button class="btn btn-danger" data-a="estop">急停</button>
        <button class="btn btn-ghost"  data-a="remove">移除</button>
      </div>
    `;
    el.querySelector("[data-a=start]").onclick  = () => c.api("/api/start");
    el.querySelector("[data-a=pause]").onclick  = () => c.api("/api/pause");
    el.querySelector("[data-a=estop]").onclick  = () => c.api("/api/emergency_stop");
    el.querySelector("[data-a=remove]").onclick = () => {
      if (confirm(`移除 ${c.addr}？`)) this.removeConn(c.addr);
    };
    return el;
  }
}

// =============== 入口 ===============
let singleMode, multiMode, currentMode;

function initApp() {
  singleMode = new SingleMode();
  multiMode  = new MultiMode();
  currentMode = "single";

  document.getElementById("mode-single").onclick = () => switchMode("single");
  document.getElementById("mode-multi") .onclick = () => switchMode("multi");

  singleMode.start();
}

function switchMode(mode) {
  if (mode === currentMode) return;
  currentMode = mode;
  document.getElementById("mode-single").classList.toggle("active", mode === "single");
  document.getElementById("mode-multi") .classList.toggle("active", mode === "multi");
  document.getElementById("single-view").style.display = mode === "single" ? "" : "none";
  document.getElementById("multi-view") .style.display = mode === "multi"  ? "" : "none";
  if (mode === "single") { multiMode.stop();  singleMode.start(); }
  else                   { singleMode.stop(); multiMode.start();  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initApp);
} else {
  initApp();
}
