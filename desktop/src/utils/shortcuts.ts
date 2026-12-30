export interface ShortcutEntry {
  keys: string;
  action: string;
}

export interface ShortcutGroup {
  label: string;
  items: ShortcutEntry[];
}

/** Real keyboard bindings verified directly from App.tsx, ConversationPage.tsx, CompanionWindow.tsx, and src-tauri/src/lib.rs. */
export const SHORTCUT_GROUPS: ShortcutGroup[] = [
  {
    label: "Workspace",
    items: [
      { keys: "Ctrl + K", action: "Open quick search & command palette" },
      { keys: "Ctrl + ,", action: "Open or close Settings" },
      { keys: "Ctrl + \\", action: "Collapse or expand the left navigation rail" },
      { keys: "Ctrl + I", action: "Show or hide the System Details side panel" },
      { keys: "Ctrl + Shift + H", action: "Show or hide the chat history panel" },
      { keys: "Ctrl + Alt + S", action: "Capture screen context in Chat" },
      { keys: "Ctrl + Shift + D", action: "Toggle debug companion state selector" },
      { keys: "Esc", action: "Close open modal/drawer or stop the active reply" },
    ],
  },
  {
    label: "Global Desktop",
    items: [
      { keys: "Ctrl + Space", action: "Summon the floating companion & toggle its prompt pill (fallback: Ctrl + Shift + C)" },
      { keys: "Alt + Shift + C", action: "Cycle between Satura, Thena, Luna, and Orbita" },
      { keys: "Ctrl + Shift + Space", action: "Push-to-talk voice input" },
      { keys: "Ctrl + Alt + Esc", action: "Emergency abort for desktop automation" },
    ],
  },
  {
    label: "Companion Window",
    items: [
      { keys: "Ctrl + Tab / Alt + Right", action: "Switch companion character" },
      { keys: "Ctrl + L", action: "Toggle voice push-to-talk" },
      { keys: "Ctrl + Enter", action: "Open the minimal prompt pill" },
    ],
  },
];
