import Papa from "papaparse";
import {
  brotherQl800Driver,
  phomemoM110Driver,
  supvanT50ProDriver,
  createLabelPrinterClient,
} from "@zaiko/label-printer/src";
import { encodeMonochromeBmpFromCanvas } from "@zaiko/label-image-generator/src/bmp/encode-monochrome-bmp";
import { drawCode128 } from "@zaiko/label-image-generator/src/barcodes/code128";
import {
  createCanvas,
  drawFixedTextWithEllipsis,
} from "@zaiko/label-image-generator/src/render/canvas-renderer";

// Code 128-B: start, data, checksum, stop and two 10-module quiet zones.
// Avoid fractional bars that disappear when the canvas is converted to 1 bit.
function render(label, { renderWidthPx: w, renderHeightPx: h }) {
  const canvas = createCanvas(w, h);
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "white";
  ctx.fillRect(0, 0, w, h);
  ctx.fillStyle = "black";
  const modules = (label.barcode.length + 2) * 11 + 13 + 20;
  const width = modules * Math.floor(w / modules);
  const bottom = Math.floor(h * 0.51);
  drawCode128(
    ctx,
    Math.floor((w - width) / 2),
    12,
    width,
    bottom - 12,
    label.barcode,
  );
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  ctx.font = "22px monospace";
  ctx.fillText(label.barcode, w / 2, bottom + 5, w - 12);
  drawFixedTextWithEllipsis(ctx, label.productName.replace(/\s+/g, " "), {
    x: w / 2,
    y: bottom + 36,
    maxWidth: w - 18,
    fontSize: w < 400 ? 24 : 32,
    fontWeight: "bold",
  });
  ctx.font = "18px system-ui";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText("登録日 " + label.registrationDate, w / 2, h - 8);
  return canvas;
}

const client = createLabelPrinterClient([
  brotherQl800Driver(),
  phomemoM110Driver(),
  supvanT50ProDriver(),
]);
const [file, model, media, preview, all, send, status, list] = [
  "file",
  "model",
  "media",
  "preview",
  "all",
  "send",
  "status",
  "list",
].map((id) => document.getElementById(id));
const choices = [];
for (const printer of client.listPrinters()) {
  for (const method of printer.supportedConnections) {
    const paper = printer.supportedMedia[0];
    choices.push({ printerId: printer.id, connectionMethod: method, paper });
    model.add(new Option(printer.displayName + " · " + method));
  }
}

let rows = [];
let busy = false;
const choice = () => choices[model.selectedIndex];
const selected = () => rows.filter((row) => row.check.checked);

function update() {
  const { paper } = choice();
  const queue = selected();
  file.disabled = model.disabled = busy;
  all.disabled = busy || !rows.length;
  all.checked = !!queue.length && queue.length === rows.length;
  all.indeterminate = !!queue.length && !all.checked;
  for (const row of rows) row.check.disabled = busy;
  send.disabled = busy || !queue.length;
  send.textContent = busy ? "送信中…" : queue.length + " 枚を一括印刷";
  media.textContent = paper.name + (queue.length ? " ／ 先頭のラベル" : "");
  preview.replaceChildren();
  if (queue.length) preview.append(render(queue[0].label, paper));
}

function parse(text) {
  const { data, errors, meta } = Papa.parse(text, {
    header: true,
    delimiter: ",",
    skipEmptyLines: true,
  });
  if (errors.length || meta.renamedHeaders || !data.length)
    throw Error("CSV の形式を確認してください。");
  const seen = new Set();
  return data.map(({ barcode, name, registrationDate, type }, i) => {
    const kinds = new Set(["Item", "Storage", "Location", "Space"]);
    // 24 Code 128-B characters fit the smallest supported 320 px label.
    if (
      !name?.trim() ||
      !kinds.has(type) ||
      !barcode ||
      !/^[!-~]{1,24}$/.test(barcode) ||
      seen.has(barcode) ||
      !/^\d{4}-\d{2}-\d{2}$/.test(registrationDate) ||
      !Number.isFinite(Date.parse(registrationDate)) ||
      new Date(registrationDate).toISOString().slice(0, 10) !== registrationDate
    )
      throw Error(i + 1 + " 件目が不正または重複しています。");
    seen.add(barcode);
    const check = document.createElement("input");
    check.type = "checkbox";
    check.checked = true;
    const label = { barcode, productName: name, registrationDate };
    return { check, label };
  });
}

file.onchange = async () => {
  rows = [];
  list.replaceChildren();
  busy = true;
  update();
  try {
    rows = parse(await file.files[0].text());
    for (const { check, label } of rows) {
      const li = document.createElement("li");
      const title = document.createElement("label");
      title.append(check, label.barcode + "　" + label.productName);
      li.append(title);
      list.append(li);
    }
    status.textContent = rows.length + " 件を読み込みました。";
  } catch (e) {
    status.textContent = e.message;
  } finally {
    busy = false;
    update();
  }
};
model.onchange = list.onchange = update;
all.onchange = () => {
  for (const row of rows) row.check.checked = all.checked;
  update();
};

send.onclick = async () => {
  const queue = selected();
  const { paper, printerId, connectionMethod } = choice();
  let session,
    done = 0;
  busy = true;
  update();
  status.textContent = "プリンターに接続中…";
  try {
    session = await client.connect({ printerId, connectionMethod });
    for (const { label, check } of queue) {
      const bmp = encodeMonochromeBmpFromCanvas(render(label, paper));
      await client.printBmp({ session, bmp, mediaId: paper.id });
      check.checked = false;
      status.textContent =
        ++done + " / " + queue.length + " 枚を送信しました。";
    }
  } catch (e) {
    status.textContent =
      done +
      " 枚送信後に停止しました。再送前に印刷結果を確認してください。 " +
      e.message;
  } finally {
    try {
      await session?.disconnect();
    } catch {
      status.textContent += " 切断に失敗しました。";
    }
    busy = false;
    update();
  }
};
update();
