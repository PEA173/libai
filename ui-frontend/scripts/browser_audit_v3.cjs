const { chromium } = require('playwright');
const path = require('path');
const fs = require('fs');

const SCREENSHOT_DIR = 'G:/梨最好食/梨最好食小说创作软件开发项目/screenshots/v3-companion-audit';

if (!fs.existsSync(SCREENSHOT_DIR)) {
  fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
}

const COMPANIONS = [
  'star-robot',
  'quantum-cat',
  'eastern-dragon',
  'micro-planet',
];

async function run() {
  const browser = await chromium.launch({ headless: true, channel: 'msedge' });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  console.log('1. Loading homepage...');
  await page.goto('http://localhost:5200/', { waitUntil: 'domcontentloaded', timeout: 15000 });
  await page.waitForTimeout(2000);

  const orbSelector = '[role="button"][aria-label*="AI 创作伙伴"], [role="button"][aria-label*="打开 AI 创作对话面板"]';
  const orb = page.locator(orbSelector).first();
  await orb.waitFor({ state: 'visible', timeout: 10000 });
  console.log('✓ AI Orb visible');

  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '01_homepage_orb.png') });

  // Hover
  const box = await orb.boundingBox();
  await page.mouse.move(box.x + 26, box.y + 26);
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '02_orb_hover.png') });

  // Dock left
  await page.mouse.down();
  await page.mouse.move(10, box.y + 26, { steps: 20 });
  await page.mouse.up();
  await page.waitForTimeout(800);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '03_orb_dock_left.png') });

  // Dock right
  const box2 = await orb.boundingBox();
  await page.mouse.move(box2.x + 26, box2.y + 26);
  await page.mouse.down();
  await page.mouse.move(1430, box2.y + 26, { steps: 25 });
  await page.mouse.up();
  await page.waitForTimeout(800);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '04_orb_dock_right.png') });

  // Navigate to settings
  console.log('2. Testing companion selector...');
  await page.goto('http://localhost:5200/settings', { waitUntil: 'domcontentloaded', timeout: 15000 });
  await page.waitForTimeout(1500);

  const companionTab = page.locator('text=AI 伙伴').first();
  if (await companionTab.isVisible()) {
    await companionTab.click();
    await page.waitForTimeout(800);
  }
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '05_settings_companion_selector.png') });

  // Test each companion
  for (let i = 0; i < COMPANIONS.length; i++) {
    const id = COMPANIONS[i];
    console.log(`3. Testing companion [${i + 1}/4]: ${id}...`);

    const card = page.locator(`[class*="card"]`).filter({ hasText: id }).or(
      page.locator(`text=${id}`)
    ).first();

    if (await card.isVisible()) {
      await card.click();
      await page.waitForTimeout(600);
    }

    const currentOrb = page.locator(orbSelector).first();
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, `companion_${i + 1}_${id}.png`) });
    console.log(`✓ Captured companion_${i + 1}_${id}.png`);
  }

  // Navigate back to homepage and test orb with each companion
  console.log('4. Testing orb on homepage with each companion...');
  await page.goto('http://localhost:5200/', { waitUntil: 'domcontentloaded', timeout: 15000 });
  await page.waitForTimeout(2000);

  for (let i = 0; i < COMPANIONS.length; i++) {
    const id = COMPANIONS[i];
    console.log(`   Capturing orb state for ${id}...`);
    
    // The orb should reflect the selected companion from settings
    const currentOrb = page.locator(orbSelector).first();
    const orbBox = await currentOrb.boundingBox();
    
    // Hover over orb
    if (orbBox) {
      await page.mouse.move(orbBox.x + 26, orbBox.y + 26);
      await page.waitForTimeout(300);
    }
    
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, `orb_state_${i + 1}_${id}.png`) });
  }

  console.log('\n5. Browser audit complete!');
  console.log(`Screenshots saved to: ${SCREENSHOT_DIR}`);

  await browser.close();
  console.log('Browser closed.');
}

run().catch(console.error);
