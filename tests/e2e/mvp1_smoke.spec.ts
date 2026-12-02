import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { expect, test } from "@playwright/test";

const API_BASE_URL = (process.env.E2E_API_URL ?? "http://localhost:8000").replace(/\/+$/, "");

function generateTestVideo(destPath: string, width = 720, height = 1280, durationS = 4): void {
  execFileSync(
    "ffmpeg",
    [
      "-y",
      "-f",
      "lavfi",
      "-i",
      `testsrc=duration=${durationS}:size=${width}x${height}:rate=24`,
      "-f",
      "lavfi",
      "-i",
      `sine=frequency=440:duration=${durationS}`,
      "-c:v",
      "libx264",
      "-pix_fmt",
      "yuv420p",
      "-c:a",
      "aac",
      "-shortest",
      destPath,
    ],
    { stdio: "pipe" },
  );
}

test.describe("MVP 1 Full 6-Screen E2E Smoke Flow", () => {
  let tmpDir: string;
  let clip1Path: string;
  let clip2Path: string;

  test.beforeAll(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "mvp1-e2e-"));
    clip1Path = path.join(tmpDir, "coffee_morning_vertical.mp4");
    clip2Path = path.join(tmpDir, "desk_focus_vertical.mp4");
    generateTestVideo(clip1Path, 720, 1280, 5);
    generateTestVideo(clip2Path, 720, 1280, 5);
  });

  test.afterAll(() => {
    if (tmpDir && fs.existsSync(tmpDir)) {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  test("Topics -> Library Upload -> New Project -> Script Brainstorm + Manual Edit + Diff -> Footage Verify -> Output Manifest", async ({
    page,
    request,
  }) => {
    const suffix = Date.now().toString().slice(-6);
    const topicName = `E2E Topic Coffee ${suffix}`;
    const projectName = `E2E Project Coffee ${suffix}`;

    // Verify backend health before running UI flow
    const healthRes = await request.get(`${API_BASE_URL}/health`);
    expect(healthRes.ok()).toBeTruthy();

    // -----------------------------------------------------------------------
    // 1. /topics — Create Topic with C2 Config + Extra Fields
    // -----------------------------------------------------------------------
    await page.goto("/topics");
    await expect(page.getByRole("heading", { name: /Quản lý Topics/i })).toBeVisible();

    await page.getByRole("button", { name: /Điền mẫu nhanh/i }).click();
    await page.locator("#topic-name").fill(topicName);
    await page.locator("#min-scenes").fill("3");
    await page.locator("#max-scenes").fill("8");
    await page.locator("#min-dur").fill("2");
    await page.locator("#max-dur").fill("12");

    await page.getByRole("button", { name: /^(Tạo Topic|Cập nhật Topic)$/i }).click();
    await expect(page.getByText(new RegExp(`Đã lưu Topic "${topicName}"`))).toBeVisible();

    // -----------------------------------------------------------------------
    // 2. /footage — Upload 2 Footage Clips & Wait for Media Worker -> ready
    // -----------------------------------------------------------------------
    await page.goto("/footage");
    await expect(page.getByRole("heading", { name: /Footage Library/i })).toBeVisible();

    const clipsToUpload = [
      {
        file: clip1Path,
        title: `Coffee Pour Morning ${suffix}`,
        description: "Close up barista pouring hot morning coffee on wooden cafe counter",
        summary: "Morning coffee pour vertical",
        tags: "coffee, morning, barista",
      },
      {
        file: clip2Path,
        title: `Desk Workspace Focus ${suffix}`,
        description: "Minimalist office desk with laptop and warm sunlight for deep work",
        summary: "Office desk focus clip",
        tags: "desk, laptop, focus",
      },
    ];

    for (const clip of clipsToUpload) {
      await page.locator("#up-file").setInputFiles(clip.file);
      await page.locator("#up-title").fill(clip.title);
      await page.locator("#up-desc").fill(clip.description);
      await page.locator("#up-summary").fill(clip.summary);
      await page.locator("#up-tags").fill(clip.tags);
      await page.getByRole("button", { name: /Upload Clip/i }).click();
      await expect(page.getByText(new RegExp(`Đã nhận clip "${clip.title}"`))).toBeVisible();
    }

    // Wait for Media Worker (RabbitMQ + FFmpeg) to mark both clips ready
    await expect
      .poll(
        async () => {
          const resp = await request.get(`${API_BASE_URL}/api/footage?status=ready&limit=50`);
          if (!resp.ok()) return 0;
          const body = (await resp.json()) as { items: Array<{ metadata: { title: string } }> };
          const matched = body.items.filter(
            (item) =>
              item.metadata.title === clipsToUpload[0].title ||
              item.metadata.title === clipsToUpload[1].title,
          );
          return matched.length;
        },
        { timeout: 60_000, intervals: [1500] },
      )
      .toBe(2);

    // Refresh library list & run Test Search v0
    await page.getByRole("button", { name: /Làm mới/i }).click();
    await page.locator("#s-visual").fill("barista pouring morning coffee");
    await page.locator("#s-keywords").fill("coffee, morning");
    await page.getByRole("button", { name: /Chạy Test Search/i }).click();
    await expect(page.getByText(/Tìm thấy \d+ kết quả/i)).toBeVisible();

    // -----------------------------------------------------------------------
    // 3. /projects/new — Create Project using Dynamic Extra Fields from Topic
    // -----------------------------------------------------------------------
    await page.goto("/projects/new");
    await expect(page.getByText(/Thông tin Project & ProjectParams/i)).toBeVisible();

    await page.locator("#project-name").fill(projectName);
    await page.locator("#project-topic").selectOption({ label: `${topicName} (v1)` });
    await page.locator("#target-duration").fill("15");
    await page.locator("#aspect-ratio").selectOption("9:16");
    await page.locator("#output-lang").selectOption("vi");

    await page.locator("#extra-product_name").fill("Cà phê Phin X");
    await page
      .locator("#extra-key_benefits")
      .fill("1. Đậm vị rang mộc\n2. Tỉnh táo nhanh\n3. Pha trong 30 giây");
    await page.locator("#extra-platform").selectOption("TikTok");

    await page.getByRole("button", { name: /Tạo Project & Bắt đầu viết kịch bản/i }).click();
    await expect(page).toHaveURL(/\/projects\/[^/]+\/script$/);

    // -----------------------------------------------------------------------
    // 4. /projects/:id/script — Chat SSE + Manual Edit + Diff Turn + Approve
    // -----------------------------------------------------------------------
    const chatBox = page.getByPlaceholder(/Nhắn với AI Agent/i);
    await expect(chatBox).toBeVisible();

    // Turn 1: Chat with Agent via SSE
    await chatBox.fill("Hãy lên dàn ý và viết 3 scene ngắn về Cà phê Phin X.");
    await page.getByRole("button", { name: /^Gửi$/i }).click();
    await expect(page.getByText("Sẵn sàng")).toBeVisible({ timeout: 90_000 });

    // Ensure at least 3 valid scenes exist (in case live stack has a stub/unconfigured key,
    // fill or add scenes in the Script Editor so manual edit + approval are deterministic)
    const hookInput = page.getByPlaceholder("Hook thu hút sự chú ý...");
    await hookInput.fill(`Hook E2E chỉnh sửa tay ${suffix}`);

    const sceneCards = page.locator("div.rounded-xl.border.bg-white.p-4.shadow-2xs");
    let currentSceneCount = await sceneCards.count();
    while (currentSceneCount < 3) {
      await page.getByRole("button", { name: /Thêm Scene/i }).click();
      currentSceneCount = await sceneCards.count();
    }

    // Update scene 1 visual query & narration so Search finds clip1 reliably
    const firstCard = sceneCards.nth(0);
    await firstCard.locator("textarea").nth(0).fill("Sáng nay bạn đã thử cà phê Phin X chưa?");
    await firstCard
      .locator("input")
      .nth(2)
      .fill("barista pouring hot morning coffee");
    await firstCard.locator("input").nth(3).fill("coffee, morning, barista");

    // Save manual edit (creates new script_version)
    await page.getByRole("button", { name: /Lưu nháp/i }).click();
    await expect(page.getByText(/Đã lưu kịch bản v\d+/i)).toBeVisible();

    // Turn 2: Second chat turn after manual edit (triggers [USER_SCRIPT_DIFF] injection)
    await chatBox.fill("Tôi vừa chỉnh sửa hook và scene 1, bạn kiểm tra lại giúp nhé.");
    await page.getByRole("button", { name: /^Gửi$/i }).click();
    await expect(page.getByText("Sẵn sàng")).toBeVisible({ timeout: 90_000 });

    // Approve script -> navigates to /projects/:id/footage
    await page.getByRole("button", { name: /Duyệt kịch bản/i }).click();
    await expect(page).toHaveURL(/\/projects\/[^/]+\/footage$/);

    // -----------------------------------------------------------------------
    // 5. /projects/:id/footage — Batch Search, Select Library + Mock AI, Approve
    // -----------------------------------------------------------------------
    await page.getByRole("button", { name: /Tìm tất cả Scenes \(Batch\)/i }).click();
    await expect(page.getByText(/Tiến độ chọn clip:/i)).toBeVisible();

    const sceneButtons = page
      .locator("div.lg\\:col-span-4 button")
      .filter({ hasText: /Chưa chọn|Library|AI Mock/i });
    const totalScenes = await sceneButtons.count();
    expect(totalScenes).toBeGreaterThanOrEqual(3);

    for (let idx = 0; idx < totalScenes; idx++) {
      await sceneButtons.nth(idx).click();
      const isLast = idx === totalScenes - 1;
      const selectClipBtn = page.getByRole("button", { name: /Chọn clip này/i }).first();

      if (!isLast && (await selectClipBtn.isVisible().catch(() => false))) {
        await selectClipBtn.click();
        await expect(page.getByText(/Đang chọn cho scene này:/i)).toBeVisible();
      } else {
        await page.getByRole("button", { name: /^Mock AI Gen$/i }).click();
        await expect(page.getByText(/Đang chọn cho scene này:/i)).toBeVisible();
      }
    }

    await expect(page.getByText(/Đủ 100% — Sẵn sàng Approve/i)).toBeVisible();
    await page.getByRole("button", { name: /Duyệt Footage & Xuất Manifest/i }).click();
    await expect(page).toHaveURL(/\/projects\/[^/]+\/output$/);

    // -----------------------------------------------------------------------
    // 6. /projects/:id/output — Verify Sequential Player & ProductionManifest JSON
    // -----------------------------------------------------------------------
    await expect(page.getByText("Sequential Proxy Player")).toBeVisible();
    await expect(page.getByText("ProductionManifest JSON (C6)")).toBeVisible();

    const playerVideo = page.locator("video").first();
    await expect(playerVideo).toBeVisible();
    const videoSrc = await playerVideo.getAttribute("src");
    expect(videoSrc).toBeTruthy();

    const jsonPre = page.locator("pre").last();
    await expect(jsonPre).toContainText('"schema_version": "0.1"');
    await expect(jsonPre).toContainText('"scenes":');
    await expect(jsonPre).toContainText(`"hook": "Hook E2E chỉnh sửa tay ${suffix}"`);
  });
});
