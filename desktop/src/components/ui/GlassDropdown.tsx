import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { IconCheck, IconChevronDown } from "./Icons";

export type GlassAccent = "cyan" | "gold" | "violet" | "silver";

export interface GlassDropdownOption<T extends string> {
  value: T;
  label: string;
  description: string;
  accent: GlassAccent;
  renderMedia: (isSelected: boolean, isActive: boolean) => React.ReactNode;
  cosmicMedia?: boolean;
  showOrbitRing?: boolean;
}

export interface GlassDropdownProps<T extends string> {
  id: string;
  ariaLabel: string;
  title?: string;
  value: T;
  options: GlassDropdownOption<T>[];
  onChange: (value: T) => void;
  triggerLabel?: string;
  triggerLeading: React.ReactNode;
  minMenuWidth?: number;
}

const VIEWPORT_MARGIN = 12;
const MENU_GAP = 8;
const EST_MENU_HEIGHT = 276;

export function GlassDropdown<T extends string>({
  id,
  ariaLabel,
  title,
  value,
  options,
  onChange,
  triggerLabel,
  triggerLeading,
  minMenuWidth = 276,
}: GlassDropdownProps<T>) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [menuPos, setMenuPos] = useState<{
    top: number;
    left: number;
    width: number;
    maxHeight: number;
    flipUp: boolean;
  } | null>(null);

  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const selectedIndex = Math.max(
    0,
    options.findIndex((o) => o.value === value),
  );
  const selectedOption = options[selectedIndex] || options[0];

  const computeMenuPosition = useCallback(() => {
    const triggerEl = triggerRef.current;
    if (!triggerEl) return null;
    const rect = triggerEl.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = Math.min(Math.max(rect.width, minMenuWidth), Math.max(200, vw - VIEWPORT_MARGIN * 2));

    // Align right edge with trigger right edge, then clamp inside viewport margins
    let left = rect.right - width;
    if (left < VIEWPORT_MARGIN) left = VIEWPORT_MARGIN;
    if (left + width > vw - VIEWPORT_MARGIN) {
      left = Math.max(VIEWPORT_MARGIN, vw - width - VIEWPORT_MARGIN);
    }

    const spaceBelow = vh - rect.bottom - MENU_GAP - VIEWPORT_MARGIN;
    const spaceAbove = rect.top - MENU_GAP - VIEWPORT_MARGIN;
    const flipUp = spaceBelow < Math.min(EST_MENU_HEIGHT, 200) && spaceAbove > spaceBelow;
    const maxHeight = Math.max(140, flipUp ? spaceAbove : spaceBelow);
    const top = flipUp ? rect.top - MENU_GAP : rect.bottom + MENU_GAP;

    return { top, left, width, maxHeight, flipUp };
  }, [minMenuWidth]);

  const updateMenuPosition = useCallback(() => {
    const pos = computeMenuPosition();
    if (pos) setMenuPos(pos);
  }, [computeMenuPosition]);

  const openMenu = useCallback(
    (initialIdx?: number) => {
      setActiveIndex(initialIdx !== undefined ? initialIdx : selectedIndex);
      setMenuPos(computeMenuPosition());
      setOpen(true);
    },
    [computeMenuPosition, selectedIndex],
  );

  const closeMenu = useCallback((restoreFocus = false) => {
    setOpen(false);
    setMenuPos(null);
    if (restoreFocus) {
      requestAnimationFrame(() => triggerRef.current?.focus());
    }
  }, []);

  const commitSelection = useCallback(
    (opt: GlassDropdownOption<T>) => {
      if (opt.value !== value) {
        onChange(opt.value);
      }
      closeMenu(true);
    },
    [closeMenu, onChange, value],
  );

  useLayoutEffect(() => {
    if (!open) return;
    updateMenuPosition();
  }, [open, updateMenuPosition]);

  useEffect(() => {
    if (!open || !menuPos) return;
    menuRef.current?.focus({ preventScroll: true });

    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (
        target &&
        !triggerRef.current?.contains(target) &&
        !menuRef.current?.contains(target)
      ) {
        closeMenu(false);
      }
    };

    const onResize = () => updateMenuPosition();
    const onScroll = (e: Event) => {
      const target = e.target as Node | null;
      if (target && menuRef.current?.contains(target)) return;
      updateMenuPosition();
    };

    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [closeMenu, menuPos, open, updateMenuPosition]);

  useEffect(() => {
    if (!open) return;
    const activeEl = document.getElementById(`${id}-opt-${activeIndex}`);
    activeEl?.scrollIntoView({ block: "nearest" });
  }, [activeIndex, id, open]);

  const handleTriggerKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (!open) openMenu(selectedIndex);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) openMenu(selectedIndex);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      if (open) closeMenu(true);
      else openMenu(selectedIndex);
    } else if (e.key === "Escape" && open) {
      e.preventDefault();
      e.stopPropagation();
      closeMenu(true);
    }
  };

  const handleMenuKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const count = options.length;
    if (count === 0) return;

    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        setActiveIndex((prev) => (prev + 1) % count);
        break;
      case "ArrowUp":
        e.preventDefault();
        setActiveIndex((prev) => (prev - 1 + count) % count);
        break;
      case "Home":
        e.preventDefault();
        setActiveIndex(0);
        break;
      case "End":
        e.preventDefault();
        setActiveIndex(count - 1);
        break;
      case "Enter":
      case " ":
        e.preventDefault();
        if (options[activeIndex]) {
          commitSelection(options[activeIndex]);
        }
        break;
      case "Escape":
        e.preventDefault();
        e.stopPropagation();
        closeMenu(true);
        break;
      case "Tab":
        e.preventDefault();
        closeMenu(true);
        break;
      default:
        break;
    }
  };

  const listboxId = `${id}-listbox`;
  const activeOptionId = `${id}-opt-${activeIndex}`;

  const menuNode =
    open && menuPos
      ? createPortal(
          <div
            ref={menuRef}
            id={listboxId}
            role="listbox"
            tabIndex={-1}
            aria-label={ariaLabel}
            aria-activedescendant={activeOptionId}
            className={`glass-dd-menu ${menuPos.flipUp ? "flip-up" : ""}`}
            style={{
              top: menuPos.top,
              left: menuPos.left,
              width: menuPos.width,
              maxHeight: menuPos.maxHeight,
              transformOrigin: menuPos.flipUp ? "bottom right" : "top right",
            }}
            onKeyDown={handleMenuKeyDown}
          >
            <div className="glass-dd-list">
              {options.map((opt, idx) => {
                const isSelected = opt.value === value;
                const isActive = idx === activeIndex;
                return (
                  <div
                    key={opt.value}
                    id={`${id}-opt-${idx}`}
                    role="option"
                    aria-selected={isSelected}
                    data-accent={opt.accent}
                    className={`glass-dd-option ${isSelected ? "selected" : ""} ${isActive ? "active" : ""}`}
                    onMouseEnter={() => setActiveIndex(idx)}
                    onMouseDown={(e) => {
                      e.preventDefault();
                      commitSelection(opt);
                    }}
                  >
                    <div
                      className={`glass-dd-media ${opt.cosmicMedia ? "glass-dd-media-cosmic" : ""} ${isSelected && opt.showOrbitRing ? "has-orbit" : ""}`}
                      aria-hidden="true"
                    >
                      {opt.renderMedia(isSelected, isActive)}
                      {isSelected && opt.showOrbitRing && (
                        <span className="glass-dd-orbit-ring" />
                      )}
                    </div>
                    <div className="glass-dd-text">
                      <div className="glass-dd-option-title">{opt.label}</div>
                      <div className="glass-dd-option-desc">{opt.description}</div>
                    </div>
                    {isSelected && (
                      <span className="glass-dd-check" aria-hidden="true">
                        <IconCheck size={14} />
                      </span>
                    )}
                  </div>
                );
              })}
            </div>
          </div>,
          document.body,
        )
      : null;

  return (
    <>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        title={title}
        aria-label={`${ariaLabel}: ${triggerLabel ?? selectedOption?.label ?? ""}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        data-accent={selectedOption?.accent}
        className={`glass-dd-trigger ${open ? "open" : ""}`}
        onClick={() => (open ? closeMenu(true) : openMenu(selectedIndex))}
        onKeyDown={handleTriggerKeyDown}
      >
        <span className="glass-dd-trigger-leading" aria-hidden="true">
          {triggerLeading}
        </span>
        <span className="glass-dd-trigger-label">
          {triggerLabel ?? selectedOption?.label}
        </span>
        <span className={`glass-dd-chevron ${open ? "open" : ""}`} aria-hidden="true">
          <IconChevronDown size={13} />
        </span>
      </button>
      {menuNode}
    </>
  );
}
