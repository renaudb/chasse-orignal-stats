"""Build a static French website of moose hunting statistics and Sépaq draw odds for Québec wildlife reserves.

Reads the DuckDB database built by loader/load_sepaq_moose.py, load_season_summary.py
and load_draw_odds.py, plus site_src/maps.json (the moose map documents listed on
sepaq.com), and writes plain HTML pages to an output folder:

    index.html                       reserves overview and rankings
    cotes.html                       draw odds by reserve and draw product
    a-propos.html                    sources and method
    reserves/<code>.html             one reserve: seasons, accommodation, draw, sectors
    reserves/<code>/<sector>.html    one hunting sector: every offering and season, maps

Example:
    python site_src/build_site.py --db sepaq_moose.duckdb --out site
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
from collections import defaultdict

import duckdb

DOCS = "https://www.sepaq.com/sites/default/files/documents/"
LISTING = "https://www.sepaq.com/fr/destinations/cartes-documents?establishment={slug}&category_primary=5056"
SLUGS = {"ash": "ashuapmushuan", "chc": "chic-chocs", "lau": "laurentides", "lvy": "la-verendrye",
         "mas": "mastigouche", "mat": "matane", "pal": "papineau-labelle", "spc": "port-cartier-sept-iles",
         "pod": "port-daniel", "por": "portneuf", "rim": "rimouski", "rom": "rouge-matawin",
         "stm": "saint-maurice"}
SHORT = {"ash": "Ashuapmushuan", "chc": "Chic-Chocs", "lau": "Laurentides", "lvy": "La Vérendrye",
         "mas": "Mastigouche", "mat": "Matane", "pal": "Papineau-Labelle", "spc": "Port-Cartier–Sept-Îles",
         "pod": "Port-Daniel", "por": "Portneuf", "rim": "Rimouski", "rom": "Rouge-Matawin",
         "stm": "Saint-Maurice"}
FULL = {"ash": "Réserve faunique Ashuapmushuan", "chc": "Réserve faunique des Chic-Chocs",
        "lau": "Réserve faunique des Laurentides", "lvy": "Réserve faunique La Vérendrye",
        "mas": "Réserve faunique Mastigouche", "mat": "Réserve faunique de Matane",
        "pal": "Réserve faunique de Papineau-Labelle", "spc": "Réserve faunique de Port-Cartier–Sept-Îles",
        "pod": "Réserve faunique de Port-Daniel", "por": "Réserve faunique de Portneuf",
        "rim": "Réserve faunique de Rimouski", "rom": "Réserve faunique Rouge-Matawin",
        "stm": "Réserve faunique du Saint-Maurice"}
REGION = {"ash": "Saguenay–Lac-Saint-Jean", "chc": "Gaspésie", "lau": "Capitale-Nationale",
          "lvy": "Abitibi-Témiscamingue et Outaouais", "mas": "Mauricie et Lanaudière", "mat": "Bas-Saint-Laurent",
          "pal": "Outaouais et Laurentides", "spc": "Côte-Nord", "pod": "Gaspésie", "por": "Capitale-Nationale",
          "rim": "Bas-Saint-Laurent", "rom": "Lanaudière", "stm": "Mauricie"}
# Reserves not run by Sépaq: who runs them, where their documents are, and how success is counted.
OTHER = {
    "duc": dict(manager="TERFA", manager_url="https://www.terfa.ca/",
                stats_url="https://www.terfa.ca/fr/chasse/carte-et-statistiques-de-chasse/",
                docs_url="https://www.terfa.ca/fr/documentation/#CartesChasse",
                unit="zone", measure="orignaux récoltés ÷ groupes, toutes chasses confondues",
                note="La réserve faunique Duchénier est gérée par la TERFA, pas par la Sépaq. Elle publie une saison à la fois, "
                     "par zone et par période : seule la saison 2026 est disponible en détail. Le rapport ne donne pas le nombre "
                     "de groupes par zone ; il est déduit de la récolte et du taux de succès de chaque zone (109 au total, alors "
                     "que le rapport en compte 108). Les taux des saisons précédentes sont ceux que la TERFA publie."),
    "dun": dict(manager="CGRMP", manager_url="https://duniere.com/",
                stats_url="https://duniere.com/fr/la-chasse-informations/statistiques.html",
                docs_url="https://duniere.com/fr/la-chasse-informations/cartes-de-secteur.html",
                unit="secteur", measure="orignaux abattus ÷ possibilités (places de chasse vendues)",
                note="La réserve faunique de Dunière est gérée par la Corporation de gestion des rivières Matapédia et Patapédia "
                     "(CGRMP), pas par la Sépaq. Son succès se calcule sur les possibilités (places de chasse vendues, 250 par "
                     "saison) plutôt que sur les groupes, et inclut les doubles abats et les méprises ; il peut donc dépasser "
                     "100 % dans un secteur. En 2026, 237 des 250 places ont été occupées. Le tirage au sort de Dunière ne publie "
                     "pas de cotes."),
}
SHORT.update(duc="Duchénier", dun="Dunière")
FULL.update(duc="Réserve faunique Duchénier", dun="Réserve faunique de Dunière")
REGION.update(duc="Bas-Saint-Laurent", dun="Bas-Saint-Laurent (Matapédia)")
PLAN = {"european": "Plan européen", "american": "Plan américain", "european_guided": "Plan européen guidé"}
WEAPON = {"rifle": "Arme à feu", "firearm": "Arme à feu", "mixed": "Toutes armes", "muzzleloader": "Arme à chargement par la bouche",
          "bow_crossbow": "Arc ou arbalète", None: "—"}
TYPE_FR = {"Chalet": "Chalet", "Chalet Modik": "Chalet Modik", "Chalet/camping": "Chalet ou camping",
           "Camping": "Camping", "Rustic camp": "Camp rustique", "Inn (auberge)": "Auberge",
           "Modified plan": "Plan modifié", "Combined moose-deer": "Combiné orignal-cerf",
           "Unspecified": "Non précisé"}
# Corrections applied to a printed figure, by (reserve, season, sector): (field, value, explanation).
CORRECTIONS = {("spc", 2026, "31"): ("total", 0,
               "Le PDF de la Sépaq indique 1 orignal au total pour ce secteur, mais 0 par sexe, "
               "0 % de succès et aucune récolte par période ; le total de la réserve (23) confirme 0.")}

SORT_JS = """
document.querySelectorAll('table.sortable').forEach(t => {
  t.querySelectorAll('thead th').forEach((th, i) => th.addEventListener('click', () => {
    const asc = !th.classList.contains('asc');
    t.querySelectorAll('thead th').forEach(h => h.classList.remove('asc', 'desc'));
    th.classList.add(asc ? 'asc' : 'desc');
    const body = t.tBodies[0];
    const key = r => { const c = r.cells[i]; const v = c.dataset.v ?? c.textContent.trim();
      const n = parseFloat(v); return isNaN(n) ? v.toLowerCase() : n; };
    [...body.rows].sort((a, b) => { const x = key(a), y = key(b);
      if (typeof x !== typeof y) return typeof x === 'number' ? -1 : 1;
      return (x < y ? -1 : x > y ? 1 : 0) * (asc ? 1 : -1); }).forEach(r => body.appendChild(r));
  }));
});
document.querySelectorAll('[data-filter]').forEach(inp => {
  const t = document.getElementById(inp.dataset.filter);
  const run = () => { const q = inp.value.trim().toLowerCase();
    let n = 0; [...t.tBodies[0].rows].forEach(r => { const ok = !q || r.textContent.toLowerCase().includes(q);
      r.hidden = !ok; n += ok; });
    const out = document.getElementById(inp.dataset.filter + '-count'); if (out) out.textContent = n; };
  inp.addEventListener('input', run);
});
"""

LOGO = ('<svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true"><circle cx="17" cy="17" r="17" fill="#9cd443"/>'
        '<path d="M17 6l-7 10h4l-5 7h6v5h4v-5h6l-5-7h4z" fill="#0e5442"/></svg>')


def esc(value) -> str:
    """HTML-escapes a value; None becomes an empty string."""
    return "" if value is None else html.escape(str(value))


def nf(value, digits: int = 0) -> str:
    """Formats a number the French way (thin-space thousands, decimal comma)."""
    if value is None:
        return '<span class="dash">—</span>'
    text = f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")
    return text


def count(n, singular: str, plural: str) -> str:
    """A number with its noun, singular for 0 and 1 as in French."""
    return f"{nf(n)} {singular if (n or 0) < 2 else plural}"


def pct(value) -> str:
    """Formats a percentage with one decimal, or a dash."""
    return '<span class="dash">—</span>' if value is None else nf(value, 1) + " %"


def bar(value, groups=None, scale: float = 1.0) -> str:
    """A small horizontal bar for a percentage; pale when the sample is small."""
    if value is None:
        return ""
    low = " low" if groups is not None and groups < 30 else ""
    return f'<span class="bar{low}" style="width:{max(2, value * scale):.0f}px"></span>'


def acc_type(lodging: str | None) -> str:
    """Groups a season report's lodging wording into an accommodation type (same rule as the report)."""
    l = (lodging or "").lower()
    if "chalet" in l and "camping" in l:
        return "Chalet/camping"
    if "auberge" in l:
        return "Inn (auberge)"
    if "modik" in l:
        return "Chalet Modik"
    if "chalet" in l:
        return "Chalet"
    if "camping" in l:
        return "Camping"
    if "camp" in l:
        return "Rustic camp"
    return "Unspecified"


def unit_key(label: str) -> str:
    """Normalises a sector label so the same sector matches across seasons ("11*" -> "11", "54/55" -> "54-55")."""
    s = label.upper().replace("*", "").strip()
    s = re.sub(r"\s*(?:\bET\b|/|,)\s*", "-", s)
    return re.sub(r"\s+", "", s)


def tokens(key: str) -> set[str]:
    """Splits a sector key into single sectors: "12AB-13" -> {"12A", "12B", "13"}."""
    out = set()
    for tok in key.split("-"):
        m = re.fullmatch(r"(\d+)([A-Z]{2,})", tok)
        if m:
            out |= {m.group(1) + letter for letter in m.group(2)}
        elif tok:
            out.add(tok)
    return out


def slugify(key: str) -> str:
    """File name for a sector page."""
    return "secteur-" + re.sub(r"[^a-z0-9-]+", "-", key.lower()).strip("-")


def page(title: str, body: str, depth: int, current: str = "", hero: str = "") -> str:
    """Wraps page content in the common layout."""
    up = "../" * depth
    nav = [("index.html", "Réserves"), ("cotes.html", "Cotes du tirage"), ("a-propos.html", "À propos")]
    links = "".join(f'<a href="{up}{href}"{" aria-current=\"page\"" if href == current else ""}>{label}</a>'
                    for href, label in nav)
    return f"""<!DOCTYPE html>
<html lang="fr-CA">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} · Chasse à l'orignal en réserve faunique</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Poppins:wght@600;700&display=swap" rel="stylesheet">
<link rel="stylesheet" href="{up}style.css">
</head>
<body>
<header class="site-header"><div class="inner">
<a class="brand" href="{up}index.html">{LOGO}<span>Chasse à l'orignal en réserve faunique<small>Statistiques et cotes du tirage · site non officiel</small></span></a>
<nav class="site-nav" aria-label="Navigation principale">{links}</nav>
</div></header>
<div class="accent-bar"></div>
{hero}
<main>
{body}
</main>
<footer class="site-footer"><div class="inner">
<p>Site indépendant, non affilié à la Sépaq, à la TERFA ni à la CGRMP. Les données proviennent des documents publics publiés sur
<a href="https://www.sepaq.com/fr/destinations/cartes-documents">sepaq.com</a>, <a href="https://www.terfa.ca/">terfa.ca</a>
(réserve faunique Duchénier) et <a href="https://duniere.com/">duniere.com</a> (réserve faunique de Dunière) : statistiques de chasse
à l'orignal (saisons 2023 à 2026), sommaire de participation au tirage de la Sépaq (2024 et 2025) et cartes des secteurs de chasse.
Vérifiez toujours l'information auprès du gestionnaire de la réserve avant de planifier un séjour.</p>
<p>Généré le 3 décembre 2026.</p>
</div></footer>
<script>{SORT_JS}</script>
</body>
</html>
"""


def doc_url(f: str) -> str:
    """A document reference from maps.json: a full URL, or a file name under Sépaq's documents folder."""
    return f if f.startswith("http") else DOCS + f


def listing(code: str) -> str:
    """The page that lists a reserve's hunting documents."""
    return OTHER[code]["docs_url"] if code in OTHER else LISTING.format(slug=SLUGS[code])


def stats_source(code: str) -> str:
    """The page that lists a reserve's moose statistics."""
    if code in OTHER:
        return OTHER[code]["stats_url"]
    return f"https://www.sepaq.com/fr/destinations/cartes-documents?establishment={SLUGS[code]}&category_primary=5056&document_type=4601"


def crumbs(depth: int, *items: tuple[str, str | None]) -> str:
    """Breadcrumb trail; the last item is the current page."""
    up = "../" * depth
    parts = [f'<a href="{up}index.html">Accueil</a>']
    for label, href in items:
        parts.append(f'<a href="{up}{href}">{esc(label)}</a>' if href else f"<span>{esc(label)}</span>")
    return '<nav class="breadcrumb" aria-label="Fil d\'Ariane">' + '<span aria-hidden="true">›</span>'.join(parts) + "</nav>"


def map_links(code: str, key: str, maps: dict) -> list[tuple[str, str]]:
    """Sector map PDFs that cover a sector, as (label, url); empty when the reserve lists none."""
    want = tokens(key)
    if code in maps.get("sector_urls", {}):
        return [(title, url) for label, title, url in maps["sector_urls"][code] if unit_key(label) == key]
    labels = maps["sectors"].get(code, [])
    exact = set().union(*(tokens(l) for l in labels)) if labels else set()
    # A plain number with no map of its own ("10") is covered by its lettered maps ("10A", "10B").
    loose = {t for t in want if t.isdigit() and t not in exact}
    found = []
    for label in labels:
        have = tokens(label)
        if have & want or any(re.match(r"\d+", h).group(0) in loose for h in have if re.match(r"\d+", h)):
            found.append((f"Carte du secteur {label}", f"{DOCS}{code.upper()}_Orignal_Secteur_{label}.pdf"))
    return found


def load(db: str):
    """Reads everything the site needs from the database."""
    con = duckdb.connect(db, read_only=True)
    q = lambda sql, *a: con.execute(sql, list(a)).fetchall()
    units = q("""SELECT hunt_unit_id, reserve_code, season, plan, section_label, is_combined_deer, sector_label,
                        lodging_type, product_label, weapon, group_count, success_pct, harvest_male, harvest_female,
                        harvest_calf, harvest_total, seen_total, sightings_basis
                 FROM v_moose_unit ORDER BY reserve_code, season, hunt_unit_id""")
    cols = ["id", "code", "season", "plan", "section", "combined", "sector", "lodging", "product", "weapon",
            "groups", "success", "male", "female", "calf", "total", "seen", "basis"]
    units = [dict(zip(cols, u)) for u in units]
    for u in units:
        fix = CORRECTIONS.get((u["code"], u["season"], u["sector"]))
        u["note"] = None
        if fix:
            u["note"] = fix[2] + f" (valeur imprimée : {u[fix[0]]})"
            u[fix[0]] = fix[1]
        u["type"] = acc_type(u["lodging"])
        u["key"] = unit_key(u["sector"])
    periods = defaultdict(list)
    for uid, series, no, span, status, total, text in q(
            """SELECT hunt_unit_id, period_series, period_no, period_span, status, harvest_total, cell_text
               FROM v_moose_period ORDER BY hunt_unit_id, period_series, period_no"""):
        periods[uid].append((series, no, status, total, text))
    draw = q("""SELECT reserve_code, product_code, product_label, accommodation, draw_year, applications_valid, winners
                FROM draw_product ORDER BY reserve_code, product_code, draw_year""")
    summary = {(c, s): (g, m) for c, s, g, m in q("SELECT reserve_code, season, group_count, harvest_total FROM reserve_season_result")}
    overall = {y: (a, w) for y, a, w in q("SELECT draw_year, sum(applications_valid), sum(winners) FROM draw_product GROUP BY 1")}
    have = {t for (t,) in q("SELECT table_name FROM information_schema.tables")}
    rates = defaultdict(list)
    if "published_rate" in have:
        for code, season, scope, rate, src in q("SELECT reserve_code, season, scope, success_pct, source FROM published_rate ORDER BY 1, 2, 3"):
            rates[code].append((season, scope, float(rate), src))
    products = defaultdict(list)
    if "product_result" in have:
        for row in q("""SELECT p.reserve_code, p.season, p.product_code, p.product_label, p.harvest_male, p.harvest_female,
                               p.harvest_calf, p.harvest_total, p.slots, p.success_pct, d.url
                        FROM product_result p JOIN source_document d USING (document_id) ORDER BY 1, 3"""):
            products[row[0]].append(row[1:])
    plan = {}
    if "draw_plan_sector" in have:
        for pcode, res, season, desc, reg, win in q("""SELECT product_code, reserve_code, season, description, registration_no, planned_winners
                                                       FROM draw_plan_product ORDER BY 1"""):
            plan[pcode] = dict(code=res, season=season, desc=desc, winners=win, sectors=[])
        for pcode, label, stays, osb in q("SELECT product_code, sector_label, stays, with_antlerless_permit FROM draw_plan_sector ORDER BY 1, 2"):
            plan[pcode]["sectors"].append((label, stays, osb))
        for pl in plan.values():
            pl["sectors"].sort(key=lambda r: natural(r[0]))
    return units, periods, draw, summary, overall, rates, products, plan


def prod_season_of(products: dict, code: str):
    """Season of a reserve's per-product results, if any."""
    return products[code][0][0] if products.get(code) else None


def natural(key: str) -> list:
    """Sort key that puts sector 2 before sector 10."""
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", key)]


def plan_keys(label: str, keys) -> list[str]:
    """Site sector keys covered by a hunting-plan sector label ("7-7A" covers sectors 7 and 7A)."""
    want = tokens(unit_key(label))
    found = [k for k in keys if tokens(k) & want]
    if not found:  # the plan may name only the number of a split sector ("15" for 15A and 15B)
        base = lambda ts: {re.sub(r"[A-Z]+$", "", t) for t in ts}
        found = [k for k in keys if base(tokens(k)) & want]
    return sorted(found, key=natural)


def lodging_family(t: str) -> set[str]:
    """Accommodation families used to match a draw code to sector results (a guided or Modik chalet is still a chalet)."""
    return {"Camping": {"camping"}, "Rustic camp": {"camp"}, "Chalet/camping": {"chalet", "camping"}}.get(t, {"chalet"})


def weapon_family(text: str | None) -> str:
    """Weapon family of a draw code description or a unit's weapon value."""
    t = (text or "").lower()
    if "arc" in t or "bow" in t or "arbal" in t:
        return "bow"
    if "poudre" in t or "muzzle" in t or "bouche" in t or "fusil" in t:
        return "muzzle"
    return "any" if t == "mixed" else "rifle"


def estimate_success(pl: dict, sectors: dict, since: int = 2023):
    """Estimated success of a draw code: each of its plan sectors' success over the recent seasons, for the
    code's accommodation and weapon, weighted by the stays the plan offers there.

    Falls back to all the sector's offers when none match. Returns (success %, groups behind it) or (None, 0).
    """
    fam = lodging_family(acc_type(pl["desc"]))
    wpn = weapon_family(pl["desc"])
    num = den = groups = 0
    for label, stays, _ in pl["sectors"]:
        us = [u for k in plan_keys(label, sectors) for u in sectors[k] if u["season"] >= since and u["groups"]]
        match = [u for u in us if lodging_family(u["type"]) & fam and weapon_family(u["weapon"]) in (wpn, "any")]
        g, m, _ = agg(match or us)
        if g:
            w = max(stays, 1)
            num += w * m / g
            den += w
            groups += g
    return (100 * num / den, groups) if den else (None, 0)


def odds_cell(ys: dict, y: int) -> str:
    """A "1 sur N" table cell for one draw year, sortable."""
    if y not in ys:
        return f'<td class="num" data-v="99999">{pct(None)}</td>'
    a, w = ys[y]
    return (f'<td class="num" data-v="{a / w if w else 99999}">'
            f'{("1 sur " + nf(a / w, 1)) if w else "aucun gagnant"}</td>')


def agg(rows) -> tuple[int, int, float | None]:
    """Groups, moose and success over a set of offerings."""
    g = sum(r["groups"] or 0 for r in rows)
    m = sum(r["total"] or 0 for r in rows)
    return g, m, (100 * m / g if g else None)


def build(db: str, out: str, maps_path: str) -> None:
    """Writes the site."""
    units, periods, draw, summary, overall, rates, products, plan = load(db)
    maps = json.load(open(maps_path, encoding="utf-8"))
    os.makedirs(os.path.join(out, "reserves"), exist_ok=True)
    shutil.copy(os.path.join(os.path.dirname(__file__), "style.css"), os.path.join(out, "style.css"))

    by_res = defaultdict(list)
    for u in units:
        by_res[u["code"]].append(u)
    draw_res = defaultdict(list)
    for row in draw:
        draw_res[row[0]].append(row)
    recent = [c for c in by_res if max(u["season"] for u in by_res[c]) >= 2023]

    def res_stats(code):
        rows = [u for u in by_res[code] if u["season"] >= 2023]
        seasons = sorted({u["season"] for u in by_res[code]})
        g, m, s = agg(rows)
        d = defaultdict(lambda: [0, 0])
        for r in draw_res[code]:
            d[r[4]][0] += r[5]
            d[r[4]][1] += r[6]
        s2425 = agg([u for u in rows if u["season"] in (2024, 2025)])[2]
        a = d[2024][0] + d[2025][0]
        w = d[2024][1] + d[2025][1]
        per_app = (a / w) / (s2425 / 100) if w and s2425 else None
        return dict(groups=g, moose=m, success=s, seasons=seasons, draw=d, per_app=per_app, s2425=s2425,
                    by_season={y: agg([u for u in by_res[code] if u["season"] == y]) for y in seasons})

    stats = {c: res_stats(c) for c in by_res}
    ranked = sorted(recent, key=lambda c: -stats[c]["success"])

    # ---------- index ----------
    all_recent = [u for u in units if u["season"] >= 2023]
    sepaq_recent = [u for u in all_recent if u["code"] not in OTHER]
    g26, m26, s26 = agg([u for u in sepaq_recent if u["season"] == 2026])
    tg, tm, ts = agg(sepaq_recent)
    a25, w25 = overall.get(2025, (0, 0))
    cards = []
    for c in ranked:
        st = stats[c]
        o25 = st["draw"][2025][0] / st["draw"][2025][1] if st["draw"][2025][1] else None
        span = [y for y in st["seasons"] if y >= 2023]
        span = f"{span[0]}–{span[-1]}" if len(span) > 1 else str(span[0])
        other = OTHER.get(c)
        unit_word = (other["unit"] if other else "secteur") + "s"
        groups_word = "possibilités" if c == "dun" else "groupes"
        cards.append(f"""<a class="card" href="reserves/{c}.html">
<div class="top"><div class="kicker">{esc(REGION[c])}{' · gérée par la ' + esc(other['manager']) if other else ''}</div><h3>{esc(SHORT[c])}</h3></div>
<div class="body">
<div><div class="v">{pct(st['success'])}</div><div class="l">succès {span}</div></div>
<div><div class="v">{nf(st['groups'])}</div><div class="l">{groups_word} {span}</div></div>
<div><div class="v">{'1 sur ' + nf(o25, 0) if o25 else '—'}</div><div class="l">{'chance au tirage 2025' if not other else 'cotes du tirage non publiées'}</div></div>
{f'<div><div class="v">{nf(round(st["groups"] * st["success"] / 100))}</div><div class="l">orignaux {span}</div></div>' if other else
 f'<div><div class="v">{"1 sur " + nf(st["per_app"], 0) if st["per_app"] else "—"}</div><div class="l">orignal par demande</div></div>'}
</div><div class="go">Voir la réserve et ses {len({u['key'] for u in by_res[c]})} {unit_word} →</div></a>""")
    lvy = "lvy" in by_res
    rows = []
    for i, c in enumerate(ranked, 1):
        st = stats[c]
        cells = "".join(f'<td class="num" data-v="{st["by_season"][y][2] if y in st["by_season"] else -1}">'
                        f'{pct(st["by_season"][y][2]) if y in st["by_season"] else pct(None)}</td>'
                        for y in (2023, 2024, 2025, 2026))
        rows.append(f'<tr><td class="num">{i}</td><td><a href="reserves/{c}.html">{esc(SHORT[c])}</a>'
                    f'{" <span class=\"tag grey\">" + esc(OTHER[c]["manager"]) + "</span>" if c in OTHER else ""}</td>'
                    f'<td class="num" data-v="{st["groups"]}">{nf(st["groups"])}</td><td class="num" data-v="{st["moose"]}">{nf(st["moose"])}</td>'
                    f'<td class="num" data-v="{st["success"]:.3f}">{pct(st["success"])}{bar(st["success"])}</td>{cells}</tr>')
    # reserve x accommodation
    acc = defaultdict(list)
    for u in sepaq_recent:   # the other reserves' reports do not give the accommodation of a sector
        acc[(u["code"], u["type"])].append(u)
    acc_rows = sorted(((c, t, *agg(v), {y: agg([u for u in v if u["season"] == y]) for y in (2023, 2024, 2025, 2026)})
                       for (c, t), v in acc.items()), key=lambda r: -(r[4] or 0))
    acc_html = "".join(
        f'<tr><td class="num">{i}</td><td><a href="reserves/{c}.html">{esc(SHORT[c])}</a></td><td>{esc(TYPE_FR[t])}</td>'
        f'<td class="num" data-v="{g}">{nf(g)}</td><td class="num" data-v="{m}">{nf(m)}</td>'
        f'<td class="num" data-v="{s:.3f}">{pct(s)}{bar(s, g)}</td>'
        + "".join(f'<td class="num" data-v="{ys[y][2] if ys[y][0] else -1}">{pct(ys[y][2]) if ys[y][0] else pct(None)}</td>'
                  for y in (2023, 2024, 2025, 2026)) + "</tr>"
        for i, (c, t, g, m, s, ys) in enumerate(acc_rows, 1))
    hero = f"""<section class="hero"><div class="inner"><div class="eyebrow">Réserves fauniques du Québec</div>
<h1>Chasse à l'orignal : succès et cotes du tirage</h1>
<p>Les résultats de chasse publiés pour chaque réserve faunique (Sépaq, Duchénier et Dunière), de la réserve jusqu'au secteur de chasse,
avec les cotes du tirage au sort et les cartes de chaque secteur.</p></div></section>"""
    body = f"""
<div class="kpis">
<div class="kpi"><div class="v">{nf(g26)}</div><div class="l">groupes de chasse en 2026 (réserves de la Sépaq)</div></div>
<div class="kpi"><div class="v">{nf(m26)}</div><div class="l">orignaux récoltés en 2026</div></div>
<div class="kpi"><div class="v">{pct(s26)}</div><div class="l">succès en 2026</div></div>
<div class="kpi"><div class="v">1 sur {nf(a25 / w25, 1) if w25 else '—'}</div><div class="l">chance au tirage 2025 ({nf(a25)} demandes, {nf(w25)} gagnants)</div></div>
</div>
<h2>Les réserves fauniques</h2>
<p class="lead">Classées selon le succès de chasse de 2023 à 2026 (orignaux récoltés ÷ groupes). Parmi les réserves de la Sépaq,
Matane, les Chic-Chocs et Rimouski dominent, mais ce sont aussi les plus difficiles à obtenir au tirage.</p>
<p class="small">Dunière et Duchénier ne sont pas gérées par la Sépaq et ne comptent pas tout à fait de la même façon :
Dunière calcule son succès sur les places de chasse vendues et inclut les doubles abats ; Duchénier ne publie en détail que la saison 2026.
Voir leurs pages pour les précisions.</p>
<div class="cards">{''.join(cards)}</div>
{'<p class="small muted">La réserve faunique <a href="reserves/lvy.html">La Vérendrye</a> ne publie plus de statistiques de chasse à l\'orignal depuis 2019 ; ses saisons 2016 à 2019 sont disponibles sur sa page.</p>' if lvy else ''}
<h2>Classement par réserve</h2>
<div class="table-wrap"><table class="sortable"><thead><tr><th class="num">#</th><th>Réserve</th><th class="num">Groupes 2023–26</th><th class="num">Orignaux</th><th class="num">Succès</th><th class="num">2023</th><th class="num">2024</th><th class="num">2025</th><th class="num">2026</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
<tfoot><tr><td></td><td>Réserves de la Sépaq</td><td class="num">{nf(tg)}</td><td class="num">{nf(tm)}</td><td class="num">{pct(ts)}</td><td colspan="4"></td></tr></tfoot></table></div>
<h2>Classement par réserve et type d'hébergement</h2>
<p>Une barre pâle signale moins de 30 groupes en quatre saisons : quelques orignaux de plus ou de moins font alors varier le taux.
Cliquez sur un en-tête pour trier.</p>
<div class="filter"><input type="search" placeholder="Filtrer (ex. Matane, camping)" data-filter="acc" aria-label="Filtrer le tableau"><span class="small muted"><span id="acc-count">{len(acc_rows)}</span> lignes</span></div>
<div class="table-wrap"><table class="sortable" id="acc"><thead><tr><th class="num">#</th><th>Réserve</th><th>Hébergement</th><th class="num">Groupes</th><th class="num">Orignaux</th><th class="num">Succès</th><th class="num">2023</th><th class="num">2024</th><th class="num">2025</th><th class="num">2026</th></tr></thead>
<tbody>{acc_html}</tbody></table></div>
"""
    write(out, "index.html", page("Accueil", body, 0, "index.html", hero))

    # ---------- odds ----------
    odds_rows = []
    for c in sorted([c for c in recent if c not in OTHER], key=lambda c: stats[c]["per_app"] or 1e9):
        st = stats[c]
        d = st["draw"]
        o24 = d[2024][0] / d[2024][1] if d[2024][1] else None
        o25 = d[2025][0] / d[2025][1] if d[2025][1] else None
        odds_rows.append(f'<tr><td><a href="reserves/{c}.html">{esc(SHORT[c])}</a></td>'
                         f'<td class="num" data-v="{d[2025][0]}">{nf(d[2025][0])}</td><td class="num" data-v="{d[2025][1]}">{nf(d[2025][1])}</td>'
                         f'<td class="num" data-v="{o24 or 0}">{nf(o24, 1)}</td><td class="num" data-v="{o25 or 0}">{nf(o25, 1)}</td>'
                         f'<td class="num" data-v="{st["s2425"] or 0}">{pct(st["s2425"])}</td>'
                         f'<td class="num" data-v="{st["per_app"] or 0}"><strong>1 sur {nf(st["per_app"])}</strong></td></tr>')
    prod = defaultdict(dict)
    for c, code, label, typ, year, a, w in draw:
        prod[(c, code, label, typ)][year] = (a, w)
    prod_rows = []
    keys_by_res = defaultdict(set)
    for u in units:
        keys_by_res[u["code"]].add(u["key"])
    plan_season = max((pl["season"] for pl in plan.values()), default=None)
    for (c, code, label, typ), years in sorted(prod.items(), key=lambda kv: sum(v[0] for v in kv[1].values()) / max(1, sum(v[1] for v in kv[1].values()))):
        cells = ""
        for y in (2024, 2025):
            a, w = years.get(y, (None, None))
            o = a / w if w else None
            cells += (f'<td class="num" data-v="{a if a is not None else -1}">{nf(a)}</td><td class="num" data-v="{w if w is not None else -1}">{nf(w)}</td>'
                      f'<td class="num" data-v="{o if o else 99999}">{nf(o, 1) if o else (pct(None) if a is None else "aucun gagnant")}</td>')
        pl = plan.get(code)
        if pl:
            keys = keys_by_res[c]
            secs = ", ".join((f'<a href="reserves/{c}/{slugify(ks[0])}.html">{esc(l)}</a>' if len(ks := plan_keys(l, keys)) == 1 else esc(l))
                             for l, _, _ in pl["sectors"]) or pct(None)
        else:
            secs = f'<span class="muted">non offert en {plan_season}</span>'
        prod_rows.append(f'<tr><td><a href="reserves/{c}.html">{esc(SHORT[c])}</a></td><td><code>{esc(code)}</code></td>'
                         f'<td class="wrap">{esc(label.title())}</td><td>{esc(TYPE_FR[typ])}</td>{cells}<td class="wrap small">{secs}</td></tr>')
    body = f"""{crumbs(0, ('Cotes du tirage', None))}
<h1>Cotes du tirage au sort</h1>
<p class="lead">La Sépaq attribue les séjours de chasse à l'orignal en réserve faunique par tirage au sort au printemps, pour la saison
de l'automne suivant. La cote est le nombre de demandes valides par gagnant : « 1 sur 25 » signifie une chance sur 25.</p>
<div class="kpis">
<div class="kpi"><div class="v">{nf(overall[2024][0])}</div><div class="l">demandes valides en 2024</div></div>
<div class="kpi"><div class="v">{nf(overall[2025][0])}</div><div class="l">demandes valides en 2025</div></div>
<div class="kpi"><div class="v">1 sur {nf(overall[2024][0] / overall[2024][1], 1)}</div><div class="l">chance globale 2024</div></div>
<div class="kpi"><div class="v">1 sur {nf(overall[2025][0] / overall[2025][1], 1)}</div><div class="l">chance globale 2025</div></div>
</div>
<h2>Par réserve</h2>
<p>« Orignal par demande » combine la cote du tirage 2024–2025 et le succès de chasse de la réserve en 2024–2025 :
c'est la chance qu'une demande se termine par un orignal, si les groupes gagnants réussissent comme la moyenne de la réserve.</p>
<div class="table-wrap"><table class="sortable"><thead><tr><th>Réserve</th><th class="num">Demandes 2025</th><th class="num">Gagnants 2025</th><th class="num">Cote 2024 (1 sur)</th><th class="num">Cote 2025 (1 sur)</th><th class="num">Succès 2024–25</th><th class="num">Orignal par demande</th></tr></thead>
<tbody>{''.join(odds_rows)}</tbody></table></div>
<h2>Par produit du tirage</h2>
<p>Chaque produit est une combinaison de réserve, d'hébergement et de formule (groupe double, arc, période tardive, chasse familiale…),
avec son code Sépaq. Le type d'hébergement est déduit du nom du produit. Triés de la meilleure à la pire cote combinée 2024–2025.
Les secteurs sont ceux du plan de chasse {plan_season} de chaque réserve ; ils peuvent différer de ceux des années du tirage.</p>
<div class="filter"><input type="search" placeholder="Filtrer (ex. Matane, arc, familiale)" data-filter="prod" aria-label="Filtrer les produits"><span class="small muted"><span id="prod-count">{len(prod_rows)}</span> produits</span></div>
<div class="table-wrap"><table class="sortable" id="prod"><thead><tr><th>Réserve</th><th>Code</th><th>Produit</th><th>Hébergement</th>
<th class="num">Demandes 2024</th><th class="num">Gagnants 2024</th><th class="num">Cote 2024</th><th class="num">Demandes 2025</th><th class="num">Gagnants 2025</th><th class="num">Cote 2025</th><th>Secteurs {plan_season}</th></tr></thead>
<tbody>{''.join(prod_rows)}</tbody></table></div>
<p class="small muted">Source : Sépaq, <a href="{DOCS}0101-724-document.pdf">Sommaire de participation par territoire (TS-310)</a>,
chasse contingentée de l'orignal dans les réserves fauniques, année d'opération 2025. Un tiret signifie que le produit n'était pas offert cette année-là.</p>
"""
    write(out, "cotes.html", page("Cotes du tirage", body, 0, "cotes.html"))

    # ---------- about ----------
    body = f"""{crumbs(0, ('À propos', None))}
<h1>À propos des données</h1>
<div class="panel">
<h3>Sources</h3>
<ul>
<li>Statistiques de chasse à l'orignal de chaque réserve faunique, une par saison (2023 à 2026, et 2016 à 2019 pour La Vérendrye),
publiées dans la section <a href="https://www.sepaq.com/fr/destinations/cartes-documents?establishment=matane&amp;category_primary=5056&amp;document_type=4601">Cartes et documents</a> de chaque réserve.</li>
<li><a href="{DOCS}or-statistiques.pdf">Résultats de la chasse contingentée à l'orignal, saison 2026</a> (sommaire de toutes les réserves), qui sert de vérification.</li>
<li><a href="{DOCS}0101-724-document.pdf">Sommaire de participation par territoire</a> : demandes et gagnants du tirage 2024 et 2025.</li>
<li>Plans de chasse à l'orignal 2027 de chaque réserve (<code>or-plan-chasse-*.pdf</code>) : les secteurs offerts sous chaque code de tirage. Pour Dunière, le <a href="https://duniere.com/images/Upload/Files/tirage/detail_forfait.pdf">détail des forfaits 2027</a> donne les secteurs de chaque code d'inscription.</li>
<li>Les cartes des secteurs de chasse à l'orignal, cartes générales et fichiers KML liés depuis les pages des réserves et des secteurs (relevé du 3 décembre 2026).</li>
<li>Réserve faunique Duchénier (TERFA) : <a href="https://www.terfa.ca/fichiersUpload/fichiers/statsorignal-2026-1663.pdf">statistiques de chasse à l'orignal 2026 par période et par zone</a>
et les taux de succès publiés sur <a href="https://www.terfa.ca/fr/chasse/carte-et-statistiques-de-chasse/">terfa.ca</a>.</li>
<li>Réserve faunique de Dunière (CGRMP) : <a href="https://duniere.com/images/Upload/Files/statistiques/tableau_quinquennal_duniere_2026.pdf">tableau quinquennal 2022–2026</a>,
<a href="https://duniere.com/images/Upload/Files/statistiques/observations_par_secteur.pdf">statistiques 2026 par secteur</a> et
<a href="https://duniere.com/images/Upload/Files/statistiques/statistiques_produits_saison.pdf">par produit</a>.</li>
</ul>
<h3>Méthode</h3>
<ul>
<li>Le succès est le nombre d'orignaux récoltés divisé par le nombre de groupes, cumulé sur les saisons indiquées. La Sépaq compte un groupe double comme deux groupes.</li>
<li>Un secteur peut apparaître plusieurs fois dans une saison : une ligne par offre (type d'hébergement, arme, plan, groupe simple ou double).</li>
<li>Les types d'hébergement sont regroupés à partir du libellé des rapports : « Chalet » inclut les chalets familiaux, à bail de 3 ans, de groupe double et « aventure » ; « Camp rustique » regroupe « camp » et « camp rustique ».</li>
<li>Les lignes chargées reproduisent 1 279 des 1 283 totaux imprimés dans les rapports de la Sépaq. Les écarts restants viennent des documents eux-mêmes.</li>
<li>Dunière compte les possibilités (places de chasse vendues) plutôt que les groupes, et inclut les doubles abats et les méprises. En 2023, ses secteurs totalisent 249 possibilités alors que son tableau en annonce 250.</li>
<li>Duchénier ne donne pas le nombre de groupes par zone : il est déduit de la récolte et du taux de succès de chaque zone, ce qui donne 109 groupes pour 2026 alors que le rapport en compte 108.</li>
</ul>
<h3>Correction appliquée</h3>
<p>Port-Cartier–Sept-Îles, 2026, secteur 31 : le rapport imprime un total de 1 orignal, mais 0 par sexe, 0 % de succès et aucune récolte
par période. Le total de la réserve et le sommaire de la saison donnent 23 orignaux, ce qui confirme 0 pour ce secteur.</p>
</div>
<p class="note">Ce site n'est pas affilié à la Sépaq, à la TERFA ni à la CGRMP. Il réorganise des documents publics pour faciliter la comparaison ;
les tarifs, les modalités d'inscription et les secteurs offerts doivent être confirmés auprès du gestionnaire de chaque réserve.</p>
"""
    write(out, "a-propos.html", page("À propos", body, 0, "a-propos.html"))

    # ---------- reserves and sectors ----------
    for code, rows in by_res.items():
        st = stats[code]
        seasons = st["seasons"]
        name = SHORT[code]
        slug = SLUGS.get(code)
        other = OTHER.get(code)
        unit_fr = (other["unit"] if other else "secteur")
        unit_cap = unit_fr.capitalize()
        os.makedirs(os.path.join(out, "reserves", code), exist_ok=True)
        # seasons table
        season_rows = []
        for y in seasons:
            yr = [u for u in rows if u["season"] == y]
            g, m, s = agg(yr)
            mal = sum(u["male"] or 0 for u in yr)
            fem = sum(u["female"] or 0 for u in yr)
            calf = sum(u["calf"] or 0 for u in yr)
            seen = sum(u["seen"] or 0 for u in yr) if any(u["seen"] is not None for u in yr) else None
            sm = summary.get((code, y))
            season_rows.append(f'<tr><td>{y}</td><td class="num">{nf(len({u["key"] for u in yr}))}</td><td class="num">{nf(g)}</td>'
                               f'<td class="num">{nf(m)}</td><td class="num">{pct(s)}{bar(s)}</td><td class="num">{nf(mal)}</td>'
                               f'<td class="num">{nf(fem)}</td><td class="num">{nf(calf)}</td><td class="num">{nf(seen)}</td>'
                               + ("" if other else f'<td class="num">{(nf(sm[0]) + " / " + nf(sm[1])) if sm else pct(None)}</td>') + '</tr>')
        # accommodation
        accr = defaultdict(list)
        for u in rows:
            accr[u["type"]].append(u)
        acc_html = "".join(
            f'<tr><td>{esc(TYPE_FR[t])}</td><td class="num" data-v="{agg(v)[0]}">{nf(agg(v)[0])}</td><td class="num" data-v="{agg(v)[1]}">{nf(agg(v)[1])}</td>'
            f'<td class="num" data-v="{agg(v)[2] or 0}">{pct(agg(v)[2])}{bar(agg(v)[2], agg(v)[0])}</td>'
            + "".join(f'<td class="num">{pct(agg([u for u in v if u["season"] == y])[2])}</td>' for y in seasons) + "</tr>"
            for t, v in sorted(accr.items(), key=lambda kv: -(agg(kv[1])[2] or 0)))
        # sectors
        sectors = defaultdict(list)
        for u in rows:
            sectors[u["key"]].append(u)
        # draw products, with the sectors each one offers in the coming season's hunting plan
        dp = defaultdict(dict)
        for c, pcode, label, typ, year, a, w in draw_res[code]:
            dp[(pcode, label, typ)][year] = (a, w)
        for pcode, pl in plan.items():
            if pl["code"] == code and not other and not any(k[0] == pcode for k in dp):
                dp[(pcode, pl["desc"], acc_type(pl["desc"]))] = {}
        plan_season = max((pl["season"] for pl in plan.values()), default=None)
        sector_codes = defaultdict(list)   # site sector key -> [(product code, label, type, years, stays)]
        draw_rows = []
        for (pcode, label, typ), ys in sorted(dp.items()):
            pl = plan.get(pcode)
            if pl:
                links = []
                for plabel, stays, osb in pl["sectors"]:
                    ks = plan_keys(plabel, sectors)
                    for k in ks:
                        sector_codes[k].append((pcode, pl["desc"], typ, ys, stays))
                    txt = esc(plabel) + (f' <span class="muted">×{stays}</span>' if stays > 1 else "")
                    links.append(f'<a href="{code}/{slugify(ks[0])}.html">{txt}</a>' if len(ks) == 1 else txt)
                sec_cell = ", ".join(links) or '<span class="muted">—</span>'
                desc = esc(pl["desc"])
            else:
                sec_cell = f'<span class="muted">non offert en {plan_season}</span>' if plan_season else ""
                desc = esc(label.title())
            draw_rows.append(
                f'<tr><td><code>{esc(pcode)}</code></td><td class="wrap">{desc}</td><td>{esc(TYPE_FR[typ])}</td>'
                + "".join(f'<td class="num">{nf(ys[y][0]) if y in ys else pct(None)}</td><td class="num">{nf(ys[y][1]) if y in ys else ""}</td>{odds_cell(ys, y)}'
                          for y in (2024, 2025))
                + f'<td class="num">{nf(pl["winners"]) if pl else pct(None)}</td><td class="wrap small">{sec_cell}</td></tr>')
        draw_html = "".join(draw_rows)
        # Dunière: registration codes and their sectors (no published odds), with each code's last-season result
        dun_res = {re.sub(r"(?i)^ori\s*", "ORI-", r[1]): r for r in products.get(code, [])}
        dun_plan = {pc: pl for pc, pl in plan.items() if pl["code"] == code} if other else {}
        for pcode, pl in dun_plan.items():
            for plabel, _, _ in pl["sectors"]:
                for k in plan_keys(plabel, sectors):
                    sector_codes[k].append((pcode, pl["desc"], pl["winners"], dun_res.get(pcode)))
        # per-code summary at the top of the page: estimated success, draw odds, and their product
        top_rows = []
        for (pcode, label, typ), ys in dp.items():
            pl = plan.get(pcode)
            est, eg = estimate_success(pl, sectors) if pl else (None, 0)
            a = sum(v[0] for y, v in ys.items() if y in (2024, 2025))
            w = sum(v[1] for y, v in ys.items() if y in (2024, 2025))
            odds = a / w if w else None
            per_app = odds * 100 / est if odds and est else None
            nsec = len(pl["sectors"]) if pl else 0
            top_rows.append((per_app or 1e9, odds or 1e9,
                f'<tr><td><code>{esc(pcode)}</code></td><td class="wrap">{esc(pl["desc"] if pl else label.title())}</td><td>{esc(TYPE_FR[typ])}</td>'
                f'<td class="num" data-v="{nsec}">{nsec or pct(None)}</td>'
                f'<td class="num" data-v="{est if est is not None else -1}">{pct(est)}{bar(est, eg)}</td>'
                f'<td class="num" data-v="{odds or 99999}">{("1 sur " + nf(odds, 1)) if odds else (pct(None) if not w and not a else "aucun gagnant")}</td>'
                f'<td class="num" data-v="{per_app or 99999}"><strong>{("1 sur " + nf(per_app, 0)) if per_app else pct(None)}</strong></td></tr>'))
        for pcode, pl in dun_plan.items():
            r = dun_res.get(pcode)
            sp = float(r[8]) if r else None
            top_rows.append((-(sp or 0), 0,
                f'<tr><td><code>{esc(pcode)}</code></td><td class="wrap">{esc(pl["desc"])}</td><td class="num">{nf(pl["winners"])}</td>'
                f'<td class="num" data-v="{len(pl["sectors"])}">{len(pl["sectors"])}</td>'
                f'<td class="num" data-v="{sp if sp is not None else -1}">{pct(sp)}{bar(sp, r[7] if r else None)}</td></tr>'))
        top_rows = [r for *_, r in sorted(top_rows, key=lambda t: (t[0], t[1]))]
        if dun_plan:
            top_html = (f'<h2>Par code d\'inscription</h2><p>Succès de chaque code à la saison {prod_season_of(products, code)} (orignaux ÷ possibilités), '
                        f'avec les groupes et le nombre de secteurs offerts en {plan_season}. La {esc(other["manager"])} ne publie pas le nombre de demandes à son tirage : '
                        'il n\'y a donc pas de cote.</p><div class="table-wrap"><table class="sortable"><thead><tr><th>Code</th><th>Forfait</th>'
                        f'<th class="num">Groupes {plan_season}</th><th class="num">Secteurs</th><th class="num">Succès</th></tr></thead><tbody>'
                        + "".join(top_rows) + '</tbody></table></div><p class="small"><a href="#tirage">Détail par code (récolte, secteurs) ↓</a></p>')
        elif top_rows:
            top_html = ('<h2>Par code de tirage</h2>'
                        '<p>Pour chaque code : la cote du tirage (demandes valides ÷ gagnants, 2024 et 2025 cumulés), le succès estimé et la chance qu\'une demande '
                        f'se termine par un orignal (cote ÷ succès). Le succès estimé est celui des secteurs du code dans le plan {plan_season}, de 2023 à 2026, '
                        'pour le même type d\'hébergement et d\'arme, pondéré par le nombre de séjours offerts dans chaque secteur. C\'est une estimation : '
                        'les rapports de chasse ne donnent pas le succès par code. Un groupe double compte pour deux groupes, comme dans les rapports de la Sépaq. '
                        'Une barre pâle signale une estimation fondée sur moins de 30 groupes. Triés de la meilleure à la pire chance.</p>'
                        '<div class="table-wrap"><table class="sortable"><thead><tr><th>Code</th><th>Produit</th><th>Hébergement</th>'
                        f'<th class="num">Secteurs {plan_season}</th><th class="num">Succès estimé</th><th class="num">Cote 2024–2025</th><th class="num">Orignal par demande</th></tr></thead><tbody>'
                        + "".join(top_rows) + '</tbody></table></div><p class="small"><a href="#tirage">Détail par code (demandes, gagnants, secteurs) ↓</a></p>')
        elif code == "duc":
            top_html = ('<h2>Tirage au sort</h2><p>La TERFA tire au sort par type de chasse (arme à feu en groupe simple ou double, arc et arbalète, '
                        'chasse familiale, arme à chargement par la bouche, orignal et cerf), et non par zone : les gagnants choisissent leur zone et leurs dates '
                        'quand on les appelle, selon leur rang. Elle ne publie ni le nombre de demandes ni le succès par type de chasse : '
                        'il n\'y a donc pas de cote ni de succès par code. Voir le <a href="https://www.terfa.ca/fr/tirages-au-sort/">tirage de la TERFA</a>.</p>')
        else:
            top_html = ""
        sec_rows = []
        for key, us in sorted(sectors.items(), key=lambda kv: natural(kv[0])):
            g, m, s = agg(us)
            types = sorted({TYPE_FR[u["type"]] for u in us})
            links = map_links(code, key, maps)
            map_html = "".join(f'<a class="btn small" href="{esc(h)}">Carte {esc(l.replace("Carte du secteur ", ""))}</a>' for l, h in links) \
                or (f'<a class="small" href="{esc(doc_url(maps["extra"][code][0][1]))}">carte générale</a>' if code in maps["extra"]
                    else f'<a class="small" href="{esc(listing(code))}">documents de la réserve</a>')
            cells = "".join(
                f'<td class="num" data-v="{agg([u for u in us if u["season"] == y])[2] if any(u["season"] == y for u in us) else -1}">'
                f'{pct(agg([u for u in us if u["season"] == y])[2]) if any(u["season"] == y for u in us) else pct(None)}</td>'
                for y in seasons)
            sec_rows.append(f'<tr><td data-v="{esc(key)}"><a href="{code}/{slugify(key)}.html"><strong>{unit_cap} {esc(key)}</strong></a></td>'
                            f'<td>{"".join(f"<span class=tag>{esc(t)}</span>" for t in types)}</td>'
                            f'<td class="num" data-v="{g}">{nf(g)}</td><td class="num" data-v="{m}">{nf(m)}</td>'
                            f'<td class="num" data-v="{s if s is not None else -1}">{pct(s)}{bar(s, g)}</td>{cells}<td>{map_html}</td></tr>')
            write_sector(out, code, key, us, periods, links, maps, st, rates, sector_codes.get(key, []), plan_season)
        extra = maps["extra"].get(code, [])
        docs_html = "".join(f'<a class="btn{" solid" if i == 0 else ""}" href="{esc(doc_url(f))}">{esc(t)}</a>' for i, (t, f) in enumerate(extra))
        host = re.sub(r"^https?://(www\.)?([^/]+).*", r"\2", listing(code))
        docs_html += f'<a class="btn" href="{esc(listing(code))}">Tous les documents de chasse sur {host}</a>'
        o25 = st["draw"][2025][0] / st["draw"][2025][1] if st["draw"][2025][1] else None
        hero = f"""<section class="hero"><div class="inner"><div class="eyebrow">{esc(REGION[code])}</div>
<h1>{esc(FULL[code])}</h1>
<p>Chasse à l'orignal, {('saison ' + str(seasons[0])) if len(seasons) == 1 else f'saisons {seasons[0]} à {seasons[-1]}'} : {nf(len(sectors))} {unit_fr}s de chasse.{' Réserve gérée par la ' + other['manager'] + ', pas par la Sépaq.' if other else ''}</p></div></section>"""
        lvy_note = ('<p class="note">La Vérendrye ne publie plus de statistiques de chasse à l\'orignal depuis la saison 2019 '
                    "et ne figure pas au sommaire du tirage. Les données ci-dessous datent de 2016 à 2019.</p>") if code == "lvy" else ""
        if other:
            lvy_note = f'<p class="note">{esc(other["note"])}</p>'
        span = [y for y in seasons if y >= 2023] or seasons
        span = f"{span[0]}–{span[-1]}" if len(span) > 1 else str(span[0])
        rate_rows = [r for r in rates.get(code, []) if r[1] == "reserve" and r[0] not in st["by_season"]]
        rate_html = ""
        if rate_rows:
            rate_html = ("<h2>Taux de succès publiés pour les saisons précédentes</h2>"
                         f"<p>{esc('La ' + other['manager'] if other else 'Le gestionnaire')} publie ces taux pour l'ensemble de la réserve, sans le détail par {unit_fr}.</p>"
                         '<div class="table-wrap"><table><thead><tr><th>Saison</th><th class="num">Succès</th><th>Source</th></tr></thead><tbody>'
                         + "".join(f'<tr><td>{y}</td><td class="num">{pct(r)}{bar(r)}</td><td><a href="{esc(src)}">{esc(re.sub(r"^https?://(www[.])?([^/]+).*", r"\2", src))}</a></td></tr>'
                                   for y, _, r, src in rate_rows) + "</tbody></table></div>")
        prod_html = ""
        if products.get(code) or dun_plan:
            prod_season = products[code][0][0] if products.get(code) else None
            def sec_links(pc):
                pl = dun_plan.get(pc)
                if not pl:
                    return f'<span class="muted">non offert en {plan_season}</span>'
                return ", ".join((f'<a href="{code}/{slugify(ks[0])}.html">{esc(l)}</a>' if len(ks := plan_keys(l, sectors)) == 1 else esc(l))
                                 for l, _, _ in pl["sectors"])
            rows_p = []
            for pc in sorted(set(dun_res) | set(dun_plan)):
                r = dun_res.get(pc)
                pl = dun_plan.get(pc)
                if r:
                    _, _, plab, ma, fe, ca, tot, sl, sp, _ = r
                    res_cells = (f'<td class="num">{nf(ma)}</td><td class="num">{nf(fe)}</td><td class="num">{nf(ca)}</td><td class="num">{nf(tot)}</td>'
                                 f'<td class="num">{nf(sl)}</td><td class="num" data-v="{float(sp)}">{pct(float(sp))}</td>')
                else:
                    plab = None
                    res_cells = "".join(f'<td class="num" data-v="-1">{pct(None)}</td>' for _ in range(6))
                label = pl["desc"] if pl else plab
                rows_p.append(f'<tr><td><code>{esc(pc)}</code></td><td class="wrap">{esc(label)}</td>{res_cells}'
                              + (f'<td class="num">{nf(pl["winners"]) if pl else pct(None)}</td><td class="wrap small">{sec_links(pc)}</td>' if dun_plan else "") + "</tr>")
            prod_html = (f'<h2 id="tirage">Codes d\'inscription au tirage et résultats par code</h2>'
                         f"<p>Résultats de la saison {prod_season}, selon le rapport par produit de la réserve. « Possibilités » : places de chasse vendues."
                         + (f' Les groupes et les secteurs de {plan_season} viennent du <a href="https://duniere.com/images/Upload/Files/tirage/detail_forfait.pdf">détail des forfaits</a> de la réserve.'
                            " Dunière ne publie pas le nombre de demandes à son tirage : il n'y a donc pas de cote." if dun_plan else "") + "</p>"
                         '<div class="table-wrap"><table class="sortable"><thead><tr><th>Code</th><th>Forfait</th><th class="num">Mâles</th><th class="num">Femelles</th>'
                         f'<th class="num">Veaux</th><th class="num">Orignaux</th><th class="num">Possibilités</th><th class="num">Succès {prod_season}</th>'
                         + (f'<th class="num">Groupes {plan_season}</th><th>Secteurs {plan_season}</th>' if dun_plan else "")
                         + "</tr></thead><tbody>" + "".join(rows_p) + "</tbody></table></div>")
        groups_word = "possibilités" if code == "dun" else "groupes"
        body = f"""{crumbs(1, (name, None))}
{lvy_note}
<div class="kpis">
<div class="kpi"><div class="v">{pct(st['success'] if code != 'lvy' else agg(rows)[2])}</div><div class="l">succès {span}</div></div>
<div class="kpi"><div class="v">{nf(st['groups'] if code != 'lvy' else agg(rows)[0])}</div><div class="l">{groups_word}</div></div>
<div class="kpi"><div class="v">{'1 sur ' + nf(o25, 1) if o25 else '—'}</div><div class="l">{'chance au tirage 2025' if not other else 'cotes du tirage non publiées'}</div></div>
{'' if other else f'''<div class="kpi"><div class="v">{'1 sur ' + nf(st['per_app']) if st['per_app'] else '—'}</div><div class="l">orignal par demande (2024–2025)</div></div>'''}
</div>
<div class="panel"><h3 style="margin-top:0">Cartes et documents</h3><div class="doc-list">{docs_html}</div></div>
{top_html}
<h2>{unit_cap}s de chasse</h2>
<p>{'Un secteur regroupe toutes ses offres (hébergement, arme, groupe simple ou double). ' if not other else ''}Cliquez sur {'une zone' if unit_fr == 'zone' else 'un secteur'} pour le détail par saison{' et par période de chasse' if code != 'dun' else ''}.
Les cartes s'ouvrent dans un nouvel onglet, sur le site du gestionnaire.</p>
<div class="filter"><input type="search" placeholder="Filtrer (ex. 12, chalet)" data-filter="sec" aria-label="Filtrer"><span class="small muted"><span id="sec-count">{len(sec_rows)}</span> {unit_fr}s</span></div>
<div class="table-wrap"><table class="sortable" id="sec"><thead><tr><th>{unit_cap}</th><th>Hébergement</th><th class="num">{groups_word.capitalize()}</th><th class="num">Orignaux</th><th class="num">Succès</th>
{''.join(f'<th class="num">{y}</th>' for y in seasons)}<th>Carte</th></tr></thead><tbody>{''.join(sec_rows)}</tbody></table></div>
<h2>Résultats par saison</h2>
<div class="table-wrap"><table><thead><tr><th>Saison</th><th class="num">{unit_cap}s</th><th class="num">{groups_word.capitalize()}</th><th class="num">Orignaux</th><th class="num">Succès</th><th class="num">Mâles</th><th class="num">Femelles</th><th class="num">Veaux</th><th class="num">Observés</th>{'' if other else '<th class="num">Sommaire Sépaq (groupes / orignaux)</th>'}</tr></thead>
<tbody>{''.join(season_rows)}</tbody></table></div>
{rate_html}
{prod_html}
{'' if other else f"""<h2>Par type d'hébergement</h2>
<div class="table-wrap"><table class="sortable"><thead><tr><th>Hébergement</th><th class="num">Groupes</th><th class="num">Orignaux</th><th class="num">Succès</th>{''.join(f'<th class="num">{y}</th>' for y in seasons)}</tr></thead>
<tbody>{acc_html}</tbody></table></div>"""}
{f'''<h2 id="tirage">Tirage au sort, par code</h2>
<p>Chaque code de tirage correspond à un hébergement et une formule. Les secteurs viennent du
<a href="{DOCS}or-plan-chasse-{code}.pdf">plan de chasse {plan_season}</a> (×N = nombre de séjours offerts dans le secteur) ;
ils peuvent changer d'une année à l'autre, alors que les cotes sont celles des tirages 2024 et 2025.</p>
<div class="filter"><input type="search" placeholder="Filtrer (ex. ORMA02, 12, arc)" data-filter="draw" aria-label="Filtrer les codes"><span class="small muted"><span id="draw-count">{len(draw_rows)}</span> codes</span></div>
<div class="table-wrap"><table class="sortable" id="draw"><thead><tr><th>Code</th><th>Produit</th><th>Hébergement</th><th class="num">Demandes 2024</th><th class="num">Gagnants</th><th class="num">Cote 2024</th><th class="num">Demandes 2025</th><th class="num">Gagnants</th><th class="num">Cote 2025</th><th class="num">Gagnants prévus {plan_season}</th><th>Secteurs {plan_season}</th></tr></thead>
<tbody>{draw_html}</tbody></table></div>''' if draw_html else ''}
<p class="small muted">Sources : <a href="{esc(stats_source(code))}">statistiques de chasse de la réserve</a>{'' if other else f' · <a href="{DOCS}0101-724-document.pdf">sommaire du tirage</a>'}.</p>
"""
        write(out, f"reserves/{code}.html", page(FULL[code], body, 1, "", hero))


def write_sector(out, code, key, us, periods, links, maps, st, rates=None, codes=(), plan_season=None) -> None:
    """Writes one sector (or zone) page."""
    name = SHORT[code]
    other = OTHER.get(code)
    unit_cap = (other["unit"] if other else "secteur").capitalize()
    gw = ("possibilité", "possibilités") if code == "dun" else ("groupe", "groupes")
    zone_rates = [(y, r, src) for y, scope, r, src in (rates or {}).get(code, [])
                  if scope != "reserve" and unit_key(scope) == key]
    seasons = sorted({u["season"] for u in us}, reverse=True)
    g, m, s = agg(us)
    rows = []
    notes = []
    for y in seasons:
        for u in [u for u in us if u["season"] == y]:
            ps = periods.get(u["id"], [])
            grid = "".join(
                f'<span class="{"no" if status == "not_offered" else "h2" if (tot or 0) >= 2 else "h1" if (tot or 0) == 1 else "h0"}" '
                f'title="Période {no}{" (" + ser + ")" if ser not in ("single", None) else ""} : '
                f'{"non offerte" if status == "not_offered" else str(tot or 0) + " orignal(s), case « " + (txt or "") + " »"}">'
                f'{"·" if status == "not_offered" else (tot or 0)}</span>'
                for ser, no, status, tot, txt in ps)
            tags = f'<span class="tag">{esc(TYPE_FR[u["type"]])}</span>'
            if u["combined"]:
                tags += '<span class="tag alt">Combiné orignal-cerf</span>'
            if u["plan"] != "european":
                tags += f'<span class="tag grey">{esc(PLAN.get(u["plan"], u["plan"]))}</span>'
            if u["note"]:
                notes.append(f"{y} : {u['note']}")
            rows.append(
                f'<tr><td>{y}</td><td>{esc(u["sector"])}</td><td>{tags}</td><td class="wrap">{esc(u["lodging"] or "")}'
                f'{"<br><span class=small muted>" + esc(u["product"]) + "</span>" if u["product"] else ""}</td>'
                f'<td>{esc(WEAPON.get(u["weapon"], u["weapon"]))}</td><td class="wrap small">{esc((u["section"] or "").capitalize())}</td>'
                f'<td class="num">{nf(u["groups"])}</td><td class="num">{nf(u["total"])}{"*" if u["note"] else ""}</td>'
                f'<td class="num">{pct(100 * u["total"] / u["groups"] if u["groups"] else None)}</td>'
                f'<td class="num">{nf(u["male"])}</td><td class="num">{nf(u["female"])}</td><td class="num">{nf(u["calf"])}</td>'
                f'<td class="num">{nf(u["seen"])}</td><td><span class="periods">{grid}</span></td></tr>')
    by_season = "".join(
        f'<div class="kpi"><div class="v">{pct(agg([u for u in us if u["season"] == y])[2])}</div>'
        f'<div class="l">{y} · {count(agg([u for u in us if u["season"] == y])[0], *gw)}, {count(agg([u for u in us if u["season"] == y])[1], "orignal", "orignaux")}</div></div>'
        for y in seasons)
    by_season += "".join(f'<div class="kpi"><div class="v">{pct(r)}</div><div class="l">{y} · taux publié par {"la " + esc(other["manager"]) if other else "le gestionnaire"}</div></div>'
                         for y, r, _ in zone_rates if y not in seasons)
    extra = maps["extra"].get(code, [])
    map_html = "".join(f'<a class="btn solid" href="{esc(h)}">{esc(l)}</a>' for l, h in links)
    if not links:
        map_html = f'<p class="small muted" style="margin:0 0 .5rem">{"Le gestionnaire" if other else "La Sépaq"} ne publie pas de carte détaillée pour ce {unit_cap.lower()} ; il figure sur la carte générale.</p>'
    map_html += "".join(f'<a class="btn" href="{esc(doc_url(f))}">{esc(t)}</a>' for t, f in extra[:2])
    if not extra:
        map_html += f'<a class="btn" href="{esc(listing(code))}">Documents de chasse de la réserve</a>'
    codes_html = ""
    if codes and other:
        codes_html = (f'<h2>Codes d\'inscription au tirage</h2><p>Selon le <a href="https://duniere.com/images/Upload/Files/tirage/detail_forfait.pdf">détail des forfaits {plan_season}</a>, '
                      f'ce {unit_cap.lower()} est offert sous {count(len(codes), "code", "codes")}. La {esc(other["manager"])} ne publie pas les cotes de son tirage ; '
                      "le succès est celui de l'ensemble du code, tous secteurs confondus, à la dernière saison.</p>"
                      '<div class="table-wrap"><table class="sortable"><thead><tr><th>Code</th><th>Forfait</th>'
                      f'<th class="num">Groupes du code en {plan_season}</th><th class="num">Succès du code</th></tr></thead><tbody>'
                      + "".join(f'<tr><td><code>{esc(pc)}</code></td><td class="wrap">{esc(d)}</td><td class="num">{nf(n)}</td>'
                                f'<td class="num">{(pct(float(r[8])) + f" ({r[0]})") if r else pct(None)}</td></tr>'
                                for pc, d, n, r in codes)
                      + f'</tbody></table></div><p class="small"><a href="../{code}.html#tirage">Tous les codes de la réserve →</a></p>')
    elif codes:
        codes_html = (f'<h2>Codes de tirage</h2><p>Selon le <a href="{DOCS}or-plan-chasse-{code}.pdf">plan de chasse {plan_season}</a>, '
                      f'ce {unit_cap.lower()} est offert sous {count(len(codes), "code", "codes")} de tirage. Les cotes sont celles des tirages 2024 et 2025 pour l\'ensemble du code, tous secteurs confondus.</p>'
                      '<div class="table-wrap"><table class="sortable"><thead><tr><th>Code</th><th>Produit</th><th>Hébergement</th>'
                      f'<th class="num">Séjours ici en {plan_season}</th><th class="num">Cote 2024</th><th class="num">Cote 2025</th></tr></thead><tbody>'
                      + "".join(f'<tr><td><code>{esc(pc)}</code></td><td class="wrap">{esc(d)}</td><td>{esc(TYPE_FR[t])}</td>'
                                f'<td class="num">{nf(n)}</td>{odds_cell(ys, 2024)}{odds_cell(ys, 2025)}</tr>'
                                for pc, d, t, ys, n in codes)
                      + f'</tbody></table></div><p class="small"><a href="../{code}.html#tirage">Tous les codes de tirage de la réserve →</a></p>')
    rel_success = (f"{'au-dessus de' if s > st['success'] else 'sous'} la moyenne de la réserve ({pct(st['success'])})"
                   if s is not None and st["success"] and code != "lvy" else "")
    body = f"""{crumbs(2, (name, f'reserves/{code}.html'), (f'{unit_cap} {key}', None))}
<h1>{unit_cap} {esc(key)} <span class="muted" style="font-weight:400;font-size:.6em">· {esc(FULL[code])}</span></h1>
<p class="lead">{count(g, *gw)} et {count(m, "orignal", "orignaux")} {f"en {seasons[0]}" if len(seasons) == 1 else f"de {seasons[-1]} à {seasons[0]}"}, soit un succès de {pct(s)}{', ' + rel_success if rel_success else ''}.</p>
<div class="panel"><h3 style="margin-top:0">Cartes</h3><div class="doc-list">{map_html}</div></div>
<div class="kpis">{by_season}</div>
{codes_html}
<h2>Détail des offres</h2>
<p class="small">Une ligne par offre et par saison, comme dans les rapports {'du gestionnaire' if other else 'de la Sépaq'}.{' Dunière ne publie pas la récolte par période.' if code == 'dun' else ''}{'' if code == 'dun' else ''' La grille montre la récolte de chaque période de chasse
(du début à la fin de la saison) ; « · » indique une période non offerte. Survolez une case pour le détail.'''}</p>
<div class="table-wrap"><table><thead><tr><th>Saison</th><th>Libellé</th><th>Type</th><th>Hébergement / produit</th><th>Arme</th><th>Section du rapport</th>
<th class="num">{gw[1].capitalize()}</th><th class="num">Orignaux</th><th class="num">Succès</th><th class="num">Mâles</th><th class="num">Femelles</th><th class="num">Veaux</th><th class="num">Observés</th><th>Récolte par période</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
{'' if code == 'dun' else '''<p class="legend"><span class="periods"><span class="h0">0</span><span class="h1">1</span><span class="h2">2</span><span class="no">·</span></span>
 aucun orignal · un orignal · deux ou plus · période non offerte</p>'''}
{''.join(f'<p class="note">* {esc(n)}</p>' for n in notes)}
{f'<p class="note">{esc(other["note"])}</p>' if other else ''}
<p><a href="../{code}.html">← {'Toutes les zones' if unit_cap == 'Zone' else 'Tous les secteurs'} · {esc(FULL[code])}</a></p>
"""
    write(out, f"reserves/{code}/{slugify(key)}.html", page(f"{unit_cap} {key} – {name}", body, 2))


def write(out: str, rel: str, text: str) -> None:
    """Writes one file under the output folder.

    Links to Sépaq documents (maps, KML files, PDFs) open in a new tab, so the
    reader keeps their place in the site.
    """
    text = re.sub(r'<a ((?:class="[^"]*" )?href="(?:' + re.escape(DOCS) + r'[^"]*|https?://[^"]+\.(?:pdf|kmz|zip))")',
                  r'<a \1 target="_blank" rel="noopener"', text)
    path = os.path.join(out, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--maps", default=os.path.join(os.path.dirname(__file__), "maps.json"))
    args = ap.parse_args()
    build(args.db, args.out, args.maps)
    n = sum(len(f) for _, _, f in os.walk(args.out))
    print(f"wrote {n} files to {args.out}")
