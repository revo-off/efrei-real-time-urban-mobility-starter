# 5.3 Tableau de bord métier interactif (Streamlit)

Ce document explique la conception du tableau de bord de `/frontend` : ce qu'il affiche, d'où viennent les données, les choix d'interface et les vérifications réalisées. Technologie retenue : **Streamlit** (option Python), avec Plotly pour les graphiques et PyDeck pour la carte.

Il s'agit d'un tableau de bord opérationnel, sans fonctionnalité de questions en langage naturel. Toutes les données viennent de l'API FastAPI (voir `backend-api.md`) : rien n'est codé en dur dans l'interface.

## 1. Architecture

```
Navigateur ──> Streamlit (frontend, :8501) ──HTTP──> FastAPI (backend, :8000) ──> PostgreSQL / Cassandra
```

| Fichier | Rôle |
|---|---|
| `frontend/app.py` | page : barre latérale, KPI, trois onglets, fiche véhicule, actualisation |
| `frontend/api_client.py` | seul point d'accès au backend (erreurs réseau, enveloppe d'erreur, paramètres) |
| `frontend/charts.py` | construction des graphiques Plotly (fonctions pures, testables) |
| `frontend/theme.py` | règles métier d'affichage : niveaux de batterie, couleurs, libellés, dates (Paris) |
| `frontend/Dockerfile`, `docker-compose.yml` | image et service (port 8501) |
| `tests/test_frontend.py` | 37 tests : règles d'affichage, client API, graphiques, page complète |

Le dashboard appelle le backend **côté serveur Streamlit** (et non depuis le navigateur) : le navigateur ne parle qu'à Streamlit, donc pas de problème de CORS, et `API_URL` (défaut `http://backend:8000/api` dans Docker, `http://localhost:8000/api` en local) reste interne.

## 2. Correspondance avec le cahier des charges

| Exigence | Réalisation |
|---|---|
| **Indicateurs** : total, disponibles, batterie moyenne, critiques (< 20 %), désactivés, réservés, autonomie moyenne | 8 cartes : Véhicules, Disponibles, **Taux de disponibilité**, Batterie moyenne, 🔴 Critiques (avec leur part du parc), Désactivés, Réservés, Autonomie moyenne |
| **Graphiques** : niveaux de batterie, autonomies, évolution de la batterie moyenne, évolution des critiques, statuts | 7 graphiques : répartition de la batterie, distribution des autonomies, répartition des statuts, véhicules par type, évolution de la batterie moyenne, évolution des véhicules critiques, évolution des véhicules disponibles |
| **Carte interactive** : position à Paris, couleur selon la batterie, fiche au clic | carte PyDeck sur fond Carto, un point par véhicule, légende avec effectifs, infobulle au survol, fiche détaillée au clic |
| **Filtres** : batterie, autonomie, disponibilité, type, période | barre latérale (voir §4) |
| **Actualisation** : automatique ou manuelle, date de dernière ingestion | bouton « Actualiser maintenant », actualisation automatique réglable (30 s, 1 min, 5 min), en-tête « Dernière ingestion » |
| **Cas d'usage** : afficher les véhicules à moins de 20 % | bouton **🔴 Critiques** en un clic, ou bascule dans l'onglet « Liste des véhicules » |

Le sujet liste 7 indicateurs et 5 graphiques, alors que le `frontend/README.md` annonce 8 KPI et 7 graphiques. Pour satisfaire les deux, j'ai ajouté un indicateur (le taux de disponibilité) et deux graphiques (répartition par type, évolution des véhicules disponibles).

### Couleurs de batterie

| Batterie | Niveau | Couleur |
|---|---|---|
| < 20 % | Critique | rouge |
| 20 % à < 40 % | Faible | orange |
| ≥ 40 % | Correct | vert |
| inconnue | — | gris |

La règle est définie une seule fois (`theme.battery_category`) et réutilisée par la carte, l'histogramme de batterie (chaque classe de 10 % prend la couleur de son niveau), la fiche véhicule et le tableau. Les bornes sont testées : 19,9 est critique, 20 est faible, 39,9 est faible, 40 est correct.

## 3. Disposition de l'écran

1. **En-tête** : date et heure de la **dernière ingestion** (heure de Paris, avec l'âge « il y a 2 min » et le statut de la collecte) et heure de dernière actualisation de l'écran. Un bandeau d'avertissement apparaît si la dernière collecte a plus de 15 minutes, ou si elle était partielle (météo indisponible).
2. **Cartes KPI** (2 rangées de 4).
3. **Onglet 🗺️ Carte** : légende (effectifs par niveau), carte, et à droite la **fiche véhicule** avec un champ de recherche par identifiant.
4. **Onglet 📊 Graphiques** : quatre graphiques d'état courant (batterie, autonomie, statuts, types), puis trois courbes d'évolution.
5. **Onglet 📋 Liste des véhicules** : tableau trié par batterie croissante (barre de progression colorée), bascule « critiques uniquement », sélection d'une ligne pour ouvrir la fiche, export CSV.

**Fiche véhicule** (clic sur la carte, ligne du tableau ou recherche par identifiant) : niveau de batterie avec pastille colorée, batterie, autonomie, statut, type, dernière remontée (avec âge), position, avertissement si la remontée est ancienne, et **historique de la batterie** sur la période choisie (lu dans Cassandra).

## 4. Filtres

| Filtre | Paramètre API | Détail |
|---|---|---|
| Batterie (%) | `min_battery`, `max_battery` | curseur à deux poignées, pas de 0,1. Aux bornes 0 et 100, aucun paramètre n'est envoyé : les véhicules à batterie inconnue restent inclus |
| Autonomie minimale (km) | `min_range_km` | curseur de 0 à 150 km |
| Disponibilité | `available` | Tous / Disponibles / Non disponibles |
| Type de véhicule | `vehicle_type` | liste construite depuis l'API (`/stats/vehicle-types`), pas écrite en dur |
| Remontées périmées | `stale=false` | case « Masquer les remontées périmées » |
| Période | `since` / `until` | 1 h, 6 h, 24 h, 7 jours : courbes d'évolution et historique du véhicule |

Les filtres s'appliquent **ensemble** aux KPI, à la carte, aux histogrammes, aux statuts et au tableau : l'utilisateur voit toujours des chiffres cohérents d'un composant à l'autre. Le bouton **↺ Réinitialiser** rétablit les valeurs par défaut.

**Limite assumée** : les courbes d'évolution portent sur **l'ensemble du parc** et ignorent les filtres, car Cassandra stocke l'historique des KPI sous forme agrégée (voir le document du pipeline). Une légende dans la barre latérale le précise, pour ne pas laisser croire qu'une courbe est filtrée.

**Cas d'usage « véhicules sous 20 % »** : le bouton 🔴 Critiques règle la batterie sur 0 à 19,9 %. La batterie étant arrondie à 0,1 % par le pipeline, « strictement inférieur à 20 % » équivaut à « inférieur ou égal à 19,9 % ». La carte, les KPI et le tableau se mettent à jour ensemble. Le nombre de « Critiques » des KPI utilise la même règle (`battery_pct < 20`).

## 5. Actualisation

- **Automatique** : le contenu principal est un *fragment* Streamlit qui se relance seul à l'intervalle choisi (`run_every`). Seule cette zone se recalcule : la barre latérale et les filtres ne bougent pas. Le pipeline collecte toutes les 5 minutes, donc un intervalle plus court n'apporte pas de données plus fraîches, mais met à jour l'âge de la dernière ingestion.
- **Manuelle** : « Actualiser maintenant » vide le cache.
- **Cache à court terme** : les réponses de l'API sont gardées 15 s, ce qui évite de redemander les mêmes données à chaque interaction (par exemple un clic sur la carte), tout en restant plus court que le plus petit intervalle d'actualisation.
- **Conservation de l'état** : la sélection d'un véhicule, les filtres et le zoom de la carte sont conservés pendant l'actualisation automatique (vérifié dans un navigateur : le zoom n'est pas réinitialisé).

## 6. Choix techniques

- **PyDeck plutôt que Folium.** La carte affiche environ 5 000 points. Folium crée un marqueur HTML par point et devient lent ; PyDeck les dessine en WebGL. La sélection d'un point au clic est gérée nativement par Streamlit (`on_select`), sans composant tiers : pas de dépendance `streamlit-folium`.
- **Fiche indépendante de la carte.** Le clic sur la carte, la sélection dans le tableau et la recherche par identifiant alimentent le même état (`selected_bike`). Un clic ne remplace la sélection que s'il est nouveau : sans cette précaution, une ancienne sélection de la carte (conservée par Streamlit) écraserait un choix fait ensuite dans le tableau.
- **Dégradation par section.** Chaque onglet est protégé séparément : une erreur dans le tableau n'empêche pas d'afficher la carte. L'historique vient de Cassandra : s'il est indisponible, seules les courbes d'évolution et l'historique du véhicule affichent un message, et tout le reste (KPI, carte, histogrammes) continue de fonctionner. Il en va de même si l'API est injoignable : un message d'erreur clair s'affiche à la place d'une trace d'exception.
- **Heure de Paris partout.** L'API renvoie de l'UTC ; l'affichage (en-tête, fiche, tableau, axes des courbes) est converti en heure de Paris, y compris l'heure d'été. Un test vérifie le décalage hiver/été.
- **Pas de valeurs métier en dur.** Seuls les seuils d'affichage du sujet (20 % / 40 %), le centre de la vue initiale de la carte (Paris) et les listes d'options de l'interface (périodes, intervalles) sont des constantes. Les listes de types, toutes les mesures et les dates viennent de l'API.

## 7. Lancement

```bash
docker compose up -d --build     # postgres, cassandra x3, pipeline, backend, frontend
# ouvrir http://localhost:8501
```

En local, sans Docker, avec le backend déjà lancé :

```bash
pip install -r frontend/requirements-python.txt
API_URL=http://localhost:8000/api streamlit run frontend/app.py
```

Il faut attendre qu'un cycle du pipeline ait abouti : sinon le tableau de bord affiche « Aucune collecte disponible pour le moment ».

## 8. Vérifications réalisées

- **37 tests** (`tests/test_frontend.py`) :
  - bornes des couleurs de batterie et priorité des statuts ;
  - conversion en heure de Paris, été comme hiver ;
  - client API : paramètres, enveloppe d'erreur, délai dépassé, API injoignable, JSON invalide ;
  - graphiques : couleurs des classes de batterie, états vides, valeurs nulles ignorées ;
  - **page complète** avec `streamlit.testing.AppTest` et un backend simulé : les 8 KPI et leurs valeurs, les 3 onglets, la traduction des filtres en paramètres d'API, le bouton Critiques, l'absence de données, l'API en panne, l'historique en panne (le reste de la page reste fonctionnel), le bandeau de données périmées, la fiche d'un véhicule connu et inconnu.
- **Essai réel dans un navigateur** (Chromium sans écran, contre la pile Docker complète et les vraies données, 5 000 véhicules) : les KPI, la carte colorée avec sa légende, le clic sur un véhicule avec sa fiche et son historique, les trois courbes d'évolution, le tableau, le bouton Critiques (la carte passe à 484 points rouges et les KPI se recalculent), et le maintien du zoom après une actualisation automatique. Aucune erreur JavaScript.
- **Défauts trouvés et corrigés grâce à ces essais** :
  - la fiche affichée dans deux onglets utilisait la même clé de graphique et faisait planter la page dès qu'un véhicule était sélectionné ;
  - les courbes s'affichaient en UTC alors que le reste de l'écran était en heure de Paris ;
  - une flèche « ↑ » trompeuse accompagnait la part de véhicules critiques ;
  - l'autonomie du tableau s'affichait avec trois décimales ;
  - le healthcheck Docker du backend dépendait de Cassandra et pouvait le déclarer en panne pendant le démarrage du cluster (ajout de `/api/health/live`).
- **Couverture** : `frontend/` est entre 83 et 100 % par fichier (`app.py` à 88 %). L'ensemble du dépôt atteint 81 %, au-dessus de l'objectif de 80 % du sujet.

## 9. Limites et pistes

- La première ouverture de la carte peut mettre quelques secondes à afficher les points (initialisation WebGL et chargement du fond de carte).
- Le fond de carte est chargé depuis Internet (Carto/OpenStreetMap) : sans accès réseau, les points s'affichent sans fond.
- Au-delà de quelques dizaines de milliers de véhicules, il faudrait filtrer par emprise de carte (l'API le permet déjà avec `min_lat`, `max_lat`, `min_lon`, `max_lon`) ou regrouper les points.
- Les courbes d'évolution ne sont pas filtrables (voir §4). Les rendre filtrables demanderait d'agréger l'historique par type de véhicule dans Cassandra.
- Le tableau est limité aux 1 000 véhicules à la plus faible batterie ; le nombre total est affiché.
- Les tests de la page utilisent un backend simulé : l'enchaînement réel (clic sur la carte, actualisation automatique) n'a été vérifié que manuellement dans un navigateur, pas dans la CI.
- Pas d'authentification (cf. `backend-api.md`).
