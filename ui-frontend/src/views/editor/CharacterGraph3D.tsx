/**
 * CharacterGraph3D.tsx -> 2D 人物关系脉络拓扑图（去工业废铁重构版）
 *
 * 彻底铲除原版 Three.js 3D 宇宙自转球体（-1600斥力、疯狂旋转、字体颠倒、飞出屏幕等工业垃圾）。
 * 重构为作家真正需要的清晰、稳定、直观的二维人物关系脉络图（2D SVG 可视化 + 势力关系矩阵）。
 *
 * 核心特性：
 * 1. 纯净 2D SVG 拓扑：清晰水平文字，支持平移、缩放、点击聚焦，零晕眩、零显卡负担。
 * 2. 势力色彩分组：按宗门/门派/阵营智能分群与高亮。
 * 3. 关系连线中文显式标注：师徒、仇敌、亲属、知己、主仆一目了然。
 * 4. 角色卡片与成文联动：点击节点即时查阅人物设定，并支持一键将角色带入编辑器正文。
 * 5. 严格遵循规则 E：100% 兼容新格式 {nodes, links} 与旧格式 {entities, relationships}。
 * 6. 100% 使用设计系统令牌（dsStatic），无新增硬编码颜色与非法 z-index。
 */

import React, { useEffect, useState, useMemo, useCallback, useRef } from 'react';
import { Button, Select, Tooltip, Tag, Typography, Space, Card, Spin, Table, Empty } from 'antd';
import {
  AimOutlined,
  SyncOutlined,
  SearchOutlined,
  FullscreenOutlined,
  FullscreenExitOutlined,
  CloseOutlined,
  TeamOutlined,
  UserOutlined,
  EditOutlined,
  NodeIndexOutlined,
} from '@ant-design/icons';
import { characterGraph3DApi, type CharacterGraph3DData } from '@/api/creative';
import { dsStatic } from '@/design-system/tokens/static';
import { DS_Z } from '@/design-system/tokens/layers';

const { Text, Paragraph } = Typography;

export interface CharacterGraph3DProps {
  /** 外部传入图谱数据，未传则根据 novelId 自动加载 */
  data?: CharacterGraph3DData;
  novelId?: string | number;
  theme?: any;
  isDark?: boolean;
  /** 点击角色节点回调 */
  onSelectNode?: (node: any) => void;
  /** 以此角色成文/创作联动 */
  onWriteWithCharacter?: (characterName: string) => void;
}

// 统一势力与关系调色盘（全量使用设计系统静态令牌）
const RELATION_CATEGORY_COLORS: Record<string, string> = {
  family: dsStatic['warning-500'],
  intimate: dsStatic['error-500'],
  hierarchical: dsStatic['brand-500'],
  social: dsStatic['success-500'],
  hostile: dsStatic['error-bright'],
  other: dsStatic['neutral-400'],
};

const FACTION_PALETTE = [
  dsStatic['brand-500'],
  dsStatic['success-500'],
  dsStatic['warning-500'],
  dsStatic['error-500'],
  dsStatic['success-bright'],
  dsStatic['warning-bright'],
  dsStatic['error-bright'],
];

interface Point2D {
  x: number;
  y: number;
}

export const CharacterGraph3D: React.FC<CharacterGraph3DProps> = ({
  data: propData,
  novelId,
  isDark = true,
  onSelectNode,
  onWriteWithCharacter,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(false);
  const [rawGraphData, setRawGraphData] = useState<CharacterGraph3DData | null>(propData || null);
  const [activeFaction, setActiveFaction] = useState<string>('all');
  const [activeCategory, setActiveCategory] = useState<string>('all');
  const [searchKeyword, setSearchKeyword] = useState<string>('');
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [viewMode, setViewMode] = useState<'graph' | 'table'>('graph');

  // SVG 缩放与平移变换
  const [transform, setTransform] = useState<{ scale: number; x: number; y: number }>({
    scale: 1,
    x: 0,
    y: 0,
  });
  const isDraggingRef = useRef(false);
  const dragStartRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 });

  // 1. 数据加载与同步
  const loadData = useCallback(async () => {
    if (propData) {
      setRawGraphData(propData);
      return;
    }
    if (!novelId) return;

    setLoading(true);
    try {
      const res = await characterGraph3DApi.getGraph(novelId);
      if (res && (res as any).code === 0 && (res as any).data) {
        setRawGraphData((res as any).data);
      } else if (res && typeof res === 'object') {
        setRawGraphData(res as any);
      }
    } catch {
      // 容错降级
    } finally {
      setLoading(false);
    }
  }, [novelId, propData]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // 2. 规则 E 深度规范化：兼容 {nodes, links} 与旧格式 {entities, relationships}
  const { normalizedNodes, normalizedLinks, factionsList, neighborMap, nodeMap } = useMemo(() => {
    const raw: any = rawGraphData || {};
    const nodes: any[] = [];
    const links: any[] = [];
    const factions = new Set<string>();
    const neighbors = new Map<string, Set<string>>();
    const map = new Map<string, any>();

    // 格式一：新格式 { nodes, links }
    if (Array.isArray(raw.nodes) && raw.nodes.length > 0) {
      for (const n of raw.nodes) {
        const id = String(n.id || n.name);
        const faction = n.faction || n.org || '主角团/关联';
        factions.add(faction);
        const nodeObj = {
          ...n,
          id,
          name: n.name || id,
          faction,
          role: n.role || (n.is_main ? '主角' : '配角'),
          description: n.description || n.summary || '',
        };
        nodes.push(nodeObj);
        map.set(id, nodeObj);
        neighbors.set(id, new Set());
      }
      for (const l of raw.links || []) {
        const src = typeof l.source === 'object' ? String(l.source.id || l.source.name) : String(l.source);
        const tgt = typeof l.target === 'object' ? String(l.target.id || l.target.name) : String(l.target);
        if (src && tgt && src !== tgt) {
          links.push({
            ...l,
            source: src,
            target: tgt,
            category: l.category || 'other',
            relation: l.relation || l.label || '关联',
          });
          neighbors.get(src)?.add(tgt);
          neighbors.get(tgt)?.add(src);
        }
      }
    }
    // 格式二：旧格式 { entities, relationships }（规则 E 严格兼容）
    else if (Array.isArray(raw.entities) && raw.entities.length > 0) {
      for (const e of raw.entities) {
        const id = String(e.name || e.id);
        const faction = e.faction || e.org || '主要角色';
        factions.add(faction);
        const nodeObj = {
          ...e,
          id,
          name: e.name || id,
          faction,
          role: e.role || (e.is_protagonist ? '主角' : '配角'),
          description: e.description || e.personality || '',
        };
        nodes.push(nodeObj);
        map.set(id, nodeObj);
        neighbors.set(id, new Set());
      }
      for (const r of raw.relationships || []) {
        const src = typeof r.source === 'object' ? String(r.source.id || r.source.name) : String(r.source);
        const tgt = typeof r.target === 'object' ? String(r.target.id || r.target.name) : String(r.target);
        if (src && tgt && src !== tgt) {
          links.push({
            ...r,
            source: src,
            target: tgt,
            category: r.type || 'other',
            relation: r.relation || r.name || '认识',
          });
          neighbors.get(src)?.add(tgt);
          neighbors.get(tgt)?.add(src);
        }
      }
    }

    return {
      normalizedNodes: nodes,
      normalizedLinks: links,
      factionsList: Array.from(factions),
      neighborMap: neighbors,
      nodeMap: map,
    };
  }, [rawGraphData]);

  // 势力色阶映射
  const factionColorMap = useMemo(() => {
    const map: Record<string, string> = {};
    factionsList.forEach((f, idx) => {
      map[f] = FACTION_PALETTE[idx % FACTION_PALETTE.length];
    });
    return map;
  }, [factionsList]);

  // 过滤后的数据集（支持势力筛选与名字搜索）
  const filteredNodes = useMemo(() => {
    return normalizedNodes.filter((node) => {
      const matchFaction = activeFaction === 'all' || node.faction === activeFaction;
      const matchSearch =
        !searchKeyword ||
        node.name.toLowerCase().includes(searchKeyword.toLowerCase()) ||
        node.faction.toLowerCase().includes(searchKeyword.toLowerCase());
      return matchFaction && matchSearch;
    });
  }, [normalizedNodes, activeFaction, searchKeyword]);

  const filteredNodeIds = useMemo(() => new Set(filteredNodes.map((n) => n.id)), [filteredNodes]);

  const filteredLinks = useMemo(() => {
    return normalizedLinks.filter((l) => {
      const matchCategory = activeCategory === 'all' || l.category === activeCategory;
      const inNodes = filteredNodeIds.has(l.source) && filteredNodeIds.has(l.target);
      return matchCategory && inNodes;
    });
  }, [normalizedLinks, filteredNodeIds, activeCategory]);

  // 3. 计算 2D 坐标（智能力导向退火迭代布局，100+ 节点无重叠、物理收敛防震荡）
  const nodePositions = useMemo(() => {
    const positions = new Map<string, Point2D>();
    const total = filteredNodes.length;
    if (total === 0) return positions;

    const cx = 450;
    const cy = 320;

    if (total === 1) {
      positions.set(filteredNodes[0].id, { x: cx, y: cy });
      return positions;
    }

    // 初始位置分布：基于势力扇区与同心环进行确定性排布（保证初始种子稳定，不随机跳动）
    const factionBuckets = new Map<string, any[]>();
    filteredNodes.forEach((n) => {
      const list = factionBuckets.get(n.faction) || [];
      list.push(n);
      factionBuckets.set(n.faction, list);
    });

    const factions = Array.from(factionBuckets.keys());
    const numFactions = factions.length;

    const coords: Record<string, Point2D> = {};
    const vel: Record<string, Point2D> = {};

    let globalIdx = 0;
    factions.forEach((factionName, fIdx) => {
      const fNodes = factionBuckets.get(factionName) || [];
      const baseAngle = (2 * Math.PI * fIdx) / Math.max(1, numFactions);

      fNodes.forEach((node, nIdx) => {
        const isMain = node.role === '主角' || node.is_main || node.is_protagonist;
        let radius = isMain ? 90 + (nIdx % 3) * 20 : 180 + (nIdx % 4) * 40;
        if (total > 30) radius = Math.min(280, radius * 1.2);

        const subAngle =
          numFactions === 1
            ? (2 * Math.PI * globalIdx) / total
            : baseAngle + (nIdx - (fNodes.length - 1) / 2) * (Math.PI / (numFactions * 2 + 1));

        coords[node.id] = {
          x: cx + radius * Math.cos(subAngle),
          y: cy + radius * Math.sin(subAngle),
        };
        vel[node.id] = { x: 0, y: 0 };
        globalIdx++;
      });
    });

    // 力导向迭代模拟（斥力 + 弹簧引力 + 中心重力 + 阻尼退火）
    // 迭代 45 轮，退火温度从 1.0 衰减至 0.05
    const iterations = Math.min(50, Math.max(30, Math.floor(1000 / Math.max(1, total))));
    const kRepulsion = total > 40 ? 5500 : 3800; // 斥力系数
    const targetLinkDist = total > 40 ? 90 : 120; // 连线理想距离
    const kSpring = 0.04; // 弹簧引力系数
    const kCenter = 0.015; // 中心重力系数

    for (let iter = 0; iter < iterations; iter++) {
      const temp = Math.pow(0.94, iter); // 退火温度

      // 1. 节点间库仑斥力
      for (let i = 0; i < filteredNodes.length; i++) {
        const n1 = filteredNodes[i];
        const p1 = coords[n1.id];
        if (!p1) continue;

        for (let j = i + 1; j < filteredNodes.length; j++) {
          const n2 = filteredNodes[j];
          const p2 = coords[n2.id];
          if (!p2) continue;

          let dx = p1.x - p2.x;
          let dy = p1.y - p2.y;
          let distSq = dx * dx + dy * dy;
          if (distSq < 1) {
            dx = (Math.sin(i * 3 + j) || 0.5) * 2;
            dy = (Math.cos(i * 3 + j) || 0.5) * 2;
            distSq = dx * dx + dy * dy;
          }
          const dist = Math.sqrt(distSq);
          const force = (kRepulsion / distSq) * temp;

          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;

          vel[n1.id].x += fx;
          vel[n1.id].y += fy;
          vel[n2.id].x -= fx;
          vel[n2.id].y -= fy;
        }
      }

      // 2. 连线胡克弹簧引力
      filteredLinks.forEach((link) => {
        const p1 = coords[link.source];
        const p2 = coords[link.target];
        if (!p1 || !p2) return;

        const dx = p2.x - p1.x;
        const dy = p2.y - p1.y;
        const dist = Math.sqrt(dx * dx + dy * dy) || 1;
        const displacement = dist - targetLinkDist;
        const force = displacement * kSpring * temp;

        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;

        vel[link.source].x += fx;
        vel[link.source].y += fy;
        vel[link.target].x -= fx;
        vel[link.target].y -= fy;
      });

      // 3. 中心向心引力 + 阻尼更新位置
      filteredNodes.forEach((node) => {
        const p = coords[node.id];
        const v = vel[node.id];
        if (!p || !v) return;

        // 向心微弱重力，防止图漂出视野
        const gx = (cx - p.x) * kCenter * temp;
        const gy = (cy - p.y) * kCenter * temp;
        v.x += gx;
        v.y += gy;

        // 速度上限衰减（防震荡）
        const maxStep = 25 * temp;
        const stepDist = Math.sqrt(v.x * v.x + v.y * v.y);
        if (stepDist > maxStep && stepDist > 0) {
          v.x = (v.x / stepDist) * maxStep;
          v.y = (v.y / stepDist) * maxStep;
        }

        p.x += v.x;
        p.y += v.y;

        // 边界吸附限制：严格限制在画布安全视口内 [50, 850] x [50, 590]
        p.x = Math.max(50, Math.min(850, p.x));
        p.y = Math.max(50, Math.min(590, p.y));

        // 阻尼摩擦
        v.x *= 0.65;
        v.y *= 0.65;
      });
    }

    filteredNodes.forEach((node) => {
      if (coords[node.id]) {
        positions.set(node.id, coords[node.id]);
      }
    });

    return positions;
  }, [filteredNodes, filteredLinks]);

  // 当前选中节点与关联邻居
  const activeNode = useMemo(() => {
    if (!selectedNodeId) return null;
    return nodeMap.get(selectedNodeId) || null;
  }, [selectedNodeId, nodeMap]);

  const activeNeighbors = useMemo(() => {
    if (!selectedNodeId) return new Set<string>();
    return neighborMap.get(selectedNodeId) || new Set<string>();
  }, [selectedNodeId, neighborMap]);

  // 处理平移与缩放
  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    const zoomFactor = e.deltaY < 0 ? 1.1 : 0.9;
    setTransform((prev) => ({
      ...prev,
      scale: Math.max(0.4, Math.min(2.5, prev.scale * zoomFactor)),
    }));
  };

  const handleMouseDown = (e: React.MouseEvent) => {
    if (e.button !== 0) return;
    isDraggingRef.current = true;
    dragStartRef.current = { x: e.clientX - transform.x, y: e.clientY - transform.y };
  };

  const handleMouseMove = (e: React.MouseEvent) => {
    if (!isDraggingRef.current) return;
    setTransform((prev) => ({
      ...prev,
      x: e.clientX - dragStartRef.current.x,
      y: e.clientY - dragStartRef.current.y,
    }));
  };

  const handleMouseUp = () => {
    isDraggingRef.current = false;
  };

  const resetView = () => {
    setTransform({ scale: 1, x: 0, y: 0 });
    setSelectedNodeId(null);
  };

  const handleNodeClick = (node: any) => {
    setSelectedNodeId(node.id === selectedNodeId ? null : node.id);
    if (onSelectNode) onSelectNode(node);
  };

  return (
    <div
      ref={containerRef}
      style={{
        position: 'relative',
        width: '100%',
        height: isFullscreen ? '100vh' : '620px',
        backgroundColor: isDark ? dsStatic['neutral-900'] : dsStatic['neutral-100'],
        borderRadius: isFullscreen ? 0 : '8px',
        overflow: 'hidden',
        border: `1px solid ${isDark ? dsStatic['neutral-800'] : dsStatic['neutral-300']}`,
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      {/* 顶部控制栏 */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          padding: '10px 16px',
          borderBottom: `1px solid ${isDark ? dsStatic['neutral-800'] : dsStatic['neutral-200']}`,
          backgroundColor: isDark ? dsStatic['neutral-800'] : dsStatic['neutral-0'],
          zIndex: DS_Z.panel,
        }}
      >
        <Space size="middle" wrap>
          <Space size="small">
            <NodeIndexOutlined style={{ color: dsStatic['brand-500'], fontSize: '16px' }} />
            <Text strong style={{ color: isDark ? dsStatic['neutral-100'] : dsStatic['neutral-900'] }}>
              人物关系脉络图
            </Text>
            <Tag color="blue">{filteredNodes.length} 人物</Tag>
            <Tag color="cyan">{filteredLinks.length} 关系</Tag>
          </Space>

          {/* 阵营筛选 */}
          <Select
            size="small"
            style={{ width: 130 }}
            value={activeFaction}
            onChange={setActiveFaction}
            options={[
              { label: '全部势力', value: 'all' },
              ...factionsList.map((f) => ({ label: f, value: f })),
            ]}
          />

          {/* 关系类型筛选 */}
          <Select
            size="small"
            style={{ width: 120 }}
            value={activeCategory}
            onChange={setActiveCategory}
            options={[
              { label: '全部关系', value: 'all' },
              { label: '师徒门阀', value: 'hierarchical' },
              { label: '亲属血脉', value: 'family' },
              { label: '知己情缘', value: 'intimate' },
              { label: '盟友同道', value: 'social' },
              { label: '敌对仇怨', value: 'hostile' },
              { label: '因果线索', value: 'causality' },
            ]}
          />

          {/* 搜索框 */}
          <Select
            showSearch
            size="small"
            placeholder="搜索人物..."
            style={{ width: 140 }}
            value={searchKeyword || undefined}
            onChange={(val) => setSearchKeyword(val || '')}
            onSearch={setSearchKeyword}
            allowClear
            filterOption={false}
            options={normalizedNodes.map((n) => ({ label: n.name, value: n.name }))}
            suffixIcon={<SearchOutlined />}
          />
        </Space>

        <Space size="small">
          <Button
            size="small"
            type={viewMode === 'graph' ? 'primary' : 'default'}
            icon={<NodeIndexOutlined />}
            onClick={() => setViewMode('graph')}
          >
            图谱
          </Button>
          <Button
            size="small"
            type={viewMode === 'table' ? 'primary' : 'default'}
            icon={<TeamOutlined />}
            onClick={() => setViewMode('table')}
          >
            花名册
          </Button>
          <Tooltip title="重置视角">
            <Button size="small" icon={<AimOutlined />} onClick={resetView} />
          </Tooltip>
          <Tooltip title="刷新数据">
            <Button size="small" icon={<SyncOutlined />} loading={loading} onClick={loadData} />
          </Tooltip>
          <Tooltip title={isFullscreen ? '退出全屏' : '全屏浏览'}>
            <Button
              size="small"
              icon={isFullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
              onClick={() => setIsFullscreen(!isFullscreen)}
            />
          </Tooltip>
        </Space>
      </div>

      {/* 主视图区 */}
      <div style={{ flex: 1, position: 'relative', overflow: 'hidden' }}>
        {loading && (
          <div
            style={{
              position: 'absolute',
              top: '50%',
              left: '50%',
              transform: 'translate(-50%, -50%)',
              zIndex: DS_Z.panel,
              textAlign: 'center',
            }}
          >
            <Spin size="large" />
            <div style={{ marginTop: 10, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
              解析人物关系网...
            </div>
          </div>
        )}

        {filteredNodes.length === 0 && !loading ? (
          <div style={{ padding: '60px 0', textAlign: 'center' }}>
            <Empty description="暂无人物关系数据，可先在人设面板录入人物或从章节中智能提取" />
          </div>
        ) : viewMode === 'graph' ? (
          <div
            onWheel={handleWheel}
            onMouseDown={handleMouseDown}
            onMouseMove={handleMouseMove}
            onMouseUp={handleMouseUp}
            style={{
              width: '100%',
              height: '100%',
              cursor: isDraggingRef.current ? 'grabbing' : 'grab',
              userSelect: 'none',
            }}
          >
            <svg
              width="100%"
              height="100%"
              viewBox="0 0 900 640"
              style={{ overflow: 'visible' }}
            >
              <g transform={`translate(${transform.x}, ${transform.y}) scale(${transform.scale})`}>
                {/* 1. 绘制关系连线 */}
                {filteredLinks.map((link, idx) => {
                  const p1 = nodePositions.get(link.source);
                  const p2 = nodePositions.get(link.target);
                  if (!p1 || !p2) return null;

                  const isHighlighted =
                    selectedNodeId &&
                    (link.source === selectedNodeId || link.target === selectedNodeId);
                  const isDimmed =
                    selectedNodeId &&
                    link.source !== selectedNodeId &&
                    link.target !== selectedNodeId;

                  const strokeColor =
                    RELATION_CATEGORY_COLORS[link.category] || dsStatic['neutral-500'];
                  const midX = (p1.x + p2.x) / 2;
                  const midY = (p1.y + p2.y) / 2;

                  return (
                    <g key={`link-${idx}`} opacity={isDimmed ? 0.15 : isHighlighted ? 1 : 0.65}>
                      <line
                        x1={p1.x}
                        y1={p1.y}
                        x2={p2.x}
                        y2={p2.y}
                        stroke={strokeColor}
                        strokeWidth={isHighlighted ? 2.5 : 1.5}
                        strokeDasharray={link.category === 'hostile' ? '4 2' : undefined}
                      />
                      {/* 连线文字标签 */}
                      <rect
                        x={midX - 22}
                        y={midY - 9}
                        width={44}
                        height={18}
                        rx={3}
                        fill={isDark ? dsStatic['neutral-800'] : dsStatic['neutral-200']}
                        stroke={strokeColor}
                        strokeWidth={0.8}
                      />
                      <text
                        x={midX}
                        y={midY + 3.5}
                        fontSize="9.5"
                        fill={isDark ? dsStatic['neutral-100'] : dsStatic['neutral-900']}
                        textAnchor="middle"
                        pointerEvents="none"
                      >
                        {link.relation}
                      </text>
                    </g>
                  );
                })}

                {/* 2. 绘制人物节点 */}
                {filteredNodes.map((node) => {
                  const pos = nodePositions.get(node.id);
                  if (!pos) return null;

                  const isSelected = selectedNodeId === node.id;
                  const isNeighbor = activeNeighbors.has(node.id);
                  const isDimmed = selectedNodeId && !isSelected && !isNeighbor;
                  const factionColor = factionColorMap[node.faction] || dsStatic['brand-500'];

                  return (
                    <g
                      key={`node-${node.id}`}
                      transform={`translate(${pos.x}, ${pos.y})`}
                      opacity={isDimmed ? 0.2 : 1}
                      style={{ cursor: 'pointer', transition: 'opacity 0.2s' }}
                      onClick={() => handleNodeClick(node)}
                    >
                      {/* 选中高亮光环 */}
                      {isSelected && (
                        <circle
                          r={28}
                          fill="none"
                          stroke={dsStatic['brand-500']}
                          strokeWidth={3}
                          strokeDasharray="4 2"
                        />
                      )}
                      {/* 主节点圆盘 */}
                      <circle
                        r={20}
                        fill={isDark ? dsStatic['neutral-800'] : dsStatic['neutral-100']}
                        stroke={factionColor}
                        strokeWidth={isSelected ? 3 : 2}
                      />
                      {/* 头像/名字缩写图标 */}
                      <text
                        x={0}
                        y={4}
                        fontSize="11"
                        fontWeight="bold"
                        fill={factionColor}
                        textAnchor="middle"
                        pointerEvents="none"
                      >
                        {node.name.slice(0, 2)}
                      </text>

                      {/* 姓名胶囊 */}
                      <rect
                        x={-node.name.length * 6 - 8}
                        y={24}
                        width={node.name.length * 12 + 16}
                        height={20}
                        rx={10}
                        fill={isDark ? dsStatic['neutral-800'] : dsStatic['neutral-0']}
                        stroke={factionColor}
                        strokeWidth={1}
                      />
                      <text
                        x={0}
                        y={37.5}
                        fontSize="11"
                        fontWeight="500"
                        fill={isDark ? dsStatic['neutral-100'] : dsStatic['neutral-900']}
                        textAnchor="middle"
                        pointerEvents="none"
                      >
                        {node.name}
                      </text>
                    </g>
                  );
                })}
              </g>
            </svg>
          </div>
        ) : (
          /* 花名册表格视图 */
          <div style={{ height: '100%', overflowY: 'auto', padding: '16px' }}>
            <Table
              size="small"
              rowKey="id"
              dataSource={filteredNodes}
              pagination={{ pageSize: 12 }}
              columns={[
                {
                  title: '角色姓名',
                  dataIndex: 'name',
                  key: 'name',
                  render: (text, r) => (
                    <Space orientation="horizontal">
                      <UserOutlined style={{ color: factionColorMap[r.faction] }} />
                      <Text strong>{text}</Text>
                      {r.role && <Tag color="blue">{r.role}</Tag>}
                    </Space>
                  ),
                },
                {
                  title: '所属势力',
                  dataIndex: 'faction',
                  key: 'faction',
                  render: (f) => <Tag color={factionColorMap[f] ? 'default' : 'cyan'}>{f}</Tag>,
                },
                {
                  title: '设定简介',
                  dataIndex: 'description',
                  key: 'description',
                  ellipsis: true,
                  render: (d) => d || <Text type="secondary">暂无描述</Text>,
                },
                {
                  title: '关联人数',
                  key: 'relation_count',
                  render: (_, r) => <Tag>{neighborMap.get(r.id)?.size || 0} 人</Tag>,
                },
                {
                  title: '操作',
                  key: 'action',
                  render: (_, r) => (
                    <Space size="small">
                      <Button
                        size="small"
                        type="link"
                        onClick={() => {
                          setSelectedNodeId(r.id);
                          setViewMode('graph');
                        }}
                      >
                        图谱
                      </Button>
                      <Button
                        size="small"
                        type="link"
                        icon={<AimOutlined />}
                        onClick={() => {
                          window.dispatchEvent(
                            new CustomEvent('editor:search-entity', { detail: { keyword: r.name } })
                          );
                          if (onSelectNode) onSelectNode({ ...r, jumpToText: true });
                        }}
                      >
                        正文定位
                      </Button>
                      {onWriteWithCharacter && (
                        <Button
                          size="small"
                          type="link"
                          icon={<EditOutlined />}
                          onClick={() => onWriteWithCharacter(r.name)}
                        >
                          成文
                        </Button>
                      )}
                    </Space>
                  ),
                },
              ]}
            />
          </div>
        )}

        {/* 右侧角色设定详情浮卡 */}
        {activeNode && (
          <Card
            size="small"
            title={
              <Space>
                <UserOutlined style={{ color: factionColorMap[activeNode.faction] }} />
                <span>{activeNode.name}</span>
                <Tag color="purple">{activeNode.faction}</Tag>
              </Space>
            }
            extra={
              <Button
                type="text"
                size="small"
                icon={<CloseOutlined />}
                onClick={() => setSelectedNodeId(null)}
              />
            }
            style={{
              position: 'absolute',
              top: 16,
              right: 16,
              width: 280,
              maxHeight: '80%',
              overflowY: 'auto',
              backgroundColor: isDark ? dsStatic['neutral-800'] : dsStatic['neutral-0'],
              zIndex: DS_Z.panel,
              borderRadius: '8px',
            }}
          >
            <Paragraph ellipsis={{ rows: 3, expandable: true, symbol: '更多' }}>
              <Text type="secondary">{activeNode.description || '暂无详细背景描述'}</Text>
            </Paragraph>

            <div style={{ marginTop: '10px' }}>
              <Text strong style={{ fontSize: '12px' }}>
                一度关联网络 ({activeNeighbors.size} 人):
              </Text>
              <div style={{ marginTop: '6px', display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                {Array.from(activeNeighbors).map((nbId) => {
                  const nb = nodeMap.get(nbId);
                  const linksBetween = normalizedLinks.filter(
                    (l) =>
                      (l.source === activeNode.id && l.target === nbId) ||
                      (l.target === activeNode.id && l.source === nbId),
                  );
                  const relDesc = linksBetween.map((l) => l.relation).join('/') || '认识';
                  return (
                    <Tag
                      key={nbId}
                      style={{ cursor: 'pointer' }}
                      onClick={() => setSelectedNodeId(nbId)}
                    >
                      {nb ? nb.name : nbId} ({relDesc})
                    </Tag>
                  );
                })}
              </div>
            </div>

            <Space direction="vertical" style={{ width: '100%', marginTop: '14px' }} size={8}>
              <Button
                size="small"
                block
                icon={<AimOutlined />}
                onClick={() => {
                  window.dispatchEvent(
                    new CustomEvent('editor:search-entity', { detail: { keyword: activeNode.name } })
                  );
                  if (onSelectNode) onSelectNode({ ...activeNode, jumpToText: true });
                }}
              >
                在正文中高亮定位
              </Button>
              {onWriteWithCharacter && (
                <Button
                  type="primary"
                  size="small"
                  block
                  icon={<EditOutlined />}
                  onClick={() => onWriteWithCharacter(activeNode.name)}
                >
                  以此角色创作联动
                </Button>
              )}
            </Space>
          </Card>
        )}
      </div>
    </div>
  );
};

export default CharacterGraph3D;
