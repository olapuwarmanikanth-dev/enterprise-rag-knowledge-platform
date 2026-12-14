import { expect, type Page, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import path from "node:path";
import { DEMO_PASSWORD } from "../playwright.config";

// The README screenshots are produced by this suite, not edited by hand.
const shots = path.resolve(import.meta.dirname, "../../docs/screenshots");
mkdirSync(shots, { recursive: true });
const shot = (page: Page, name: string) => page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });

async function login(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(DEMO_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Ask the knowledge base" })).toBeVisible();
}

async function logout(page: Page) {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByLabel("Email")).toBeVisible();
}

async function ask(page: Page, question: string) {
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByLabel("Question").fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const turn = page.getByRole("article", { name: `Answer to: ${question}` });
  await expect(turn).toBeVisible();
  return turn;
}

// A fact that exists nowhere in the seeded knowledge pack.
const NEW_DOC = [
  "# Canteen Guide",
  "",
  "Fictional sample document for the end-to-end test.",
  "",
  "## Opening hours",
  "",
  "The Quillmoor staff canteen opens at 07:30 and closes at 15:00 on working days.",
  "",
].join("\n");
const CANTEEN_Q = "When does the staff canteen open?";

test("reader: ask → cited answer → open highlighted source; abstains when evidence is missing", async ({ page }) => {
  await login(page, "reader@demo.local");
  const turn = await ask(page, "What are the payment terms for vendors?");
  const answer = turn.getByRole("list", { name: "Answer" });
  await expect(answer).toContainText("45 days from the invoice date");
  await expect(turn.getByText(/Extractive answer/)).toBeVisible();
  await turn.getByText(/Retrieved passages/).click();
  await expect(turn.getByText(/contains instruction-like text/).first()).toBeVisible();
  await shot(page, "01-answer-with-citations");

  await answer.getByRole("link", { name: /Source 1: Vendor Onboarding Notes/ }).click();
  await expect(page.getByRole("heading", { name: "Vendor Onboarding Notes" })).toBeVisible();
  await expect(page.getByTestId("citation-highlight")).toContainText("45 days");
  await shot(page, "02-source-viewer");
  await page.getByRole("button", { name: "Back" }).click();

  // Editors-only price list is invisible to a reader, so this has no evidence.
  const hidden = await ask(page, "What is the price of the battery pack QFR-BAT-R5?");
  await expect(hidden.getByText("Not enough evidence to answer.")).toBeVisible();
  const offTopic = await ask(page, "What is the capital of France?");
  await expect(offTopic.getByText("Not enough evidence to answer.")).toBeVisible();
  await shot(page, "03-abstention");
});

test("editor: upload → indexed → answer cites it → re-index → delete removes it", async ({ page }) => {
  await login(page, "editor@demo.local");
  await page.getByRole("link", { name: "Documents", exact: true }).click();
  await page.getByLabel("File", { exact: true }).setInputFiles({ name: "canteen-guide.md", mimeType: "text/markdown", buffer: Buffer.from(NEW_DOC) });
  await page.getByLabel(/^Title/).fill("Canteen Guide");
  await page.getByRole("button", { name: "Upload", exact: true }).click();
  await expect(page.getByText(/queued for indexing/)).toBeVisible();
  const row = page.getByRole("row").filter({ hasText: "Canteen Guide" });
  await expect(row.getByText("ready")).toBeVisible({ timeout: 30_000 });
  await shot(page, "04-documents");

  // Duplicate checksum is refused.
  await page.getByLabel("File", { exact: true }).setInputFiles({ name: "copy.md", mimeType: "text/markdown", buffer: Buffer.from(NEW_DOC) });
  await page.getByRole("button", { name: "Upload", exact: true }).click();
  await expect(page.getByRole("alert")).toBeVisible();

  await page.getByRole("link", { name: "Ask", exact: true }).click();
  const turn = await ask(page, CANTEEN_Q);
  await expect(turn.getByRole("list", { name: "Answer" })).toContainText("07:30");
  await expect(turn.getByRole("link", { name: /Source 1: Canteen Guide/ })).toBeVisible();

  await page.getByRole("link", { name: "Documents", exact: true }).click();
  await page.getByRole("link", { name: "Canteen Guide" }).click();
  await page.getByRole("button", { name: "Re-index" }).click();
  await expect(page.getByText(/Re-index queued/)).toBeVisible();
  await page.getByRole("link", { name: "Ingestion jobs" }).click();
  await expect(page.getByRole("row").filter({ hasText: "reindex" }).getByText("succeeded")).toBeVisible({ timeout: 30_000 });
  await shot(page, "05-ingestion-jobs");

  await page.getByRole("link", { name: "Documents", exact: true }).click();
  await page.getByRole("link", { name: "Canteen Guide" }).click();
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete document" }).click();
  await expect(page.getByRole("heading", { name: "Documents" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Canteen Guide" })).toBeHidden();

  await page.getByRole("link", { name: "Ask", exact: true }).click();
  const after = await ask(page, CANTEEN_Q);
  await expect(after.getByText("Not enough evidence to answer.")).toBeVisible();
  await logout(page);
});

test("admin: reported answer reaches the review queue; usage and audit", async ({ page }) => {
  await login(page, "reader@demo.local");
  const turn = await ask(page, "How many days of annual leave do employees get?");
  await expect(turn.getByRole("list", { name: "Answer" })).toContainText("26 days");
  await turn.getByRole("button", { name: "Report answer" }).click();
  await turn.getByLabel("What is wrong with this answer?").fill("Please double-check part-time staff");
  await turn.getByRole("button", { name: "Send report" }).click();
  await expect(turn.getByText(/Reported/)).toBeVisible();
  await logout(page);

  await login(page, "admin@demo.local");
  await page.getByRole("link", { name: "Feedback review" }).click();
  const row = page.getByRole("row").filter({ hasText: "Please double-check part-time staff" });
  await expect(row).toBeVisible();
  await shot(page, "06-feedback-review");
  await row.getByRole("button", { name: "Mark reviewed" }).click();
  await expect(row).toBeHidden();
  await page.getByRole("link", { name: "Usage & audit" }).click();
  await expect(page.getByText("answer.reported")).toBeVisible();
  await shot(page, "07-usage-audit");
});

test("admin: runs the evaluation set and reviews a case", async ({ page }) => {
  test.setTimeout(120_000);
  await login(page, "admin@demo.local");
  await page.getByRole("link", { name: "Evaluation" }).click();
  await expect(page.getByRole("heading", { name: "Index configurations" })).toBeVisible();
  await page.getByRole("button", { name: "Run evaluation" }).click();
  const detail = page.getByRole("region", { name: /Run #\d+/ });
  await expect(detail.getByText("succeeded")).toBeVisible({ timeout: 90_000 });
  await expect(detail.getByText("citation validity")).toBeVisible();
  await expect(page.getByRole("region", { name: "Runs" }).getByText("succeeded")).toBeVisible();
  await expect(detail.locator(".stat").filter({ hasText: "injection violations" })).toContainText("0");
  const first = detail.getByRole("combobox").first();
  await first.selectOption("supported");
  await expect(detail.locator(".stat").filter({ hasText: "reviewed" })).toContainText("1 (1/0/0)");
  await shot(page, "09-evaluation-run");
});

test("signs in and asks on a phone @mobile", async ({ page }) => {
  await login(page, "reader@demo.local");
  const turn = await ask(page, "How long is the warranty on the robots?");
  await expect(turn.getByRole("list", { name: "Answer" })).toContainText("24-month");
  await page.getByRole("button", { name: "Menu" }).click();
  await expect(page.getByRole("link", { name: "Documents", exact: true })).toBeVisible();
  await shot(page, "08-mobile-ask");
});
