// Plain (server-safe) module: inlined into <head> by the root layout so the saved theme is applied
// before first paint. Keep STORAGE_KEY/DEFAULT in sync with components/theme.tsx.
export const THEME_STORAGE_KEY = "bac-theme";
export const THEME_DEFAULT = "dark" as const;

export const THEME_INIT_SCRIPT = `(function(){try{var p=localStorage.getItem("${THEME_STORAGE_KEY}")||"${THEME_DEFAULT}";var d=p==="dark"||(p==="system"&&window.matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.dataset.theme=d?"dark":"light";}catch(e){document.documentElement.dataset.theme="dark";}})();`;
