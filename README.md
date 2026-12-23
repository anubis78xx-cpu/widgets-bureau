# Widgets Bureau

Des widgets pour le bureau Windows, avec un centre de contrôle pour les allumer, les régler et les lancer au démarrage. Les couleurs suivent le fond d'écran.

## Les widgets

| Widget | Ce qu'il fait |
|---|---|
| Bulle | Pilule en haut de l'écran : heure et date, ou pochette et onde pendant la musique. Pages Lecteur, Calendrier, Météo (Open-Meteo), Minuteur, Contrôles (volume, luminosité, Wi-Fi, Bluetooth, capture), Claude (activité de Claude Code, avec `ile/claude_hook.py`), et les cartes d'infos que vous y placez. |
| Moniteur | Processeur, mémoire, carte graphique et réseau en direct, bouton « Optimiser ». |
| Disques | Un rang par disque (SSD, HDD, USB), place utilisée, vitesse de lecture et d'écriture, éjection des clés USB. |
| Barre | Barre des tâches masquée quand une fenêtre est agrandie, volume à la molette sur la barre, titres de l'Explorateur raccourcis. |
| Alt+Tab | Sélecteur de fenêtres avec aperçus en direct. |
| Dock | Lanceur rapide sur le bord de l'écran : glissez-y un raccourci, un programme ou un dossier. |
| Barre flottante | Remplace la barre des tâches par un petit panneau en bas de l'écran. Windows + Échap revient à celle de Windows. |
| Ma journée | Les rendez-vous du jour dans Outlook. |
| Mails non lus | Les mails non lus de chaque boîte Outlook. |
| Réseau | Débit, ping, VPN allumé ou non, adresse publique et sa ville. |
| Mises à jour | Les logiciels qui ont une mise à jour winget, installée en un clic. |
| Pense-bête | Une note tapée sur le bureau, enregistrée toute seule. |

## Installer

Téléchargez `WidgetsBureau.exe` dans la page **Releases**, lancez-le : il propose de s'installer et ouvre le centre de contrôle.

## Lancer depuis le code

Windows 10 ou 11, Python 3.10 ou plus récent.

```
pip install psutil pywin32 pillow winrt-runtime winrt-Windows.Media.Control winrt-Windows.Storage.Streams winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Devices.Radios pycaw comtypes
python app/widgets_bureau.py
```

Construire l'exe : `python app/build_exe.py` (PyInstaller).

Ma journée et Mails non lus demandent Outlook classique. La ville de la météo se règle dans le centre (Réglages).

## Licence

MIT, voir `LICENSE`.
