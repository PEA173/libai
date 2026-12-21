/**
 * CharacterGraph3DSphere.tsx — 3D 球形力导向发光人物关系图谱（浅/深主题实时同步）
 *
 * 采用单一 three 实例 + OrbitControls + Raycaster 实现：
 * - 底色、经纬球壳、星尘、发光球材质、中文名浮标、连线与 HUD 全部跟随软件浅/深主题实时同步；
 * - 黄金螺旋球面分布 + 势力扇区聚簇，38+ 人立体饱满、不挤团；
 * - 细直线光束连线（默认克制，悬停/点选高亮一跳关系并激活流动光粒子，其余退暗）；
 * - 360° 拖拽旋转、滚轮缩放、点击/搜索平滑飞镜聚焦、慢速自转与一键重置视角。
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { Button, Tooltip } from 'antd';
import { AimOutlined, ReloadOutlined } from '@ant-design/icons';
import { DS_Z } from '@/design-system/tokens/layers';
import { useSettingsStore } from '@/stores/useSettingsStore';
import {
  GRAPH3D_FACTION_PALETTE,
  GRAPH3D_FACTION_PALETTE_LIGHT,
  GRAPH3D_RELATION_COLORS,
  GRAPH3D_RELATION_COLORS_LIGHT,
  GRAPH3D_THEMES,
  type Graph3DSceneTheme,
  factionColorOf,
} from '@/design-system/tokens/graph3dPalette';

export interface Graph3DNodeInput {
  id: string;
  name: string;
  faction?: string;
  role?: string;
  description?: string;
  importance?: string;
  is_main?: boolean;
  is_protagonist?: boolean;
  [key: string]: any;
}

export interface Graph3DLinkInput {
  source: string;
  target: string;
  relation?: string;
  category?: string;
  _clusterLink?: boolean;
  [key: string]: any;
}

export interface CharacterGraph3DSphereProps {
  nodes: Graph3DNodeInput[];
  links: Graph3DLinkInput[];
  isDark?: boolean;
  hideLinks?: boolean;
  selectedNodeId: string | null;
  hoverNodeId: string | null;
  focusRequest?: { nodeId: string; seq: number } | null;
  onSelectNode: (nodeId: string | null, node?: Graph3DNodeInput) => void;
  onHoverNode: (nodeId: string | null) => void;
}

/** 探测当前运行环境是否可用 WebGL（jsdom 单测与无 GPU 环境返回 false） */
export function isWebGLAvailable(): boolean {
  if (typeof window === 'undefined' || typeof document === 'undefined') return false;
  if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent || '')) return false;
  try {
    const canvas = document.createElement('canvas');
    const gl = canvas.getContext('webgl2') || canvas.getContext('webgl');
    return Boolean(gl);
  } catch {
    return false;
  }
}

/** 离屏 Canvas 生成柔和径向发光贴图（按颜色+主题缓存） */
function createGlowTexture(
  hexColor: string,
  isDark: boolean,
  cache: Map<string, THREE.CanvasTexture>,
): THREE.CanvasTexture {
  const key = `${isDark ? 'd' : 'l'}:${hexColor}`;
  const cached = cache.get(key);
  if (cached) return cached;
  const size = 128;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    const grad = ctx.createRadialGradient(size / 2, size / 2, 2, size / 2, size / 2, size / 2);
    if (isDark) {
      grad.addColorStop(0, hexColor);
      grad.addColorStop(0.28, `${hexColor}bb`);
      grad.addColorStop(0.62, `${hexColor}33`);
      grad.addColorStop(1, `${hexColor}00`);
    } else {
      grad.addColorStop(0, `${hexColor}66`);
      grad.addColorStop(0.36, `${hexColor}33`);
      grad.addColorStop(0.7, `${hexColor}12`);
      grad.addColorStop(1, `${hexColor}00`);
    }
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, size, size);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.needsUpdate = true;
  cache.set(key, tex);
  return tex;
}

/** 高清 2x DPI 离屏 Canvas 生成中文名胶囊浮标贴图（浅深两套主题清晰可读） */
function createLabelSprite(
  text: string,
  emphasized: boolean,
  dimmed: boolean,
  theme: Graph3DSceneTheme,
): THREE.Sprite {
  const dpr = 2;
  const fontSize = emphasized ? 26 : 21;
  const padX = 14;
  const padY = 7;
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d');
  let textW = text.length * fontSize;
  if (ctx) {
    ctx.font = `${emphasized ? '700' : '500'} ${fontSize}px system-ui, -apple-system, "Microsoft YaHei", sans-serif`;
    textW = Math.ceil(ctx.measureText(text).width);
  }
  const w = Math.max(48, textW + padX * 2);
  const h = fontSize + padY * 2;
  canvas.width = w * dpr;
  canvas.height = h * dpr;
  if (ctx) {
    ctx.scale(dpr, dpr);
    const radius = 8;
    ctx.fillStyle = emphasized ? theme.labelFocusBg : theme.labelBg;
    ctx.beginPath();
    ctx.moveTo(radius, 0);
    ctx.lineTo(w - radius, 0);
    ctx.quadraticCurveTo(w, 0, w, radius);
    ctx.lineTo(w, h - radius);
    ctx.quadraticCurveTo(w, h, w - radius, h);
    ctx.lineTo(radius, h);
    ctx.quadraticCurveTo(0, h, 0, h - radius);
    ctx.lineTo(0, radius);
    ctx.quadraticCurveTo(0, 0, radius, 0);
    ctx.closePath();
    ctx.fill();

    ctx.strokeStyle = emphasized ? theme.selectedRing : theme.labelBorder;
    ctx.lineWidth = emphasized ? 1.8 : 1.1;
    ctx.stroke();

    ctx.font = `${emphasized ? '700' : '500'} ${fontSize}px system-ui, -apple-system, "Microsoft YaHei", sans-serif`;
    ctx.fillStyle = dimmed ? theme.labelMuted : theme.labelText;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, w / 2, h / 2 + 1);
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.minFilter = THREE.LinearFilter;
  tex.needsUpdate = true;
  const mat = new THREE.SpriteMaterial({
    map: tex,
    transparent: true,
    opacity: dimmed ? 0.28 : 0.98,
    depthWrite: false,
  });
  const sprite = new THREE.Sprite(mat);
  const scaleFactor = emphasized ? 0.24 : 0.19;
  sprite.scale.set(w * scaleFactor, h * scaleFactor, 1);
  return sprite;
}

/** 球面黄金螺旋初始排布：按势力分组排序，主角/反派靠内球壳、配角铺外球壳 */
export function computeSphericalPositions(
  nodes: Graph3DNodeInput[],
  links: Graph3DLinkInput[],
): Map<string, { x: number; y: number; z: number; targetR: number; degree: number }> {
  const degree = new Map<string, number>();
  for (const l of links) {
    const s = typeof l.source === 'object' ? (l.source as any).id : String(l.source);
    const t = typeof l.target === 'object' ? (l.target as any).id : String(l.target);
    degree.set(s, (degree.get(s) || 0) + 1);
    degree.set(t, (degree.get(t) || 0) + 1);
  }

  const ordered = [...nodes].sort((a, b) => {
    const fa = String(a.faction || 'zzz');
    const fb = String(b.faction || 'zzz');
    if (fa !== fb) return fa.localeCompare(fb, 'zh');
    return (degree.get(b.id) || 0) - (degree.get(a.id) || 0);
  });

  const n = Math.max(1, ordered.length);
  const baseRadius = Math.max(115, Math.min(230, 82 + Math.sqrt(n) * 16));
  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  const map = new Map<string, { x: number; y: number; z: number; targetR: number; degree: number }>();

  ordered.forEach((node, idx) => {
    const deg = degree.get(node.id) || 0;
    const isCore = node.role === '主角' || node.role === '反派' || node.is_main || node.is_protagonist;
    const shellFactor = isCore ? 0.56 : deg >= 5 ? 0.78 : 1.0;
    const r = baseRadius * shellFactor;
    const yNorm = n === 1 ? 0 : 1 - (idx / (n - 1)) * 2;
    const ring = Math.sqrt(Math.max(0, 1 - yNorm * yNorm));
    const theta = goldenAngle * idx;
    map.set(node.id, {
      x: Math.cos(theta) * ring * r,
      y: yNorm * r,
      z: Math.sin(theta) * ring * r,
      targetR: r,
      degree: deg,
    });
  });

  return map;
}

interface SimNode {
  id: string;
  raw: Graph3DNodeInput;
  pos: THREE.Vector3;
  color: string;
  radius: number;
  degree: number;
  group?: THREE.Group;
  sphereMesh?: THREE.Mesh;
  glowSprite?: THREE.Sprite;
  labelSprite?: THREE.Sprite;
  ringMesh?: THREE.Mesh;
}

interface SimLink {
  source: string;
  target: string;
  category: string;
  color: string;
  line?: THREE.Line;
  particle?: THREE.Mesh;
  phase: number;
}

const CharacterGraph3DSphere: React.FC<CharacterGraph3DSphereProps> = ({
  nodes,
  links,
  isDark: isDarkProp,
  hideLinks = false,
  selectedNodeId,
  hoverNodeId,
  focusRequest,
  onSelectNode,
  onHoverNode,
}) => {
  const storeDark = useSettingsStore((s) => s.theme === 'dark');
  const isDark = isDarkProp ?? storeDark;
  const theme = isDark ? GRAPH3D_THEMES.dark : GRAPH3D_THEMES.light;

  const containerRef = useRef<HTMLDivElement>(null);
  const [autoRotate, setAutoRotate] = useState(false);

  const selectedRef = useRef<string | null>(selectedNodeId);
  const hoverRef = useRef<string | null>(hoverNodeId);
  const hideLinksRef = useRef<boolean>(hideLinks);
  const autoRotateRef = useRef<boolean>(autoRotate);
  const themeRef = useRef<Graph3DSceneTheme>(theme);
  const isDarkRef = useRef<boolean>(isDark);
  const onSelectRef = useRef(onSelectNode);
  const onHoverRef = useRef(onHoverNode);

  selectedRef.current = selectedNodeId;
  hoverRef.current = hoverNodeId;
  hideLinksRef.current = hideLinks;
  autoRotateRef.current = autoRotate;
  themeRef.current = theme;
  isDarkRef.current = isDark;
  onSelectRef.current = onSelectNode;
  onHoverRef.current = onHoverNode;

  const sceneCtxRef = useRef<{
    scene: THREE.Scene;
    camera: THREE.PerspectiveCamera;
    renderer: THREE.WebGLRenderer;
    controls: OrbitControls;
    ambientLight: THREE.AmbientLight;
    wireMesh: THREE.Mesh;
    starsPoints: THREE.Points;
    graphGroup: THREE.Group;
    glowCache: Map<string, THREE.CanvasTexture>;
    simNodes: Map<string, SimNode>;
    simLinks: SimLink[];
    pickMeshes: THREE.Object3D[];
    cameraAnim: {
      startPos: THREE.Vector3;
      endPos: THREE.Vector3;
      startTarget: THREE.Vector3;
      endTarget: THREE.Vector3;
      startTime: number;
      duration: number;
    } | null;
  } | null>(null);

  const neighborSetMap = useMemo(() => {
    const m = new Map<string, Set<string>>();
    for (const l of links) {
      const s = String(l.source);
      const t = String(l.target);
      if (!m.has(s)) m.set(s, new Set());
      if (!m.has(t)) m.set(t, new Set());
      m.get(s)!.add(t);
      m.get(t)!.add(s);
    }
    return m;
  }, [links]);
  const neighborMapRef = useRef(neighborSetMap);
  neighborMapRef.current = neighborSetMap;

  // 势力顺序配色表（按主题切换深/浅色盘，前 10 个势力不撞色）
  const factionColorMap = useMemo(() => {
    const palette = isDark ? GRAPH3D_FACTION_PALETTE : GRAPH3D_FACTION_PALETTE_LIGHT;
    const counts = new Map<string, number>();
    for (const n of nodes) {
      const f = String(n.faction || '').trim();
      if (!f || f === '未分势力' || f === '未知' || f === '无') continue;
      counts.set(f, (counts.get(f) || 0) + 1);
    }
    const sorted = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'zh'));
    const colorMap = new Map<string, string>();
    sorted.forEach(([name], idx) => {
      colorMap.set(name, palette[idx % palette.length]);
    });
    return { sorted, colorMap };
  }, [nodes, isDark]);

  const factionLegend = useMemo(() => (
    factionColorMap.sorted
      .slice(0, 8)
      .map(([name, count]) => ({
        name,
        count,
        color: factionColorMap.colorMap.get(name) || factionColorOf(name, undefined, isDark),
      }))
  ), [factionColorMap, isDark]);

  const animateCameraTo = (endPos: THREE.Vector3, endTarget: THREE.Vector3, duration = 650) => {
    const ctx = sceneCtxRef.current;
    if (!ctx) return;
    ctx.cameraAnim = {
      startPos: ctx.camera.position.clone(),
      endPos,
      startTarget: ctx.controls.target.clone(),
      endTarget,
      startTime: performance.now(),
      duration,
    };
  };

  const flyToNode = (nodeId: string) => {
    const ctx = sceneCtxRef.current;
    const sn = ctx?.simNodes.get(nodeId);
    if (!ctx || !sn) return;
    const p = sn.pos;
    const dir = p.clone().lengthSq() > 1 ? p.clone().normalize() : new THREE.Vector3(0, 0.2, 1).normalize();
    const camPos = p.clone().addScaledVector(dir, 175).add(new THREE.Vector3(0, 22, 0));
    animateCameraTo(camPos, p.clone(), 680);
  };

  const resetCamera = () => {
    animateCameraTo(new THREE.Vector3(0, 58, 465), new THREE.Vector3(0, 0, 0), 600);
  };

  const refreshVisualHighlight = () => {
    const ctx = sceneCtxRef.current;
    if (!ctx) return;
    const t = themeRef.current;
    const focusId = hoverRef.current || selectedRef.current;
    const neighbors = focusId ? neighborMapRef.current.get(focusId) : null;

    ctx.simNodes.forEach((sn) => {
      const isSelf = focusId === sn.id;
      const isNeighbor = Boolean(focusId && neighbors?.has(sn.id));
      const dimmed = Boolean(focusId && !isSelf && !isNeighbor);

      if (sn.sphereMesh) {
        const mat = sn.sphereMesh.material as THREE.MeshStandardMaterial;
        mat.emissiveIntensity = dimmed ? t.emissiveDim : isSelf ? t.emissiveFocus : t.emissiveBase;
        mat.opacity = dimmed ? 0.26 : 0.98;
        mat.transparent = dimmed;
        const sc = isSelf ? 1.28 : 1.0;
        sn.sphereMesh.scale.set(sc, sc, sc);
      }
      if (sn.glowSprite) {
        const mat = sn.glowSprite.material as THREE.SpriteMaterial;
        mat.opacity = dimmed ? 0.08 : isSelf ? 0.94 : (isDarkRef.current ? 0.68 : 0.45);
        const halo = sn.radius * (isSelf ? 5.2 : 3.8);
        sn.glowSprite.scale.set(halo, halo, 1);
      }
      if (sn.ringMesh) {
        const showRing = isSelf || sn.raw.role === '主角' || sn.raw.role === '反派';
        sn.ringMesh.visible = showRing;
        const mat = sn.ringMesh.material as THREE.MeshBasicMaterial;
        mat.color.set(
          isSelf
            ? t.selectedRing
            : sn.raw.role === '主角'
              ? t.protagonistRing
              : t.antagonistRing,
        );
        mat.opacity = dimmed ? 0.18 : 0.88;
      }
      if (sn.labelSprite) {
        const mat = sn.labelSprite.material as THREE.SpriteMaterial;
        mat.opacity = dimmed ? 0.24 : 0.98;
      }
    });

    for (const sl of ctx.simLinks) {
      if (!sl.line) continue;
      if (hideLinksRef.current) {
        sl.line.visible = false;
        if (sl.particle) sl.particle.visible = false;
        continue;
      }
      sl.line.visible = true;
      const isFocus = Boolean(focusId && (sl.source === focusId || sl.target === focusId));
      const mat = sl.line.material as THREE.LineBasicMaterial;
      if (!focusId) {
        const important = sl.category === 'hostile' || sl.category === 'ally' || sl.category === 'family';
        mat.color.set(important ? sl.color : t.linkMuted);
        mat.opacity = important ? t.linkBaseOpacity : t.linkMutedOpacity;
      } else if (isFocus) {
        mat.color.set(sl.color);
        mat.opacity = 0.95;
      } else {
        mat.color.set(t.linkDimmed);
        mat.opacity = isDarkRef.current ? 0.06 : 0.12;
      }
      if (sl.particle) {
        sl.particle.visible = isFocus;
      }
    }
  };

  // 初始化 WebGL 场景 + 轨道控制器 + 交互拾取 + 动画循环
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const width = el.clientWidth || 900;
    const height = el.clientHeight || 580;
    const t = themeRef.current;

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(t.bg);

    const camera = new THREE.PerspectiveCamera(48, width / height, 1, 3000);
    camera.position.set(0, 58, 465);

    const renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: false,
      powerPreference: 'high-performance',
      preserveDrawingBuffer: true,
    });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height);
    el.innerHTML = '';
    el.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.minDistance = 90;
    controls.maxDistance = 900;
    controls.autoRotate = autoRotateRef.current;
    controls.autoRotateSpeed = 0.6;

    const ambientLight = new THREE.AmbientLight(0xffffff, t.ambientIntensity);
    scene.add(ambientLight);
    const keyLight = new THREE.PointLight(0xffffff, 1.15, 1600);
    keyLight.position.set(240, 260, 300);
    scene.add(keyLight);

    const wireGeo = new THREE.SphereGeometry(205, 24, 16);
    const wireMat = new THREE.MeshBasicMaterial({
      color: t.sphereWire,
      wireframe: true,
      transparent: true,
      opacity: t.sphereWireOpacity,
      depthWrite: false,
    });
    const wireMesh = new THREE.Mesh(wireGeo, wireMat);
    scene.add(wireMesh);

    const starCount = 280;
    const starPositions = new Float32Array(starCount * 3);
    for (let i = 0; i < starCount; i += 1) {
      const r = 460 + (i % 7) * 48;
      const theta = i * 2.39996;
      const phi = Math.acos(1 - (2 * (i + 0.5)) / starCount);
      starPositions[i * 3] = r * Math.sin(phi) * Math.cos(theta);
      starPositions[i * 3 + 1] = r * Math.cos(phi);
      starPositions[i * 3 + 2] = r * Math.sin(phi) * Math.sin(theta);
    }
    const starGeo = new THREE.BufferGeometry();
    starGeo.setAttribute('position', new THREE.BufferAttribute(starPositions, 3));
    const starMat = new THREE.PointsMaterial({
      color: t.starColor,
      size: 2.0,
      transparent: true,
      opacity: 0.42,
      depthWrite: false,
    });
    const starsPoints = new THREE.Points(starGeo, starMat);
    starsPoints.visible = t.showStars;
    scene.add(starsPoints);

    const graphGroup = new THREE.Group();
    scene.add(graphGroup);

    const ctx = {
      scene,
      camera,
      renderer,
      controls,
      ambientLight,
      wireMesh,
      starsPoints,
      graphGroup,
      glowCache: new Map<string, THREE.CanvasTexture>(),
      simNodes: new Map<string, SimNode>(),
      simLinks: [] as SimLink[],
      pickMeshes: [] as THREE.Object3D[],
      cameraAnim: null as any,
    };
    sceneCtxRef.current = ctx;

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    let downX = 0;
    let downY = 0;

    const pickNodeAt = (clientX: number, clientY: number): SimNode | null => {
      const rect = renderer.domElement.getBoundingClientRect();
      if (!rect.width || !rect.height) return null;
      pointer.x = ((clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(ctx.pickMeshes, false);
      if (!hits.length) return null;
      const nodeId = hits[0].object.userData?.nodeId;
      return nodeId ? ctx.simNodes.get(nodeId) || null : null;
    };

    const handlePointerDown = (ev: PointerEvent) => {
      downX = ev.clientX;
      downY = ev.clientY;
      ctx.cameraAnim = null;
    };
    const handlePointerMove = (ev: PointerEvent) => {
      const hit = pickNodeAt(ev.clientX, ev.clientY);
      const nextId = hit ? hit.id : null;
      renderer.domElement.style.cursor = nextId ? 'pointer' : 'grab';
      if (nextId !== hoverRef.current) {
        onHoverRef.current(nextId);
      }
    };
    const handlePointerUp = (ev: PointerEvent) => {
      if (Math.hypot(ev.clientX - downX, ev.clientY - downY) > 5) return;
      const hit = pickNodeAt(ev.clientX, ev.clientY);
      if (hit) {
        onSelectRef.current(hit.id, hit.raw);
        flyToNode(hit.id);
      } else {
        onSelectRef.current(null);
      }
    };

    renderer.domElement.addEventListener('pointerdown', handlePointerDown);
    renderer.domElement.addEventListener('pointermove', handlePointerMove);
    renderer.domElement.addEventListener('pointerup', handlePointerUp);

    const resize = () => {
      const w = el.clientWidth || 900;
      const h = el.clientHeight || 580;
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    };
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(resize) : null;
    ro?.observe(el);

    let rafId = 0;
    const renderLoop = (now: number) => {
      rafId = requestAnimationFrame(renderLoop);
      controls.autoRotate = autoRotateRef.current;

      if (ctx.cameraAnim) {
        const progress = Math.min(1, (now - ctx.cameraAnim.startTime) / ctx.cameraAnim.duration);
        const ease = 1 - Math.pow(1 - progress, 3);
        camera.position.lerpVectors(ctx.cameraAnim.startPos, ctx.cameraAnim.endPos, ease);
        controls.target.lerpVectors(ctx.cameraAnim.startTarget, ctx.cameraAnim.endTarget, ease);
        if (progress >= 1) ctx.cameraAnim = null;
      }

      for (const sl of ctx.simLinks) {
        if (sl.particle && sl.particle.visible) {
          const sn = ctx.simNodes.get(sl.source);
          const tn = ctx.simNodes.get(sl.target);
          if (sn && tn) {
            sl.phase = (sl.phase + 0.008) % 1;
            sl.particle.position.lerpVectors(sn.pos, tn.pos, sl.phase);
          }
        }
      }

      controls.update();
      renderer.render(scene, camera);
    };
    rafId = requestAnimationFrame(renderLoop);

    return () => {
      cancelAnimationFrame(rafId);
      ro?.disconnect();
      renderer.domElement.removeEventListener('pointerdown', handlePointerDown);
      renderer.domElement.removeEventListener('pointermove', handlePointerMove);
      renderer.domElement.removeEventListener('pointerup', handlePointerUp);
      controls.dispose();
      ctx.glowCache.forEach((tex) => tex.dispose());
      ctx.glowCache.clear();
      renderer.dispose();
      sceneCtxRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 主题切换时实时同步背景、经纬球壳、星尘与环境光
  useEffect(() => {
    const ctx = sceneCtxRef.current;
    if (!ctx) return;
    ctx.scene.background = new THREE.Color(theme.bg);
    ctx.ambientLight.intensity = theme.ambientIntensity;
    const wireMat = ctx.wireMesh.material as THREE.MeshBasicMaterial;
    wireMat.color.set(theme.sphereWire);
    wireMat.opacity = theme.sphereWireOpacity;
    ctx.starsPoints.visible = theme.showStars;
  }, [theme]);

  // 数据或主题变更时重建 3D 球面节点与细直线光束（确保浅深两套配色与中文浮标贴图完全同步）
  useEffect(() => {
    const ctx = sceneCtxRef.current;
    if (!ctx) return;

    while (ctx.graphGroup.children.length > 0) {
      ctx.graphGroup.remove(ctx.graphGroup.children[0]);
    }
    ctx.simNodes.clear();
    ctx.simLinks = [];
    ctx.pickMeshes = [];

    const posMap = computeSphericalPositions(nodes, links);
    const relPalette = isDark ? GRAPH3D_RELATION_COLORS : GRAPH3D_RELATION_COLORS_LIGHT;

    for (const raw of nodes) {
      const p = posMap.get(raw.id);
      const deg = p?.degree || 0;
      const fKey = String(raw.faction || '').trim();
      const color = factionColorMap.colorMap.get(fKey) || factionColorOf(raw.faction, raw.role, isDark);
      const isCore = raw.role === '主角' || raw.role === '反派' || raw.is_main || raw.is_protagonist;
      const radius = isCore ? 7.8 : Math.min(6.6, Math.max(4.0, 3.6 + Math.sqrt(deg) * 0.95));

      const group = new THREE.Group();
      const pos = new THREE.Vector3(p?.x ?? 0, p?.y ?? 0, p?.z ?? 0);
      group.position.copy(pos);

      const sphereGeo = new THREE.SphereGeometry(radius, 22, 22);
      const sphereMat = new THREE.MeshStandardMaterial({
        color,
        emissive: color,
        emissiveIntensity: theme.emissiveBase,
        roughness: isDark ? 0.22 : 0.32,
        metalness: isDark ? 0.12 : 0.06,
      });
      const sphereMesh = new THREE.Mesh(sphereGeo, sphereMat);
      sphereMesh.userData = { nodeId: raw.id };
      group.add(sphereMesh);
      ctx.pickMeshes.push(sphereMesh);

      const glowMat = new THREE.SpriteMaterial({
        map: createGlowTexture(color, isDark, ctx.glowCache),
        transparent: true,
        opacity: isDark ? 0.68 : 0.45,
        depthWrite: false,
        blending: theme.useAdditiveGlow ? THREE.AdditiveBlending : THREE.NormalBlending,
      });
      const glowSprite = new THREE.Sprite(glowMat);
      const halo = radius * 3.8;
      glowSprite.scale.set(halo, halo, 1);
      group.add(glowSprite);

      const ringGeo = new THREE.RingGeometry(radius * 1.48, radius * 1.78, 32);
      const ringMat = new THREE.MeshBasicMaterial({
        color: raw.role === '主角' ? theme.protagonistRing : theme.antagonistRing,
        side: THREE.DoubleSide,
        transparent: true,
        opacity: 0.85,
      });
      const ringMesh = new THREE.Mesh(ringGeo, ringMat);
      ringMesh.rotation.x = Math.PI / 2.4;
      ringMesh.visible = raw.role === '主角' || raw.role === '反派';
      group.add(ringMesh);

      const labelSprite = createLabelSprite(String(raw.name || raw.id), Boolean(isCore), false, theme);
      labelSprite.position.set(0, radius + 7.2, 0);
      group.add(labelSprite);

      ctx.graphGroup.add(group);
      ctx.simNodes.set(raw.id, {
        id: raw.id,
        raw,
        pos,
        color,
        radius,
        degree: deg,
        group,
        sphereMesh,
        glowSprite,
        labelSprite,
        ringMesh,
      });
    }

    const particleGeo = new THREE.SphereGeometry(1.7, 8, 8);
    for (let i = 0; i < links.length; i += 1) {
      const l = links[i];
      const src = ctx.simNodes.get(String(l.source));
      const tgt = ctx.simNodes.get(String(l.target));
      if (!src || !tgt) continue;

      const cat = String(l.category || 'other');
      const color = relPalette[cat] || relPalette.other;
      const lineGeo = new THREE.BufferGeometry().setFromPoints([src.pos, tgt.pos]);
      const lineMat = new THREE.LineBasicMaterial({
        color,
        transparent: true,
        opacity: theme.linkBaseOpacity,
        depthWrite: false,
      });
      const line = new THREE.Line(lineGeo, lineMat);
      ctx.graphGroup.add(line);

      const pMat = new THREE.MeshBasicMaterial({ color });
      const particle = new THREE.Mesh(particleGeo, pMat);
      particle.visible = false;
      ctx.graphGroup.add(particle);

      ctx.simLinks.push({
        source: src.id,
        target: tgt.id,
        category: cat,
        color,
        line,
        particle,
        phase: (i * 0.19) % 1,
      });
    }

    refreshVisualHighlight();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, links, isDark, factionColorMap]);

  useEffect(() => {
    refreshVisualHighlight();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedNodeId, hoverNodeId, hideLinks]);

  useEffect(() => {
    if (!focusRequest?.nodeId) return;
    flyToNode(focusRequest.nodeId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusRequest]);

  return (
    <div
      data-testid="character-graph-3d-sphere"
      data-theme={isDark ? 'dark' : 'light'}
      style={{
        width: '100%',
        height: '100%',
        position: 'relative',
        background: theme.bg,
        overflow: 'hidden',
      }}
    >
      <div ref={containerRef} style={{ width: '100%', height: '100%' }} />

      {/* 左下角：势力配色图例 */}
      {factionLegend.length > 0 && (
        <div
          data-testid="graph-3d-faction-legend"
          style={{
            position: 'absolute',
            left: 14,
            bottom: 14,
            zIndex: DS_Z.control,
            display: 'flex',
            flexWrap: 'wrap',
            gap: 8,
            maxWidth: 460,
            padding: '7px 11px',
            borderRadius: 10,
            background: theme.hudBg,
            border: `1px solid ${theme.hudBorder}`,
            backdropFilter: 'blur(8px)',
            fontSize: 11.5,
            color: theme.hudText,
            pointerEvents: 'auto',
          }}
        >
          {factionLegend.map((f) => (
            <span key={f.name} style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
              <span
                style={{
                  width: 8,
                  height: 8,
                  borderRadius: '50%',
                  background: f.color,
                  boxShadow: isDark ? `0 0 8px ${f.color}` : 'none',
                  flexShrink: 0,
                }}
              />
              <span>{f.name}</span>
              <span style={{ color: theme.hudSubText }}>({f.count})</span>
            </span>
          ))}
        </div>
      )}

      {/* 右下角：3D 视角控制胶囊 */}
      <div
        style={{
          position: 'absolute',
          right: 14,
          bottom: 14,
          zIndex: DS_Z.control,
          display: 'flex',
          alignItems: 'center',
          gap: 6,
          padding: '5px 10px',
          borderRadius: 999,
          background: theme.hudBg,
          border: `1px solid ${theme.hudBorder}`,
          backdropFilter: 'blur(8px)',
          fontSize: 11.5,
          color: theme.hudSubText,
        }}
      >
        <span>拖拽旋转 · 滚轮缩放 · 点击人物高亮关系</span>
        <Tooltip title={autoRotate ? '暂停球体旋转' : '开启球体慢速自转'}>
          <Button
            size="small"
            type="text"
            icon={<ReloadOutlined spin={autoRotate} />}
            data-testid="graph-3d-autorotate"
            onClick={() => setAutoRotate((v) => !v)}
            style={{ color: autoRotate ? theme.selectedRing : theme.hudText, height: 22, padding: '0 6px' }}
          />
        </Tooltip>
        <Tooltip title="重置 3D 视角">
          <Button
            size="small"
            type="text"
            icon={<AimOutlined />}
            data-testid="graph-3d-reset-camera"
            onClick={resetCamera}
            style={{ color: theme.hudText, height: 22, padding: '0 6px' }}
          />
        </Tooltip>
      </div>
    </div>
  );
};

export default CharacterGraph3DSphere;
