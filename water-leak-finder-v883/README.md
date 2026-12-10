# ADI WATER LEAK FINDER — V8.83

Application indépendante située dans `water-leak-finder-v883/`. Elle lit les 11 candidats directement depuis `field-verification/v879-field-dossier.json`, sans recopier ni modifier les coordonnées.

Fonctions : carte et liste synchronisées, fiches détaillées, recherche, filtre de statut, formulaire de visite et export JSON des brouillons.

Limites : les positions sont raster-dérivées et non certifiées GPS; aucune fuite n'est confirmée; les mesures VV/VH sont des indices de surface; aucune cause ni confiance numérique n'est attribuée. Les brouillons restent en mémoire dans la page et doivent être exportés pour être conservés. Aucune synchronisation avec une équipe ou une base distante n'est disponible. Le fond cartographique nécessite Internet.

Test local depuis la racine du dépôt : `python -m http.server 8765`, puis ouvrir `http://localhost:8765/water-leak-finder-v883/`.

Le workflow V8.83 lance des tests Playwright sur une fenêtre ordinateur et une fenêtre mobile. Il ne publie rien. Le dossier V6.0 préexistant `water-leak-finder/` et les fichiers commerciaux ADI INTERNATIONAL restent inchangés.