// Use a fresh practice session on a local app. The checks never sign in to a sandbox.
import { chromium } from "playwright-core";
import assert from "node:assert/strict";
const b = await chromium.launch(
  process.env.CHROME_PATH
    ? { executablePath: process.env.CHROME_PATH }
    : { channel: process.platform === "win32" ? "msedge" : "chrome" },
);
const p = await b.newPage({ viewport: { width: 1440, height: 920 } });
p.setDefaultTimeout(30000);
const failures = [];
p.on("pageerror", (e) => failures.push(e.name));
p.on("response", (r) => {
  if (r.status() >= 400) failures.push(r.status());
});
const click = async (name) =>
  await p.getByText(name, { exact: true }).first().click();
const checkWidth = async () => {
  await p.evaluate(() => document.fonts.ready);
  assert(
    await p.evaluate(() => document.body.scrollWidth <= window.innerWidth),
  );
};
try {
  await p.goto("http://127.0.0.1:8000/");
  await p.waitForSelector(".msg", { timeout: 60000 });
  await p.getByText(/Sample shipments/).waitFor();
  await checkWidth();
  await click("Customer chat");
  await p.waitForSelector(".quick");
  assert.equal(
    await p.getByLabel("Language").locator('option[value="hinglish"]').count(),
    0,
  );
  await checkWidth();
  await p.setViewportSize({ width: 360, height: 740 });
  await checkWidth();
  await p.getByLabel("Message", { exact: true }).fill("afternoon");
  await p.getByLabel("Send", { exact: true }).click();
  await p
    .getByText(/afternoon\?/)
    .first()
    .waitFor();
  await click("Yes, confirm");
  await p.locator(".tools").getByText("Confirmed").waitFor();
  await click("Queue");
  await p.waitForSelector(".msg", { timeout: 60000 });
  await checkWidth();
  await p.locator(".back").click();
  await p.locator(".stats").getByText("42%").waitFor();
  await checkWidth();
  await p.setViewportSize({ width: 768, height: 960 });
  await checkWidth();
  await click("DL-1102");
  await click("Take over");
  await click("Send reply");
  await click("Timeline");
  await p.getByText("Operator send", { exact: true }).waitFor();
  p.on("dialog", async (d) => d.accept());
  await click("Resume bot");
  await click("Take over");
  await click("Close case");
  await p.locator(".caseHead").getByText("Closed").waitFor();
  await p.setViewportSize({ width: 1440, height: 920 });
  await click("Outcomes");
  await checkWidth();
  await click("Feedback");
  await checkWidth();
  await click("Queue");
  await click("DL-1172");
  await click("Customer chat");
  await p
    .getByLabel("Message", { exact: true })
    .fill("switch language to tamil");
  await p.getByLabel("Send", { exact: true }).click();
  await p.getByText("முகவரியை மாற்று").waitFor();
  await p.getByLabel("Language").selectOption("en");
  await click("Correct address");
  await p.setViewportSize({ width: 360, height: 740 });
  for (const value of ["12 Lake Road", "Park", "Bengaluru", "560001"])
    await p.getByPlaceholder(value).fill(value);
  await click("Check address");
  await click("Yes, confirm");
  await click("No, thanks");
  await p.getByRole("button", { name: "3 stars" }).click();
  await p.getByPlaceholder("Optional comment").fill("The button was slow");
  await click("Submit");
  await p.getByText(/Thanks for your feedback/).waitFor();
  await click("Stop messages");
  await click("Request restart");
  await p.getByText(/Restart requested/).waitFor();
  await click("Queue");
  await click("Feedback");
  await p.getByRole("button", { name: /3/ }).first().click();
  await checkWidth();
  await p.setViewportSize({ width: 1440, height: 920 });
  await click("Health");
  await click("Pause outbound");
  await click("Resume outbound");
  await click("Queue");
  await p.getByLabel("Search shipments").fill("1130");
  await click("DL-1130");
  await click("Customer chat");
  await p.getByLabel("Language").selectOption("ta");
  await p.locator(".msg").getByText(/பணம்/).first().waitFor();
  await click("செய்திகளை நிறுத்து");
  await p.getByText("செய்திகள் நிறுத்தப்பட்டன").waitFor();
  assert.deepEqual(failures, []);
  console.log("Browser checks passed");
} catch (error) {
  console.error(
    "Check /health/ready, the current migration and DESK_DEMO=true. Browser errors and HTTP status codes",
    failures,
  );
  throw error;
} finally {
  await b.close();
}
