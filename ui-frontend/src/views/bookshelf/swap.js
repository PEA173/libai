const fs = require('fs');
const path = 'ui-frontend/src/views/bookshelf/Bookshelf.tsx';
let c = fs.readFileSync(path, 'utf8');
let lines = c.split(/\r?\n/);
console.log('Total lines:', lines.length);

// Find the line with "const [deletingLibraryId" (0-indexed)
let insertIdx = -1;
for (let i = 0; i < lines.length; i++) {
  if (lines[i].includes("const [deletingLibraryId")) {
    insertIdx = i + 1;
    break;
  }
}
console.log('Inserting after line:', insertIdx + 1);

// Insert activeTab state
lines.splice(insertIdx, 0,
  '',
  "  // 顶部主导航 Tab：书架主页 / 作品孵化 / 下载书库",
  "  const [activeTab, setActiveTab] = useState<'bookshelf' | 'incubation' | 'download'>('bookshelf');"
);
console.log('After adding state, lines:', lines.length);

// Now find the JSX blocks and reorder them
// Current order: 顶部区域(1315), 内容区域(1520), 孵化区(1553), 重命名弹窗(1620), 下载书库(1639), 抽屉(1738)
// New order: 内容区域+顶部区域 first, then nav tabs, then remaining

// Find block boundaries (0-indexed)
let topAreaStart = -1, topAreaEnd = -1;
let contentAreaStart = -1, contentAreaEnd = -1;
let incubationStart = -1, incubationEnd = -1;
let renameModalStart = -1, renameModalEnd = -1;
let downloadStart = -1, downloadEnd = -1;
let drawersStart = -1;

for (let i = 0; i < lines.length; i++) {
  const l = lines[i];
  if (l.includes('顶部区域 ===') && topAreaStart === -1) topAreaStart = i;
  if (l.includes('内容区域：100%') && contentAreaStart === -1) contentAreaStart = i;
  if (l.includes('第一阶段·第一步：作品孵化区 ===') && incubationStart === -1) incubationStart = i;
  if (l.includes('孵化项目重命名弹窗 ===') && renameModalStart === -1) renameModalStart = i;
  if (l.includes('V11.3: 下载书库 ===') && downloadStart === -1) downloadStart = i;
  if (l.includes('V11.4: 下载书库详情抽屉 ===') && drawersStart === -1) drawersStart = i;
}

console.log('topArea:', topAreaStart+1, 'content:', contentAreaStart+1, 'incubation:', incubationStart+1, 'rename:', renameModalStart+1, 'download:', downloadStart+1, 'drawers:', drawersStart+1);

// Find end of each block by looking for the next block start or closing patterns
// top area ends before contentAreaStart
topAreaEnd = contentAreaStart;
// content area ends before incubationStart
contentAreaEnd = incubationStart;
// incubation ends before renameModalStart
incubationEnd = renameModalStart;
// rename modal ends before downloadStart
renameModalEnd = downloadStart;
// download ends before drawersStart
downloadEnd = drawersStart;

console.log('topAreaEnd:', topAreaEnd+1, 'contentAreaEnd:', contentAreaEnd+1, 'incubationEnd:', incubationEnd+1, 'renameModalEnd:', renameModalEnd+1, 'downloadEnd:', downloadEnd+1);

// Reorder: contentArea + topArea (combined) first, then incubation, download, modals, then nav tabs
const beforeNav = lines.slice(0, topAreaStart);  // everything before 顶部区域
const topArea = lines.slice(topAreaStart, topAreaEnd);
const contentArea = lines.slice(contentAreaStart, contentAreaEnd);
const incubation = lines.slice(incubationStart, incubationEnd);
const renameModal = lines.slice(renameModalStart, renameModalEnd);
const download = lines.slice(downloadStart, downloadEnd);
const drawers = lines.slice(drawersStart);

// Build new order: contentArea + topArea first, then incubation, download, modals, nav tabs
const newLines = [
  ...beforeNav,
  // Content area first (book list)
  ...contentArea,
  // Then top area (header card + stats + filter)
  ...topArea,
  // Then incubation
  ...incubation,
  // Then rename modal
  ...renameModal,
  // Then download
  ...download,
  // Then nav tabs (to be added after drawers)
  ...drawers,
  // Then nav tabs
  '',
  '      {/* ====== 顶部主导航 Tab 栏 ====== */}',
      '      <div style={{',
      '        display: \'flex\',',
      '        alignItems: \'center\',',
      '        gap: 4,',
      '        marginBottom: 16,',
      '        borderBottom: \'1px solid var(--ds-border)\',',
      '        paddingBottom: 12,',
      '        flexShrink: 0,',
      '      }}>',
      '        <button',
      '          onClick={() => setActiveTab(\'bookshelf\')}',
      '          style={{',
      '            display: \'flex\', alignItems: \'center\', gap: 6,',
      '            padding: \'6px 16px\', borderRadius: 8, border: \'none\', cursor: \'pointer\',',
      '            fontSize: 14,',
      '            fontWeight: activeTab === \'bookshelf\' ? 600 : 400,',
      '            color: activeTab === \'bookshelf\' ? \'var(--ds-accent)\' : \'var(--ds-text-secondary)\',',
      '            background: activeTab === \'bookshelf\' ? \'rgba(99,102,241,0.1)\' : \'transparent\',',
      '            transition: \'all 0.2s\',',
      '          }}',
      '        >',
      '          <BookOutlined />',
      '          书架主页',
      "          {novels.length > 0 && <Tag color=\"blue\" style={{ margin: 0, fontSize: 11 }}>{novels.length}</Tag>}",
      '        </button>',
      '        <button',
      '          onClick={() => setActiveTab(\'incubation\')}',
      '          style={{',
      '            display: \'flex\', alignItems: \'center\', gap: 6,',
      '            padding: \'6px 16px\', borderRadius: 8, border: \'none\', cursor: \'pointer\',',
      '            fontSize: 14,',
      '            fontWeight: activeTab === \'incubation\' ? 600 : 400,',
      '            color: activeTab === \'incubation\' ? \'var(--ds-accent)\' : \'var(--ds-text-secondary)\',',
      '            background: activeTab === \'incubation\' ? \'rgba(99,102,241,0.1)\' : \'transparent\',',
      '            transition: \'all 0.2s\',',
      '          }}',
      '        >',
      '          <RocketOutlined />',
      '          作品孵化',
      "          <Tag color=\"purple\" style={{ margin: 0, fontSize: 11 }}>{incubationProjects.filter((p) => !p.archived).length}</Tag>",
      '        </button>',
      '        <button',
      '          onClick={() => setActiveTab(\'download\')}',
      '          style={{',
      '            display: \'flex\', alignItems: \'center\', gap: 6,',
      '            padding: \'6px 16px\', borderRadius: 8, border: \'none\', cursor: \'pointer\',',
      '            fontSize: 14,',
      '            fontWeight: activeTab === \'download\' ? 600 : 400,',
      '            color: activeTab === \'download\' ? \'var(--ds-accent)\' : \'var(--ds-text-secondary)\',',
      '            background: activeTab === \'download\' ? \'rgba(99,102,241,0.1)\' : \'transparent\',',
      '            transition: \'all 0.2s\',',
      '          }}',
      '        >',
      '          <FileTextOutlined />',
      '          下载书库',
      "          <Tag color=\"blue\" style={{ margin: 0, fontSize: 11 }}>{downloadedNovels.length}</Tag>",
      '        </button>',
      '        <div style={{ flex: 1 }} />',
      '      </div>',
];

fs.writeFileSync(path, newLines.join('\n'), 'utf8');
console.log('Done. New line count:', newLines.length);
