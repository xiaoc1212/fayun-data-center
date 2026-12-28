import type { SelectionBag } from '../core/viewModel';
import type { DispatchUnit } from '../types/api';
import { useAppStore } from './AppContext';

export function useBoardSelection(scope: DispatchUnit[], visible: DispatchUnit[], bag: SelectionBag) {
  const { sel, setSel, clearSelection } = useAppStore();
  const hasSelection = scope.some((u) => sel[u.id]);

  function togglePageUnits(ids: string[], checked: boolean) {
    if (!checked) return clearSelection(ids);
    setSel((prev) => {
      const next = { ...prev };
      ids.forEach((id) => { next[id] = true; });
      return next;
    });
  }

  function pickUnits(mode: 'ready' | 'all' | 'none') {
    if (mode === 'none') return clearSelection(scope.map((u) => u.id));
    const targets = visible.filter((u) => u.canExport && (mode === 'all' || u.defaultChecked));
    togglePageUnits(targets.map((u) => u.id), true);
  }

  return {
    hasSelection,
    pickUnits,
    togglePageUnits,
    toggleUnit: (id: string, checked: boolean) => togglePageUnits([id], checked),
    dropHiddenSelection: () => clearSelection(bag.hidden.map((u) => u.id)),
    // 勾选全部被筛掉时，禁止自动改为导出另一批未勾选的数据。
    exportTargets: hasSelection ? bag.usable : visible.filter((u) => u.canExport),
  };
}
