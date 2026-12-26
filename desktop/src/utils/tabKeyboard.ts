/**
 * CAELUS — Shared keyboard navigation for ARIA tab strips
 */

import type React from "react";

/**
 * Handles ArrowLeft/ArrowRight/Home/End on a role="tablist" (wrapping around),
 * selecting the target tab and moving focus to the button with id `${idPrefix}-${tab}`.
 */
export function handleTabKeyDown<T extends string>(
  event: React.KeyboardEvent<HTMLElement>,
  tabs: readonly T[],
  activeTab: T,
  onSelectTab: (tab: T) => void,
  idPrefix: string,
): void {
  const index = tabs.indexOf(activeTab);
  let next: number;
  switch (event.key) {
    case "ArrowRight":
      next = (index + 1) % tabs.length;
      break;
    case "ArrowLeft":
      next = (index - 1 + tabs.length) % tabs.length;
      break;
    case "Home":
      next = 0;
      break;
    case "End":
      next = tabs.length - 1;
      break;
    default:
      return;
  }
  event.preventDefault();
  const tab = tabs[next];
  onSelectTab(tab);
  document.getElementById(`${idPrefix}-${tab}`)?.focus();
}
