# ADI WATER LEAK FINDER — V8.86 PWA personnelle

Cette branche ajoute un lanceur PWA installable autour du tableau de bord autonome V8.85.

## Installation Android
1. Servir ce dossier depuis une origine HTTPS (la PWA ne s'installe pas depuis `file://` ou un lien GitHub Raw).
2. Ouvrir l'URL HTTPS du dossier dans Chrome sur Android.
3. Ouvrir le menu Chrome puis choisir **Installer l'application** ou **Ajouter à l'écran d'accueil**.
4. Lancer l'icône ADI WATER LEAK FINDER.

## Limites
- Cette version est une application web installable, pas un APK natif.
- Le tableau de bord intégré conserve les comptes rendus dans le stockage local du navigateur. Export JSON conseillé pour sauvegarde/transfert.
- La carte et les tuiles OpenStreetMap nécessitent une connexion Internet; le service worker conserve seulement l'enveloppe et le document HTML de l'application.
- L'installation et la compatibilité réelle doivent encore être vérifiées sur le téléphone cible.
- Les points sont des anomalies radar à vérifier, leurs coordonnées restent provisoires; aucune fuite ni cause n'est confirmée.

## Sécurité du dépôt
Branche isolée `water-leak-v886-personal-pwa`. Aucun changement sur `main`, aucun déploiement, aucune publication de production et aucune modification de l'application commerce ADI INTERNATIONAL.
