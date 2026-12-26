import { chromium } from "playwright";

const BASE_URL = "http://localhost:5174";
const SCRATCH = "C:/Users/FTT/.gemini/antigravity/brain/d7d3e6a6-2f40-45b7-88c3-bb1158703a1b/scratch";

async function run() {
    const browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();

    try {
        await page.goto(BASE_URL, { waitUntil: "networkidle" });
        await page.locator("input[type='email']").first().fill("rbac_a@example.com");
        await page.locator("input[type='password']").first().fill("Password123!");
        await page.getByRole("button", { name: /sign in/i }).click();
        await page.waitForSelector("text=Workspace Dashboard", { timeout: 10000 });

        await page.goto(`${BASE_URL}/workspace/smart-documents/sessions/cmy083ow40005dxcwbhsf8w6h`, { waitUntil: "networkidle" });
        const sessionUrl = page.url();

        await page.waitForSelector("text=Document Readiness", { timeout: 10000 });
        await page.waitForSelector("text=Conversation & Proposed Changes", { timeout: 10000 });
        await page.waitForSelector("text=Document Preview", { timeout: 10000 });

        await page.locator("input[placeholder*='Ask to update']").fill("Update vesting schedule to 4 years");
        await page.getByRole("button", { name: /send/i }).click();
        await page.waitForSelector("text=Update vesting schedule to 4 years", { timeout: 5000 });

        await page.screenshot({ path: `${SCRATCH}/artifact-workspace.png` });

        // Refresh and verify same session resumes
        await page.reload({ waitUntil: "networkidle" });
        await page.waitForSelector("text=Document Readiness", { timeout: 10000 });
        if (page.url() !== sessionUrl) {
            throw new Error(`Session URL changed after reload: ${page.url()} != ${sessionUrl}`);
        }
        console.log("[PASS] Artifact Workspace 3-region + message + reload:", sessionUrl);
    } catch (err) {
        console.error("[FAIL]", err.message);
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
}

run();
