// T-470 版式方案图 —— 叠加层 HTML 生成（只出图，不进生产代码）
// 方法：底图 = 真实界面截图（vite 5200 实拍），差异点用绝对定位 HTML/CSS 叠加 + 红框 + 引导线标注；
// B-1 的侧栏列表区用同尺寸 HTML 复刻（行高/内边距对齐实拍量到的 32px 栅格），因为原行被 unpin 掉了。

const FONT = "'Microsoft YaHei','PingFang SC',system-ui,sans-serif";

function tag(x, y, text, cls) {
  return '<div class="tag ' + (cls || '') + '" style="left:' + x + 'px;top:' + y + 'px">' + text + '</div>';
}
function note(x, y, w, html, checkName) {
  return '<div class="note" ' + (checkName ? 'data-check="' + checkName + '"' : '') + ' style="left:' + x + 'px;top:' + y + 'px;width:' + w + 'px">' + html + '</div>';
}
function frame(x, y, w, h, cls, checkName) {
  return '<div class="ab ' + (cls || '') + '" ' + (checkName ? 'data-check="' + checkName + '"' : '') + ' style="left:' + x + 'px;top:' + y + 'px;width:' + w + 'px;height:' + h + 'px"></div>';
}

// ── 审批卡（A 方案的核心新增物：宿主在 App 根部，不在面板里） ──────────────
function approvalCard(x, y, w, hgt, shrink) {
  const s = shrink ? 'font-size:11px;' : 'font-size:12px;';
  return [
    '<div class="card" data-check="审批卡" style="left:' + x + 'px;top:' + y + 'px;width:' + w + 'px;height:' + hgt + 'px;display:flex;flex-direction:column;' + s + '">',
    '  <div style="display:flex;align-items:center;gap:6px;padding:9px 12px;border-bottom:1px solid #f1f5f9">',
    '    <span style="font-size:13px">🤖</span>',
    '    <b style="font-size:13px;color:#0f172a">AI 想修改文件</b>',
    '    <span class="pill pill-warn">待确认</span>',
    '    <span style="margin-left:auto;color:#94a3b8;font-size:11px">已等 2 分 14 秒</span>',
    '  </div>',
    '  <div style="flex:1;overflow:hidden;padding:9px 12px;color:#334155;line-height:1.65">',
    '    <div><span style="color:#94a3b8">工具</span> write_file</div>',
    '    <div><span style="color:#94a3b8">目标</span> <span style="font-family:Consolas,monospace;font-size:11px">src/views/editor/ChapterEditor.tsx</span></div>',
    '    <div style="margin-top:4px;padding:6px 8px;background:#f8fafc;border-radius:6px;border-left:2px solid #cbd5e1;color:#475569">「把第 3 段的天气描写改得更冷一些」</div>',
    '  </div>',
    '  <div style="display:flex;gap:8px;align-items:center;padding:8px 12px;border-top:1px solid #f1f5f9;background:#fcfdff">',
    '    <span style="color:#94a3b8;font-size:11px">还有 1 条待确认</span>',
    '    <span style="margin-left:auto"></span>',
    '    <span class="btn btn-ghost">拒绝</span>',
    '    <span class="btn btn-primary">允许</span>',
    '  </div>',
    '</div>',
  ].join('');
}

function leader(x1, y1, x2, y2, bend) {
  const mx = (x1 + x2) / 2;
  const my = (y1 + y2) / 2 + (bend || 0);
  return '<path d="M' + x1 + ' ' + y1 + ' Q' + mx + ' ' + my + ' ' + x2 + ' ' + y2 + '" fill="none" stroke="#e11d48" stroke-width="1.6" stroke-dasharray="5 4"/>' +
    '<circle cx="' + x2 + '" cy="' + y2 + '" r="3" fill="#e11d48"/>';
}
function svg(w, h, children) {
  return '<svg class="leaders" width="' + w + '" height="' + h + '" style="position:absolute;left:0;top:0;pointer-events:none">' + children + '</svg>';
}

// ── 状态栏里的「待确认 N」入口（A-乙） ──────────────────────────────
function pendingChip(x, y, n) {
  return '<div class="chip" data-check="状态栏入口" style="left:' + x + 'px;top:' + y + 'px">' +
    '<span class="chip-dot"></span>待确认 ' + n + '</div>';
}
function pendingList(x, y, w) {
  const rows = [
    ['write_file', 'src/views/editor/ChapterEditor.tsx', '2 分 14 秒'],
    ['bash', 'npm run verify:style', '5 分 02 秒'],
  ];
  return [
    '<div class="card" data-check="待确认清单" style="left:' + x + 'px;top:' + y + 'px;width:' + w + 'px">',
    '  <div class="pop-head">2 条待确认工单</div>',
    rows.map(function (r) {
      return '<div class="pop-row"><div style="min-width:0"><div class="pop-tool">' + r[0] + '</div>' +
        '<div class="pop-path">' + r[1] + '</div></div>' +
        '<div class="pop-wait">' + r[2] + '</div>' +
        '<span class="btn btn-mini">处理</span></div>';
    }).join(''),
    '  <div class="pop-foot">处理入口还是 AI 面板：点一条 → 打开面板并把这张卡置顶</div>',
    '</div>',
  ].join('');
}

export function buildOverlay(spec, m) {
  const w = spec.w, h = spec.h;
  const out = [];
  const kind = spec.kind;

  // 右上角 AI 面板开关：所有 A 方案图都要说明它是开还是关
  if (m.avatar) {
    const a = m.avatar;
    out.push(frame(a.x - 4, Math.max(0, a.y - 4), a.w + 8, a.h + 8, 'ring', '面板开关圈'));
  }

  if (kind === 'A-jia-1') {
    const cw = w >= 1200 ? 392 : 340;
    const chh = w >= 1200 ? 236 : 240;
    const cx = w - 24 - cw;
    const cy = h - 52 - chh;
    out.push(approvalCard(cx, cy, cw, chh, w < 1200));
    out.push(frame(cx - 6, cy - 6, cw + 12, chh + 12, '', '卡片外框'));
    out.push(tag(cx - 6, cy - 26, m.panel ? '② 面板开着也照样弹（根部浮层，盖在面板之上）' : '② 面板关着也会弹 —— 卡片宿主在 App 根部'));
    const panelTxt = m.panel ? ('面板开着：x ' + Math.round(m.panel.x) + '–' + Math.round(m.panel.right) + '（' + Math.round(m.panel.w) + ' 宽）') : '面板是关的（右上角按钮为关闭态）';
    out.push(note(272, cy - 150, w >= 1200 ? 330 : 300,
      '<b>① 面板开关</b>：' + panelTxt + '<br>' +
      '<b>② 审批卡</b>：宿主移到 App 根部（与面板无关），书架 / 编辑器 / 孵化 / 设置任何页面都在同一位置弹出。' +
      (m.panel ? '<br><span class="muted">卡片是根部浮层，盖在面板之上；右边缘 ' + (cx + cw) + ' ≤ ' + w + '，下边缘 ' + (cy + chh) + ' ≤ ' + h + '</span>' : '') +
      '', '说明块'));
    out.push(svg(w, h, leader(272 + 60, cy - 150, cx - 8, cy + 60, 40)));
  }

  if (kind === 'A-jia-2') {
    const cw = w >= 1200 ? 392 : 340;
    const chh = w >= 1200 ? 236 : 240;
    const cx = w - 24 - cw;
    const cy = h - 52 - chh;
    out.push('<div class="ghost" data-check="卡片原位置" style="left:' + cx + 'px;top:' + cy + 'px;width:' + cw + 'px;height:' + chh + 'px">卡片已消失（原位置）</div>');
    const rw = w >= 1200 ? 400 : 360;
    // 窄窗口：回执靠左，别压到「卡片原位置」的虚线框
    const rx = w >= 1200 ? Math.round((w - rw) / 2) : 272;
    const ry = cy + 70;
    out.push([
      '<div class="receipt" data-check="回执" style="left:' + rx + 'px;top:' + ry + 'px;width:' + rw + 'px">',
      '  <span class="ok">✓</span>',
      '  <div><div style="color:#0f172a"><b>已允许</b> write_file · ChapterEditor.tsx 已放行</div>',
      '  <div class="muted">这条回执 3 秒后自动收起，不弹窗、不打断</div></div>',
      '</div>',
    ].join(''));
    out.push(tag(rx, ry - 24, '① 点「允许」后：卡片消失 + 一句回执'));
    out.push(note(Math.max(272, rx - 360), ry + 76, 330,
      '<b>结果态</b>：卡片立即消失，只留一句回执（3s 淡出，可在状态栏右侧的历史里回看）。<br>' +
      '<span class="muted">不把用户拽进面板、不弹模态框 —— 这正是「提到 App 根部」才做得到：卡片与面板生命周期解耦。</span>', '说明块'));
  }

  if (kind === 'A-yi-1') {
    const sb = m.statusbar || { y: h - 32, h: 32 };
    const cw = 118;
    const cx = w >= 1200 ? 1050 : 700;
    const cy = sb.y + Math.round((sb.h - 24) / 2);
    out.push(pendingChip(cx, cy, 2));
    out.push(frame(cx - 4, cy - 4, cw + 8, 32, '', '入口外框'));
    const pw = w >= 1200 ? 360 : 340;
    const px = cx + cw - pw;
    const ph = 168;
    const py = sb.y - 10 - ph;
    out.push(pendingList(px, py, pw));
    out.push(tag(px, py - 24, '② 点开：清单（仍不动布局）'));
    out.push(note(w >= 1200 ? 300 : 280, py - 160, 330,
      '<b>① 状态栏常驻入口</b>：零布局改动，红色数字自己会咬人。<br>' +
      '<span class="muted">代价：不主动弹，用户得先注意到这个数字；真正处理仍要打开 AI 面板（多一跳）。</span>', '说明块'));
    out.push(svg(w, h, leader(px + pw - 40, py + ph, cx + 40, cy, 8)));
  }

  if (kind === 'B-1') {
    out.push(sidebarReplica(m, w, h));
  }

  if (kind === 'B-2') {
    out.push(panelEntrySettings(m, w, h));
  }

  return out.join('');
}

// ── B-1：侧栏列表区按新规则复刻（4 主入口 + 「更多」）+ 「更多」飞出菜单 ──────
function sidebarReplica(m, w, h) {
  const r = m.rows;
  const top = (r['孵化项目'] ? r['孵化项目'].y : 142) - 32;
  const rowH = 32;
  const left = 6;
  const width = 251;
  const items = [
    ['📖', '作品', true],
    ['🧪', '孵化项目', false],
    ['📊', 'AI 扫榜/排行榜', false],
    ['💡', '素材与灵感', false],
  ];
  const rows = items.map(function (it, i) {
    return '<div class="srow' + (it[2] ? ' on' : '') + '" style="left:' + left + 'px;top:' + (top + i * rowH) + 'px;width:' + width + 'px">' +
      '<span class="sicon">' + it[0] + '</span><span>' + it[1] + '</span>' +
      (it[2] ? '<span class="sbar"></span>' : '') + '</div>';
  }).join('');
  const moreTop = top + items.length * rowH;
  const more = '<div class="srow more" data-check="更多入口" style="left:' + left + 'px;top:' + moreTop + 'px;width:' + width + 'px">' +
    '<span class="sicon">⋯</span><span>更多</span><span class="sbadge">2</span></div>';
  const boxTop = top - 4;
  const nextY = r['模型与设置'] ? r['模型与设置'].y : boxTop + 204;
  const boxH = nextY - 2 - boxTop;
  const box = '<div class="sbox" data-check="侧栏列表区" style="left:0px;top:' + boxTop + 'px;width:260px;height:' + boxH + 'px"></div>';
  const fx = 264, fy = moreTop - 8, fw = 252;
  const flyout = [
    '<div class="card" data-check="更多飞出菜单" style="left:' + fx + 'px;top:' + fy + 'px;width:' + fw + 'px">',
    '  <div class="pop-head">已收起的入口</div>',
    '  <div class="frow"><span class="sicon">🖼</span><span>封面创作</span><span class="fwhere">原第 3 行</span></div>',
    '  <div class="frow"><span class="sicon">🎬</span><span>漫剧工坊</span><span class="fwhere">原第 5 行</span></div>',
    '  <div class="pop-foot">在「设置 › 面板入口」取消勾选 → 入口移到这里；勾回去就回到侧栏</div>',
    '</div>',
  ].join('');
  const n = note(560, moreTop + 26, 340,
    '<b>① 侧栏列表区＝按新规则复刻</b>（其余全为真实截图）：面板行 6 → 4，多出「更多」。<br>' +
    '<b>② 更多</b>：被 unpin 的按原顺序收进来，点开一层就回到。<br>' +
    '<span class="muted">代价：多一层点击、可发现性下降（收进去的入口不再一屏可见）。</span>', '说明块');
  const t2 = tag(fx, fy - 26, '② 「更多」飞出菜单');
  return box + rows + more + flyout + n + t2;
}
// ── B-2：设置 › 通用 › 面板入口（新增设置组） ──────────────────────
function panelEntrySettings(m, w, h) {
  const tr = m.themeRow || { x: 352, y: 392, bottom: 414, right: 568 };
  const cw = Math.min(620, w - 300 - 24);
  const cx = 300;
  const cy = tr.bottom + 40;
  const ch = Math.min(300, h - cy - 30);
  const rows = [
    ['作品', true, '固定'],
    ['孵化项目', true, ''],
    ['封面创作', false, ''],
    ['AI 扫榜/排行榜', true, ''],
    ['漫剧工坊', false, ''],
    ['素材与灵感', true, '固定'],
  ];
  const list = rows.map(function (r) {
    return '<div class="crow">' +
      '<span class="cb' + (r[1] ? ' on' : '') + '">' + (r[1] ? '✓' : '') + '</span>' +
      '<span class="clabel' + (r[1] ? '' : ' off') + '">' + r[0] + '</span>' +
      (r[2] ? '<span class="muted tiny">' + r[2] + '</span>' : '') +
      (r[1] ? '' : '<span class="muted tiny">→ 收进「更多」</span>') +
      '<span class="grip">⠿</span></div>';
  }).join('');
  const card = [
    '<div class="card scard" data-check="新增设置组" style="left:' + cx + 'px;top:' + cy + 'px;width:' + cw + 'px;height:' + ch + 'px">',
    '  <div class="scard-head">🎛 面板入口</div>',
    '  <div class="scard-sub">勾选要留在侧栏的面板；取消的收进「更多」。拖动 ⠿ 改顺序。</div>',
    '  <div class="scard-body">' + list + '</div>',
    '  <div class="scard-foot">侧栏当前：4 个入口 + 「更多」</div>',
    '</div>',
  ].join('');
  const f = frame(cx - 6, cy - 6, cw + 12, ch + 12, 'solid', '设置组外框');
  const t = tag(cx - 6, cy - 28, '新增设置组：设置 › 通用 › 面板入口（不新增顶级入口）');
  const l = svg(w, h, leader(tr.right + 6, tr.y + 11, cx + cw - 80, cy + 2, 24));
  const roomRight = cx + cw + 16 + 230 <= w - 8;
  // 窄窗口放不下侧注：说明交给卡片内部与标题条，宁可不画也不许出窗
  const n = roomRight
    ? note(cx + cw + 16, cy + 30, 230,
        '<b>不是新页面</b>：挂在已有「通用」分组里，与「界面主题」同级。<br>' +
        '<span class="muted">窄窗口下同样单列排布，宽度随内容区自适应。</span>', '说明块')
    : '';
  return card + f + t + l + n;
}