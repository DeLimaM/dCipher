/* Thème : celui du système par défaut, clair ou sombre au choix (bouton ou touche T), retenu par le navigateur.
   Chargé dans <head>, avant la feuille de style : la page s'affiche d'emblée dans le bon thème, sans éclair. */
"use strict";

const THEME_KEY = "dcipher-theme";

function storedTheme() {
  try {
    const value = localStorage.getItem(THEME_KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch (error) {
    return null; // stockage refusé (navigation privée) : le thème du système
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
