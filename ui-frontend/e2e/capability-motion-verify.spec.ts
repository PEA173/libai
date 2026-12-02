import { test, expect } from '@playwright/test';

test('Capability-Driven 实机 — idle breathing → wander → walk → settle', async ({ page }) => {
  test.setTimeout(60000);
  await page.goto('/');
  await page.waitForTimeout(3000);

  // 确保 AI 面板关闭（isOpen false）且不 hover
  const orb = page.locator('[class*="orb"]').first();
  await expect(orb).toBeVisible({ timeout: 10000 });

  // 记录初始位置
  const getPos = async () => {
    return await page.evaluate(() => {
      const el = document.querySelector('[class*="orb"]') as HTMLElement | null;
      if (!el) return null;
      const style = window.getComputedStyle(el);
      return { left: el.style.left, top: el.style.top, transform: el.style.transform, leftNum: parseFloat(el.style.left || '0'), topNum: parseFloat(el.style.top || '0') };
    });
  };

  const pos0 = await getPos();
  console.log('pos0', pos0);

  // 检查 idle breathing：base 应有 weightShiftIdle 动画
  const hasBreathing = await page.evaluate(() => {
    const el = document.querySelector('[class*="weightShiftIdle"]');
    return !!el;
  });
  console.log('hasBreathing', hasBreathing);
  // 对于 Wink，breathing 应为 true
  expect(hasBreathing).toBeTruthy();

  // 等待 wander 周期 (12s + jitter) — 观察是否 walk
  // walk 仅 560ms，需 100ms 细粒度轮询；baseWalking 存在即 isPetWalking=true
  let walked = false;
  let posChanged = false;
  let anticipWalk = false;
  let maxSamples = 300; // 30s *10
  for (let i = 0; i < maxSamples; i++) {
    await page.waitForTimeout(100);
    const diag = await page.evaluate(() => {
      const hasWalking = !!document.querySelector('[class*="baseWalking"]');
      const hasAnticip = !!document.querySelector('[class*="baseAnticipation"]');
      const hasSettle = !!document.querySelector('[class*="baseSettle"]');
      const hasTorsoWalk = !!document.querySelector('[class*="torsoWalk"]');
      const hasArmWalk = !!document.querySelector('[class*="armWalk"]');
      const w = (window as any).__isPetWalking;
      const d = (window as any).__walkDir;
      return { hasWalking, hasAnticip, hasSettle, hasTorsoWalk, hasArmWalk, w, d };
    });
    const pos = await getPos();
    if (diag.hasWalking) walked = true;
    if (diag.hasAnticip || diag.hasSettle || diag.hasTorsoWalk || diag.hasArmWalk) anticipWalk = true;
    if (diag.w) walked = true; // also count state flag
    if (pos && pos0 && (Math.abs(pos.leftNum - pos0.leftNum) > 5 || Math.abs(pos.topNum - pos0.topNum) > 5)) posChanged = true;
    if (i % 10 === 0 || diag.hasWalking || diag.w) console.log(`t=${(i/10).toFixed(1)}s walk=${diag.hasWalking} anticip=${diag.hasAnticip} settle=${diag.hasSettle} torso=${diag.hasTorsoWalk} arm=${diag.hasArmWalk} flag=${diag.w} dir=${diag.d} pos=${pos?.left},${pos?.top} changed=${posChanged} walked=${walked}`);
    if (walked && posChanged) { console.log(`walk detected at ${(i/10).toFixed(1)}s`); break; }
  }
  console.log(`final walked=${walked} anticipWalk=${anticipWalk} posChanged=${posChanged}`);

  // 断言：至少发生过一次 walk 且位置改变
  expect(walked).toBeTruthy();
  expect(posChanged).toBeTruthy();

  // 检查 settle：walk 结束后应回到 idle (无 baseWalking) 且恢复 breathing
  await page.waitForTimeout(2000); // settle 260ms + margin
  let hasBreathingAfter = false;
  let stillWalking = true;
  for (let i = 0; i < 30; i++) {
    await page.waitForTimeout(200);
    stillWalking = await page.evaluate(() => !!document.querySelector('[class*="baseWalking"]'));
    hasBreathingAfter = await page.evaluate(() => !!document.querySelector('[class*="weightShiftIdle"]') || !!document.querySelector('[class*="torsoBreathe"]'));
    console.log(`settle check ${i}: walking=${stillWalking} breathing=${hasBreathingAfter}`);
    if (!stillWalking && hasBreathingAfter) break;
  }
  console.log('final stillWalking after settle', stillWalking, 'breathing', hasBreathingAfter);
  expect(hasBreathingAfter).toBeTruthy();
});
