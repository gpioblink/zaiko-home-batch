import { build } from "esbuild";
import { execFileSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const revision = "25d5e700fdf23854dacb1083dd262606e0e17877";
const temp = mkdtempSync(join(tmpdir(), "zaiko-"));
try {
  const archive = execFileSync(
    "git",
    [
      "-C",
      process.env.ZAIKO_SOURCE || "../zaiko-home",
      "archive",
      revision + ":front/zaiko-home",
      "packages/label-image-generator",
      "packages/label-printer",
      "public/vendor/supvan",
    ],
    { maxBuffer: 8 << 20 },
  );
  execFileSync("tar", ["-xf", "-", "-C", temp], { input: archive });
  mkdirSync("dist", { recursive: true });
  cpSync(join(temp, "public/vendor"), "dist/vendor", { recursive: true });
  cpSync("index.html", "dist/index.html");
  await build({
    entryPoints: ["print.js"],
    bundle: true,
    outfile: "dist/print.js",
    alias: { "@zaiko": join(temp, "packages") },
  });
} finally {
  rmSync(temp, { recursive: true, force: true });
}
