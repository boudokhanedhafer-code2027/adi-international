# ADI WATER LEAK FINDER — V8.84

V8.84 étend l'application indépendante V8.83 avec un échange contrôlé de comptes rendus terrain par fichiers JSON.

## Flux
1. Une équipe saisit un compte rendu local et exporte un JSON.
2. Un autre poste importe ce JSON dans V8.84.
3. L'import vérifie la version, l'identifiant du candidat, le statut, la date, les coordonnées mesurées et l'identifiant du compte rendu.
4. Les doublons identiques sont ignorés. Un identifiant déjà présent avec un contenu différent est traité comme conflit et n'écrase pas l'existant.
5. Les comptes rendus sont visibles dans la fiche du candidat et dans le statut de la liste.

## Limites et garde-fous
- C'est un échange de fichiers, PAS une synchronisation automatique ni une base partagée. Les données restent en mémoire dans la page jusqu'à export.
- Aucun compte rendu ne modifie les coordonnées raster d'origine.
- L'import rejette les fichiers qui déclarent `gps_certified=true` ou `leak_confirmed=true`; il ne certifie aucun point et ne confirme aucune fuite.
- Les statuts de confirmation sont libellés « Confirmation externe à examiner » et ne modifient jamais l'indicateur global de fuite confirmée.
- Les positions d'origine restent provisoires, GPS non certifié; les anomalies Sentinel-1 ne prouvent ni conduite, ni vanne, ni fuite.
- Le fond OpenStreetMap et Leaflet nécessitent Internet.
- Aucun service backend, authentification, stockage distant ou chiffrement n'est implémenté.
- Le dossier V6.0 `water-leak-finder/`, les fichiers commerciaux ADI INTERNATIONAL et `main` ne sont pas ciblés.

## Test
Le workflow `.github/workflows/water-leak-v883-responsive.yml` est réutilisé sur cette branche et couvre ordinateur, mobile, import valide, doublons et rejet de données non fiables. Il ne publie rien.