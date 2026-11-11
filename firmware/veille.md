# Veille du WiCAN Pro (`auto-16`, 11/11/2026)

Portage de la veille de wican-fw **v4.52p** (`main/sleep_mode.c` et `main/elm327.c`, © 2022 Meatpi Electronics,
**GPL-3.0** : `main/sleep_mode.c` et `components/tripcore/tripsleep.c` en dérivent, à garder en tête si le dépôt devient
public). Demandé par moi pour la fiabilité éprouvée de MeatPi. Copie de référence du code : `~/.cache/voiture-ecu/references/`
(**pas** dans `third_party/`, que le build prend entier comme composants ESP-IDF).

## Ce que fait la carte

- Tension batterie lue toutes les 3 s : GPIO4 (ADC1 canal 3, 6 dB, 8 lectures calibrées), × 11 + 0,1 V, arrondie au
  dixième (`ts_battery_mv`).
- **Sous 13,1 V pendant 5 min** (réglages d'usine de MeatPi, réveil codé à seuil + 0,1 V) : le mode en cours s'arrête
  (enregistreur : capture fermée et écrite, CAN fermé, LED éteinte, Wi-Fi coupé, envoi en cours jusqu'à 60 s ; pont :
  tâches arrêtées, CAN fermé), transceiver en veille, puce OBD endormie, puis *light sleep* de 2 s en boucle.
- **Au-dessus de 13,2 V pendant 1 s** : redémarrage complet.
- Puce OBD relue à chaque sieste, comme MeatPi : trouvée éveillée (`VCHG WAKE` pourrait la réveiller au démarreur,
  *non essayé*), elle est rendormie, six fois de suite au plus.
- Écarts voulus à MeatPi : pas de veille tant qu'un ordinateur est branché sur l'USB ; après six essais sans effet, la
  puce est mise en reset et la carte continue de dormir (MeatPi redémarre).
- Règle en C pur testée sur l'hôte : `tripsleep.{h,c}` (machine d'états, conversion de tension, surveillance de la puce).

Seuil sans risque en roulant (*vérifié le 11/11 sur les sessions du 07 au 09/11, PID 0x42, ~50 min de conduite*) :
moteur tournant, jamais plus de 19 s sous 13,1 V (juste après un démarrage), médiane 14,56 V en roulant.

## Broche d'état de la puce OBD (GPIO7) : 0 = en marche, 1 = endormie

Le commentaire de `hw_config.h` de wican-fw dit l'inverse (« High = Active, Low = Sleep ») ; son code non : `elm327.h`
pose `ELM327_READY = 0` et `ELM327_SLEEP = 1`, `elm327_chip_get_status()` rend le niveau de la broche, et sa veille
rendort la puce quand elle lit 0. **`auto-15` suivait le commentaire** : la puce endormie (broche à 1, 550 ms après
`STSLEEP0`) passait pour « réveillée d'elle-même » et était remise en reset pour toute la veille. C'était le seul écart
avec MeatPi ; corrigé en `auto-16`.

*Vérifié le 11/11 (`XO`, `auto-16`, voiture, 12,8 V, contact coupé)* :

- Sortie du reset : 0 tant que NRST la tient, 1 de 19 à 285 ms (démarrage de la puce), puis 0 : en marche, répond à `ATI`.
- `STSLEEP0` → `OK`, broche à 1 après 550 ms, toujours à 1 après 5 s ; `ATI` sans réponse et sans effet sur la broche
  (`UART_WAKE` est coupé). Second endormissement, POWER DOWN (GPIO9) déjà tenu à 0 : 510 ms.
- GPIO9 laissé à 1 (essais `XT` et `XA1` d'`auto-15`) : endormie en 2 110 ms au lieu de 550 ; avec un `ATI` à 300 ms
  et à 1 s, encore en marche à 3 s.
- Puce : **MIC3624 V2.3.24**, UART1 à 2 Mbit/s (TX GPIO16, RX GPIO15), `VTPPSWS` = `10` (ce qu'impose wican-fw).
  `STSLCS`, réglage d'usine laissé tel quel : `CTRL MODE: NATIVE`, `PWR_CTRL: LOW PWR = LOW`, `UART_SLEEP: OFF`,
  `UART_WAKE: OFF`, `EXT_INPUT: LOW = SLEEP`, `EXT_SLEEP: OFF`, `EXT_WAKE: OFF`, `VL_SLEEP: OFF`, `VL_WAKE: OFF`,
  `VCHG WAKE: ON, -!2.50V IN 10 ms`. Réveil : impulsion de reset (*vérifié*) ; variation de tension (*lecture de
  `STSLCS`, non essayé*).

*Réfuté le 11/11 (par ce qui précède)* : « la puce ne reste pas endormie, « prête » remonte à 560 ms, cause non
trouvée ». Les essais de la matinée (VCHG WAKE coupé, tirages, Wi-Fi, broches comme wican-fw, gel des broches)
cherchaient la cause d'un réveil qui n'existait pas ; leurs commandes `XT`, `XA`, `XH` sont retirées. « Sous wican-fw,
« prête » reste à 0 » est faux aussi : l'absence de redémarrage en 3,5 min montre qu'il lisait 1, comme nous.

**Veille complète** (*vérifié le 11/11*, `auto-16`, laptop branché, `XS` à 11:35:44, moteur démarré ~95 s après) :
`XV` au retour → `enter 12800 wake 14500 naps 46 forced 1 reason 1 obd 1 asleep-ms 560 resleeps 0 woke-nap 0`. La puce
est restée endormie pendant les 46 siestes (relue à chacune, light sleep compris), aucun nouvel essai ; pont revenu à
11:37:22. Le démarreur ne l'a pas fait trouver éveillée (une sieste en attente de réveil n'est pas relue).

**Déclenchement naturel** (*vérifié le 11/11*, `auto-16`, USB débranché et moteur coupé vers 11:38, moteur redémarré
et USB rebranché à 11:48) : `enter 12800 wake 14000 naps 163 forced 0 reason 1 obd 1 asleep-ms 560 resleeps 1 woke-nap
159`. Veille prise seule, ~6 min de siestes, réveil à 14,0 V. La puce a été trouvée éveillée à la sieste 159, ~9 s avant
le redémarrage, et rendormie du premier coup : la surveillance reprise de MeatPi sert. Cause du réveil *non établie*
(`VCHG WAKE` au contact ou au démarreur, *hypothèse*).

**Démarrage manqué au réveil** (*vu le 11/11*, `auto-17`) : WiCAN en veille depuis ~12:01, moteur démarré vers 12:06 ; la
capture commence à 12:06:30 au ralenti déjà stable (801 tr/min) : le démarreur et les premières secondes manquent
(redémarrage complet après 1 s au-dessus de 13,2 V, puis le démarrage du firmware). Durée perdue non mesurée.
Revu l'après-midi (`direct-essais.md`), si ces démarrages sont des réveils (*non distingué* d'un rebranchement) :
à 14:46, première valeur à 1 091 tr/min qui redescend (démarrage juste capté) ; à 16:14, 803 tr/min stables
(manqué), carte démarrée à 16:14:24, capture ouverte 2 s après.

## Commandes de service (canal fermé)

| Commande | Effet |
|---|---|
| `XV` | `XV <mV> <état>` puis le bilan de la veille précédente (RTC, survit au redémarrage) : tension d'entrée et de réveil, siestes, forcée ou non, raison, `obd` (1 endormie au dernier contrôle, 0 éveillée, 2 abandon → reset), `asleep-ms` (délai du premier endormissement, -1 : raté), `resleeps` (endormissements refaits), `woke-nap` (première sieste où elle était éveillée) |
| `XS` | Veille tout de suite, même laptop branché (essais) ; sans effet au-dessus de 13,2 V. **L'USB tombe, seul un démarrage du moteur (ou un débranchement) la réveille** |
| `XO` | Sonde de la puce OBD, ~10 s, rien sur le CAN : broche d'état à la sortie du reset, bannière, `ATI`, `VTVERS`, `STSLCS`, puis la séquence de veille carte éveillée (endormissement, état 5 s après, `ATI`, second endormissement) et retour en reset |

## Vérifié le 11/11 en `auto-15` (voiture, laptop branché, veille forcée par `XS`)

- Tension lue : 12,2 à 13,1 V moteur coupé, 14,4 à 14,7 V moteur tournant (cohérent avec le PID 0x42 des sessions).
- *Light sleep* réel : 27, 48 et 44 siestes en 60, 109 et ~95 s (≈ 2,2 s chacune). Réveil sur la tension au démarrage du
  moteur, pont revenu, `XI` et `XV` répondent. ~4 s entre le démarrage et le pont.
- Côté ESP32, mêmes options de veille que MeatPi (*comparé le 11/11*, son `sdkconfig` du Pro contre le nôtre) : coupure
  du CPU en light sleep, correctifs de fuite flash et PSRAM, horloge RTC interne, pas de veille automatique (`PM_ENABLE`).
  LED : même traitement que lui (AW2023 laissé actif, PWM à 0, *code comparé le 11/11*).
- Retour de wican-fw à dCipher : USB natif muet pendant sa veille, flash de secours par le CH342F coupé à
  921 600 bit/s, repris par `esptool` à 460 800 bit/s avec reset automatique (`--before default-reset`). Journaux de
  wican-fw coupés en usine (`ESP_LOG_NONE`), seuls ses `printf` sortent, sur l'USB natif.
- Laptop branché pendant la veille : l'USB peut se ré-énumérer plusieurs fois (vu à 10:07:44-46).

## Non vérifié

- **Consommation** en veille : rien de mesuré, ni en `auto-15` (puce en reset) ni en `auto-16` (puce endormie). MeatPi
  annonce < 1 mA (doc commune à tous les WiCAN ; 2,8 mA selon CNX, modèle inconnu). Mesure : rallonge OBD avec la
  broche 16 accessible et multimètre en série.
- Garde contre une veille pendant un envoi au NAS : écrite, pas éprouvée.
