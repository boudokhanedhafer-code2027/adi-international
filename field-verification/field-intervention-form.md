# V8.81 — Fiche de retour d'intervention terrain

**Statut initial :** À réaliser — aucune visite n'est réputée effectuée par ce document.

## Consignes de traçabilité
- Conserver l'identifiant ADI-SUS et les coordonnées provisoires d'origine.
- Relever séparément la position mesurée sur le terrain, le système de coordonnées, l'appareil utilisé et sa précision annoncée.
- Ne pas déplacer/corriger le point source dans les données; consigner tout écart dans le champ dédié.
- Une anomalie radar n'est pas une preuve de fuite, de métal, de vanne ou de conduite enterrée.
- Ne pas ouvrir de voirie, regard, équipement ou installation sans autorisation et personnel qualifié.
- Ne jamais conclure à une fuite sur la seule base d'une image satellite ou d'un indice indirect.

## Fiche à remplir pour chaque point

| Champ | Retour intervenant |
|---|---|
| Identifiant ADI-SUS-____ | |
| Date et heure locale (avec fuseau) | |
| Équipe / responsable | |
| Visite effectuée (oui/non) | |
| Coordonnées provisoires consultées | |
| Coordonnées terrain mesurées | |
| Système de coordonnées / datum | |
| GNSS/appareil, méthode et précision | |
| Écart par rapport au point provisoire (m) | |
| Conditions météo et pluie récente | |
| Contexte de surface observé | |
| Regard/vanne/caniveau visible (description factuelle) | |
| Plan réseau consulté et référence/autorisation | |
| Instrument de contrôle utilisé (type/modèle) | |
| Étalonnage / vérification instrumentale | |
| Méthode et conditions de mesure | |
| Résultats bruts et unités | |
| Photos/documentation (référence, sans données personnelles inutiles) | |
| Indice de fuite indépendant observé (décrire la preuve) | |
| Intervention complémentaire nécessaire | |
| Limites, incertitudes et incidents | |
| Nom/fonction du validateur | |
| Date de validation et signature selon procédure interne | |

## Statuts autorisés
- NOT_VISITED : aucune visite documentée.
- VISITED_NO_CONCLUSION : visite réalisée, preuve insuffisante.
- FOLLOW_UP_REQUIRED : contrôle complémentaire nécessaire.
- INDEPENDENT_EVIDENCE_RECORDED : preuve indépendante jointe et traçable, à examiner.
- LEAK_CONFIRMED : uniquement après confirmation par une procédure technique compétente et une preuve indépendante documentée.

Les hypothèses (humidité, travaux, structure de surface, éléments métalliques visibles, regard, vanne, caniveau) doivent rester descriptives et non conclusives tant qu'elles ne sont pas vérifiées. Aucun pourcentage de confiance automatique n'est attribué sans méthode validée.

## Contrôle après retour
1. Vérifier que chaque fiche référence un identifiant existant et unique.
2. Vérifier unités, CRS, date/heure, appareil, méthode et preuve jointe.
3. Comparer coordonnées terrain et coordonnées provisoires sans écraser les sources.
4. Revoir indépendamment toute conclusion de fuite.
5. Mettre à jour les statuts seulement après validation humaine documentée.
6. Rejouer les tests de cohérence carte/GeoJSON/KML/GPX et confirmer qu'aucun point n'a été déplacé artificiellement.

**Ce formulaire prépare la collecte. Il ne transmet pas de mission à une équipe et ne prouve pas qu'une intervention a eu lieu.**