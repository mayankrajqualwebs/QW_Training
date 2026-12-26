import { chromium } from "playwright";

const BASE_URL = "http://localhost:5174";
const SCRATCH = "C:/Users/FTT/.gemini/antigravity/brain/d7d3e6a6-2f40-45b7-88c3-bb1158703a1b/scratch";

async function run() {
    const browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await context.newPage();

    const log = (name, ok, detail = "") => {
        console.log(`[${ok ? "PASS" : "FAIL"}] ${name}${detail ? ": " + detail : ""}`);
    };

    try {
        // 1. Login as rbac_a@example.com
        await page.goto(BASE_URL, { waitUntil: "networkidle" });
        await page.locator("input[type='email']").first().fill("rbac_a@example.com");
        await page.locator("input[type='password']").first().fill("Password123!");
        await page.getByRole("button", { name: /sign in/i }).click();
        await page.waitForSelector("text=Workspace Dashboard", { timeout: 10000 });
        log("1. Login -> Workspace Dashboard", true);

        // 2. Open Template Library -> Create DOCX Template
        await page.getByRole("link", { name: "Template Library" }).click();
        await page.waitForSelector("text=Create Template", { timeout: 10000 });
        await page.getByRole("button", { name: /create template/i }).click();
        await page.locator("input[placeholder='Template name']").fill(`E2E DOCX ${Date.now()}`);
        await page.locator("input[type='file']").setInputFiles(`${SCRATCH}/test_tpl.docx`);
        await page.getByRole("button", { name: /upload & discover fields/i }).click();

        await page.waitForURL("**/workspace/templates/**/edit", { timeout: 15000 });
        await page.waitForSelector("text=Publish Version", { timeout: 10000 });
        await page.screenshot({ path: `${SCRATCH}/docx-editor.png` });
        log("2. DOCX upload + discovery + Template Editor", true, page.url());

        // Add manual field, edit & Save field, then refresh
        if (await page.locator("input[placeholder='Label']").count() === 0) {
            await page.locator("input[placeholder='key_name']").fill("emp_name");
            await page.locator("input[placeholder='Label']").first().fill("Employee Name");
            await page.getByRole("button", { name: /add field/i }).click();
            await page.waitForSelector("text=Field Configuration", { timeout: 10000 });
        }
        const labelInput = page.locator("input[placeholder='Label']").first();
        await labelInput.fill("Employee Full Name");
        await page.getByRole("button", { name: /^save$/i }).click();
        await page.waitForSelector("text=Saved field", { timeout: 10000 });
        await page.reload({ waitUntil: "networkidle" });
        await page.waitForSelector("text=Employee Full Name", { timeout: 10000 });
        log("3. DOCX field edit + refresh persistence", true);

        // 4. Create PDF Template
        await page.getByRole("link", { name: "Template Library" }).click();
        await page.getByRole("button", { name: /create template/i }).click();
        await page.locator("input[placeholder='Template name']").fill(`E2E PDF ${Date.now()}`);
        await page.locator("select").last().selectOption("FILLABLE_PDF");
        await page.locator("input[type='file']").setInputFiles(`${SCRATCH}/test_tpl.pdf`);
        await page.getByRole("button", { name: /upload & discover fields/i }).click();

        await page.waitForURL("**/workspace/templates/**/edit", { timeout: 15000 });
        await page.waitForSelector("text=Publish Version", { timeout: 10000 });
        await page.screenshot({ path: `${SCRATCH}/pdf-editor.png` });
        log("4. PDF upload + discovery + Template Editor", true, page.url());
    } catch (err) {
        log("E2E Error", false, err.message);
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
}

run();
