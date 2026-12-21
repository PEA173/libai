/**
 * 章节目录拖拽落点计算（antd Tree onDrop 的 dropPosition 语义）：
 * -1 = 放到目标章之前，1 = 放到目标章之后，0 = 放到目标位置。
 *
 * 先抽出被拖章后，它后面的章节整体前移一位，所以向下拖时插入位要减 1；
 * 不减就会比放手位置多走一格（向上拖不受影响）。批3 修「向下拖错位一格」。
 */
export function reorderChapterKeys(
  keys: string[],
  dragKey: string,
  targetKey: string,
  dropPosition: number,
): string[] | null {
  const dragIdx = keys.indexOf(dragKey);
  const targetIdx = keys.indexOf(targetKey);
  if (dragIdx === -1 || targetIdx === -1 || dragIdx === targetIdx) return null;
  const next = [...keys];
  const [dragged] = next.splice(dragIdx, 1);
  let insertAt = dropPosition === -1 ? targetIdx : dropPosition === 1 ? targetIdx + 1 : targetIdx;
  if (dragIdx < targetIdx) insertAt -= 1;
  next.splice(insertAt, 0, dragged);
  return next;
}
