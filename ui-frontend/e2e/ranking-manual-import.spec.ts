import { test, expect } from '@playwright/test';
import * as path from 'path';
import * as fs from 'fs';

test('Batch 2-6: Manual Import Ranking End-to-End Acceptance', async ({ page }) => {
  test.setTimeout(60000);

  const shotDir = path.resolve('./e2e/screenshots');
  if (!fs.existsSync(shotDir)) {
    fs.mkdirSync(shotDir, { recursive: true });
  }

  // 0. 禁用开屏启动动画
  await page.addInitScript(() => {
    sessionStorage.setItem('pear_opening_splash_played_v18', '1');
  });

  // 1. 打开页面并导航到「健康诊断」
  await page.goto('/settings?tab=health', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(1000);

  // 如果开屏还在，点击进入
  const splashBtn = page.locator('button:has-text("启程进入")');
  if (await splashBtn.isVisible({ timeout: 1500 }).catch(() => false)) {
    await splashBtn.click();
    await page.waitForTimeout(500);
  }

  // 确保在健康诊断分区
  const healthNavBtn = page.locator('button[data-tab-key="health"], button:has-text("健康诊断")').first();
  if (await healthNavBtn.isVisible({ timeout: 3000 }).catch(() => false)) {
    await healthNavBtn.click({ force: true });
    await page.waitForTimeout(1000);
  }

  await page.screenshot({ path: path.join(shotDir, '2-6-step1-health-page.png') });

  // 验证多平台榜单数据源卡片可见
  const cardTitle = page.locator('text=多平台榜单数据源与适配器健康门');
  await expect(cardTitle).toBeVisible({ timeout: 15000 });

  // 2. 点击「手动导入榜单兜底」
  const openImportBtn = page.getByRole('button', { name: '手动导入榜单兜底' });
  await expect(openImportBtn).toBeVisible();
  await openImportBtn.click();

  // 验证模态框出现
  const modalTitle = page.locator('.ant-modal-title:has-text("手动导入榜单数据（兜底通道）")');
  await expect(modalTitle).toBeVisible({ timeout: 5000 });
  await page.screenshot({ path: path.join(shotDir, '2-6-step2-modal-opened.png') });

  // 3. 填写表单
  // 3.1 平台：选择七猫中文网
  await page.click('#platform');
  const qimaoOption = page.locator('.ant-select-item-option-content:has-text("七猫中文网")');
  await expect(qimaoOption).toBeVisible({ timeout: 5000 });
  await qimaoOption.click();

  // 3.2 榜单名称：外部测试榜
  await page.fill('#board_name', '外部测试榜');

  // 3.3 频道：男频 (male)
  await page.click('#channel');
  const maleOption = page.locator('.ant-select-item-option-content:has-text("男频")').first();
  await expect(maleOption).toBeVisible({ timeout: 5000 });
  await maleOption.click();

  // 3.4 品类：玄幻
  await page.fill('#category_name', '玄幻');

  // 3.5 榜单数据文本
  const testData = `1, 偏偏宠爱, 藤萝为枝, 现代言情, 22282596352, 336649
2, 难哄, 竹已, 现代言情, 21417449472, 389931
《万相之王》 天蚕土豆`;
  await page.fill('#raw_text', testData);
  await page.screenshot({ path: path.join(shotDir, '2-6-step3-form-filled.png') });

  // 4. 点击「确认导入入库」
  const confirmBtn = page.getByRole('button', { name: '确认导入入库' });
  await confirmBtn.click();

  // 5. 验证提示「手动导入成功！入库 3 本榜单数据（标记 source='manual'）」
  const successMsg = page.locator('.ant-message:has-text("手动导入成功！入库 3 本榜单数据（标记 source=\'manual\'）")');
  await expect(successMsg).toBeVisible({ timeout: 10000 });
  await page.screenshot({ path: path.join(shotDir, '2-6-step4-success-toast.png') });

  // 模态框应自动关闭
  await expect(modalTitle).toBeHidden({ timeout: 5000 });

  // 6. 表格刷新，七猫行的遥测记录显示连续成功和最近测试时间
  const qimaoRow = page.locator('tr:has-text("七猫中文网")');
  await expect(qimaoRow).toBeVisible({ timeout: 5000 });
  const telemetryCell = qimaoRow.locator('text=连续成功');
  await expect(telemetryCell).toBeVisible();
  await page.screenshot({ path: path.join(shotDir, '2-6-step5-table-refreshed.png') });
});
