# simpliK - assistant prix HDV Dofus

**V1**

Assistant passif pour l'HDV de Dofus : il lit le prix du lot sélectionné, en retire **1 kama**, l'affiche dans un panneau et le copie dans le presse-papier. Tu colles ensuite le prix toi-même.

Il **ne clique pas** dans le jeu, **n'envoie aucune touche**, **ne lit pas la mémoire** et **ne se connecte pas** au client. Il fait uniquement des captures d'écran et écrit dans le presse-papier.

![Panneau de contrôle](docs/overlay.png)

## Téléchargement

La version Windows prête à l'emploi est disponible dans les **releases GitHub** :

**https://github.com/Cafe-Soluble/simpliK/releases/latest**

Télécharge `SimpliK.exe`, place-le où tu veux et lance-le. L'exe crée `config.json` et `logs/` à côté de lui.

## Fonctionnalités

- Détection **au clic gauche**, sans hook souris.
- Lecture OCR rapide de la quantité et du prix du lot.
- **Prix proposé = prix HDV - 1 kama** (500 devient 499).
- Copie automatique du prix proposé dans le presse-papier.
- Panneau toujours visible, déplaçable, redimensionnable par les bords et les coins.
- Mode **icône flottante** quand l'app est arrêtée, avec déploiement en fondu.
- **Icône dans la zone de notification** Windows : ouvrir, réduire, quitter.
- Réglages intégrés : police, opacité, taille, en temps réel.
- Calibration assistée : screenshot du jeu, détection automatique des zones, ajustement à la souris, validation.
- Interface sombre, coins arrondis, icône de l'app.

## Prérequis

- Windows 10/11
- Dofus 3 en **fenêtré**
- HDV ouvert sur **Vente**, panneau entièrement visible
- Fenêtre Dofus assez grande pour afficher tout l'HDV
- Pour la version source uniquement : Python 3.10+ (testé avec 3.12)

## Installation depuis les sources

1. Double-clique sur `setup.bat`.
2. Double-clique sur **`SimpliK.vbs`** pour lancer sans console.
3. `run.bat` lance aussi l'app. `run.bat --debug` ouvre une console pour voir les logs.

## Intégration

`SimpliK.exe` est autonome : aucun installateur, aucune dépendance Python. Un autre programme peut le télécharger depuis la dernière release et le lancer directement.

Un script d'installation simple est fourni :

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

Il télécharge `SimpliK.exe` dans `%LOCALAPPDATA%\SimpliK` et le lance. L'app crée `config.json` et `logs/` **à côté de l'exe**. Place-la donc dans un dossier accessible en écriture, et non dans `Program Files` sans droits administrateur.

## Calibration

1. Ouvre Dofus et l'HDV sur **Vente**.
2. Clique sur **Calibrer**.
3. L'app prend un screenshot de la fenêtre du jeu et propose les zones : nom, quantité, prix x1, x10, x100, x1000.
4. Déplace ou redimensionne les zones si besoin. Décoche **Zone nom** si tu ne veux pas lire le nom.
5. Clique sur **Valider**.

Si une calibration existe déjà, l'app affiche d'abord les anciennes zones. Le bouton **Nouvelle calibration** relance une détection complète.

Les quatre zones de prix ont la même largeur et la même position horizontale, avec une marge à gauche pour les petits prix.

## Utilisation

1. Ouvre le panneau, puis clique sur **Démarrer**.
2. Sélectionne une ressource et la quantité.
3. Le **prix proposé** (prix HDV - 1 kama) est affiché et copié automatiquement. Colle-le avec **Ctrl+V**.
4. Clique sur **Arrêter** pour couper la détection. Le panneau se réduit en icône.
5. Le **×** quitte l'app, la flèche la masque dans la zone de notification.

Seules les quantités **1, 10, 100 et 1000** sont gérées.

## Réglages

![Réglages](docs/settings.png)

- **Police** : 100 à 250 %, appliquée en temps réel.
- **Opacité** : appliquée en temps réel.
- **Largeur / Hauteur** : taille du panneau en pixels.
- **Appliquer** : enregistre dans `config.json`.
- **Annuler** : restaure les réglages précédents.
- Les info-bulles suivent la taille de police.

## Configuration

| Champ | Défaut | Rôle |
|---|---|---|
| `undercut` | `1` | Kamas retirés au prix HDV. `1` = 1 kama en dessous (499 pour 500). |
| `auto_copy` | `true` | Copie automatique du prix dans le presse-papier. |
| `scan_interval` | `2.0` | Scan de secours en secondes. |
| `settle_seconds` | `0.9` | Durée maximale d'observation après un clic. |
| `ocr_threads` | `4` | Threads CPU de l'OCR. |
| `debug` | `false` | Sauvegarde les captures dans `debug/`. |
| `overlay_pos` | `null` | Position du panneau. |
| `compact_pos` | `null` | Position de l'icône réduite. |
| `overlay_size` | `null` | Taille du panneau. |
| `font_scale` | `null` | Échelle de police ; `null` = DPI Windows. |
| `overlay_alpha` | `0.95` | Opacité du panneau. |
| `calibration` | `null` | Zones calibrées. Géré par **Calibrer**. |

## Dépannage

- **Un « 8 » apparaît devant le prix, ou le prix est faux** : la zone de prix englobe probablement l'icône ou la colonne des lots. Relance **Calibrer**, clique sur **Nouvelle calibration**, vérifie que les quatre zones sont sur la colonne **Prix** à droite, puis valide.
- **« Fenêtre Dofus introuvable »** : le jeu est fermé ou minimisé. Restaure-le.
- **« En pause - clique dans Dofus »** : Dofus n'est pas la fenêtre active.
- **Logs** : `logs/session.log` pour le détail, `logs/prix.csv` pour l'historique.

## Fichiers

- `hdv_price.py` : panneau, détection au clic, copie, tray, logs.
- `dofus_hdv.py` : capture, calibration, détection des zones, OCR.
- `overlay.py` : panneau, mode icône, réglages, éditeur de calibration.
- `assets/icon.png`, `assets/icon.ico` : icône de l'app.
- `SimpliK.vbs` : lancement sans console.
- `install.ps1` : téléchargement de l'exe depuis la dernière release.
- `LICENSE` : licence MIT.
- `docs/` : captures du panneau et des réglages.
- `.github/workflows/build.yml` : build automatique de `SimpliK.exe` et publication des releases.
- `logs/session.log` : journal de la dernière session.
- `logs/prix.csv` : historique des prix copiés.

## Notes

- Outil tiers passif : aucun clic envoyé au jeu, aucune touche, aucune lecture mémoire, aucun échange réseau avec le client.
- À utiliser en connaissance de cause.
