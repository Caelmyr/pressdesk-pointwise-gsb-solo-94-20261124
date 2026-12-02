"use strict";
/* Frame work-card rail work orders: analysis, Save proof storage and return
   photo verification. Coordinates and code rules live in pressdesk/rails.py. */

const railEl = id => document.getElementById(id);

const RAIL_STATUS = {
  ready: {label: "可开机长单", cls: "ok"},
  manual: {label: "导轨可通 · 整单退回人工", cls: "warn"},
  no_rail: {label: "三站无一根导轨可通", cls: "bad"},
  pending: {label: "待补拍", cls: "warn"},
  released: {label: "已放行", cls: "ok"},
  open: {label: "待回照", cls: "warn"},
};

const STATION_LABEL = {front: "前站", middle: "中站", rear: "后站"};
const PORT_LABEL = {front: "读标口", rear: "交纸槽"};

const R = {
  analysis: null,
  orders: [],
  order: null,
  sheetId: null,
};

function railPath(suffix = "") {
  return "/sheets/" + R.sheetId + suffix;
}

async function railRequest(path, method = "GET", data) {
  const options = {method};
  if (data instanceof FormData) options.body = data;
  else if (data !== undefined) {
    options.headers = {"Content-Type": "application/json"};
    options.body = JSON.stringify(data);
  }
  const response = await fetch("/press" + path, options);
  const message = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(railError(response.status, message.error || "") ||
      "Request failed (" + response.status + ").");
    error.pending = response.status === 428;
    throw error;
  }
  return message;
}

function railError(status, text) {
  if (status === 428) return "待补：" + text;
  if (status !== 422) return text;
  if (text.includes("channels")) return "退单（错标）：码牌三通道必须同值。" + text;
  if (text.includes("valid spacing")) return "退单（错标）：码值超出 0–4 mm 量程。" + text;
  if (text.includes("frame label") || text.includes("frame-mark"))
    return "退单（错标）：机架原标位置或 RGB 不符。" + text;
  if (text.includes("mislabelled")) return "退单（错标）：净空下限高于上限。" + text;
  if (text.includes("not one straight rail"))
    return "退单（松销）：三个实测码不在一根直导轨上（中站必须等于两端均值，端差≤2 mm）。";
  if (text.includes("clearance window")) return "退单：有站实测落在原单净空窗口之外。";
  if (text.includes("read-mark")) return "退单：承诺直交的读标口已落空（前站超过 0.50 mm）。";
  if (text.includes("hand-over")) return "退单：承诺直交的交接舌已落空（后站低于 3.50 mm）。";
  return "退单：" + text;
}

function railStatus(message, error = false) {
  const node = railEl("status");
  node.hidden = !message;
  node.textContent = message;
  node.classList.toggle("error", error);
}

function fmtMm(value) {
  return value === null || value === undefined ? "—" : Number(value).toFixed(2) + " mm";
}

function codeText(reading) {
  if (reading.state === "covered") return "240 遮盖·待测";
  if (reading.state === "out_of_frame") return "出框·待补";
  if (reading.state === "mismatched_channels") return "错标 RGB" + JSON.stringify(reading.rgb);
  if (reading.state === "out_of_range") return `错标 码${reading.code}→${reading.mm.toFixed(2)}mm`;
  return `码${reading.code} → ${reading.mm.toFixed(2)} mm`;
}

function renderAnalysis(analysis) {
  R.analysis = analysis;
  const box = railEl("railResult");
  box.hidden = false;
  const meta = RAIL_STATUS[analysis.status] || {label: analysis.status, cls: "warn"};
  const stations = analysis.stations.map(station => {
    const window = station.window_mm
      ? `净空窗口 ${fmtMm(station.window_mm[0])} – ${fmtMm(station.window_mm[1])}`
      : "无窗口（缺测，不拿邻站猜）";
    return `<div class="rail-station ${station.state}">
      <b>${STATION_LABEL[station.station]} · 走纸 ${station.travel_mm.toFixed(0)} mm · 原列${station.column}</b>
      <span>下限 ${codeText(station.lower)}</span>
      <span>上限 ${codeText(station.upper)}</span>
      <span class="window">${window}</span>
      ${station.reason ? `<em>${station.reason}</em>` : ""}
    </div>`;
  }).join("");
  const pairs = (analysis.pairs || []).map(pair => {
    const verdict = pair.feasible === null ? "待补" : pair.feasible ? "合得上" : "合不上";
    return `<span class="pair ${pair.feasible === null ? "warn" : pair.feasible ? "ok" : "bad"}">${
      STATION_LABEL[pair.pair[0]]}×${STATION_LABEL[pair.pair[1]]} ${verdict}</span>`;
  }).join("");
  const tiers = (analysis.tiers || []).map(tier => {
    const names = tier.direct_ports.length
      ? tier.direct_ports.map(p => PORT_LABEL[p]).join("+")
      : "不承诺直交";
    return `<span class="pair ${tier.feasible ? "ok" : "bad"}">${names}：${
      tier.feasible ? "可通" : "不可通"}${tier.lock ? ` · 锁 F ${fmtMm(tier.lock.front_mm)} R ${
      fmtMm(tier.lock.rear_mm)} · 余量 ${tier.slack_mm.toFixed(2)} mm` : ""}</span>`;
  }).join("");
  const lock = analysis.lock ? `<div class="rail-lock">
      <h3>实际导轨（一根直轨，中站=两端均值）</h3>
      <p>前端锁 <b>${fmtMm(analysis.lock.front_mm)}</b> · 中站 <b>${fmtMm(analysis.lock.middle_mm)}</b> ·
         后端锁 <b>${fmtMm(analysis.lock.rear_mm)}</b> · 最小余量 ${analysis.slack_mm.toFixed(2)} mm</p>
      <p class="commit">直交承诺：${
        analysis.commitments.direct_ports.map(p => "直交" + PORT_LABEL[p]).join("，") || "无（退回人工）"}
        <small>前站≤0.50 mm 进读标口 · 后站≥3.50 mm 出交接舌</small></p>
    </div>` : "";
  const saveButton = analysis.status === "ready"
    ? `<button class="primary" id="railSave">用 Save proof 存原单</button>` : "";
  box.innerHTML = `
    <div class="rail-headline ${meta.cls}"><b>${meta.label}</b><span>${analysis.headline}</span></div>
    <div class="rail-stations">${stations}</div>
    <div class="rail-pairs"><b>两两合轨</b>${pairs}</div>
    ${tiers ? `<div class="rail-pairs"><b>限位档核算</b>${tiers}</div>` : ""}
    ${lock}
    <div class="panel-buttons">${saveButton}</div>`;
  const save = railEl("railSave");
  if (save) {
    save.onclick = () => {
      const dialog = railEl("railOrderDialog");
      dialog.querySelector(".form-error").textContent = "";
      dialog.querySelector("form").reset();
      dialog.showModal();
    };
  }
}

function renderOrders() {
  const select = railEl("railOrderSelect");
  select.replaceChildren(new Option("选择已存导轨单", ""),
    ...R.orders.map(order => new Option(
      `${order.title} · ${RAIL_STATUS[order.status].label}`, order.id)));
  select.value = R.order ? R.order.id : "";
}

function renderOrder(order) {
  R.order = order;
  const box = railEl("railVerifyResult");
  const lock = order.lock;
  const history = order.verifications.map(item => {
    const v = item.verdict.status === "released";
    return `<div class="verify-row ${v ? "ok" : "bad"}">
      <span>${item.created_at.replace("T", " ").slice(0, 19)}</span>
      <b>${v ? "放行" : "未放行"}</b>
      <a href="/press${railPath(`/rail-orders/${order.id}/verifications/${item.id}/photo.png`)}" target="_blank">回照</a>
      <em>${item.verdict.headline}</em>
    </div>`;
  }).join("");
  box.hidden = false;
  box.innerHTML = `
    <div class="rail-headline ${RAIL_STATUS[order.status].cls}">
      <b>${RAIL_STATUS[order.status].label}</b><span>${order.title}</span>
    </div>
    <div class="rail-lock">
      <p>锁定 前端 ${fmtMm(lock.front_mm)} · 中站 ${fmtMm(lock.middle_mm)} · 后端 ${fmtMm(lock.rear_mm)}</p>
      <p class="commit">承诺直交：${order.commitments.direct_ports.map(p => PORT_LABEL[p]).join("、") || "无"}</p>
    </div>
    ${history ? `<div class="verify-history"><b>回照记录</b>${history}</div>` : ""}`;
}

async function loadRail(sheetId) {
  R.sheetId = sheetId;
  R.analysis = null;
  R.order = null;
  railEl("railResult").hidden = true;
  railEl("railVerifyResult").hidden = true;
  const hasPhoto = Boolean(railSheet().photo);
  railEl("railTitle").closest(".rail-panel").hidden = !hasPhoto;
  if (!hasPhoto) return;
  R.orders = await railRequest(railPath("/rail-orders"));
  renderOrders();
}

function railSheet() {
  return window.PressState.sheet;
}

window.PressRail = {loadRail};

railEl("railAnalyze").onclick = (() => {
  let busy = false;
  return async function () {
    if (busy) return;
    busy = true;
    try {
      const analysis = await railRequest(railPath("/rail-analysis"));
      renderAnalysis(analysis);
      railStatus(analysis.headline);
    } catch (error) {
      railStatus(error.message, !error.pending);
    } finally {
      busy = false;
    }
  };
})();

railEl("railOrderForm").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector("[type=submit]");
  submit.disabled = true;
  try {
    const order = await railRequest(railPath("/rail-orders"), "POST", {
      revision: railSheet().revision,
      title: new FormData(form).get("title"),
    });
    form.closest("dialog").close();
    R.orders = await railRequest(railPath("/rail-orders"));
    renderOrders();
    railEl("railOrderSelect").value = order.id;
    renderOrder(order);
    railStatus("导轨单已存：原照、净空窗口、实际锁位和直交承诺已随原单归档。");
  } catch (error) {
    form.querySelector(".form-error").textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

railEl("railOrderSelect").onchange = async () => {
  const id = railEl("railOrderSelect").value;
  railEl("railVerifyResult").hidden = !id;
  if (!id) {
    R.order = null;
    return;
  }
  renderOrder(await railRequest(railPath("/rail-orders/" + id)));
};

railEl("railVerifyBtn").onclick = () => {
  if (!R.order) return railStatus("先选择一张已存导轨单，再另拍同格实装照片。", true);
  railEl("railVerifyFile").click();
};

railEl("railVerifyFile").onchange = async event => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  const data = new FormData();
  data.append("photo", file);
  railStatus("回照核验中……");
  try {
    const doc = await railRequest(
      railPath(`/rail-orders/${R.order.id}/verify`), "POST", data);
    R.orders = await railRequest(railPath("/rail-orders"));
    renderOrders();
    railEl("railOrderSelect").value = doc.order.id;
    renderOrder(doc.order);
    railStatus(doc.verdict.headline);
  } catch (error) {
    railStatus(error.message, !error.pending);
    if (R.order) renderOrder(await railRequest(railPath("/rail-orders/" + R.order.id)));
  }
};
