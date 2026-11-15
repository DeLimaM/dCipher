# Performances du tableau de bord

Choix de conception qui gardent la lecture fluide et les réponses du NAS rapides.

## Rendu dans le navigateur

- **Une boucle d'images** (`tick`, `view.js`) : rien n'est redessiné si rien n'a bougé (`S.dirty`, lecture en cours).
  La construction de la page (`render`) et le dessin de chaque image (`paintFrame`) sont séparés : une image ne fait
  qu'écrire des valeurs dans des nœuds relevés une fois (`afterRender`, attributs `data-val`, `data-bar`, `data-st`…),
  textes écrits seulement s'ils changent (`setText`, `setHidden`).
- **Pistes en deux couches** (`plot.js`) : le fond (grille, axes, courbes) est dessiné dans un canvas hors écran
  (`canvas._base`), refait seulement si sa clé change (taille, thème, données, fenêtre au pixel près) ; chaque image ne
  recopie que ce fond puis trace curseur et sélection. Même principe pour la vue d'ensemble.
- **Tailles suivies par `ResizeObserver`**, jamais lues à chaque image ; un nouveau signal en direct ne reconstruit la
  page qu'une fois par seconde au plus (`S.relayout`).
- **Barre du bas** : repeinte toutes les 200 ms au plus pendant la lecture, chaque seconde sinon (fraîcheur du direct).
- **Min, médiane, moyenne, max des pistes** (`rangeStats`) : mis en cache par mesure, portion et version des données.
- **Liaison en direct** : `/api/session/<id>/counts` (une requête `GROUP BY` sur les événements) toutes les 5 s, page
  visible seulement ; pas `/events`, qui relit tous les échantillons.
- **Navigation** : trajets voisins préchargés au repos, le dernier clic l'emporte quel que soit l'ordre des réponses,
  poll suspendu quand la page est cachée.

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
