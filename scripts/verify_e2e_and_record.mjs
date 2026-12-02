#!/usr/bin/env node
/**
 * Playwright E2E + HD 1280x720 MP4 demo capture for RepoSentinel (Cortensor Hackathon #5 / OpenMinion 0.1).
 * Uses the sibling workspace's playwright-core or global playwright without duplicating node_modules.
 */
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, rmSync, statSync } from "node:fs";
import { join } from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const playwrightMod = process.env.PLAYWRIGHT_CORE_PATH || "playwright-core";
const { chromium } = require(playwrightMod);

const PORT = 8790;
const URL = `http://127.0.0.1:${PORT}`;
const DEMO_DIR = join(process.cwd(), "demo");
mkdirSync(DEMO_DIR, { recursive: true });

const pyExe = join(process.cwd(), ".venv", "Scripts", "python.exe");
const server = spawn(pyExe, ["-m", "repo_sentinel.web"], {
  stdio: ["ignore", "pipe", "pipe"],
  env: { ...process.env, PYTHONPATH: join(process.cwd(), "src"), SENTINEL_WEB_PORT: String(PORT) },
});

async function waitHealth(timeoutMs = 25000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const r = await fetch(`${URL}/api/health`);
      if (r.ok) return await r.json();
    } catch {
      // poll
    }
    await new Promise((r) => setTimeout(r, 400));
  }
  throw new Error("RepoSentinel FastAPI server did not become ready");
}

let browser;
try {
  const health = await waitHealth();
  console.log("WEB SERVER LIVE:", health);

  browser = await chromium.launch({ channel: "msedge", headless: true });

  const ctx = await browser.newContext({
    viewport: { width: 1280, height: 720 },
    recordVideo: { dir: DEMO_DIR, size: { width: 1280, height: 720 } },
  });
  const page = await ctx.newPage();

  const consoleErrors = [];
  const pageErrors = [];
  page.on("console", (msg) => {
    if (msg.type() === "error" && !(msg.location()?.url ?? "").includes("local.adguard.org")) {
      consoleErrors.push(msg.text());
    }
  });
  page.on("pageerror", (e) => pageErrors.push(String(e)));

  await page.goto(URL, { waitUntil: "networkidle" });
  await page.waitForFunction(
    () => (document.querySelector('[data-testid="sdk-pill"]')?.textContent ?? "").includes("openminion v0.1"),
    { timeout: 15000 }
  );

  const deskOverflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  if (deskOverflow) throw new Error("Desktop 1280x720 horizontal overflow detected");

  await page.waitForTimeout(1000);

  // Run real OpenMinion 0.1.24 session with dangerous write DENIED by approval_callback
  await page.locator('[data-testid="run-agent-btn"]').click();
  await page.waitForFunction(
    () => (document.querySelector('[data-testid="result-box"]')?.textContent ?? "").includes('"verdict":'),
    { timeout: 65000 }
  );
  const outText = await page.locator('[data-testid="result-box"]').textContent();
  if (!outText?.includes('"approved": false') || !outText.includes('"report_written": false')) {
    throw new Error(`Expected approval_callback denial in UI output: ${outText}`);
  }
  await page.waitForTimeout(2200);
  await page.screenshot({ path: join(DEMO_DIR, "01-reposentinel-desktop.png") });

  const videoPath = await page.video()?.path();
  await ctx.close();

  if (consoleErrors.length > 0 || pageErrors.length > 0) {
    throw new Error(`Browser errors: console=${JSON.stringify(consoleErrors)} page=${JSON.stringify(pageErrors)}`);
  }

  // Mobile 390x844 check
  const mobCtx = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const mobPage = await mobCtx.newPage();
  await mobPage.goto(URL, { waitUntil: "networkidle" });
  await mobPage.waitForTimeout(800);
  const mobOverflow = await mobPage.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  if (mobOverflow) throw new Error("Mobile 390x844 horizontal overflow detected");
  await mobPage.screenshot({ path: join(DEMO_DIR, "02-reposentinel-mobile.png") });
  await mobCtx.close();

  // Clean up any temporary READINESS_REPORT.md if generated
  const strayReport = join(process.cwd(), "READINESS_REPORT.md");
  if (existsSync(strayReport)) rmSync(strayReport, { force: true });

  const mp4Out = join(DEMO_DIR, "reposentinel-demo.mp4");
  const ff = spawnSync(
    "ffmpeg",
    ["-y", "-i", videoPath, "-c:v", "libx264", "-preset", "medium", "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart", mp4Out],
    { stdio: "pipe" }
  );
  if (ff.status !== 0) throw new Error(`ffmpeg failed: ${ff.stderr?.toString()}`);
  rmSync(videoPath, { force: true });

  const stats = statSync(mp4Out);
  const probe = spawnSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "json", mp4Out], {
    encoding: "utf8",
  });
  console.log("DEMO VIDEO READY:", {
    path: mp4Out,
    sizeKB: Math.round(stats.size / 1024),
    durationSec: JSON.parse(probe.stdout || "{}")?.format?.duration,
  });
  console.log("ALL REPOSENTINEL E2E + RESPONSIVE + HD DEMO VIDEO CHECKS PASSED!");
} finally {
  if (browser) await browser.close();
  if (process.platform === "win32" && server.pid) {
    spawnSync("taskkill", ["/pid", String(server.pid), "/T", "/F"], { stdio: "ignore" });
  } else {
    server.kill("SIGTERM");
  }
}
process.exit(0);
