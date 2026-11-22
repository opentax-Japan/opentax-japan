// OpenTax YELLOW レシート・領収書の QR（opentax-receipt/1。DESIGN §36）。
// 形の決まりと集計は src/opentax/receipt.py と同じ（validate・summarize）。通信しない。
"use strict";
const FORMAT = "opentax-receipt/1";
const $ = (id) => document.getElementById(id);
const yen = (n) => n.toLocaleString("ja-JP");
qrcode.stringToBytes = qrcode.stringToBytesFuncs["UTF-8"];   // 日本語は UTF-8 で入れる（既定のままだと化ける）

function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
  for (const c of kids) e.append(c);
  return e;
}

// ---- 1 作る ----
{ const n = new Date(); $("m-date").value = new Date(n.getTime() - n.getTimezoneOffset() * 60000).toISOString().slice(0, 10); }   // 端末の地方時の今日
$("m-make").addEventListener("click", () => {
  const rates = [];
  for (const r of [10, 8]) {
    const total = Math.floor(Number($(`m-${r}`).value) || 0);
    if (total > 0) rates.push([r, total, Math.floor(total * r / (100 + r))]);   // 税込から税率ごとに1回・切り捨て（施行令70条の10第2号）
  }
  const d = { v: FORMAT, kind: $("m-kind").value, iss: $("m-iss").value.trim() };
  const reg = $("m-reg").value.trim();
  if (reg) d.reg = reg;
  d.no = $("m-no").value.trim();
  d.date = $("m-date").value;
  const to = $("m-to").value.trim();
  if (to) d.to = to;
  d.total = rates.reduce((a, r) => a + r[1], 0);
  d.incl = 1;
  d.rates = rates;
  const naiyo = $("m-naiyo").value.trim();
  // 取引の内容（法第57条の4第1項第3号）。軽減税率の対象はその旨を書く
  d.items = rates.map(([r, t]) => [d.date, r === 8 ? `${naiyo}（軽減税率対象）` : naiyo, t, r]);
  let err;
  if (!naiyo) err = "取引の内容（品名・但し書き）を書いてください";
  else if (d.kind === "請求書" && !to) err = "請求書は宛名を書いてください（法第57条の4第1項第6号）";
  if (!err) try { validate(d); } catch (e) { err = e.message; }
  if (err) { alert(err); return; }
  let text = JSON.stringify(d);
  if (new TextEncoder().encode(text).length > 330) {   // receipt.py の make と同じく、入りきらなければ明細を省く（内容は印字に残る）
    delete d.items;
    d.items_omitted = 1;
    text = JSON.stringify(d);
  }
  if (new TextEncoder().encode(text).length > 330) { alert("発行者名・宛名が長すぎて QR が細かくなります。短くしてください"); return; }
  const qr = qrcode(0, "M");
  qr.addData(text);
  qr.make();
  $("m-qr").innerHTML = qr.createSvgTag({ cellSize: 4, margin: 4, scalable: true });
  const lines = [`${d.kind}　${d.iss}`, reg ? `登録番号 ${reg}` : "（適格請求書発行事業者の登録番号なし）", `No. ${d.no}　${d.date}`];
  if (to) lines.push(`${to} 様`);
  lines.push(`内容：${naiyo}`);
  for (const [r, t, tax] of rates) lines.push(`${r === 8 ? "8％対象（軽減税率）" : "10％対象"} ${yen(t)}円（うち消費税等 ${yen(tax)}円）`);
  lines.push(`合計 ${yen(d.total)}円（税込）`);
  $("m-text").replaceChildren(...lines.map((s) => el("div", {}, s)));
  $("m-out").hidden = false;
});
$("m-print").addEventListener("click", () => {   // 作った書類だけを刷る
  document.body.classList.add("printing-receipt");
  // スマホのブラウザは print() が待たずに戻るので、印刷が終わってから外す
  window.addEventListener("afterprint", () => document.body.classList.remove("printing-receipt"), { once: true });
  window.print();
});

// ---- 形の確かめ（receipt.py の validate と同じ） ----
function validate(d) {
  const dateRe = /^(19|20)[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$/;
  if (!d || d.v !== FORMAT) throw new Error(`${FORMAT} の QR ではありません`);
  for (const k of ["iss", "no"]) if (typeof d[k] !== "string" || !d[k].trim()) throw new Error(`${k} がありません`);
  if ("reg" in d && !/^T[0-9]{13}$/.test(String(d.reg))) throw new Error(`登録番号は T＋13桁です: ${d.reg}`);
  if (!dateRe.test(d.date || "")) throw new Error(`日付は YYYY-MM-DD です: ${d.date}`);
  if (!Number.isInteger(d.total)) throw new Error("total がありません");
  if (![0, 1, undefined].includes(d.incl)) throw new Error("incl は 1（税込）か 0（税抜）です");
  if (!Array.isArray(d.rates) || !d.rates.length) throw new Error("rates（税率ごとの合計と消費税額）がありません");
  const seen = new Set();
  for (const r of d.rates) {
    if (!(Array.isArray(r) && r.length === 3 && [8, 10].includes(r[0]) && Number.isInteger(r[1]) && Number.isInteger(r[2]))) throw new Error(`rates の形が違います: ${JSON.stringify(r)}`);
    if (seen.has(r[0])) throw new Error(`rates に税率 ${r[0]}% が2回あります`);
    seen.add(r[0]);
    if (r[1] < 0 || r[2] < 0) throw new Error("マイナスの金額（返還インボイス）は対象外です");
    const den = (d.incl ?? 1) ? 100 + r[0] : 100;   // 税率ごとに1回計算した額から ±1円未満（端数処理は自由。令70条の10）
    if (Math.abs(r[2] * den - r[1] * r[0]) >= den) throw new Error(`消費税額等 ${r[2]} が ${r[0]}％の合計 ${r[1]} から計算した額と合いません`);
  }
  for (const it of d.items || []) {
    if (!(Array.isArray(it) && (it.length === 3 || it.length === 4))) throw new Error(`items の形が違います: ${JSON.stringify(it)}`);
    if (it[0] !== "" && it[0] !== null && !dateRe.test(String(it[0]))) throw new Error(`items の取引日は YYYY-MM-DD です: ${it[0]}`);
    if (it[2] !== null && !Number.isInteger(it[2])) throw new Error(`items の金額は整数です: ${it[2]}`);
    if (it.length === 4 && ![8, 10].includes(it[3])) throw new Error(`items の税率は 8 か 10 です: ${it[3]}`);
  }
  if (d.rates.reduce((a, r) => a + r[1], 0) !== d.total) throw new Error("rates の合計が total と合いません");
  return d;
}

// ---- 2 読む ----
const texts = [];
async function detect(source) {
  if (!("BarcodeDetector" in window)) throw new Error("このブラウザは QR の読み取り（BarcodeDetector）に対応していません。読んだ文字列を欄に貼ってください");
  const det = new BarcodeDetector({ formats: ["qr_code"] });
  return (await det.detect(source)).map((b) => b.rawValue);
}
function addText(t) {
  if (t && !texts.includes(t)) { texts.push(t); $("r-paste").value = texts.join("\n"); }
}
$("r-files").addEventListener("change", async (ev) => {
  for (const f of ev.target.files) {
    try {
      const found = await detect(await createImageBitmap(f));
      if (!found.length) $("r-msg").textContent = `${f.name}: QR が見つかりません`;
      found.forEach(addText);
    } catch (e) { $("r-msg").textContent = e.message; break; }
  }
  ev.target.value = "";
});
$("r-camera").addEventListener("click", async () => {
  const v = $("r-video");
  try {
    v.srcObject = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
    v.hidden = false;
    await v.play();
    const tick = async () => {
      if (v.hidden) return;
      try { (await detect(v)).forEach(addText); } catch (e) { $("r-msg").textContent = e.message; return stop(); }
      setTimeout(tick, 400);
    };
    const stop = () => { v.hidden = true; v.srcObject.getTracks().forEach((t) => t.stop()); $("r-msg").textContent = "カメラを止めました"; };
    v.onclick = stop;
    $("r-msg").textContent = "読んでいます（映像を押すと止まります）";
    tick();
  } catch (e) { $("r-msg").textContent = `カメラを使えません: ${e.message}`; }
});

// receipt.py の summarize と同じ数え方
function summarize(rs) {
  const out = { count: 0, skipped: [], rates: {}, incl: null };
  const seen = new Set();
  const who = (r) => r.reg || r.iss;
  const isInvoice = (r) => String(r.kind ?? "").includes("請求");
  const invoices = new Set(rs.filter(isInvoice).map((r) => `${who(r)}\u0000${r.no}`));
  for (const r of rs) {
    const key = [who(r), r.no, String(r.kind ?? ""), r.date, r.total].join("\u0000");
    if (seen.has(key)) { out.skipped.push(`${r.iss} ${r.no}: 同じ書類を2回読みました`); continue; }
    seen.add(key);
    if (!isInvoice(r) && r.ref && invoices.has(`${who(r)}\u0000${r.ref}`)) { out.skipped.push(`${r.iss} ${r.no}: 請求書 ${r.ref} の入金の領収書なので数えません`); continue; }
    const incl = r.incl ?? 1;
    if (out.incl === null) out.incl = incl;
    else if (out.incl !== incl) throw new Error("税込（incl 1）と税抜（incl 0）の書類が混ざっています");
    const side = r.reg ? "invoice" : "non_invoice";
    for (const [rate, total, tax] of r.rates) {
      out.rates[rate] ??= { invoice: { total: 0, tax: 0 }, non_invoice: { total: 0, tax: 0 } };
      out.rates[rate][side].total += total;
      out.rates[rate][side].tax += tax;
    }
    out.count += 1;
  }
  return out;
}

let last = null;
$("r-sum").addEventListener("click", () => {
  const rs = [], bad = [];
  for (const line of $("r-paste").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean)) {
    try { rs.push(validate(JSON.parse(line))); } catch (e) { bad.push(`${line.slice(0, 30)}…: ${e.message}`); }
  }
  let s;
  try { s = summarize(rs); } catch (e) { $("r-msg").replaceChildren(el("div", {}, e.message), ...bad.map((x) => el("div", {}, `読めなかった: ${x}`))); return; }
  last = { receipts: rs, summary: s };
  $("r-msg").replaceChildren(el("div", {}, `${s.count}枚を集計しました。`), ...s.skipped.map((x) => el("div", {}, `数えなかった: ${x}`)), ...bad.map((x) => el("div", {}, `読めなかった: ${x}`)));
  $("r-table").tBodies[0].replaceChildren(...rs.map((r) => el("tr", {}, el("td", {}, r.iss), el("td", {}, r.kind || ""), el("td", {}, r.no), el("td", {}, r.date), el("td", {}, r.reg || "なし"), el("td", { class: "num" }, yen(r.total)))));
  $("r-total").tBodies[0].replaceChildren(...Object.entries(s.rates).map(([rate, v]) => el("tr", {}, el("td", {}, `${rate}％`),
    ...[v.invoice.total, v.invoice.tax, v.non_invoice.total, v.non_invoice.tax].map((n) => el("td", { class: "num" }, yen(n))))));
  $("r-table").hidden = $("r-total").hidden = $("r-save").hidden = !rs.length;
});
$("r-save").addEventListener("click", () => {
  const a = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify(last, null, 1)], { type: "application/json" })), download: "レシート集計.json" });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
});
