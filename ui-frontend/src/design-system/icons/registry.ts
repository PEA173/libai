/* ========================================
 * Design System V1 — Icon Registry（全产品唯一图标来源）
 *
 * 规则（§57）：
 * - 所有 UI 功能图标统一通过 <Icon name="..." /> 暴露
 * - 页面禁止直接调用第三方图标（lucide-react 仅可在此注册）
 * - 禁止 Emoji / Unicode 字符作为 UI 图标
 *
 * 新增图标：在此处 import 并登记 name 即可，IconName 类型自动派生。
 * ======================================== */
import {
  X, Check, Minus, Plus, ChevronDown, ChevronRight, ChevronLeft, ChevronUp,
  Menu, Search, Sun, Moon, Settings, SlidersHorizontal, Palette, Trash2, Copy,
  Download, Upload, RefreshCw, Save, Undo2, Redo2, Sparkles, Brain, Bot, Send,
  User, Users, Folder, FolderOpen, FileText, Home, Rocket, TrendingUp, Image,
  Database, Wrench, ShoppingBag, FlaskConical, Zap, Stethoscope, BookOpen,
  LayoutGrid, ArrowLeft, ArrowRight, ArrowUp, ArrowDown, ExternalLink, Filter,
  SortAsc, Eye, EyeOff, Lock, Link, MoreHorizontal, MoreVertical, Command,
  Keyboard, Grid3X3, List, PanelLeft, PanelRight, Maximize2, Minimize2, Bold,
  Italic, Underline, Type, AlignLeft, AlignCenter, AlignRight, Quote, Wand2,
  PenLine, Layers, Target, Compass, Flag, Clock, Calendar, Play,
  Pause, Square, Mic, Volume2, Cloud, CloudOff, Wifi, WifiOff, Share2, Shield,
  Flame, Info, AlertTriangle, CheckCircle2, XCircle, HelpCircle, Paperclip,
  CornerUpLeft, Library, Globe, MapPin, Heart, Star, Bell, BookMarked, LibraryBig,
  CircleDot, LoaderCircle, FilePlus2, FolderPlus, ArrowUpRight, ArrowDownLeft,
  Eraser, Highlighter, PencilRuler, MessagesSquare, Lightbulb, Boxes, Package,
  ScrollText, Sigma, Gauge, Cpu, HardDrive, Activity, Circle, Ellipsis, Bug,
  Clapperboard, Trophy, Smartphone, QrCode, Github,
} from 'lucide-react';

/** 图标注册表：name → lucide 组件（类型安全，自动派生 IconName） */
export const iconRegistry = {
  /* 基础操作 */
  close: X,
  check: Check,
  minus: Minus,
  plus: Plus,
  'chevron-down': ChevronDown,
  'chevron-right': ChevronRight,
  'chevron-left': ChevronLeft,
  'chevron-up': ChevronUp,
  'arrow-left': ArrowLeft,
  'arrow-right': ArrowRight,
  'arrow-up': ArrowUp,
  'arrow-down': ArrowDown,
  'arrow-up-right': ArrowUpRight,
  'arrow-down-left': ArrowDownLeft,
  'corner-up-left': CornerUpLeft,
  'more-horizontal': MoreHorizontal,
  'more-vertical': MoreVertical,
  ellipsis: Ellipsis,
  external: ExternalLink,
  filter: Filter,
  sort: SortAsc,
  search: Search,
  menu: Menu,
  grid: LayoutGrid,
  'grid-3': Grid3X3,
  list: List,
  'panel-left': PanelLeft,
  'panel-right': PanelRight,
  maximize: Maximize2,
  minimize: Minimize2,
  command: Command,
  keyboard: Keyboard,

  /* 主题 */
  sun: Sun,
  moon: Moon,

  /* 状态 */
  info: Info,
  warning: AlertTriangle,
  alert: AlertTriangle,
  'check-circle': CheckCircle2,
  'x-circle': XCircle,
  help: HelpCircle,
  'circle-dot': CircleDot,
  circle: Circle,

  /* 操作 */
  edit: PenLine,
  trash: Trash2,
  copy: Copy,
  download: Download,
  upload: Upload,
  refresh: RefreshCw,
  save: Save,
  undo: Undo2,
  redo: Redo2,
  settings: Settings,
  sliders: SlidersHorizontal,
  palette: Palette,
  eye: Eye,
  'eye-off': EyeOff,
  lock: Lock,
  link: Link,
  share: Share2,
  shield: Shield,
  flame: Flame,
  'paperclip': Paperclip,
  eraser: Eraser,
  highlighter: Highlighter,
  ruler: PencilRuler,

  /* AI */
  sparkles: Sparkles,
  brain: Brain,
  bot: Bot,
  send: Send,
  wand: Wand2,
  lightbulb: Lightbulb,

  /* 内容 / 创作 */
  book: BookOpen,
  'book-marked': BookMarked,
  file: FileText,
  'file-plus': FilePlus2,
  folder: Folder,
  'folder-open': FolderOpen,
  'folder-plus': FolderPlus,
  home: Home,
  layers: Layers,
  library: Library,
  'library-big': LibraryBig,
  scroll: ScrollText,
  quote: Quote,
  type: Type,
  bold: Bold,
  italic: Italic,
  underline: Underline,
  'align-left': AlignLeft,
  'align-center': AlignCenter,
  'align-right': AlignRight,

  /* 导航 / 探索 */
  rocket: Rocket,
  trending: TrendingUp,
  target: Target,
  compass: Compass,
  trophy: Trophy,
  globe: Globe,
  github: Github,
  map: MapPin,
  flag: Flag,
  clock: Clock,
  calendar: Calendar,
  star: Star,
  heart: Heart,
  bell: Bell,
  user: User,
  users: Users,
  messages: MessagesSquare,
  package: Package,
  boxes: Boxes,

  /* 模型 / 系统 */
  cpu: Cpu,
  gauge: Gauge,
  activity: Activity,
  'hard-drive': HardDrive,
  database: Database,
  wrench: Wrench,
  shop: ShoppingBag,
  flask: FlaskConical,
  zap: Zap,
  stethoscope: Stethoscope,
  experiment: FlaskConical,
  appstore: LayoutGrid,
  image: Image,
  sigma: Sigma,
  bug: Bug,

  /* 媒体 / 播放 */
  play: Play,
  clapperboard: Clapperboard,
  pause: Pause,
  stop: Square,
  mic: Mic,
  volume: Volume2,

  /* 网络状态 */
  cloud: Cloud,
  'cloud-off': CloudOff,
  wifi: Wifi,
  'wifi-off': WifiOff,
  smartphone: Smartphone,
  qrcode: QrCode,

  /* 加载 */
  loader: LoaderCircle,
} as const;

export type IconName = keyof typeof iconRegistry;

/** 图标注册表索引（Playground / 文档用） */
export const iconNames: IconName[] = Object.keys(iconRegistry) as IconName[];