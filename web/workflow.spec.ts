import { test, expect } from "@playwright/test";
test("upload and approve sample in a fresh demo", async ({ page, request }) => {
  const url = process.env.TEST_SERVER;
  if (!url) throw Error("Set TEST_SERVER to a disposable demo instance");
  await page.goto(url);
  await expect(page.locator("nav button")).toHaveText([
    "Invoices",
    "Purchase orders",
    "Activity",
  ]);
  await expect(page.locator("tbody tr")).toHaveCount(10);
  await page.setViewportSize({ width: 390, height: 820 });
  await expect(page.getByText("Northstar Studio").first()).toBeInViewport();
  await expect(page.getByText("$2,520.00").first()).toBeInViewport();
  await page.getByText("Northstar Studio").first().click();
  await page.getByText("Approve invoice").click();
  await expect(page.getByRole("alert").last()).toContainText("2420");
  await page.getByLabel("Close", { exact: true }).click();
  await page.setViewportSize({ width: 1280, height: 850 });
  await page.getByText("Upload invoice").first().click();
  const pdf = await request.get(url + "/api/sample");
  await page.locator("input[type=file]").setInputFiles({
    name: "sample.pdf",
    mimeType: "application/pdf",
    buffer: await pdf.body(),
  });
  await expect(page.getByRole("heading", { name: "INV-4087" })).toBeVisible({
    timeout: 160000,
  });
  if (process.env.TEST_PROVIDER === "qwen")
    await expect(page.getByText(/qwen3-vl:4b-instruct/)).toBeVisible();
  await page.getByText("Approve invoice").click();
  await expect(page.getByText("Invoice approved")).toBeVisible();
  await expect(page.locator("tbody tr").first()).toContainText("Approved");
});
