# Essais sur le vrai bus : direct, ou envoi au retour

Suite de `direct-hotspot.md` (conception, essais au banc du 09/11), séparée le 11/11 pour la taille.

## 11/11/2026 : WiCAN Pro, trajet réel, partage iPhone (*vérifié le 11/11*)

Firmware `auto-17-wican`, NVS provisionnée à 14:09 (`POLL=1`). Laptop sur le même partage pour suivre le NAS par
Tailscale, sans câble USB vers le WiCAN (sinon il passe en pont).

- **Réinscription Tailscale** : WiCAN rebranché sur l'OBD à 14:28:25, contact coupé. Le provisionnement avait effacé
  l'identité MicroLink : nouveau nœud `dcipher-board` (100.76.16.93) avec `TS_AUTHKEY`, sans approbation à donner. Clé
  donc réutilisable et pré-approuvée. État reçu par le NAS à 14:28:41 depuis 100.76.16.93, RSSI −41 dBm.
- **Démarrage capté** : moteur démarré à 14:29:58, WiCAN déjà éveillé : 342 puis 981 tr/min dans les premiers
  échantillons (comparer `veille.md`, démarrage manqué au réveil). Trajet `20261111T132958Z` ouvert sur le NAS dans la
  seconde, capture `765222592-3` en direct, 10 à 14 Ko par 30 s (~400 o/s).
- **Trajet** : 6 min 15, 1,5 km, 45 km/h au plus, eau 33 → 62 °C. 18 911 échantillons, aucun trou de plus de 2 s.
  Signaux interrogés présents : suralimentation et consigne, charge, débit d'air, rail, quantité injectée, couple,
  huile, suie.
- **Interrogation** : 6 445 requêtes, 6 435 réponses, 10 sans réponse, toutes dans la première minute (PID `0x5E` et
  `0x2F` écartés par le NAS, événements `signal_dropped`). **`rx_dropped` 0 et `bus_off` 0** sur tout le trajet : pas
  de perte de trames pendant l'envoi sur le vrai bus.
- **Fin** : moteur coupé à 14:36:11, interrogation arrêtée. Trajet fermé par le NAS à 14:38:24 (2 min sans régime). Bus
  actif jusqu'à ~14:40:20, capture fermée, envoi complet confirmé à 14:40:51 (`uploads_ok 1`, `pending 0`, capture
  `complete: true`).
- Vu du laptop, la liaison Tailscale vers le WiCAN alterne entre direct et relais de Paris à peu près chaque minute,
  sans effet sur l'envoi. LED non observée (au volant).

**Non vérifié** : long trajet, changement de cellule, partage sans laptop connecté (un client garde le partage actif),
iPhone écran verrouillé ; réponse de l'iPhone à une recherche générale (retours d'utilisateurs : il peut ne répondre
qu'à une demande qui le nomme, d'où la seconde recherche par son nom dans `scan_best`, `auto_mode.c`).

## 11/11/2026 après-midi : deux trajets sans réseau, envoyés au retour (*vérifié le 11/11*)

Même firmware, même NVS (`POLL=1`), sans laptop. « Tout s'est bien passé » d'après moi ; vérifié sur le NAS (dates de
création des fichiers reçus, bases des deux trajets, `device.json`). **Aucune connexion pendant les trajets** : rien en
direct, tout gardé dans le journal puis envoyé par le Wi-Fi de la maison à l'arrivée. Partage iPhone allumé ou non :
*non relevé*.

| | `20261111T134623Z` | `20261111T151426Z` |
|---|---|---|
| Capture, datation | `2111338008-4`, par le compteur de minutes `350` (aucune heure reçue dans ce démarrage) | `524169796-5`, par l'heure du NAS reçue à 16:28 |
| Heures | 14:46:23 → 14:55:10 (8 min 47) | 16:14:26 → 16:28:55 (14 min 29) |
| Distance, vitesse max. | 6,9 km, 92 km/h | 7,3 km, 83 km/h |
| Eau | 56 → 81 °C | 49 → 81 °C |
| Échantillons | 28 598, aucun trou de plus de 2 s | 45 210, aucun trou de plus de 2 s |
| Premier régime capté | 1 091 tr/min, qui redescend : démarrage juste capté | 803 tr/min stable : démarrage manqué (`veille.md`) |

- **Envoi** : Wi-Fi de la maison rejoint à 16:28:18 (RSSI −80 dBm), moteur encore tournant. Capture 4 envoyée d'un bloc
  depuis le journal (226 Ko, reçue à 16:28:18) ; capture 5 ouverte sur le NAS à 16:28:19 et rattrapée en direct jusqu'à
  sa fermeture, à 16:33:00 (`complete: true`). Trajet 5 fermé par le NAS à 16:31:48. Fin : `uploads_ok 2`,
  `uploads_failed 0`, `pending 0`.
- **Démarrage du trajet 5** (seul état reçu) : 14 971 requêtes, 14 961 réponses, 10 sans réponse ; `rx_dropped`,
  `bus_off`, `overwritten`, `write_errors` à 0. PID `0x5E` et `0x2F` écartés dans la première minute des deux trajets,
  comme le matin. Le démarrage du trajet 4 ne s'est jamais connecté : aucun état reçu pour lui.
- Un démarrage de la carte par trajet (765222592, 2111338008, 524169796) : veille puis réveil, ou débranchement, *non
  distingué*. Trajet 5 : carte démarrée à 16:14:24 (d'après `uptime_ms`), capture ouverte 2 s après.
- PID `0x5C` lu sur les deux trajets : il suit l'eau (`../../signaux.md`). LED *non relevée*.

## 11/11/2026 18:46 : trajet coupé en deux par le NAS (*vérifié le 11/11*, défaut ouvert)

Premier trajet de la carte aux définitions `2026-11-11.1` (capture `323946151-7`), une seule conduite de 18:46:42 à
18:50:49. Le NAS en a fait deux trajets, `20261111T174642Z` (jusqu'à 18:47:20,719, en accélération à 18 km/h) et
`20261111T174720Z` (dès 18:47:20,765). Capture saine : heure toujours croissante, aucun trou de plus d'1 s, aucun
événement à 18:47:20.

- Dates de création sur le NAS : trajet 1 ouvert à 18:46:43, **fermé à 18:49:58** ; trajet 2 ouvert à **18:50:16**,
  avec des données datées de 18:47:20. Le direct s'est donc arrêté ~2 min 50 (dernière réception vers 18:47:28) puis
  la carte a repris à son dernier offset confirmé.
- Côté NAS, `settle()` ferme un trajet après `SETTLE_SECONDS` = 150 s sans rien recevoir (`core/captures.py`), règle
  faite pour une carte qui perd le courant. Le cutter repart alors hors trajet : la suite de la même capture ouvre un
  nouveau trajet.
- Cause de la pause : *hypothèse*, passage du Wi-Fi de la maison au partage iPhone en quittant la maison (le NAS voit
  la carte par 192.168.1.119 et par 100.76.16.93 ; pas de journal de la carte pour le prouver).

**Corrigé le 11/11** (recollage, choix de moi) : `settle()` garde le trajet qu'il ferme ; si la même capture reprend
et que son premier enregistrement tombe moins de `CUT_AFTER_S` après le dernier régime, le trajet est rouvert sous le
même identifiant, réécrit depuis ses captures, puis republié entier (`_continue_settled`, `core/captures.py`). Tests :
reprise en direct, fin envoyée d'un bloc, morceau sans trame entière, redémarrage du service, trajet à cheval sur
deux captures, et nouvel arrêt du moteur (autre trajet, le premier n'est pas republié). *Vérifié* : les cinq tests de
recollage échouent sur le code d'avant. Redémarrage du service pendant la pause : même recollage (trajet repris déjà
publié, capture pas finie) ; avant, la suite n'entrait dans aucun trajet (*vu le 11/11 par un essai*).
Le laptop garde la version déjà rapatriée d'un trajet recollé ensuite : la synchro signale le conflit sans rien toucher.

**Déployé sur le NAS le 11/11 à 19:13** (`cab08be`). Trajet du jour réparé à la main (*vérifié le 11/11*) : reconstruit
depuis la capture `323946151-7` par le même code, un seul trajet `20261111T174642Z` (18:46:42 → 18:50:49, 18 535
échantillons, 13 474 trames, autant que les deux morceaux réunis). Morceaux et manifeste du second mis de côté, pas
effacés : `data/remplaces/2026-11-11-recollage/` sur le NAS, `~/.local/share/voiture-ecu/remplaces/` sur le laptop.
Même empreinte SHA-256 du `.bin` des deux côtés, synchro sans conflit.

## Suivre un essai depuis le laptop

- Sur le NAS, sans sudo : `ss -tn "( sport = :30131 )"` donne l'adresse de la carte. 100.x = par Tailscale (partage),
  192.168.1.x = Wi-Fi de la maison (le 11/11 : 192.168.1.119, `espressif.lan`).
- `data/status/device.json` (état toutes les 30 s : trames, `rx_dropped`, `bus_off`, `poll`, `pending`, envois),
  taille de `data/captures/<boot>-<n>.bin` (direct), `data/captures/trips/*.json` (`done`).
- Côté laptop : `tailscale status`, nœud `dcipher-board`. Laptop maintenu éveillé par
  `systemd-inhibit --what=sleep:idle:handle-lid-switch`.
