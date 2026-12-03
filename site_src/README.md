# Site statique : chasse à l'orignal en réserve faunique

Static French website built from `sepaq_moose.duckdb`. It is generated into `../site/`, which can be opened directly (`site/index.html`) or hosted anywhere as plain files.

## Rebuild

After reloading the database (`loader/load_sepaq_moose.py`, then `load_season_summary.py`, `load_draw_odds.py`, `load_draw_plans.py` for the sectors under each draw code, and `load_other_reserves.py` for Duchénier and Dunière):

```bash
python site_src/build_site.py --db sepaq_moose.duckdb --out site
```

Needs Python 3.9+ and `duckdb`.

## Files

- `build_site.py`: the generator (pages, French labels, accommodation grouping, sector-to-map matching).
- `style.css`: the stylesheet, copied into the output. Colours and fonts follow sepaq.com's palette (greens, warm greys, Poppins/Inter); no Sépaq logo is used, and every page says the site is unofficial.
- `maps.json`: the moose map documents listed on each reserve's "Cartes et documents" page (category Chasse), read on 2026-12-03. `sectors` holds the sector part of each `<CODE>_Orignal_Secteur_<sectors>.pdf` file; `extra` holds the general map, KML file and other reserve-wide documents. `sector_urls` lists full map URLs for the two reserves not run by Sépaq (Duchénier, from terfa.ca; Dunière, from duniere.com), matched to a zone or sector by its exact label. Refresh it when new maps are published. The listing pages show 20 documents at a time, so read every `&page=N`.

## Sector matching

Sector labels change slightly between seasons (`11*`, `54/55`, `3AB`). `unit_key` normalises them so a sector's seasons land on one page. `map_links` links a sector to every map whose sector list shares a sector with it (`3AB` matches `3A` and `3B`; `13-13A` matches both maps). A sector with no map of its own falls back to the reserve's general map; as of December 2026 that is only Mastigouche 66 and 68 among recent sectors, plus every La Vérendrye sector (no moose maps published).

## Draw codes and sectors

`load_draw_plans.py` reads each reserve's `or-plan-chasse-<code>.pdf` (the coming season's hunting plan) into `draw_plan_product` and `draw_plan_sector`. Reserve pages list the sectors of each draw code, sector pages list the codes that offer them, and the odds page adds a sector column. `plan_keys` matches a plan label to site sectors like `map_links` does, falling back to the sector number ("15" covers 15A and 15B). The odds come from the 2024 and 2025 draws while the sectors come from the latest plan, so a code's sectors may have changed in between; codes missing from the plan are shown as not offered. For Dunière, the loader reads the CGRMP's `detail_forfait.pdf` (ORI-xx codes, groups and sectors); Dunière publishes no draw applications, so its pages show each code's last-season success instead of odds. Duchénier is not covered: the TERFA draws by type of hunt and winners pick a zone when called.
