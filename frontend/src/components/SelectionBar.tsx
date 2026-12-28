import type { PropsWithChildren } from 'react';

// 工具栏可能在取数结束后才挂载，勾选提示和窗口宽度都会改变它的高度。
function observeBar(el: HTMLElement | null) {
  if (!el) return;
  const style = document.documentElement.style;
  const update = () => style.setProperty('--use', el.offsetHeight + 'px');
  update();
  const observer = new ResizeObserver(update);
  observer.observe(el);
  return () => {
    observer.disconnect();
    style.removeProperty('--use');
  };
}

export function SelectionBar({ children }: PropsWithChildren) {
  return <section ref={observeBar} className="band use" id="useBar">{children}</section>;
}
