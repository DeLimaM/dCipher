# All trips : tous les trajets cumulés

Code : `viewer/analysis.py` (`trip_totals`, `merge_totals`, `heat_cells`, `heat_from_cells`),
`viewer/sessions.py` (`finished_trips`, `trip_totals`, `overall`), route `GET /api/overall`, interface `viewer/web/stats.js` (`renderAll`), même mise en page que Stats d'un trajet.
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
- Km par jour sur les 10 derniers jours roulés (`DAYS_SHOWN`), dans le fuseau du navigateur.
- Plages des mesures : min, p05, médiane, p95, max, moyenne et écart type pondérés par le temps, nombre de trajets qui ont la
  mesure, statut des définitions actuelles. **Un clic sur un min ou un max ouvre le trajet à cet instant** dans Dashboard.
- **Centiles par histogrammes additionnables** : chaque trajet compte son temps par case de largeur fixe dans l'unité de la
  mesure (`PERCENTILE_STEP`, `value_bins`) ; le cumul additionne les cases et lit p05, médiane et p95 sur leur somme
  (`bins_quantile`, précision : une demi-case, bornée par le min et le max réels). Aucune mesure n'est relue.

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
- Instants des extrêmes **arrondis au millième, comme ceux de `session_data`** : sans cela, la tuile montrerait
  l'échantillon d'avant.
- La page se redessine quand la liste des trajets change (un trajet arrive ou se termine).
- Limite : les résumés ne vivent qu'en mémoire ; après un redémarrage, le premier appel relit tous les trajets. À
  revoir au-delà de quelques centaines de trajets (résumés sur disque, par exemple dans `cache/`).
