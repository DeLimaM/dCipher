# Performances du tableau de bord

Choix de conception qui gardent la lecture fluide et les réponses du NAS rapides.

## Rendu dans le navigateur

- **`placeOverlays`** : `hidden` n'est écrit que s'il change, position lue une seule fois avant toute écriture. La barre
  de lecture bouge par `transform` sur sa propre couche, sans mise en page. Elle est dessinée en 2 px sur trois colonnes
  (`placeHead`) : sa colonne la plus brillante ne varie pas d'un pixel à l'autre, contrairement à un trait de 1 px
  réparti sur deux colonnes, dont la crête pulse en bougeant sur un écran à haute fréquence.
- **Tuiles et barre de lecture** : tailles lues avant d'écrire, textes écrits seulement s'ils changent, pied de page
  suivi par `ResizeObserver`.
- **Courbes du tableau de bord** : redessinées dès qu'elles ont bougé d'un pixel, pas à intervalle fixe. L'intervalle
  minimal (33 à 250 ms) vaut 6 fois la durée de l'image qui suit le dessin (`CHART_BUDGET`, `base.js`) : mesurer le seul
  JavaScript ne suffit pas, la peinture des canvas pèse autant. Compromis : à ×8, les courbes sont dessinées plus souvent,
  au prix de quelques images sautées sur un processeur lent.
- **Navigation** : trajets voisins préchargés au repos, le dernier clic l'emporte quel que soit l'ordre des réponses,
  poll suspendu quand l'onglet est caché.

## Réponses du serveur

- **`ResponseCache`** (`viewer/webserver.py`) : trajets terminés, 128 Mo au plus, clé = fichier + version (`stamp`),
  donc jamais servi après un `redecode --overwrite`. Les 4 derniers trajets gardent leurs mesures en mémoire pour les
  statistiques d'une portion. Rien de tout ça pour un trajet en direct.
- **gzip et ETag** sur tout (`no-cache` : toujours revérifié, jamais périmé, y compris après un déploiement).
- Recherche d'un trajet par parcours de la liste (`find`) : linéaire, à revoir si le nombre de trajets se compte en
  milliers.

## Mesurer

Le JavaScript n'a pas de tests automatiques. Chrome headless piloté par CDP (`--remote-debugging-port`) : métriques
`Performance.getMetrics`, trace `devtools.timeline`, et `Emulation.setCPUThrottlingRate` pour simuler un téléphone.
`--disable-gpu` alourdit la peinture des canvas par rapport à un vrai GPU. Pendant une mesure, `Page.navigate` vers la
même page avec seul le `#` différent ne recharge rien. Firefox : `layout.frame_rate` pour simuler un écran rapide.
