# V8.13 — Protocole de relevé des GCP indépendants (Abobo)

## Objet et règle de validation

Ce protocole prépare le contrôle géométrique indépendant des deux scènes Sentinel-1 RTC utilisées par ADI WATER LEAK FINDER V8.13. Aucun GCP ne doit être inventé, interpolé depuis les images, copié d'un fond cartographique non vérifié ou remplacé par des points ORB/RANSAC.

Les GCP doivent être relevés par un géomètre ou une équipe de terrain qualifiée, avec autorisation d'accès au site et un équipement GNSS/topographique adapté. Ne pas effectuer de relevé seul ni pénétrer dans une zone privée, un chantier, une route ou une installation sans autorisation et encadrement appropriés.

## Référentiel à fournir

- CRS horizontal : EPSG:4326 (longitude/latitude) ou EPSG:32630 (UTM zone 30N). Déclarer explicitement le CRS réellement utilisé.
- Référentiel vertical : indiquer le datum vertical ou écrire `unknown`; ne pas mélanger altitude ellipsoïdale et altitude orthométrique.
- Mesures : coordonnées observées sur le terrain, date/heure UTC, méthode et appareil, précision estimée horizontale et verticale.
- Provenance : nom/fonction de l'équipe ou identifiant de campagne, méthode de contrôle qualité, nombre d'observations et éventuelle correction RTK/PPK.
- Indépendance : les points de contrôle ne doivent pas avoir servi à ajuster les images, la transformation ou le recalage. Séparer les GCP de contrôle des points de calage.

## Contenu GeoJSON attendu

Fichier à remettre : `tests/data/v813-independent-gcps.geojson`

Chaque entité doit être un `Feature` de type `Point`, avec des coordonnées dans l'ordre GeoJSON `[longitude, latitude]` si le CRS est EPSG:4326. Exemple de structure uniquement — valeurs fictives de démonstration interdites dans le fichier de production :

```json
{
  "type": "FeatureCollection",
  "name": "v813-independent-surveyed-gcps",
  "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
  "metadata": {
    "survey_date_utc": "À REMPLIR PAR L'ÉQUIPE",
    "horizontal_datum": "À DÉCLARER",
    "vertical_datum": "À DÉCLARER OU unknown",
    "survey_method": "GNSS RTK/PPK ou méthode topographique documentée",
    "independent_of_image_adjustment": true
  },
  "features": [
    {
      "type": "Feature",
      "id": "GCP-001",
      "properties": {
        "surveyed": true,
        "survey_date_utc": "À REMPLIR",
        "method": "À REMPLIR",
        "instrument": "À REMPLIR",
        "horizontal_accuracy_m": null,
        "vertical_accuracy_m": null,
        "independent_check": true,
        "notes": "Description stable et non ambiguë du point"
      },
      "geometry": {
        "type": "Point",
        "coordinates": [null, null]
      }
    }
  ]
}
```

**Ne pas utiliser cet exemple comme jeu de données** : les champs `null` et les mentions « À REMPLIR » doivent être remplacés uniquement par des mesures authentiques. Aucun point ne sera accepté si sa provenance, son CRS, sa date ou sa précision sont absents.

## Contrôles d'acceptation avant calcul

1. Vérifier que chaque point est situé dans l'emprise d'étude et correspond à un détail stable, clairement identifiable et mesurable.
2. Vérifier les doublons, les coordonnées hors plage, le CRS, l'ordre longitude/latitude et les unités.
3. Examiner les rapports de précision de l'instrument et la méthode de correction; conserver les fichiers bruts de campagne.
4. Réserver les GCP indépendants au contrôle final; ne pas les réutiliser pour ajuster la transformation.
5. Calculer les résidus X/Y, RMSE horizontal, médiane, P95 et biais par axe; rapporter les résultats séparément pour VV et VH.
6. Définir les seuils d'acceptation avant de consulter les résultats. En cas de points insuffisants ou de résidus non conformes, conserver le statut bloqué.

## État actuel

Aucun fichier de GCP mesurés n'est présent ou certifié à ce stade. Les correspondances ORB/RANSAC sont des points homologues d'image, pas des contrôles topographiques indépendants. Les candidats GPS restent désactivés jusqu'à réception et validation du relevé terrain.
