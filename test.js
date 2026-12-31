import test from "node:test";
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { createServer } from "node:http";
import { readFileSync, writeFileSync } from "node:fs";
import Papa from "papaparse";

const csv = process.env.TEST_CSV
  ? readFileSync(process.env.TEST_CSV)
  : Buffer.from(
      'key,resourceId,type,name,barcode,registrationDate\na,1,Storage,箱,ZB1234567,2026-01-01\nb,2,Item,"赤, 青",ZIABCDEFG,2026-01-01',
    );
const labels = Papa.parse(csv.toString(), {
  header: true,
  skipEmptyLines: true,
}).data;

// Only replace browser device APIs. Real drivers still render and packetize each label.
function devices() {
  window.jobs = { closed: 0, bytes: 0, pages: [], lines: [] };
  const j = window.jobs;
  const close = () => j.closed++;
  const write = (data) => {
    j.bytes += data.length;
  };
  Object.defineProperty(navigator, "usb", {
    value: {
      requestDevice: async () => ({
        configuration: {
          interfaces: [
            {
              interfaceNumber: 1,
              alternates: [
                {
                  endpoints: [
                    { type: "bulk", direction: "out", endpointNumber: 1 },
                  ],
                },
              ],
            },
          ],
        },
        open() {},
        claimInterface() {},
        releaseInterface() {},
        close,
        transferOut(endpoint, data) {
          if (j.fail && j.pages.length) throw Error("offline");
          write(data);
          if (data.length <= 64) (j.usb ??= []).push(...data);
          if (data.length === 90) j.lines.push(...data);
          if (data.length === 1 && data[0] === 12) {
            j.pages.push(j.lines);
            j.lines = [];
          }
          return { status: "ok" };
        },
      }),
    },
  });
  Object.defineProperty(navigator, "bluetooth", {
    value: {
      requestDevice: async () => ({
        gatt: {
          connected: true,
          connect() {
            return this;
          },
          disconnect: close,
          getPrimaryService() {
            return {
              getCharacteristic() {
                return {
                  properties: { write: true },
                  writeValue(data) {
                    write(data);
                    (j.ble ??= []).push(...data);
                  },
                };
              },
            };
          },
        },
      }),
    },
  });
  Object.defineProperty(navigator, "hid", {
    value: {
      requestDevice: async () => [
        {
          opened: true,
          open() {},
          close,
          removeEventListener() {},
          addEventListener(_, fn) {
            this.receive = fn;
          },
          sendReport(_, data) {
            if (j.remaining > 0) {
              j.hid.at(-1).push(...data.slice(0, j.remaining));
              j.remaining -= data.length;
            } else if (data[0] === 192 && data[1] === 64 && data[4] === 92) {
              (j.hid ??= []).push([]);
              j.remaining = data[2] * 256 + data[3];
            }
            write(data);
            this.receive({ data: new DataView(new ArrayBuffer(64)) });
          },
        },
      ],
    },
  });
}

test("Web 印刷", async (t) => {
  const server = createServer((req, res) => {
    const path = req.url === "/" ? "/index.html" : req.url;
    if (
      ![
        "/index.html",
        "/print.js",
        "/vendor/supvan/lzma.js",
        "/vendor/supvan/lzma_worker.js",
      ].includes(path)
    )
      return res.writeHead(404).end();
    res.setHeader(
      "Content-Type",
      path.endsWith(".js") ? "text/javascript" : "text/html",
    );
    res.end(readFileSync("dist" + path));
  }).listen(0, "127.0.0.1");
  t.after(() => server.close());
  await new Promise((resolve) => server.once("listening", resolve));
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM,
  });
  t.after(() => browser.close());
  const page = await browser.newPage();
  await page.addInitScript(devices);
  page.on("pageerror", console.error);
  async function load(buffer = csv) {
    await page.goto("http://127.0.0.1:" + server.address().port);
    await page.setInputFiles("#file", {
      name: "test.csv",
      mimeType: "text/csv",
      buffer,
    });
    await page.waitForFunction(() => !document.querySelector("#file").disabled);
  }
  await load();
  assert.equal(
    await page.locator("li").count(),
    labels.length,
    await page.textContent("#status"),
  );
  const options = await page.locator("option").allTextContents();
  assert.equal(options.length, 4);
  for (const [index, name] of options.entries())
    await t.test(name, async () => {
      await load();
      await page.selectOption("#model", { index });
      await page.click("#send");
      await page.waitForFunction(
        () => !document.querySelector("#model").disabled,
      );
      assert.match(
        await page.textContent("#status"),
        new RegExp("^" + labels.length + " / " + labels.length),
      );
      const job = await page.evaluate(() => window.jobs);
      assert.equal(job.closed, 1);
      assert.ok(job.bytes > 1000);
      if (name.includes("SUPVAN")) {
        assert.ok(job.hid.length >= labels.length);
        if (process.env.RASTER_DIR)
          writeFileSync(
            process.env.RASTER_DIR + "/supvan.json",
            JSON.stringify(job.hid),
          );
      }
      if (name.includes("webbluetooth")) {
        assert.equal(job.ble.length, 9627 * labels.length);
        if (process.env.RASTER_DIR)
          writeFileSync(
            process.env.RASTER_DIR + "/ble.bin",
            Buffer.from(job.ble),
          );
      }
      if (name.includes("Phomemo") && name.includes("webusb")) {
        assert.equal(job.usb.length, 9627 * labels.length);
        if (process.env.RASTER_DIR)
          writeFileSync(
            process.env.RASTER_DIR + "/m110.bin",
            Buffer.from(job.usb),
          );
      }
      if (name.includes("Brother")) {
        assert.equal(job.pages.length, labels.length);
        for (const [i, p] of job.pages.entries()) {
          assert.equal(p.length, 271 * 90);
          if (process.env.RASTER_DIR)
            writeFileSync(
              process.env.RASTER_DIR + "/" + i + ".bin",
              Buffer.from(p),
            );
        }
      }
    });
  await load();
  await page.evaluate(() => (window.jobs.fail = true));
  await page.click("#send");
  await page.waitForSelector("#status:text('offline')");
  assert.equal(
    await page.locator("li input:checked").count(),
    labels.length - 1,
  );
  await load(Buffer.from("name,barcode\na,b"));
  assert.ok(await page.isDisabled("#send"));
});
