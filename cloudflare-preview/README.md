# ADI WATER LEAK FINDER — déploiement Cloudflare isolé

## Séparation des projets

- ADI INTERNATIONAL reste sur la branche `main` et conserve son hébergement actuel.
- WATER LEAK FINDER est isolé dans le dossier `cloudflare-preview/` et la branche `cloudflare-water-leak-safety`.
- Ne pas connecter le Worker de production ADI INTERNATIONAL à ce dossier.
- Ne pas remplacer ni modifier le site Netlify d'ADI INTERNATIONAL.

## Déploiement recommandé

Ce projet utilise les conventions **Cloudflare Pages Functions** (`functions/api/`). Il doit être créé comme un **nouveau projet Cloudflare Pages**, distinct du Worker `adi-water-leak-finder` actuellement configuré en assets statiques.

Dans Cloudflare :
1. Workers & Pages → Create application → Pages → Connect to Git.
2. Sélectionner le dépôt `boudokhanedhafer-code2027/adi-international`.
3. Choisir la branche `cloudflare-water-leak-safety`.
4. Définir le répertoire racine sur `cloudflare-preview`.
5. Laisser la commande de build vide et définir le répertoire de sortie sur `.` si Cloudflare demande un répertoire de sortie.
6. Créer un nouveau projet Pages avec un nom distinct, par exemple `adi-water-leak-finder-pages`.

Ne pas modifier le projet Worker existant pendant cette création. Le nouveau projet Pages recevra sa propre URL `*.pages.dev`.

## API

- `POST /api/landsat-search` : recherche STAC dans Landsat Collection 2 Level-2 via Microsoft Planetary Computer.
- `POST /api/landsat-sign` : signature temporaire en lecture seule des cinq ressources nécessaires.
- `HEAD /api/landsat-asset?url=...` et `GET` avec en-tête Range : relais limité aux GeoTIFF signés hébergés sur Azure Blob.

## Données et limites

La recherche utilise le catalogue public Microsoft Planetary Computer. Les URL SAS sont temporaires et en lecture seule. Aucun secret USGS, achat ou abonnement n'est ajouté au dépôt.

Les 100 lignes V5.7 sont des données de démonstration, pas des observations satellite. NDVI/NDMI décrivent la surface et ne prouvent pas une fuite souterraine. Une lecture GeoTIFF réussie et une validation de terrain restent nécessaires avant toute conclusion.

## Règle de sécurité de déploiement

Le Worker de production actuellement relié à la mauvaise racine peut continuer d'afficher ADI INTERNATIONAL. Ne pas le redéployer. Créer le nouveau projet Pages séparément, vérifier son URL et ses API, puis seulement envisager de désactiver l'ancien Worker WATER LEAK FINDER après confirmation explicite.

## Vérification du déploiement Pages

Tout commit de cette branche doit déclencher un déploiement de production dans le projet Pages `adi-water-leak-finder-pages`. Vérifier que le déploiement indique bien la branche `cloudflare-water-leak-safety` avant de tester le site et ses API.
