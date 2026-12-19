/**
 * IncubateEntry — /incubate 旧路由兼容重定向
 *
 * 孵化入口收敛为一处：书架「作品孵化」页签（项目列表 + 空态新建）。
 * 左栏「孵化项目」、扫榜 incubate_return_url 兜底等旧路径都落到这里，
 * 再统一 replace 到列表，不再有第二套空态/创建入口，也不再直达最近项目
 * 造成「点同一入口有时进列表、有时进工作区」的不可预期。
 */
import { Navigate } from 'react-router-dom';

export default function IncubateEntry() {
  return <Navigate to="/?tab=incubation" replace />;
}
