# Performances du tableau de bord

Mesures du 08/11/2026, sur le trajet le plus long (`20261108T132228Z`, 23 min 43, 85 000 points). Navigateur : Chrome
headless `--disable-gpu`, 1920×1080, serveur local. Métriques CDP `Performance.getMetrics` et trace `devtools.timeline`.
`--disable-gpu` : la peinture des canvas pèse donc plus qu'avec un vrai GPU. *Firefox non profilé.*

## Lecture à ×8 pendant 10 s

| | Avant | Après |
|---|---|---|
| Calculs de mise en page | 1 512 | 47 |
| Recalculs de style | 4 330 | 652 |
| JS par image (`paintFrame`, cumul) | 334 ms | 112 ms |
| Dessins des courbes | 38 | 92 |
| Images sautées, CPU normal | 0 | 0 |
| Images sautées, CPU ralenti ×6 (~570) | 25 | 35 |

Le dernier chiffre est un **compromis assumé** : à ×8 les courbes sont dessinées 2,4 fois plus souvent. À ×1, ralenti ×6 : 24 images
sautées avant, 9 après (*mesuré avec un budget de 4, porté à 6 ensuite*). Déplacement dans le trajet (60 sauts) : 995 → 60 calculs de mise en page.

## Réponses du NAS (*mesuré le 08/11 après déploiement*, `curl` depuis le LAN)

| | Avant | Après |
|---|---|---|
| Ouvrir un trajet, 1ʳᵉ fois | 345 ms | 345 ms |
| Ouvrir un trajet, ensuite | 300 ms | 7 ms |
| Volume transféré | 1 396 Ko | 385 Ko |
| Statistiques, 1ʳᵉ fois / ensuite | 190 ms / 190 ms | 76 ms / 8 ms |
| `app.js` (alors 58 Ko, un seul fichier) déjà connu du navigateur | 58 Ko | 304 en 6 ms |

## Ce qui a été fait, et pourquoi

- **`placeOverlays`** : `hidden` n'est écrit que s'il change, position lue une seule fois avant toute écriture. La barre bouge par `transform` sur
  sa propre couche, sans mise en page. *Vérifié aux pixels* : identique à ×1 et ×2, plus nette à ×1,25 et ×1,5.
- **Tuiles et barre de lecture** : tailles lues avant d'écrire, textes écrits seulement s'ils changent, pied de page suivi par `ResizeObserver`.
- **Courbes du tableau de bord** : redessinées dès qu'elles ont bougé d'un pixel, plus toutes les 250 ms. L'intervalle (33 à 250 ms) vaut 6 fois la durée de
  l'image qui suit le dessin. Mesurer le seul JS ne suffit pas : à ×8 sous CPU ralenti, cela faisait sauter 65 images sur 536.
- **`ResponseCache`** (`viewer/webserver.py`) : trajets terminés, 128 Mo au plus, clé = fichier + version (`stamp`), donc jamais servi après un `redecode --overwrite`.
  Les 4 derniers trajets gardent leurs mesures en mémoire pour les statistiques d'une portion. Rien de tout ça pour un trajet en direct.
- **gzip et ETag** sur tout (`no-cache` : toujours revérifié, jamais périmé, y compris après un déploiement).
- **Navigation** : trajets voisins préchargés au repos, le dernier clic l'emporte quel que soit l'ordre des réponses, poll suspendu quand l'onglet est caché.

## Barre de lecture qui clignote à 240 Hz (08/11)

Signalé sur l'écran 240 Hz, sauf barre bloquée à droite du graphe, c'est-à-dire immobile. Ni le laptop ni le thinkcentre ne sont à 240 Hz (`xrandr`, *60 Hz tous les
deux*) : **l'effet à l'écran n'a pas pu être observé d'ici**. Mesuré par balayage de 1/16 de pixel, pixels relus dans Chrome et Firefox :

| Trait | Crête | Lumière totale |
|---|---|---|
| 1 px sur 2 colonnes (avant) | 183 à 243, luminance × 0,54 | 0,90 à 0,96 |
| 2 px sur 3 colonnes (après) | 243 partout | 1,79 à 1,85 |

La lumière totale était déjà constante : c'est la colonne la plus brillante qui variait, une fois par pixel parcouru. **Cause probable, à confirmer sur l'écran.**
Firefox `layout.frame_rate=240`, après correctif, ×8 et ×32 : 721 images, aucune masquée, aucun recul, saut maximal 0,09 px.

## Écartés

- **Nagle / ACK retardé** : soupçonné, *réfuté par la mesure* (connexion persistante vers le NAS : 6 à 26 ms, pas de palier à 40 ms).
- **`find` sans parcourir la liste** : 0,4 ms à 11 trajets, ~50 ms à 2 000 ; à reprendre si le nombre de trajets le justifie.

## Refaire la mesure

Le JavaScript n'a pas de tests automatiques. Chrome headless piloté par CDP (`--remote-debugging-port`), avec `Emulation.setCPUThrottlingRate`
pour simuler un téléphone. Scripts non conservés. Pendant une mesure, `Page.navigate` vers la même page avec seul le `#` différent ne recharge rien.
