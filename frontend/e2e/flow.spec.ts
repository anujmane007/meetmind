import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";

// Needs the full stack with a working GEMINI_API_KEY: docker compose up --build
// Set E2E_EMAIL to also send the results by email.
const RECORDING = fileURLToPath(new URL("fixtures/meeting.mp3", import.meta.url));

test("from a new account to finished action items", async ({ page }) => {
  const email = `e2e-${Date.now()}@example.com`;
  const password = "e2e-password";
  const uploadButton = page.getByRole("button", { name: "Upload" });
  const meetings = page.locator(".meetings li");
  page.on("dialog", (dialog) => dialog.accept());

  async function logIn() {
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill(password);
    await page.getByRole("button", { name: "Log in", exact: true }).click();
  }

  await test.step("an unknown account cannot log in", async () => {
    await page.goto("/");
    await logIn();
    await expect(page.getByRole("alert")).toHaveText("Incorrect email or password");
  });

  await test.step("register", async () => {
    await page.getByRole("button", { name: "Create an account" }).click();
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill(password);
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page.getByText("No meetings yet.")).toBeVisible();
  });

  await test.step("an invalid recording is refused", async () => {
    await page.getByLabel("Audio file").setInputFiles({
      name: "fake.mp3",
      mimeType: "audio/mpeg",
      buffer: Buffer.from("not audio"),
    });
    await page.getByLabel("Title").fill("Broken");
    await uploadButton.click();
    await expect(page.getByRole("alert")).toContainText("not readable audio");
    await expect(meetings).toHaveCount(0);
  });

  await test.step("upload and process a recording", async () => {
    await page.getByLabel("Audio file").setInputFiles(RECORDING);
    await page.getByLabel("Title").fill("<b>Release</b> review");
    await page.getByLabel("Email results to").fill(process.env.E2E_EMAIL ?? "");
    await uploadButton.click();
    await expect(meetings).toHaveCount(1);
    await expect(page.locator(".detail .status")).toHaveText("Completed", { timeout: 200_000 });
  });

  const bugFix = page.getByRole("row", { name: /payment bug/i });
  await test.step("the results are shown", async () => {
    await expect(page.locator(".detail h2")).toHaveText("<b>Release</b> review");
    await expect(page.locator(".detail pre")).toContainText(/payment bug/i);
    await expect(page.locator(".detail")).toContainText(/January/);
    await expect(bugFix).toContainText(/\d{4}-\d{2}-\d{2}/);
    await expect(bugFix).toContainText("high");
  });

  await test.step("a completed item stays completed after reloading", async () => {
    await bugFix.getByRole("checkbox").click();
    await expect(bugFix).toHaveClass("done");
    await page.screenshot({ path: "test-results/results.png", fullPage: true });
    await page.reload();
    await meetings.getByRole("button").click();
    await expect(bugFix.getByRole("checkbox")).toBeChecked();
  });

  await test.step("log out, log in and delete", async () => {
    await page.getByRole("button", { name: "Log out" }).click();
    await logIn();
    await meetings.getByRole("button").click();
    await page.getByRole("button", { name: "Delete" }).click();
    await expect(page.getByText("No meetings yet.")).toBeVisible();
  });
});
