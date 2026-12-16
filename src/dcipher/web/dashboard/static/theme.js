/* Theme: the system one by default, light or dark by choice (button or T key), remembered by the browser.
   Loaded in <head>, before the stylesheet: the page shows in the right theme straight away, without a flash. */
"use strict";

const THEME_KEY = "dcipher-theme";

function storedTheme() {
  try {
    const value = localStorage.getItem(THEME_KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch (error) {
    return null; // storage refused (private browsing): the system theme
  }
}
function effectiveTheme() {
  return document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
}
function applyTheme(mode) {
  if (mode) document.documentElement.dataset.theme = mode;
  else delete document.documentElement.dataset.theme;
}
applyTheme(storedTheme());
