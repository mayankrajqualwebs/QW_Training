import { chromium } from "playwright";

const BASE_URL = "http://localhost:5174";
const SCRATCH = "C:/Users/FTT/.gemini/antigravity/brain/d7d3e6a6-2f40-45b7-88c3-bb1158703a1b/scratch";

async function run() {
    const browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await context.newPage();

    page.on("response", (res) => {
        if (res.status() >= 400) {
            console.log(`[HTTP ${res.status()}] ${res.request().method()} ${res.url()}`);
        }
    });

    try {
        await page.goto(BASE_URL, { waitUntil: "networkidle" });
        await page.locator("input[type='email']").first().fill("rbac_a@example.com");
        await page.locator("input[type='password']").first().fill("Password123!");
        await page.getByRole("button", { name: /sign in/i }).click();
        await page.waitForSelector("text=Workspace Dashboard", { timeout: 10000 });

        await page.getByRole("link", { name: "Template Library" }).click();
        await page.getByRole("button", { name: /create template/i }).click();
        await page.locator("input[placeholder='Template name']").fill(`E2E PDF ${Date.now()}`);
        await page.locator("select").last().selectOption("FILLABLE_PDF");
        await page.locator("input[type='file']").setInputFiles(`${SCRATCH}/test_tpl.pdf`);
        await page.getByRole("button", { name: /upload & discover fields/i }).click();

        await page.waitForURL("**/workspace/templates/**/edit", { timeout: 15000 });
        await page.waitForSelector("text=Publish Version", { timeout: 10000 });
        const overlay = page.locator("[data-testid='pdf-highlight-overlay']");
        await overlay.waitFor({ state: "visible", timeout: 10000 });
        const container = overlay.locator("..");

        const assertAligned = async (zoomPct) => {
            const cBox = await container.boundingBox();
            const oBox = await overlay.boundingBox();
            const scale = zoomPct / 100;
            const expX = cBox.x + (72 / 595) * cBox.width * scale;
            const expY = cBox.y + (100 / 842) * cBox.height * scale;
            const expW = ((300 - 72) / 595) * cBox.width * scale;
            const expH = ((120 - 100) / 842) * cBox.height * scale;
            const tol = 3;
            const dx = Math.abs(oBox.x - expX);
            const dy = Math.abs(oBox.y - expY);
            const dw = Math.abs(oBox.width - expW);
            const dh = Math.abs(oBox.height - expH);
            if (dx > tol || dy > tol || dw > tol || dh > tol) {
                throw new Error(`Alignment failed at ${zoomPct}%: dx=${dx}, dy=${dy}, dw=${dw}, dh=${dh}`);
            }
            console.log(`[PASS] Alignment ${zoomPct}%: dx=${dx.toFixed(2)}, dy=${dy.toFixed(2)}, dw=${dw.toFixed(2)}, dh=${dh.toFixed(2)}`);
        };

        await assertAligned(100);
        // 100% -> 50% (5 clicks of -10%)
        for (let i = 0; i < 5; i++) await page.getByRole("button", { name: "Zoom out" }).click();
        await assertAligned(50);
        // 50% -> 150% (10 clicks of +10%)
        for (let i = 0; i < 10; i++) await page.getByRole("button", { name: "Zoom in" }).click();
        await assertAligned(150);
        // 150% -> 200% (5 clicks of +10%)
        for (let i = 0; i < 5; i++) await page.getByRole("button", { name: "Zoom in" }).click();
        await assertAligned(200);

        await page.screenshot({ path: `${SCRATCH}/pdf-editor.png` });
        console.log("[PASS] PDF upload + discovery + Template Editor:", page.url());

        // Edit & Save field, then refresh
        const labelInput = page.locator("input[placeholder='Label']").first();
        await labelInput.fill("Contractor Full Name");
        await page.getByRole("button", { name: /^save$/i }).click();
        await page.waitForSelector("text=Saved field", { timeout: 10000 });
        await page.reload({ waitUntil: "networkidle" });
        await page.waitForSelector("text=Contractor Full Name", { timeout: 10000 });
        console.log("[PASS] PDF field edit + refresh persistence");
    } catch (err) {
        console.error("[FAIL]", err.message);
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
}

run();
