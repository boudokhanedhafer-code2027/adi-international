# ADI WATER LEAK FINDER — Cloudflare Pages preview

Cette copie est isolée dans `cloudflare-preview/` et ne modifie ni le site commercial, ni la version Netlify en production.

## Déploiement de prévisualisation

Dans Cloudflare Pages, connecter le dépôt GitHub `boudokhanedhafer-code2027/adi-international`, sélectionner la branche `cloudflare-pages-preview`, définir le répertoire racine / répertoire de sortie sur `cloudflare-preview`, sans commande de build. Les Pages Functions sont dans `cloudflare-preview/functions/api/` et exposent :

- `POST /api/landsat-search` : recherche STAC dans la collection `landsat-c2-l2` de Microsoft Planetary Computer.
- `POST /api/landsat-sign` : signature SAS temporaire en lecture seule des quatre bandes requises.
- `HEAD /api/landsat-asset?url=...` et `GET` avec en-tête Range : relais limité aux GeoTIFF signés hébergés sur Azure Blob.

## Accès aux données Landsat

La prévisualisation V6.1 utilise le catalogue public Microsoft Planetary Computer au lieu du relais de fichiers USGS qui renvoyait des pages HTML/HTTP 200 au lieu de plages GeoTIFF HTTP 206. Le service de signature Microsoft délivre des URL SAS temporaires en lecture seule ; aucun identifiant ni token USGS n'est stocké dans le dépôt. Les données sont annoncées comme gratuites, avec des limites de service et des conditions d'utilisation à respecter. La signature est renouvelée lorsque l'utilisateur examine à nouveau une scène.

Les URL signées sont limitées au compte `landsateuwest.blob.core.windows.net`, au conteneur `landsat-c2` et au chemin des GeoTIFF Landsat Collection 2 Level-2. Le relais vérifie la signature TIFF et chaque `Content-Range` avant de transmettre des octets au navigateur.

## Vérifications et limites

- La version Netlify reste inchangée ; ne pas basculer le domaine principal.
- Le code est une adaptation initiale des fonctions Netlify vers l'API Cloudflare Pages Functions. Il doit être déployé et testé sur une URL de prévisualisation avant toute migration.
- Aucun résultat de pixels n'est considéré comme validé tant qu'une lecture GeoTIFF réussie ne l'a pas confirmé.
- Les 100 lignes V5.7 sont des données de démonstration. NDVI/NDMI décrivent la surface et ne prouvent pas une fuite souterraine.
- Aucun secret, achat ou abonnement n'est ajouté.
