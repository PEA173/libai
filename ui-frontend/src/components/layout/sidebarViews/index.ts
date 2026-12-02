/* ========================================
 * sidebarViews barrel — SideBar 容器的分派表数据源
 *
 * 容器（Task 9）按 activityRegistry 的 view 键从这里取组件，
 * 新增视图只加一行导出，不在容器里写 if 链。
 * ======================================== */
export { default as ObjectListView } from './ObjectListView';
export { default as NovelListView } from './NovelListView';
export { default as NovelExplorerView } from './NovelExplorerView';
export { default as ProjectListView } from './ProjectListView';
export { default as EntriesView } from './EntriesView';
export { default as BrowserSideView } from './BrowserSideView';
/* T-368：左栏正文不一定是一份「列表」——设置页与素材页各自画自己的导航，
   活动项用 panelKind 声明（见 workspace/activityRegistry）。 */
export { default as SettingsNavView } from './SettingsNavView';
export { default as MaterialsNavView } from './MaterialsNavView';
