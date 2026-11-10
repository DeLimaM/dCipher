# Onglet All trips : tous les trajets cumulés

Ajouté le 10/11/2026. Code : `viewer/analysis.py` (`trip_totals`, `merge_totals`, `heat_cells`, `heat_from_cells`),
`viewer/sessions.py` (`finished_trips`, `trip_totals`, `overall`), route `GET /api/overall`, interface `viewer/web/overall.js`.
Tests : `tests/viewer/test_dash.py`, section « tous trajets confondus ».

## Ce qui est compté

- **Trajets terminés seulement** (0,2 km au moins, comme le filtre Trips du sélecteur). Le trajet en direct (jusqu'à sa fin) et
  les essais à l'arrêt ou vides sont annoncés dans l'en-tête, pas cumulés.
- Totaux : trajets, distance (vitesse intégrée), odomètre (dernière valeur, écart depuis le premier trajet : il inclut les trajets
  non enregistrés), temps de conduite et moteur tournant, ralenti, coupure d'injection, vitesse moyenne en roulant.
- **Consommation moyenne = litres ÷ kilomètres des seuls trajets dont le carburant est connu** : quantité injectée, sinon compteur
  66A, comme Stats. L'indicateur dit combien de trajets viennent du 66A.
- Mode éco pondéré par le temps où le mode est connu.
- Temps par bande (régime, vitesse, pédale, suralimentation) et carte moteur cumulés. Une bande ou la carte qui ne couvre pas tous
  les trajets l'indique (« 5 of 9 trips » : la suralimentation manque aux trajets en écoute seule).
- Tableau par trajet, jour, semaine (du lundi) ou mois, dans le fuseau du navigateur. Un trajet s'y ouvre dans Stats.
- Tableau des mesures : min, moyenne et écart type pondérés par le temps, max, nombre de trajets qui ont la mesure, statut des
  définitions actuelles. **Un clic sur un min ou un max ouvre le trajet à cet instant** dans Dashboard. Pas de centiles : ils ne
  se cumulent pas sans relire toutes les mesures.

## Calcul et cache

- Chaque trajet est résumé une fois par version de fichier (`SessionStore._totals`, clé fichier + `stamp`, quelques Ko) ; un
  résumé est oublié dès que son fichier change ou disparaît. Les résumés s'additionnent ensuite sans relire les mesures.
- La réponse entière passe aussi par `ResponseCache`, clé = versions de tous les trajets cumulés : un trajet de plus ne recalcule
  que le sien.
- Les mesures lues pour ce cumul ne passent pas par le cache des 4 trajets ouverts (sinon le parcours les évincerait) ; elles sont
  reprises de ce cache si le trajet vient d'être ouvert.
- Carte moteur : l'échelle verticale n'est connue qu'à la fin. Chaque trajet compte son temps dans des cases fines (5 Nm, 2 %,
  0,05 bar), regroupées ensuite par paquets entiers (16 rangées au plus) : une case fine ne tombe jamais sur deux rangées. Axe :
  la grandeur du plus grand nombre de trajets, couple d'abord.
- Instants des extrêmes **arrondis au millième, comme ceux de `session_data`** : sans cela la tuile montrait l'échantillon
  d'avant (*vu le 10/11 : 95 au lieu de 96 km/h*).
- La page se redessine quand la liste des trajets change (un trajet arrive ou se termine).

## Mesures et vérifications

- 10/11, 9 trajets du NAS copiés sur le laptop : 0,35 s au premier appel, 1 ms ensuite. Sur le NAS après déploiement (`curl`
  depuis le LAN) : 0,57 s au premier appel, 10 à 13 ms ensuite, 14 Ko.
- Limite : après un redémarrage, le premier appel relit tous les trajets. À reprendre au-delà de quelques centaines de trajets
  (résumés sur disque, par exemple dans `cache/`).
- *Vérifié le 10/11* : Chrome headless à 1920 et 390 px ; scénario Firefox Marionette, 16 contrôles : onglet ouvert par le lien,
  barre de lecture masquée, quatre groupements, clic sur le max de vitesse → bon trajet, bon instant, tuile à 96 km/h, trajet
  ouvert dans Stats, pas de défilement horizontal (à 500 px, largeur minimale de Firefox headless). Script non conservé.
  Rejoué le 10/11 sur la page du NAS après déploiement : 16/16.
