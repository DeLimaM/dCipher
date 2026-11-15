# dCipher : tableau de bord (`dcipher dash`)

Commandes, enregistrement, limites : [`application.md`](application.md). Performances : [`performance.md`](performance.md).
Tous les trajets : [`tous-les-trajets.md`](tous-les-trajets.md).

Serveur local sans dépendance ajoutée (bibliothèque standard), interface sans bibliothèque ni réseau : tout est dessiné
en canvas par `viewer/web/plot.js`. Bases ouvertes en `mode=ro`, écoute sur `127.0.0.1`, hôtes étrangers refusés,
**serveur en lecture seule** (POST et DELETE : 405) : aucun chemin vers le bus. Le direct suit la base écrite par
`record` (Server-Sent Events).

## Écran

- **Interface en anglais, icônes d'abord** : chaque bouton, chiffre clé ou mesure porte une icône (`ICONS`,
  `MEASURE_ICON` dans `base.js`) ; l'explication est dans une infobulle, jamais en phrase sur la page.
- **En-tête** : la **portée** (Live, grisé sans enregistrement en cours ; Trips, un trajet enregistré, second clic = le
  sélecteur ; All trips), le trajet ouvert avec ‹ › pour ses voisins, les **pages** (`PAGES` dans `base.js`) : Dashboard,
  Measures, Stats ; à droite la liaison (débit, ouvre Diagnostics), la carte d'enregistrement (NAS seulement) et le thème.
- **Barre du bas** (portée trajet ou direct) : lecture, horloge, vitesse de rejeu (×0,25 à ×32, un clic passe à la
  suivante), et la **vue d'ensemble** du trajet : glisser = zoom (2 s au moins), clic hors du zoom = le recentrer,
  double-clic = tout le trajet. En direct : fenêtres 1, 2 ou 5 min (`WINDOWS`), fraîcheur (`−Ns` après 2 s sans donnée,
  en alerte après 5 s), retour au direct.
- **Sélection** : glisser sur une piste ; la puce de sélection (ou Échap) l'efface. Les min, médiane, moyenne et max
  des pistes portent alors sur elle, et Stats aussi.
- **Lien partageable** : `#s=<trajet>&page=<page>&t=<s>&v=<vitesse>&sel=a-b&zoom=a-b`, ou `#scope=all`. Les anciens
  liens (`tab=…`, `tab=overall`) restent lus (`OLD_TABS`, `view.js`).
- **Clavier** : espace (lecture), `/` (sélecteur), flèches (5 s, Maj : 30 s), `T` (thème), Échap.

## Pages

- **Dashboard** (`dash.js`, mesures primaires seulement) : cadrans vitesse, régime, puissance, couple ; boule des
  accélérations (latérale, longitudinale, ±0,6 g) ; pédales frein, embrayage, accélérateur. Tuiles : suralimentation,
  liquide de refroidissement, L/100 km, batterie, puis accélérateur et charge en double largeur. En bas, **4 pistes au
  plus** choisies par clic (ou Entrée) sur un cadran ou une tuile, retenues par le navigateur (`dcipher-picked`) ; une
  piste peut superposer deux mesures de même unité (trait plein puis tirets, `PICK`). Chaque piste donne min, médiane,
  moyenne et max de la fenêtre ou de la sélection ; un clic sur min ou max va à cet instant.
- **Measures** : les 25 mesures (`MEAS_ORDER`), grille 5 × 5, une courbe chacune avec min et max cliquables.
- **Stats** : chiffres clés, temps par bande (régime, vitesse, pédale, suralimentation ; bandes vides de début et de fin
  masquées), plages des mesures (barre p05–p95, médiane, min et max cliquables), carte régime × couple, et la
  **répartition du temps** (en mouvement, ralenti, coupure d'injection). Avec une sélection : statistiques de la seule
  sélection. Même mise en page que All trips, qui remplace la répartition par les km par jour.
- **Diagnostics** (icône de la liaison, second clic = retour) : échantillons, manques, refus, trames d'erreur, version des
  définitions (et la commande `redecode` si elle a changé), tous les signaux bruts dans leur unité d'origine, événements.
- **Embrayage** : pas de signal connu. `CLUTCH` (`base.js`) lui garde une place vide (« – », carte sans donnée) ; aucune
  mesure côté serveur.

## Mesures et couleurs

- **Une grandeur = une mesure** (`MEASURES` dans `viewer/measures.py`) : titre, unité, type, nombre de décimales,
  échelle `range` (cadrans, barres, courbes) et sources essayées dans l'ordre (ex. pression d'admission : `2401`, sinon
  PID `0B`). Pressions en bar ; admission et consigne **relatives** à l'atmosphère, 0 au ralenti. Les signaux bruts,
  doublons et témoins (`DIAGNOSTIC_ONLY`) ne se voient que dans Diagnostics ; un signal ajouté doit être placé dans l'un
  des deux (vérifié par `test_dash.py`). `status:` dans `definitions.yaml` affiche un badge.
- **Frein** : pression brute ÷ 2, plafonnée à 100 % (`cap`) ; son titre signale que l'échelle est provisoire.
- **Puissance** (`power_kw`) : couple × régime / 9549, depuis la trame 0x186, donc aussi en écoute seule. Affichée en
  chevaux métriques (`hp`, 66 kW = 90, `KW_TO_METRIC_HP`). C'est une **estimation du calculateur**, pas une mesure au
  banc. Trajets enregistrés avant l'ajout d'un dérivé : `redecode --overwrite`.
- **Une couleur par type** de mesure (`TYPES` dans `plot.js`) : speed, rpm, power, pedal, pressure, fuel, temperature,
  neutral ; `data-g=<type>` pose `--c` sur un bloc. Rouge réservé aux alertes. Aucune information ne repose sur la seule
  paire jaune/vert ou blanc/cyan.

## Thèmes, taille, police

- **Deux thèmes** : celui du système par défaut, clair ou sombre au choix (bouton ou `T`, retenu par le navigateur et
  oublié s'il redevient celui du système ; `theme.js`, chargé avant la feuille de style). Jetons dans `:root`
  (`--bg`, `--surface`, `--ink`… et `--c-<type>`), redéfinis pour le sombre sous `prefers-color-scheme` et sous
  `[data-theme="dark"]` (chaque couleur redéfinie : vérifié par `test_dash.py`). Changer de thème relit les couleurs
  (`readColors`) et redessine.
- **Taille** : `html { font-size: clamp(13px, min(100vw / 120, 100vh / 67.5), 19px) }`, 14 px sur téléphone : tout est
  en `rem`, donc l'écran garde ses proportions de 1920 × 1080 à 2560 × 1440. **Sur ordinateur, aucune page ne défile** :
  la vue remplit la hauteur restante et les blocs s'y répartissent. Sur téléphone (≤ 600 px), une colonne, une seule
  piste, et Measures, Stats et All trips défilent.
- **Police** : Barlow et Barlow Semi Condensed (chiffres), embarquées en woff2 (licence OFL, `Barlow.LICENSE`), chiffres
  à chasse fixe.

## Infobulles

Tout élément porteur de `data-tip` affiche son texte dans `#tip` après 300 ms de survol ou au focus clavier. La bulle se
place sous l'élément, au-dessus s'il manque la place, et entre dans une boîte de dialogue ouverte (couche supérieure).
Elle disparaît au défilement, au clic, à la fermeture d'une boîte de dialogue et à chaque rendu.

## Calculs

- Statistiques du serveur pondérées par le temps : chaque valeur compte pour la durée où elle reste la dernière connue
  (`weighted_pairs`). Trames `can:` tenues jusqu'au changement suivant, les autres 30 s au plus.
- Min, médiane, moyenne, max d'une piste : calculés dans le navigateur sur les échantillons de la fenêtre
  (`rangeStats`, `base.js`).
- Manques et refus viennent de la session d'origine : ils n'existent pas dans un `.redecode.sqlite`.
  `redecode --overwrite` remplace un `.redecode.sqlite` (jamais la session d'origine).

## Vérifier

Le JavaScript n'a pas de tests automatiques ; `test_dash.py` vérifie la structure (scripts servis, pages, mesures,
couleurs, échelle, absence de défilement). Pour l'interface : Chrome headless piloté par CDP
(`--remote-debugging-port`), qui envoie de vrais événements souris et clavier (`Input.dispatchMouseEvent`) et relève les
erreurs de la console ; Firefox : `firefox --headless --marionette`.
