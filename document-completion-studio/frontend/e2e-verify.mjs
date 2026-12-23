import { chromium } from "playwright";

const BASE_URL = "http://localhost:5174";
const SCREENSHOT_DIR = "C:/Users/FTT/.gemini/antigravity/brain/d7d3e6a6-2f40-45b7-88c3-bb1158703a1b/scratch";

async function run() {
    const browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page = await context.newPage();

    const results = [];
    const log = (name, ok, detail = "") => {
        results.push({ name, ok, detail });
        console.log(`[${ok ? "PASS" : "FAIL"}] ${name}${detail ? ": " + detail : ""}`);
    };

    try {
        // 1. Open app -> Login screen
        await page.goto(BASE_URL, { waitUntil: "networkidle" });
        await page.screenshot({ path: `${SCREENSHOT_DIR}/login.png` });
        const hasSignIn = await page.getByRole("button", { name: /sign in/i }).isVisible();
        log("1. Login screen rendered", hasSignIn);

        // 2. Register a fresh account -> automatic Personal Workspace initialization
        const freshEmail = `pw_fresh_${Date.now()}@example.com`;
        await page.getByText("Create an account").click();
        const nameInput = page.locator("input[name='name'], input[placeholder*='name' i]");
        if (await nameInput.count() > 0) {
            await nameInput.first().fill("Playwright Fresh");
        }
        await page.locator("input[type='email'], input[name='email']").first().fill(freshEmail);
        await page.locator("input[type='password'], input[name='password']").first().fill("Password123!");
        await page.getByRole("button", { name: /create account|sign up|register/i }).click();

        await page.waitForSelector("text=Personal Workspace", { state: "attached", timeout: 10000 });
        await page.waitForSelector("text=Default Workspace", { state: "attached", timeout: 10000 });
        await page.screenshot({ path: `${SCREENSHOT_DIR}/dashboard.png` });
        log("2. Fresh account -> automatic Personal Workspace & Dashboard", true, freshEmail);

        // 3. Refresh dashboard -> auth & workspace context persist
        await page.reload({ waitUntil: "networkidle" });
        await page.waitForSelector("text=Personal Workspace", { state: "attached", timeout: 10000 });
        const emailVisible = await page.locator(`text=${freshEmail}`).isVisible();
        log("3. Dashboard refresh persists auth & workspace", emailVisible);

        // 4. Sign out and sign in again with existing account
        await page.getByRole("button", { name: /sign out/i }).click();
        await page.getByRole("button", { name: /sign in/i }).waitFor({ timeout: 10000 });
        await page.locator("input[type='email'], input[name='email']").first().fill(freshEmail);
        await page.locator("input[type='password'], input[name='password']").first().fill("Password123!");
        await page.getByRole("button", { name: /sign in/i }).click();
        await page.waitForSelector("text=Personal Workspace", { state: "attached", timeout: 10000 });
        log("4. Sign out and sign in again", true);

        // 5. Simulate workspace initialization failure -> visible error state -> Retry -> success
        await page.getByRole("button", { name: /sign out/i }).click();
        await page.getByRole("button", { name: /sign in/i }).waitFor({ timeout: 10000 });

        let failOnce = true;
        await page.route("**/organizations", async (route) => {
            if (failOnce && route.request().method() === "GET") {
                failOnce = false;
                await route.fulfill({
                    status: 500,
                    contentType: "application/json",
                    body: JSON.stringify({ detail: "Simulated workspace initialization failure" }),
                });
            } else {
                await route.continue();
            }
        });

        await page.locator("input[type='email'], input[name='email']").first().fill(freshEmail);
        await page.locator("input[type='password'], input[name='password']").first().fill("Password123!");
        await page.getByRole("button", { name: /sign in/i }).click();

        await page.waitForSelector("text=Unable to initialize workspace", { timeout: 10000 });
        await page.screenshot({ path: `${SCREENSHOT_DIR}/bootstrap-error.png` });
        log("5. Simulated bootstrap failure shows visible error state", true);

        await page.getByRole("button", { name: /retry/i }).click();
        await page.waitForSelector("text=Personal Workspace", { state: "attached", timeout: 10000 });
        log("6. Retry recovers and loads workspace", true);
    } catch (err) {
        log("Browser test suite error", false, err.message);
        process.exitCode = 1;
    } finally {
        await browser.close();
    }

    const failed = results.filter((r) => !r.ok).length;
    console.log(`\nSummary: ${results.length - failed}/${results.length} passed`);
    if (failed > 0) process.exit(1);
}

run();
