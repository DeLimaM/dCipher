# Veille du WiCAN Pro

Portage de la veille de wican-fw **v4.52p** (`main/sleep_mode.c` et `main/elm327.c`, © 2022 Meatpi Electronics,
**GPL-3.0** : `main/sleep_mode.c` et `components/tripcore/tripsleep.c` en dérivent). Copie de référence du code de
wican-fw : `~/.cache/voiture-ecu/references/` (**pas** dans `third_party/`, que le build prend entier comme composants
ESP-IDF). La Waveshare n'a pas de veille (`BOARD_HAS_SLEEP 0`).

## Ce que fait la carte

- Tension batterie lue toutes les 3 s : GPIO4 (ADC1 canal 3, 6 dB, 8 lectures calibrées), × 11 + 0,1 V, arrondie au
  dixième (`ts_battery_mv`).
- **Sous 13,1 V pendant 5 min** (réglages d'usine de wican-fw, réveil codé à seuil + 0,1 V) : le mode en cours s'arrête
  (enregistreur : capture fermée et écrite, CAN fermé, LED éteinte, Wi-Fi coupé, envoi en cours jusqu'à 60 s ; pont :
  tâches arrêtées, CAN fermé), transceiver en veille, puce OBD endormie, puis *light sleep* de 2 s en boucle.
- **Au-dessus de 13,2 V pendant 1 s** : redémarrage complet. Le démarreur et les premières secondes de ralenti peuvent
  donc manquer à la capture qui suit un réveil.
- Puce OBD relue à chaque sieste, comme wican-fw : trouvée éveillée, elle est rendormie, six fois de suite au plus.
- Écarts voulus à wican-fw : pas de veille tant qu'un ordinateur est branché sur l'USB ; après six essais sans effet,
  la puce est mise en reset et la carte continue de dormir (wican-fw redémarre).
- Même côté ESP32 que wican-fw : coupure du CPU en light sleep, correctifs de fuite flash et PSRAM, horloge RTC
  interne, pas de veille automatique (`PM_ENABLE`). LED AW2023 laissée active, PWM à 0.
- Règle en C pur testée sur l'hôte : `tripsleep.{h,c}` (machine d'états, conversion de tension, surveillance de la puce).

## Broche d'état de la puce OBD (GPIO7) : 0 = en marche, 1 = endormie

Le commentaire de `hw_config.h` de wican-fw dit l'inverse (« High = Active, Low = Sleep ») ; son code non : `elm327.h`
pose `ELM327_READY = 0` et `ELM327_SLEEP = 1`, `elm327_chip_get_status()` rend le niveau de la broche, et sa veille
rendort la puce quand elle lit 0. dCipher suit le code.

- Sortie du reset : 0 tant que NRST la tient, 1 pendant le démarrage de la puce, puis 0 : en marche, répond à `ATI`.
- `STSLEEP0` → `OK`, broche à 1 environ 550 ms après ; endormie, la puce ne répond plus (`UART_WAKE` est coupé) et
  n'émet rien. POWER DOWN (GPIO9) est tenu à 0 pendant l'endormissement, comme wican-fw.
- Puce : **MIC3624**, UART1 à 2 Mbit/s (TX GPIO16, RX GPIO15), `VTPPSWS` = `10` (ce qu'impose wican-fw). Réglages de
  veille d'usine (`STSLCS`) laissés tels quels. Réveil : impulsion de reset.

## Commandes de service (canal fermé)

| Commande | Effet |
|---|---|
| `XV` | `XV <mV> <état>` puis le bilan de la veille précédente (RTC, survit au redémarrage) : tension d'entrée et de réveil, siestes, forcée ou non, raison, `obd` (1 endormie au dernier contrôle, 0 éveillée, 2 abandon → reset), `asleep-ms` (délai du premier endormissement, -1 : raté), `resleeps` (endormissements refaits), `woke-nap` (première sieste où elle était éveillée) |
| `XS` | Veille tout de suite, même laptop branché (essais) ; sans effet au-dessus de 13,2 V. **L'USB tombe, seul un démarrage du moteur (ou un débranchement) la réveille** |
| `XO` | Sonde de la puce OBD, ~10 s, rien sur le CAN : broche d'état à la sortie du reset, bannière, `ATI`, `VTVERS`, `STSLCS`, puis la séquence de veille carte éveillée (endormissement, état 5 s après, `ATI`, second endormissement) et retour en reset |

Laptop branché pendant la veille : l'USB peut se ré-énumérer plusieurs fois.
