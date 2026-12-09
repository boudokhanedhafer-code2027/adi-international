# V8.79 — Dossier de vérification terrain

Ce dossier reprend les 11 candidats de l'artefact V8.78 sans recalculer ni déplacer leurs coordonnées. Il prépare le travail de l'équipe terrain; il ne constitue pas un rapport de visite.

## Qualification

**Anomalie radar Sentinel-1 — à vérifier sur le terrain.** Les valeurs VV/VH sont des changements de rétrodiffusion entre les acquisitions A et B, pas une identification de fuite, de métal, de vanne, de conduite ou de caniveau.

- Acquisition A : 2026-12-05 06:02:35 UTC
- Acquisition B : 2026-11-23 06:02:35 UTC
- 11 points provisoires issus du raster; aucun relevé indépendant GPS.
- 0 fuite confirmée; causes non évaluées; pourcentages de confiance non calculés.

## Séquence de vérification

1. Repérer le point avec son identifiant; conserver les coordonnées sources comme référence provisoire.
2. Documenter le contexte de surface et les conditions météo/pluie récentes.
3. Consulter les plans de réseaux autorisés, regards, vannes, caniveaux et historiques de travaux.
4. Faire les observations et mesures adaptées par l'équipe compétente; consigner instrument, méthode, étalonnage et précision.
5. Ne changer le statut qu'avec une preuve indépendante traçable. Sans preuve, conserver `NOT_ASSESSED` / `NOT_CONFIRMED`.

## Données attendues par point

Le fichier JSON associe à chaque identifiant les coordonnées provisoires, dates et identifiants d'acquisition, deltas VV/VH, puis un formulaire de relevé terrain vide. Les champs de relevé sont intentionnellement vides : aucune visite terrain n'a été réalisée dans cette tâche.


## Carte géographique V8.80

Une carte interactive et les exports GeoJSON, KML et GPX sont générés automatiquement par `build_visit_map.py` pour préparer les visites des 11 points. La numérotation propose un ordre de proximité à vol d'oiseau depuis le centre de référence d'Abobo; elle ne calcule pas un trajet routier. Les coordonnées restent provisoires et non certifiées.
