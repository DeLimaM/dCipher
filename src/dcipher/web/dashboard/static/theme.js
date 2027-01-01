/* Theme: the system one by default, light or dark by choice (button or T key), remembered by the browser. The only script
   that is not a module: a module runs once the page is read, this one before the stylesheet, so that the page shows in the
   right theme straight away, without a flash. */
"use strict";

const Theme = {
  KEY: "dcipher-theme",
  stored() {
    try {
      const value = localStorage.getItem(Theme.KEY);
      return value === "light" || value === "dark" ? value : null;
    } catch {
      return null; // storage refused (private browsing): the system theme
    }
  },
  effective() {
    return document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  },
  /** @param {string | null} mode `light`, `dark`, or null for the one of the system */
  apply(mode) {
    if (mode) document.documentElement.dataset.theme = mode;
    else delete document.documentElement.dataset.theme;
  },
};
Theme.apply(Theme.stored());
