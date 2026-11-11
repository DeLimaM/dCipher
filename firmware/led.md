# LED d'état (`auto-17`, 11/11/2026)

Savoir d'un coup d'œil ce que fait la carte, dans les deux modes. Jusqu'à `auto-16`, la LED ne servait qu'à
l'enregistreur, pour le réseau : en pont, ou en enregistrant sans réseau, elle restait éteinte.

**Flashé le 11/11 sur le WiCAN**, code commité le 11/11 (`df6b7e6`). *Vérifié le 11/11 (vu par moi, moteur tournant, laptop branché)* : bleu à éclats canal
fermé, bleu fixe canal ouvert en écoute seule (~1 330 trames/s reçues pendant ce temps). L'initialisation de l'AW2023
reprise de wican-fw fonctionne.

*Vu le 11/11 à midi (par moi, premier trajet sans laptop, démarrage en enregistreur)* : vert fixe tout le trajet ;
moteur coupé, encore ~5 min de vert fixe, puis ~1 min de vert à éclats, puis éteinte : veille naturelle. *Recoupé le
11/11 avec la capture reçue sur le NAS* : moteur coupé à 12:11:59, bus encore actif jusqu'à ~12:15:59 (`350` et `5DE`
seuls), capture fermée 10 s après (`TC_SILENT_AFTER_MS`), veille 5 min après la coupure (sous 13,1 V,
`TS_SLEEP_DELAY_MS`) : ~4 min de fixe et ~50 s d'éclats, conforme. **Pas de jaune : normal, NVS jamais provisionné sur
le WiCAN** (*vérifié le 11/11* : un seul `provision.py --flash` dans l'historique, le 09/11 à 17:30, sur la Waveshare,
le WiCAN est arrivé le 10/11 ; aucun dans les sessions Claude). Sans Wi-Fi ni NAS réglés, `configured` est faux : la
tâche réseau ne cherche jamais (`tn_scan_due`, `tripnet.c`) et la LED ne passe jamais au jaune
(`status_led_net_idle(configured && pending > 0)`, `auto_mode.c`).

*Vu le 11/11 à 14:12, premier envoi (par moi ; je suis daltonien, LED derrière le plastique blanc)* : clignotement rapide
« vert », puis fixe « cyan », puis vert toutes les 2 s. **Les motifs sont ceux d'un envoi réussi** (jaune à 5 Hz,
`LED_UPLOAD_HALF_MS`, puis blanc 5 s, `LED_DONE_MS`, puis vert à éclats) ; envoi réussi *vérifié sur le NAS* (`wican.md`).
Les deux couleurs sont perçues **sans leur part de rouge** : jaune → vert, blanc → cyan. Explication probable : jaune/vert
et blanc/cyan sont des paires que le daltonisme rouge-vert confond. *Non exclu* : canal rouge (PWM0) qui ne s'allume pas
(initialisation identique à `led_init` de wican-fw 4.52p, ordre R, G, B identique ; rouge jamais vu sous dCipher). À
trancher par une photo au téléphone d'une phase jaune ou blanche. *Pas encore vus* : cyan réel, rouge.

**Code couleur gardé tel quel** (décision de moi, le 11/11) : daltonisme léger, je distingue le rouge du vert. Les
confusions possibles restent jaune/vert et blanc/cyan : s'y fier au rythme (5 Hz = envoi, fixe 5 s = fini).

## WiCAN Pro (LED RGB)

| LED | La carte… |
|---|---|
| Éteinte | dort (ou n'est pas alimentée) ; aussi les ~3 à 5 s du démarrage |
| Bleu, éclat toutes les 2 s | pont slcan (ordinateur branché), canal fermé |
| Bleu fixe | pont slcan, canal ouvert |
| Vert, éclat toutes les 2 s | enregistreur éveillé, pas de trajet en cours |
| Vert fixe | trajet en cours, gardé dans le journal |
| Cyan fixe | trajet en cours, envoyé en direct |
| Jaune, clignote lentement | cherche un réseau, des trajets attendent |
| Jaune, clignote vite | connexion, envoi des trajets en attente |
| Blanc fixe 5 s | envoi terminé |
| Rouge, 3 impulsions | envoi échoué |
| Rouge, éclat ou fixe | journal indisponible : rien ne s'enregistre |

Éclat = éveillée au repos, fixe = au travail, éteinte = veille. Le réseau passe devant l'état de fond, sauf panne du
journal. Couleurs et durées choisies par Claude, à ajuster après les avoir vues (niveau 200 sur 255, celui de wican-fw).

## Waveshare (une LED verte)

Inchangé : motifs réseau seuls (lente = recherche, rapide = envoi, éclat par seconde = direct, fixe 5 s = fini,
3 impulsions = échec), jamais en mode pont (`autonome.md`).

## Code

- Règle en C pur, testée sur l'hôte : `tn_led_rgb` (`components/tripcore/tripnet.c`, tableau ci-dessus dans `tripnet.h`).
- `main/status_led.{h,c}` : l'état courant et la tâche (25 ms). Alimenté par `main.c` (canal ouvert), `auto_mode.c`
  (trajet, réseau, panne du journal). Éteinte et arrêtée avant la veille (`status_led_park`).
- `board_led_rgb` (`main/board.c`) : trois PWM de l'AW2023, écrits seulement aux changements.

## À vérifier sur l'appareil

*Vus le 11/11* (par moi, ci-dessus) : bleu à éclats et fixe (pont), vert fixe puis à éclats (enregistreur), éteinte
en veille, motifs d'un envoi réussi (couleurs perçues sans leur rouge). Restent : cyan d'un direct (LED non observée
pendant celui de 14:30, `direct-essais.md`), rouge (échec d'envoi, journal indisponible), éteinte après `XS`.

## À faire (reporté le 11/11, décision de moi)

**Bascule du pont vers l'enregistreur** quand l'ordinateur part : absente (*code lu le 11/11* : mode choisi au
démarrage, seul l'enregistreur surveille l'USB). Après une session au laptop, USB débranché moteur tournant, la carte
reste en pont (bleu à éclats) et n'enregistre rien jusqu'au prochain cycle veille / réveil. Piste : ordinateur absent
quelques secondes et canal fermé → redémarrage, comme `tn_host_switch_due` dans l'autre sens.
