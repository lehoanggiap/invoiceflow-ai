import { chromium } from "playwright";
import { writeFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { build } from "vite";
import react from "@vitejs/plugin-react";
const dir = resolve("../portfolio");
mkdirSync(dir, { recursive: true });
const { output } = await build({
  configFile: false,
  plugins: [react()],
  build: {
    write: false,
    assetsInlineLimit: 200000,
    rollupOptions: {
      input: "src/portfolio.tsx",
      output: { codeSplitting: false },
    },
  },
});
const js = output.find((o) => o.type === "chunk").code;
const css = output.find((o) => o.fileName.endsWith(".css")).source;
const file = dir + "/InvoiceFlow.html";
writeFileSync(
  file,
  '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>InvoiceFlow AI | Architecture</title><style>body{margin:0}' +
    css +
    '</style><div id="root"></div><script type="module">' +
    js.replaceAll("</script", "<\\/script") +
    "</script>",
);
const browser = await chromium.launch();
try {
  const page = await browser.newPage({
    viewport: { width: 1328, height: 920 },
    deviceScaleFactor: 1.5,
    offline: true,
  });
  await page.goto(pathToFileURL(file).href);
  await page.waitForSelector(".decision", { timeout: 4000 });
  await page.evaluate(() => document.fonts.ready);
  await page
    .locator(".architecture")
    .screenshot({ path: dir + "/InvoiceFlow.png" });
  for (const width of [1328, 390]) {
    await page.setViewportSize({ width, height: 880 });
    for (const [name, result] of [
      ["Matching order", "Ready for approval"],
      ["Duplicate PDF", "Duplicate blocked"],
      ["Price mismatch", "Approval blocked"],
    ]) {
      await page.getByText(name, { exact: true }).click();
      if (!(await page.locator(".decision").innerText()).includes(result))
        throw Error(name);
      if (
        await page.evaluate(
          () => document.documentElement.scrollWidth > innerWidth,
        )
      )
        throw Error("Overflow");
    }
  }
} finally {
  await browser.close();
}
