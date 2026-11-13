# LED d'état

Savoir d'un coup d'œil ce que fait la carte, dans les deux modes.

## WiCAN Pro (LED RGB)

| LED | La carte… |
|---|---|
| Éteinte | dort (ou n'est pas alimentée) ; aussi les ~3 à 5 s du démarrage |
| Bleu, éclat toutes les 2 s | pont slcan (ordinateur branché), canal fermé |
| Bleu fixe | pont slcan, canal ouvert |
| Vert, éclat toutes les 2 s | enregistreur éveillé, pas de capture en cours |
| Vert fixe | capture en cours, gardée dans le journal |
| Cyan fixe | capture en cours, envoyée en direct |
| Jaune, clignote lentement | cherche un réseau, des captures attendent |
| Jaune, clignote vite (5 Hz) | connexion, envoi des captures en attente |
| Blanc fixe 5 s | envoi terminé |
| Rouge, 3 impulsions | envoi échoué |
| Rouge, éclat ou fixe | journal indisponible : rien ne s'enregistre |

Éclat = éveillée au repos, fixe = au travail, éteinte = veille. Le réseau passe devant l'état de fond, sauf panne du
journal. Niveau 200 sur 255, celui de wican-fw.

Jaune/vert et blanc/cyan sont des paires faciles à confondre derrière le diffuseur : le rythme les distingue (5 Hz =
envoi, fixe 5 s = fini). Sans réglage réseau (NVS vide), la tâche réseau ne cherche jamais (`tn_scan_due`) et la LED ne
passe jamais au jaune.

## Waveshare (une LED verte)

Motifs réseau seuls (lente = recherche, rapide = envoi, éclat par seconde = direct, fixe 5 s = fini, 3 impulsions =
échec), jamais en mode pont (`autonome.md`).

## Code

- Règle en C pur, testée sur l'hôte : `tn_led_rgb` (`components/tripcore/tripnet.c`, tableau ci-dessus dans `tripnet.h`).
- `main/status_led.{h,c}` : l'état courant et la tâche (25 ms). Alimenté par `main.c` (canal ouvert), `auto_mode.c`
  (capture, réseau, panne du journal). Éteinte et arrêtée avant la veille (`status_led_park`).
- `board_led_rgb` (`main/board.c`) : trois PWM de l'AW2023, initialisés comme wican-fw, écrits seulement aux changements.
