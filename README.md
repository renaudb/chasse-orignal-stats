# Chasse à l'orignal en réserve faunique : statistiques et cotes du tirage

Site statique (en français) qui regroupe les résultats de chasse à l'orignal publiés par la Sépaq pour chaque réserve faunique du Québec, de la réserve jusqu'au secteur de chasse, avec les cotes du tirage au sort et des liens vers les cartes de chaque secteur.

**Site non officiel, non affilié à la Sépaq.** Les données viennent des documents publics de la Sépaq (statistiques de chasse 2023 à 2026, sommaire de participation au tirage 2024 et 2025) ; les cartes sont liées directement sur sepaq.com. Vérifiez toujours l'information auprès de la Sépaq.

## Contenu

- `site/` : le site généré, publié tel quel par GitHub Pages (`.github/workflows/pages.yml`).
- `site_src/` : le générateur (`build_site.py`), la feuille de style et la liste des cartes (`maps.json`). Voir `site_src/README.md`.

## Mettre à jour

Le générateur lit une base DuckDB construite à partir des PDF de la Sépaq (non incluse ici) :

```bash
python site_src/build_site.py --db sepaq_moose.duckdb --out site
```

Puis valider et pousser `site/` : le déploiement est automatique.
