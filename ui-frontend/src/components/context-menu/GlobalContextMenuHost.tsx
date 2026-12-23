import { useEffect } from 'react';
import { GlobalContextMenu, __setContextMenuActions } from './GlobalContextMenu';
import { useContextMenuActions } from './actions';

/**
 * 全局右键菜单宿主（帧率第二轮从 App.tsx 拆出独立 chunk）。
 * 动作表用 useNavigate，必须在 BrowserRouter 之内；App 空闲帧才挂载，
 * 菜单+动作表约 800 行的解析不进冷启动首块。挂载前右键走浏览器原生菜单。
 */
export default function GlobalContextMenuHost() {
  const actions = useContextMenuActions();
  useEffect(() => {
    __setContextMenuActions(actions);
    return () => __setContextMenuActions(null);
  }, [actions]);
  return <GlobalContextMenu actions={actions} />;
}
