# LED d'état

Savoir d'un coup d'œil où en sont les données et ce que fait la carte. La couleur dit où en sont les données, le rythme
ce que fait la carte.

## WiCAN Pro (LED RGB)

| Couleur | Les données… |
|---|---|
| Bleu fixe | pont slcan (ordinateur branché) : pas d'enregistreur |
| Vert | tout est sur le NAS (rien en attente, ou envoi au fil de l'eau pendant une capture) ; aussi sans réglage réseau |
| Magenta | des données attendent le NAS |
| Rouge fixe | archive indisponible (ni microSD ni mémoire interne) : rien ne s'enregistre |

| Rythme (vert, magenta) | La carte… |
|---|---|
| Fixe | capture en cours |
| Éclat de 100 ms toutes les 2 s | éveillée, pas de capture |
| Clignote vite (5 Hz, magenta seulement) | connectée, envoie son retard au NAS |
| Éteinte | dort (ou n'est pas alimentée) ; aussi les ~3 à 5 s du démarrage |

Un trajet sans réseau : vert fixe ou magenta fixe pendant la capture, magenta en éclats une fois le moteur coupé, puis
5 Hz au retour à portée, et vert en éclats quand tout est passé. Un envoi raté ne s'affiche pas (la carte réessaie à la
recherche suivante) : `last_error` dans l'état reçu par le NAS. Niveau 200 sur 255, celui de wican-fw.

Pas de jaune, de cyan ni de blanc : paires faciles à confondre avec le vert derrière le diffuseur. Bleu et magenta se
ressemblent un peu, mais le bleu n'apparaît qu'ordinateur branché.

## Waveshare (une LED verte)

Le même rythme, sans la couleur : fixe = capture, éclat toutes les 2 s = éveillée, 5 Hz = envoi du retard, fixe aussi
pour une archive indisponible. Éteinte en mode pont (`autonome.md`).

## Code

- Règle en C pur, testée sur l'hôte : `tn_led_rgb` (`components/tripcore/tripnet.c`, tableau dans `tripnet.h`).
- `main/status_led.{h,c}` : l'état courant et la tâche (25 ms). Alimenté par `auto_mode.c` : capture, panne de
  l'archive, et où en sont les données (`status_led_net` : `TN_LED_SYNCED`, `TN_LED_WAITING`, `TN_LED_SENDING`, posé
  par la tâche réseau à chaque tour et pendant l'envoi). Éteinte et arrêtée avant la veille (`status_led_park`).
- `board_led_rgb` (`main/board.c`) : trois PWM de l'AW2023, initialisés comme wican-fw, écrits seulement aux changements.
