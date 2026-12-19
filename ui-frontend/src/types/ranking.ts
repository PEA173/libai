// 排行榜相关类型定义（独立文件，避免循环依赖）

export interface RankedBook {
  id: string;
  rank: number;
  name: string;
  author: string;
  category: string;
  wordCount: string;
  // T-106：平台没给连载状态时是「未知」，不许折成「已完结」。
  status: '连载中' | '已完结' | '未知';
  platform: string;
  /** 热度值；null = 平台没给（界面显示"未取到"），不是 0。单位看 heatLabel */
  readCount: number | null;
  /** 平台热度口径（番茄=在读、晋江=积分…），后端 heatLabel；没给就写「热度」 */
  heatLabel?: string;
  rankChange: number;
  /**
   * 榜单涨跌方向。番茄接口给的是 rankPosDiff（幅度），但入库只存了方向
   * （heat_trend 列），所以这里只有方向、没有幅度——rankChange 因此恒为 0，
   * 界面要显示涨跌请用它，不要把 0 当"没变化"。
   */
  heatTrend?: 'up' | 'down' | 'stable';
  lastChapter: string;
  coverUrl: string;
  description?: string;
  tags?: string[];
  rating?: number;
  lastUpdated: string;
}

export interface CategoryTrend {
  id: string;
  name: string;
  heat: number;
  heatChange: number;
  bookCount: number;
  avgWords: number;
  completionRate: number;
  topTags: string[];
  trend: 'up' | 'down' | 'stable';
}

export interface PlatformData {
  id: string;
  name: string;
  logo?: string;
  channels: PlatformChannel[];
}

export interface PlatformChannel {
  id: string;
  name: string;
  /** short = 番茄短故事频道（App gender=1 口径），与长篇 male/female 并列 */
  gender: 'male' | 'female' | 'all' | 'short';
  rankType: 'read' | 'new' | string;
  subCategories: SubCategory[];
}

export interface SubCategory {
  name: string;
  readerCount?: number;
}
