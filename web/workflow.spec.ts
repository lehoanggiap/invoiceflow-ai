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

test("Gmail controls and invoice origin", async ({ page }) => {
  const url = process.env.TEST_SERVER!;
  await page.route("**/api/dashboard", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    data.gmail = {
      label: "Invoices",
      running: false,
      checked: new Date().toISOString(),
      failed: 0,
    };
    data.invoices[0].email = {
      sender: "billing@example.org",
      subject: "December billing",
      received: new Date().toISOString(),
      filename: "bill.pdf",
    };
    await route.fulfill({ response, json: data });
  });
  await page.route("**/api/gmail/sync", async (route) => {
    expect(route.request().headers()["x-invoiceflow"]).toBe("1");
    await route.fulfill({ status: 202, json: { queued: true } });
  });
  await page.goto(url);
  const sync = page.getByRole("button", { name: "Sync now" });
  await sync.click();
  await expect(sync).toBeDisabled();
  await expect(sync).toBeEnabled();
  await page.locator("tbody tr").first().click();
  await expect(page.getByText("billing@example.org")).toBeVisible();
  await expect(page.getByText("December billing")).toBeVisible();
});

test("connect and disconnect Gmail", async ({ page }) => {
  const url = process.env.TEST_SERVER!;
  let connected = false;
  await page.route("**/api/dashboard", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    data.gmailLabel = "Invoices";
    data.gmail = connected
      ? {
          account: "billing@example.org",
          label: "Invoices",
          running: false,
          checked: null,
          failed: 0,
        }
      : null;
    await route.fulfill({ response, json: data });
  });
  await page.route("**/api/gmail/connect", async (route) => {
    expect(route.request().method()).toBe("POST");
    connected = true;
    await route.fulfill({ json: { url: url + "/?authorized" } });
  });
  await page.route("**/api/gmail/disconnect", async (route) => {
    expect(route.request().method()).toBe("POST");
    connected = false;
    await route.fulfill({ json: { disconnected: true } });
  });
  await page.goto(url);
  const connect = page.getByRole("button", { name: "Connect Gmail" });
  await connect.click();
  await expect(page.getByText(/billing@example.org/)).toBeVisible();
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Disconnect" }).click();
  await expect(connect).toBeVisible();
});

test("QuickBooks sandbox connection, retry and bill link", async ({ page }) => {
  const url = process.env.TEST_SERVER!;
  let connected = false;
  let attempts = 0;
  await page.route("**/api/dashboard", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    data.quickbooks = {
      origin: url,
      realm: connected ? "123" : null,
      company: connected ? "Sample Company" : null,
      expense: "42",
    };
    if (connected) {
      data.invoices[0].status = "Approved";
      data.invoices[0].posting = {
        realm: "123",
        error: attempts ? null : "Sandbox request failed.",
        id: attempts ? "83" : null,
      };
    }
    await route.fulfill({ response, json: data });
  });
  await page.route("**/api/quickbooks/connect", async (route) => {
    expect(route.request().headers()["x-invoiceflow"]).toBe("1");
    connected = true;
    await route.fulfill({ json: { url: url + "/?authorized" } });
  });
  await page.route("**/api/invoices/*/quickbooks", async (route) => {
    expect(route.request().method()).toBe("POST");
    attempts++;
    await route.fulfill({
      json: Number(route.request().url().split("/").at(-2)),
    });
  });
  await page.goto(url);
  await page.getByRole("button", { name: "Connect QuickBooks" }).click();
  await expect(page.getByText(/Sample Company/)).toBeVisible();
  await page.getByText("QuickBooks issue").click();
  await expect(page.getByText("Sandbox request failed.")).toBeVisible();
  await page.getByRole("button", { name: "Retry QuickBooks" }).click();
  await expect(page.getByRole("link", { name: "Bill #83" })).toHaveAttribute(
    "href",
    "https://sandbox.qbo.intuit.com/app/bill?txnId=83",
  );
  expect(attempts).toBe(1);
});

test("change limits and approve as manager", async ({ page }) => {
  await page.goto(process.env.TEST_SERVER!);
  await page.getByRole("button", { name: "Approval rules" }).click();
  await expect(page.getByLabel("Auto-approve new invoices")).not.toBeChecked();
  await page.getByLabel("Auto-approve new invoices").check();
  await page.getByLabel("Manager above (USD)").fill("400");
  await expect(page.getByRole("alert")).toContainText("cannot exceed");
  await page.getByLabel("Manager above (USD)").fill("500");
  await page.getByLabel("Manager password").fill("ui-test-manager");
  await page.getByRole("button", { name: "Save rules" }).click();
  await expect(page.getByText("Approval rules updated")).toBeVisible();
  const row = page
    .locator("tbody tr")
    .filter({ hasText: "Manager approval" })
    .first();
  await row.click();
  await page.getByLabel("Manager password").fill("wrong");
  await page.getByRole("button", { name: "Approve as manager" }).click();
  await expect(page.getByRole("alert")).toContainText("manager password");
  await page.getByLabel("Manager password").fill("ui-test-manager");
  await page.getByRole("button", { name: "Approve as manager" }).click();
  await expect(page.getByText("Invoice approved")).toBeVisible();
  await page.getByRole("button", { name: "Activity" }).click();
  await expect(page.getByText(/Manager approved/)).toBeVisible();
});

test("preview a review email and follow its invoice link", async ({
  page,
  request,
}) => {
  const url = process.env.TEST_SERVER!;
  const invoices = (await (await request.get(url + "/api/dashboard")).json())
    .invoices;
  const bill = invoices.find(
    (b: { status: string }) => b.status === "Needs review",
  );
  const save = await request.put(
    url + "/api/invoices/" + bill.id + "?version=" + bill.version,
    { data: bill },
  );
  expect(save.ok()).toBeTruthy();
  const link = url + "/?invoice=" + bill.id;
  await page.goto(link);
  await expect(page.getByRole("heading", { name: bill.number })).toBeVisible();
  await page.getByText("Email preview · Not sent").click();
  await expect(page.getByText("To review@example.test")).toBeVisible();
  await expect(page.locator(".mailPreview pre")).toContainText(link);
  await expect(page.locator(".mailPreview pre")).toContainText(bill.issues[0]);
});

test("receive the final unit and release a matching invoice for review", async ({
  page,
}) => {
  await page.goto(process.env.TEST_SERVER!);
  await page.getByRole("button", { name: "Purchase orders" }).click();
  const order = page.locator("tr").filter({ hasText: "PO-2381" });
  await order.getByRole("button", { name: "3 of 4" }).click();
  await page.getByLabel("Delivery reference").fill("SLIP-424");
  await page.getByLabel("Received now").fill("2");
  await expect(
    page.getByRole("button", { name: "Record receipt" }),
  ).toBeDisabled();
  await page.getByLabel("Received now").fill("1");
  await page.getByRole("button", { name: "Record receipt" }).click();
  await expect(order).toContainText("4 of 4");
  await page.getByRole("button", { name: "Invoices", exact: true }).click();
  const invoice = page.locator("tr").filter({ hasText: "INV-4083" });
  await expect(invoice).toContainText("Ready");
  await invoice.click();
  await expect(page.getByText(/4 of 4 received/)).toBeVisible();
});
