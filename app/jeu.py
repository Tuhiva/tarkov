"""Données du jeu (Escape from Tarkov, mode PvE), prises chez tarkov.dev et rangées pour la page.

Source : les fichiers publics de tarkov.dev (https://json.tarkov.dev/endpoints), qui marchent même quand leur API
GraphQL est en panne. Noms en français et en anglais. Les plans des cartes viennent du dépôt public
the-hideout/tarkov-dev-svg-maps, leur calage (où placer un point du jeu sur le plan) de the-hideout/tarkov-dev.

Bibliothèque standard Python uniquement. Le serveur appelle `mettre_a_jour(dossier)` au démarrage puis toutes les
12 heures ; en cas d'échec, les données d'avant restent en place.
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

SOURCE = os.environ.get("TARKOV_SOURCE") or "https://json.tarkov.dev/pve/"
CALAGE = "https://raw.githubusercontent.com/the-hideout/tarkov-dev/main/src/data/maps.json"
PLANS = "https://raw.githubusercontent.com/the-hideout/tarkov-dev-svg-maps/main/"
FICHIERS = ["tasks", "tasks_fr", "tasks_en", "hideout", "hideout_fr", "hideout_en", "maps", "maps_fr", "maps_en",
            "traders", "traders_fr", "traders_en", "items", "items_fr", "items_en"]
LISTE_MAX = 60        # au-delà, une liste d'objets acceptés (« n'importe quelle arme ») n'est pas détaillée
STATUTS = {"complete": "c", "active": "a", "failed": "f"}
AGENT = "quetes-tarkov/1 (appli perso)"


# ----- téléchargement -----------------------------------------------------------------------------------------------
def lire_url(url, maxi=80_000_000, essais=3):
    erreur = None
    for i in range(essais):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read(maxi + 1)
            if len(data) > maxi:
                raise ValueError(f"fichier trop gros : {url}")
            return data
        except Exception as e:      # réseau, HTTP, taille
            erreur = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"{url} : {erreur}")


def lire_brut(source_dir=None):
    """Les fichiers bruts de tarkov.dev : {nom: data}. Depuis un dossier local (essais) ou depuis internet."""
    brut = {}
    for nom in FICHIERS:
        if source_dir:
            chemin = Path(source_dir) / f"{nom}.json"
            texte = chemin.read_bytes() if chemin.exists() else b'{"data":{}}'
        else:
            texte = lire_url(SOURCE + nom)
        j = json.loads(texte)
        brut[nom] = j.get("data", j) if isinstance(j, dict) else {}
    if source_dir and (Path(source_dir) / "calage.json").exists():
        brut["calage"] = json.loads((Path(source_dir) / "calage.json").read_text(encoding="utf-8"))
    elif source_dir:
        brut["calage"] = []
    else:
        brut["calage"] = json.loads(lire_url(CALAGE, 5_000_000))
    return brut


# ----- mise en forme pour la page -----------------------------------------------------------------------------------
def _pos(p):
    if not isinstance(p, dict):
        return None
    try:
        return [round(float(p["x"]), 1), round(float(p["z"]), 1), round(float(p.get("y") or 0), 1)]
    except (KeyError, TypeError, ValueError):
        return None


def _calages(calage):
    """normalizedName de la carte → réglages du plan (seulement les plans en SVG)."""
    r = {}
    for groupe in calage if isinstance(calage, list) else []:
        for m in groupe.get("maps", []):
            if m.get("projection") != "interactive" or not m.get("svgPath") or not m.get("transform"):
                continue
            fichier = m["svgPath"].rsplit("/", 1)[-1]
            if not re.fullmatch(r"[A-Za-z0-9_-]+\.svg", fichier):
                continue
            reglage = {"fichier": fichier, "couche": m.get("svgLayer") or "", "t": m["transform"],
                       "r": m.get("coordinateRotation") or 0, "b": m.get("svgBounds") or m.get("bounds")}
            for cle in [m.get("key"), groupe.get("normalizedName")] + list(m.get("altMaps") or []):
                if cle and cle not in r:
                    r[cle] = reglage
    return r


def construire(brut):
    """Les données rangées pour la page (un seul fichier JSON, environ 1 Mo)."""
    noms_objets = _noms_objets(brut)

    def tr(fr_en, cle, repli=""):
        fr, en = brut.get(fr_en + "_fr") or {}, brut.get(fr_en + "_en") or {}
        e = en.get(cle) if isinstance(en.get(cle), str) else repli
        f = fr.get(cle) if isinstance(fr.get(cle), str) and fr.get(cle).strip() else e
        if f == e or anglais(f):        # pas de version française chez tarkov.dev (ou laissée en anglais) : on traduit
            f = traduire(f, noms_objets)
        return f, e

    taches = (brut.get("tasks") or {}).get("tasks") or {}
    objets_quete = (brut.get("tasks") or {}).get("questItems") or {}
    items = (brut.get("items") or {}).get("items") or {}
    cartes_brutes = (brut.get("maps") or {}).get("maps") or {}
    planque_brute = brut.get("hideout") or {}
    marchands_bruts = brut.get("traders") or {}
    if not taches:
        raise ValueError("aucune quête dans les données reçues")

    utiles = set()

    def liste_objets(ids):
        ids = [i for i in (ids or []) if isinstance(i, str)]
        if len(ids) > LISTE_MAX:
            return None, len(ids)
        utiles.update(ids)
        return ids, len(ids)

    quetes = []
    qo = {}
    for t in taches.values():
        if not isinstance(t, dict) or not t.get("id"):
            continue
        n, e = tr("tasks", f"{t['id']} name", t.get("normalizedName", ""))
        q = {"id": t["id"], "n": n, "e": e, "m": t.get("trader") or "", "lv": t.get("minPlayerLevel") or 0}
        if t.get("map"):
            q["c"] = t["map"]
        if t.get("kappaRequired"):
            q["k"] = 1
        if t.get("lightkeeperRequired"):
            q["lk"] = 1
        if t.get("factionName") in ("BEAR", "USEC"):
            q["f"] = t["factionName"]
        if t.get("wikiLink"):
            q["w"] = t["wikiLink"]
        req = []
        for r in t.get("taskRequirements") or []:
            if isinstance(r, dict) and r.get("task"):
                req.append([r["task"], "".join(STATUTS.get(s, "") for s in r.get("status") or []) or "c"])
        if req:
            q["r"] = req
        tl = []
        for r in t.get("traderRequirements") or []:     # niveau (ou réputation) de marchand demandé
            if isinstance(r, dict) and r.get("trader") and isinstance(r.get("value"), (int, float)):
                tl.append([r["trader"], "r" if r.get("requirementType") == "reputation" else "l", r["value"]])
        if tl:
            q["tl"] = tl
        cles = []
        for nk in t.get("neededKeys") or []:
            ks, _ = liste_objets(nk.get("keys"))
            if ks:
                cles.append([nk.get("map") or "", ks])
        if cles:
            q["cl"] = cles
        objs = []
        for o in t.get("objectives") or []:
            if not isinstance(o, dict) or not o.get("id"):
                continue
            d, de = tr("tasks", o.get("description") or o["id"])
            ob = {"id": o["id"], "t": o.get("type") or "", "d": d, "de": de}
            if o.get("optional"):
                ob["op"] = 1
            if isinstance(o.get("count"), int) and o["count"] > 1:
                ob["n"] = o["count"]
            if o.get("foundInRaid"):
                ob["fir"] = 1
            for cle in ("items", "useAny"):
                if o.get(cle):
                    ids, total = liste_objets(o[cle])
                    if ids is None:
                        ob["ni"] = total            # trop de choix : « n'importe lequel parmi … »
                    else:
                        ob["i"] = ids
            if o.get("item"):
                ids, _ = liste_objets([o["item"]])
                ob["i"] = ids
            if o.get("markerItem"):
                liste_objets([o["markerItem"]])
                ob["mk"] = o["markerItem"]
            if o.get("questItem"):
                qid = o["questItem"]
                ob["q"] = qid
                brut_q = objets_quete.get(qid) or {}
                qn, qe = tr("tasks", f"{qid} Name", brut_q.get("normalizedName", ""))
                qo[qid] = {"n": qn, "e": qe}
                if brut_q.get("iconLink"):
                    qo[qid]["ic"] = brut_q["iconLink"]
            cartes = [c for c in (o.get("maps") or []) if isinstance(c, str)]
            if cartes:
                ob["c"] = cartes
            pts = []
            for z in o.get("zones") or []:
                p = _pos(z.get("position")) if isinstance(z, dict) else None
                if p and z.get("map"):
                    pts.append([z["map"]] + p)
            for loc in o.get("possibleLocations") or []:
                for p in (loc.get("positions") or [])[:12]:
                    p = _pos(p)
                    if p and loc.get("map"):
                        pts.append([loc["map"]] + p)
            vus, uniques = set(), []
            for p in pts:
                k = (p[0], round(p[1]), round(p[2]))
                if k not in vus:
                    vus.add(k)
                    uniques.append(p)
            if uniques:
                ob["p"] = uniques[:40]
            rk = []
            for groupe in o.get("requiredKeys") or []:
                ids, _ = liste_objets(groupe if isinstance(groupe, list) else [groupe])
                if ids:
                    rk.append(ids)
            if rk:
                ob["k"] = rk
            if o.get("targetNames"):
                ob["ci"] = [tr("tasks", x, x)[0] for x in o["targetNames"] if isinstance(x, str)][:6]
            if o.get("exitName"):
                ob["x"] = o["exitName"]
            if o.get("type") == "playerLevel" and o.get("playerLevel"):
                ob["lv"] = o["playerLevel"]
            objs.append(ob)
        q["o"] = objs
        quetes.append(q)

    planque = []
    for s in planque_brute.values():
        if not isinstance(s, dict) or not s.get("id"):
            continue
        n, e = tr("hideout", s.get("name") or "", s.get("normalizedName", ""))
        niveaux = []
        for lv in sorted(s.get("levels") or [], key=lambda x: x.get("level") or 0):
            its = []
            for r in lv.get("itemRequirements") or []:
                it = r.get("item")
                if isinstance(it, str):
                    utiles.add(it)
                    fir = 1 if (r.get("attributes") or {}).get("foundInRaid") is True else 0
                    its.append([it, r.get("count") or 1, fir])
            sts = [[r.get("station"), r.get("level")] for r in lv.get("stationLevelRequirements") or [] if r.get("station")]
            niveaux.append({"l": lv.get("level") or 0, "it": its, "st": sts})
        if niveaux:
            planque.append({"id": s["id"], "n": n, "e": e, "nv": niveaux})
    planque.sort(key=lambda s: s["n"].lower())

    objets = {}
    for i in sorted(utiles):
        it = items.get(i) or {}
        n, e = tr("items", f"{i} Name", it.get("normalizedName", i))
        s, se = tr("items", f"{i} ShortName", "")
        o = {"n": n, "e": e}
        if s and s != n:
            o["s"] = s
        if se and se != e and se != s:
            o["se"] = se
        if it.get("iconLink"):
            o["ic"] = it["iconLink"]
        if it.get("wikiLink"):
            o["w"] = it["wikiLink"]
        objets[i] = o

    calages = _calages(brut.get("calage"))
    cartes = {}
    for c in cartes_brutes.values():
        if not isinstance(c, dict) or not c.get("id"):
            continue
        n, e = tr("maps", f"{c['id']} Name", c.get("normalizedName", ""))
        carte = {"n": n, "e": e, "nn": c.get("normalizedName") or ""}
        ex = []
        for x in c.get("extracts") or []:
            p = _pos(x.get("position"))
            if p:
                nom = tr("maps", x.get("name") or "", x.get("name") or "")[0]
                ex.append([nom, x.get("faction") or "", p[0], p[1]])
        if ex:
            carte["ex"] = ex
        cal = calages.get(carte["nn"])
        if cal:
            carte["plan"] = cal
        cartes[c["id"]] = carte

    marchands = {}
    for m in marchands_bruts.values():
        if isinstance(m, dict) and m.get("id"):
            n, e = tr("traders", f"{m['id']} Nickname", m.get("normalizedName", ""))
            marchands[m["id"]] = {"n": n, "e": e, "nn": m.get("normalizedName") or ""}
            if m.get("imageLink"):
                marchands[m["id"]]["img"] = m["imageLink"]

    return {"version": 1, "mode": "pve", "quetes": quetes, "objetsQuete": qo, "objets": objets, "cartes": cartes,
            "marchands": marchands, "planque": planque}


# ----- plans des cartes ---------------------------------------------------------------------------------------------
def preparer_plan(texte, couche):
    """Plan SVG prêt à afficher dans une balise <img> : seulement le rez-de-chaussée, rien d'actif. Renvoie (svg, viewBox)."""
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    racine = ET.fromstring(texte)
    ns = "{http://www.w3.org/2000/svg}"
    if racine.tag != ns + "svg":
        raise ValueError("ce n'est pas un SVG")
    vb = [float(x) for x in (racine.get("viewBox") or "").replace(",", " ").split()]
    if len(vb) != 4:
        raise ValueError("viewBox manquant")
    for el in list(racine.iter()):
        for enfant in list(el):
            if enfant.tag in (ns + "script", ns + "foreignObject", "script", "foreignObject"):
                el.remove(enfant)
        for att in list(el.attrib):
            if att.lower().startswith("on") or (att.endswith("href") and not el.attrib[att].startswith("#")):
                del el.attrib[att]
    for g in list(racine):
        if g.tag == ns + "g" and g.get("id"):
            garder = g.get("id") == couche or g.get("data-keep-with-group") == couche
            if not garder:
                g.set("style", "display:none")
    racine.set("preserveAspectRatio", "none")
    return ET.tostring(racine, encoding="unicode").encode("utf-8"), vb


def ecrire_fichier(chemin, contenu):
    tmp = chemin.with_suffix(chemin.suffix + ".tmp")
    tmp.write_bytes(contenu)
    os.replace(tmp, chemin)


def mettre_a_jour(dossier, source_dir=None, journal=sys.stderr):
    """Télécharge, range et enregistre jeu.json + les plans. Renvoie le dict rangé. Exception si ça échoue."""
    dossier = Path(dossier)
    plans = dossier / "plans"
    plans.mkdir(parents=True, exist_ok=True)
    jeu = construire(lire_brut(source_dir))
    for carte in jeu["cartes"].values():
        plan = carte.get("plan")
        if not plan:
            continue
        nom = plan["fichier"]
        try:
            if source_dir:
                chemin = Path(source_dir) / "plans" / nom
                texte = chemin.read_bytes() if chemin.exists() else None
            else:
                texte = lire_url(PLANS + nom, 20_000_000)
            if texte is None:
                raise FileNotFoundError(nom)
            svg, vb = preparer_plan(texte, plan["couche"])
            ecrire_fichier(plans / nom, svg)
            plan["vb"] = vb
        except Exception as e:      # un plan manquant n'empêche pas le reste
            journal.write(f"plan {nom} : {e}\n")
            if (plans / nom).exists() and plan.get("vb") is None:
                try:
                    _, vb = preparer_plan((plans / nom).read_bytes(), plan["couche"])
                    plan["vb"] = vb
                except Exception:
                    carte.pop("plan", None)
            else:
                carte.pop("plan", None)
    jeu["maj"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    ecrire_fichier(dossier / "jeu.json", json.dumps(jeu, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return jeu



# ---------------------------------------------------------------------------
# Traductions françaises des textes que tarkov.dev ne donne qu'en anglais (demande de Tuhiva, 04/12/2026).
# Texte anglais exact → français. Ce qui n'est pas dans la liste passe par les règles de traduire().
# ----- Cartes du wiki français (escapefromtarkov.fandom.com/fr), demande de Tuhiva le 04/12/2026 ----------------------
# Le serveur télécharge les images des cartes et les garde dans donnees/jeu/wiki/ : elles s'ouvrent dans l'appli.
# Contenu du wiki sous licence CC BY-SA : la page affiche la source de chaque image.
WIKI_API = "https://escapefromtarkov.fandom.com/fr/api.php"
WIKI_API_EN = "https://escapefromtarkov.fandom.com/api.php"
WIKI_SAUTER = {"night-factory", "the-lab-dark", "ground-zero-21", "ground-zero-tutorial", "infected-lab", "infected-factory"}
WIKI_MAX_IMAGES = 4
WIKI_TOTAL_MAX = 200_000_000     # toutes les images ensemble, au plus
WIKI_FORMATS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
_WIKI_MOTS = re.compile(r"(map|carte)", re.I)
_WIKI_PAS = re.compile(r"(icon|ic[oô]ne|logo|banni|banner|loading|chargement)", re.I)


def wiki_appel(params, api=WIKI_API):
    params = dict(params, format="json", formatversion="2")
    return json.loads(lire_url(api + "?" + urllib.parse.urlencode(params), maxi=5_000_000))


def wiki_candidats(fichiers):
    """Parmi les fichiers d'une page du wiki, ceux qui peuvent être une carte (image, pas une icône)."""
    garde = []
    for t in fichiers:
        nom = t.split(":", 1)[-1]
        if re.search(r"\.(png|jpe?g|webp)$", nom, re.I) and not _WIKI_PAS.search(nom):
            garde.append(t)
    return garde[:50]


def wiki_choisir(infos):
    """infos : {titre: imageinfo}. Les grandes images (une carte fait au moins 1000 px), celles dont le nom
    dit « map » ou « carte » d'abord, puis les plus grandes. WIKI_MAX_IMAGES au plus."""
    ok = []
    for t, ii in infos.items():
        l, h = ii.get("width") or 0, ii.get("height") or 0
        if max(l, h) >= 1000 and min(l, h) >= 500 and ii.get("mime") in WIKI_FORMATS:
            ok.append((0 if _WIKI_MOTS.search(t.split(":", 1)[-1]) else 1, -l * h, t))
    return [t for _, _, t in sorted(ok)][:WIKI_MAX_IMAGES]


def wiki_page(nom_fr, nom_en, api=WIKI_API):
    """Titre de la page du wiki pour une carte, et ses images. (None, []) si rien trouvé."""
    for titre in (nom_fr, nom_en):
        if not titre:
            continue
        r = wiki_appel({"action": "query", "titles": titre, "redirects": "1", "prop": "images", "imlimit": "200"}, api)
        for p in (r.get("query") or {}).get("pages") or []:
            if not p.get("missing") and p.get("ns") == 0:
                return p["title"], [i["title"] for i in p.get("images") or []]
    return None, []


def _wiki_une_carte(nn, noms, api, neuf, budget):
    """Cherche la carte sur un wiki (api) : (page, lien, images) ou (None, raison, [])."""
    page, fichiers = wiki_page(noms[0], noms[1] if len(noms) > 1 else None, api)
    if not page:
        return None, "page introuvable", []
    candidats = wiki_candidats(fichiers)
    if not candidats:
        return None, f"« {page} » : aucune image", []
    r = wiki_appel({"action": "query", "titles": "|".join(candidats), "prop": "imageinfo",
                    "iiprop": "url|size|mime", "iiurlwidth": "2400"}, api)
    infos = {p["title"]: (p.get("imageinfo") or [{}])[0] for p in (r.get("query") or {}).get("pages") or []}
    choisis = wiki_choisir(infos)
    if not choisis:
        return None, f"« {page} » : {len(candidats)} images, aucune assez grande", []
    images = []
    for t in choisis:
        ii = infos.get(t) or {}
        ext = WIKI_FORMATS.get(ii.get("mime"))
        url = ii.get("thumburl") or ii.get("url")
        if not ext or not url or not (url.startswith("https://") or api.startswith("http://127.0.0.1:")):
            continue
        try:
            data = lire_url(url, maxi=15_000_000, essais=2)
        except Exception:
            continue
        budget[0] += len(data)
        if budget[0] > WIKI_TOTAL_MAX:
            raise RuntimeError("trop d'images, on s'arrête là")
        f = f"{nn}-{len(images) + 1}.{ext}"
        (neuf / f).write_bytes(data)
        images.append({"f": f, "titre": t.split(":", 1)[-1].rsplit(".", 1)[0],
                       "l": ii.get("thumbwidth") or ii.get("width") or 0,
                       "h": ii.get("thumbheight") or ii.get("height") or 0,
                       "source": ii.get("descriptionurl") or ""})
        time.sleep(0.3)
    if not images:
        return None, f"« {page} » : images illisibles", []
    return page, api.rsplit("/", 1)[0] + "/wiki/" + urllib.parse.quote(page.replace(" ", "_")), images


def wiki_cartes(dossier, cartes, api=WIKI_API, journal=sys.stderr, api_en=None, notes=None):
    """Télécharge les cartes du wiki pour chaque carte du jeu. Écrit dossier/wiki/ (index.json + images).
    D'abord le wiki français ; s'il n'a rien pour une carte, le wiki anglais (api_en), avec le nom anglais.
    On prépare tout à côté et on remplace d'un coup : en cas d'échec, l'ancienne version reste.
    notes (liste) reçoit ce qui n'a pas marché, carte par carte."""
    dossier = Path(dossier)
    notes = notes if notes is not None else []
    neuf = dossier / "wiki.tmp"
    if neuf.exists():
        for f in neuf.iterdir():
            f.unlink()
    neuf.mkdir(parents=True, exist_ok=True)
    index, vus, budget = {}, set(), [0]
    for c in cartes:
        nn = c.get("nn") or ""
        if not re.fullmatch(r"[a-z0-9-]{1,40}", nn) or nn in WIKI_SAUTER or nn in vus:
            continue
        vus.add(nn)
        essais = [(api, [c.get("n"), c.get("e")], "fr")] + ([(api_en, [c.get("e")], "en")] if api_en and c.get("e") else [])
        raisons = []
        for a, noms, langue in essais:
            try:
                page, lien, images = _wiki_une_carte(nn, noms, a, neuf, budget)
            except Exception as e:      # une carte en échec n'empêche pas les autres
                m = str(e)
                if m.startswith("http") and " : " in m:
                    m = m.split(" : ", 1)[1]       # sans l'adresse, trop longue
                page, lien, images = None, f"erreur : {m[:160]}", []
            if page:
                index[nn] = {"page": page, "lien": lien, "images": images, "langue": langue}
                break
            raisons.append(f"wiki {langue} : {lien}")
        if nn not in index:
            notes.append(f"{c.get('n')} : " + " ; ".join(raisons))
            journal.write(f"wiki : {notes[-1]}\n")
    if not index:
        raise RuntimeError("aucune carte trouvée. " + " | ".join(notes[:3]))
    (neuf / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    final, ancien = dossier / "wiki", dossier / "wiki.ancien"
    if ancien.exists():
        for f in ancien.iterdir():
            f.unlink()
        ancien.rmdir()
    if final.exists():
        os.replace(final, ancien)
    os.replace(neuf, final)
    if ancien.exists():
        for f in ancien.iterdir():
            f.unlink()
        ancien.rmdir()
    return index


TRADUCTIONS = {
    "Launch a yellow signal flare at the train depot on Reserve": "Tirer une fusée éclairante jaune au dépôt ferroviaire sur Base militaire",
    "Eliminate any target at the train depot on Reserve": "Éliminer n'importe quelle cible au dépôt ferroviaire sur Base militaire",
    "Gain the Fatigue status effect and maintain it for 8 minutes": "Obtenir l'effet Fatigue et le garder pendant 8 minutes",
    "Find the item in raid: Bars A-2607 95Kh18 knive": "Trouver en raid : couteau Bars A-2607 95Kh18",
    "Stash a Gas analyzer in the med lab on Factory": "Cacher un analyseur de gaz dans le labo médical sur Usine",
    "Eliminate PMC operatives with Scav weapons while wearing the specified gear on Customs": "Éliminer des PMC avec des armes de Scav en portant l'équipement indiqué sur Douanes",
    "Hand over the item: Dogtag BEAR (Level 20 or higher)": "Remettre : plaque d'identité BEAR (niveau 20 ou plus)",
    "Hand over the item: Dogtag USEC (Level 20 or higher)": "Remettre : plaque d'identité USEC (niveau 20 ou plus)",
    "Locate the first pharmacy on Primorsky Ave on Streets of tarkov": "Trouver la première pharmacie de l'avenue Primorsky sur Rues de Tarkov",
    "Locate the second pharmacy on Primorsky Ave on Streets of tarkov": "Trouver la deuxième pharmacie de l'avenue Primorsky sur Rues de Tarkov",
    "Locate the pharmacy near Cardinal apartment complex on Streets of tarkov": "Trouver la pharmacie près du complexe d'appartements Cardinal sur Rues de Tarkov",
    "Eliminate any target with headshots using a 12ga shotgun on Streets of tarkov": "Éliminer n'importe quelle cible d'une balle dans la tête avec un fusil à pompe calibre 12 sur Rues de Tarkov",
    "Crossroads": "Carrefour",
    "Emercom Checkpoint": "Poste de contrôle Emercom",
    "Helicopter": "Hélicoptère",
    "Railroad to Reserve": "Rails vers la base militaire",
    "Railway Exfil": "Extraction chemin de fer",
    "Stolen weapon case": "Mallette d'armes volées",
    "Box with supplies for Rogues": "Caisse de ravitaillement pour les Rogues",
    "Case with goods for the smugglers #1": "Mallette de marchandises pour les contrebandiers n° 1",
    "Case with goods for the smugglers #2": "Mallette de marchandises pour les contrebandiers n° 2",
    "Nuclear power unit control log": "Journal de contrôle du réacteur nucléaire",
    "6B45 body armor (EMR)": "Gilet pare-balles 6B45 (EMR)",
    "A Big Loss": "Une grosse perte",
    "A Difficult Choice": "Un choix difficile",
    "A Familiar Face...": "Un visage familier...",
    "A Wedge Between Us": "Un coin entre nous",
    "AMG-10 hydraulic fluid": "Liquide hydraulique AMG-10",
    "Aid Stations": "Postes de secours",
    "Akimbo": "Akimbo",
    "All This Filth...": "Toute cette saleté...",
    "Antique Enthusiast": "Passionné d'antiquités",
    "Arena Business [PVE ZONE]": "Les affaires de l'Arena [JcE]",
    "Audiophile": "Audiophile",
    "Audit": "Audit",
    "Balaclava (Born to Die)": "Cagoule (Born to Die)",
    "Balaclava (Green)": "Cagoule (verte)",
    "Balaclava (Not Nice)": "Cagoule (Not Nice)",
    "Balaclava (Scars)": "Cagoule (cicatrices)",
    "Balaclava (Scratches)": "Cagoule (griffures)",
    "Balaclava (Yellow)": "Cagoule (jaune)",
    "Balaclava (Zaebtsa)": "Cagoule (Zaebtsa)",
    "Battery Change": "Changement de batterie",
    "Beyond the Red Meat": "Au-delà de la viande rouge",
    "Blood in the Water": "Du sang dans l'eau",
    "Bottle of YMXC water": "Bouteille d'eau YMXC",
    "Bring a yellow signal flare into raid": "Emporter une fusée éclairante jaune en raid",
    "Bring an MS2000 Marker into raid": "Emporter une balise MS2000 en raid",
    "CENS ProFlex DX5 tactical earplug": "Bouchon d'oreille tactique CENS ProFlex DX5",
    "Can of GigaBeef meat": "Boîte de viande GigaBeef",
    "Can't Drink Away Skill": "Le talent ne se noie pas dans l'alcool",
    "Cargo X": "Cargaison X",
    "Champion's helmet": "Casque du champion",
    "Charity": "Charité",
    "Check the first armory in the eastern barracks (Black Pawn) on Reserve": "Fouiller la première armurerie de la caserne est (Pion noir) sur Base militaire",
    "Check the first armory in the southern barracks (White Pawn) on Reserve": "Fouiller la première armurerie de la caserne sud (Pion blanc) sur Base militaire",
    "Check the second armory in the eastern barracks (Black Pawn) on Reserve": "Fouiller la deuxième armurerie de la caserne est (Pion noir) sur Base militaire",
    "Check the second armory in the southern barracks (White Pawn) on Reserve": "Fouiller la deuxième armurerie de la caserne sud (Pion blanc) sur Base militaire",
    "Chemical Experiments": "Expériences chimiques",
    "Claim a trophy from The Wedge": "Prendre un trophée sur The Wedge",
    "Cold Fear infrared balaclava (Alien)": "Cagoule infrarouge Cold Fear (Alien)",
    "Cold Fear infrared balaclava (Blue Moss)": "Cagoule infrarouge Cold Fear (Blue Moss)",
    "Cold Fear infrared balaclava (DNC)": "Cagoule infrarouge Cold Fear (DNC)",
    "Cold Fear infrared balaclava (Kukla)": "Cagoule infrarouge Cold Fear (Kukla)",
    "Cold Fear infrared balaclava (M90)": "Cagoule infrarouge Cold Fear (M90)",
    "Cold Fear infrared balaclava (MultiCam Alpine)": "Cagoule infrarouge Cold Fear (MultiCam Alpine)",
    "Cold Fear infrared balaclava (Typhon)": "Cagoule infrarouge Cold Fear (Typhon)",
    "Colleagues": "Collègues",
    "Complete the task Hold the Lead": "Terminer la quête « Garder la tête »",
    "Complete the task Professional Fitness - Part 2": "Terminer la quête « Forme professionnelle - Partie 2 »",
    "Complete the task To Great Heights! - Part 6": "Terminer la quête « Vers les sommets ! - Partie 6 »",
    "Corporate Perks": "Avantages de l'entreprise",
    "Demonstration Model": "Modèle de démonstration",
    "DesmondPilak CD": "CD de DesmondPilak",
    "DevTac Ronin helmet": "Casque DevTac Ronin",
    "Diamond Age NeoSteel High Cut helmet (Aces)": "Casque Diamond Age NeoSteel High Cut (Aces)",
    "District Patrol": "Ronde de quartier",
    "Documents": "Documents",
    "Dogtag BEAR": "Plaque d'identité BEAR",
    "Dogtag USEC": "Plaque d'identité USEC",
    "Dollars": "Dollars",
    "Double dogtag BEAR": "Double plaque d'identité BEAR",
    "Double dogtag USEC": "Double plaque d'identité USEC",
    "Dunduk floppy disk": "Disquette de Dunduk",
    "Ease the Move": "Faciliter le déménagement",
    "Easy Job": "Boulot tranquille",
    "Easy-Breezy": "Fastoche",
    "Eliminate BEAR PMC operatives on Lighthouse, Ground Zero, Reserve, Shoreline, or Streets of Tarkov": "Éliminer des PMC BEAR sur Phare, Point zéro, Base militaire, Littoral ou Rues de Tarkov",
    "Eliminate PMC operatives": "Éliminer des PMC",
    "Eliminate PMC operatives at the specified Scav bases on Customs, Shoreline, or Woods": "Éliminer des PMC dans les bases Scav indiquées sur Douanes, Littoral ou Bois",
    "Eliminate PMC operatives from less than 25 meters away with a bolt-action rifle": "Éliminer des PMC à moins de 25 mètres avec un fusil à verrou",
    "Eliminate PMC operatives on Factory": "Éliminer des PMC sur Usine",
    "Eliminate PMC operatives on Interchange": "Éliminer des PMC sur Échangeur",
    "Eliminate PMC operatives while using an active headset without wearing any armor or helmet": "Éliminer des PMC avec un casque audio actif, sans gilet pare-balles ni casque",
    "Eliminate PMC operatives while wearing 6B43 body armor and Kiver-M helmet on Factory": "Éliminer des PMC en portant le gilet 6B43 et le casque Kiver-M sur Usine",
    "Eliminate PMC operatives while wearing the TSh-4M-L soft tank crew helmet": "Éliminer des PMC en portant le casque souple de tankiste TSh-4M-L",
    "Eliminate PMC operatives with Light machine guns": "Éliminer des PMC avec des mitrailleuses légères",
    "Eliminate PMC operatives with a bolt-action rifle headshot on Customs or Lighthouse": "Éliminer des PMC d'une balle dans la tête au fusil à verrou sur Douanes ou Phare",
    "Eliminate PMC operatives with a bolt-action rifle headshot on Interchange or Ground Zero": "Éliminer des PMC d'une balle dans la tête au fusil à verrou sur Échangeur ou Point zéro",
    "Eliminate PMC operatives with a bolt-action rifle headshot on Streets of Tarkov or Shoreline": "Éliminer des PMC d'une balle dans la tête au fusil à verrou sur Rues de Tarkov ou Littoral",
    "Eliminate PMC operatives with a bolt-action rifle headshot on Woods or Reserve": "Éliminer des PMC d'une balle dans la tête au fusil à verrou sur Bois ou Base militaire",
    "Eliminate PMC operatives with a bolt-action rifle with night or thermal scope": "Éliminer des PMC avec un fusil à verrou équipé d'une lunette de vision nocturne ou thermique",
    "Eliminate PMC operatives with a bolt-action rifle without dying": "Éliminer des PMC avec un fusil à verrou sans mourir",
    "Eliminate PMC operatives with a suppressed bolt-action rifle": "Éliminer des PMC avec un fusil à verrou équipé d'un silencieux",
    "Eliminate PMC operatives with an MP5SD on Woods, Ground Zero, Interchange, or Customs": "Éliminer des PMC avec un MP5SD sur Bois, Point zéro, Échangeur ou Douanes",
    "Eliminate PMC operatives with grenades or grenade launchers": "Éliminer des PMC avec des grenades ou des lance-grenades",
    "Eliminate PMC operatives with the specified weapons on Lighthouse, Shoreline, Reserve, Ground Zero, or The Lab": "Éliminer des PMC avec les armes indiquées sur Phare, Littoral, Base militaire, Point zéro ou Le labo",
    "Eliminate PMC operatives without wearing any body armor or plate carriers": "Éliminer des PMC sans porter de gilet pare-balles ni de porte-plaques",
    "Eliminate PMCs with SR-25 with Hybrid 46 suppressor and S&B PM II 1-8x24 scope on Lighthouse or Reserve": "Éliminer des PMC avec un SR-25 équipé du silencieux Hybrid 46 et de la lunette S&B PM II 1-8x24 sur Phare ou Base militaire",
    "Eliminate Raiders or Black Division operatives on Reserve or The Lab": "Éliminer des Raiders ou des agents de Black Division sur Base militaire ou Le labo",
    "Eliminate Reshala's guards": "Éliminer les gardes de Reshala",
    "Eliminate Rogues or The Goons with 7.62x54R caliber weapons on Lighthouse": "Éliminer des Rogues ou The Goons avec des armes de calibre 7.62x54R sur Phare",
    "Eliminate Rogues with a GP-25 grenade launcher": "Éliminer des Rogues avec un lance-grenades GP-25",
    "Eliminate Scavs along the shore and the main road on Lighthouse or Shoreline": "Éliminer des Scavs le long du rivage et de la route principale sur Phare ou Littoral",
    "Eliminate Scavs around the main barracks on Reserve": "Éliminer des Scavs autour de la caserne principale sur Base militaire",
    "Eliminate Scavs at USEC camp, Scav camp, sawmill, or abandoned village on Woods": "Éliminer des Scavs au camp USEC, au camp Scav, à la scierie ou au village abandonné sur Bois",
    "Eliminate Scavs from over 40 meters away with a bolt-action rifle with iron sights": "Éliminer des Scavs à plus de 40 mètres avec un fusil à verrou aux organes de visée mécaniques",
    "Eliminate Scavs in the underground storage warehouse on Reserve": "Éliminer des Scavs dans l'entrepôt souterrain sur Base militaire",
    "Eliminate Scavs on Interchange, Ground Zero, Woods, or Customs": "Éliminer des Scavs sur Échangeur, Point zéro, Bois ou Douanes",
    "Eliminate Scavs on Interchange, Ground Zero, or Woods": "Éliminer des Scavs sur Échangeur, Point zéro ou Bois",
    "Eliminate Scavs on Lighthouse (In one raid)": "Éliminer des Scavs sur Phare (en un seul raid)",
    "Eliminate Scavs on Shoreline (In one raid)": "Éliminer des Scavs sur Littoral (en un seul raid)",
    "Eliminate Scavs on Streets of Tarkov": "Éliminer des Scavs sur Rues de Tarkov",
    "Eliminate Scavs on Woods, Ground Zero, Interchange, or Customs": "Éliminer des Scavs sur Bois, Point zéro, Échangeur ou Douanes",
    "Eliminate Scavs while completing the other objectives": "Éliminer des Scavs en remplissant les autres objectifs",
    "Eliminate Scavs while using UNTAR helmet and armor, and 5.56x45 UN weapons on Customs or Lighthouse": "Éliminer des Scavs avec le casque et le gilet UNTAR et des armes 5.56x45 de l'ONU sur Douanes ou Phare",
    "Eliminate Scavs while using UNTAR helmet and armor, and 5.56x45 UN weapons on Ground Zero or Interchange": "Éliminer des Scavs avec le casque et le gilet UNTAR et des armes 5.56x45 de l'ONU sur Point zéro ou Échangeur",
    "Eliminate Scavs while using UNTAR helmet and armor, and 5.56x45 UN weapons on Shoreline or Streets of Tarkov": "Éliminer des Scavs avec le casque et le gilet UNTAR et des armes 5.56x45 de l'ONU sur Littoral ou Rues de Tarkov",
    "Eliminate Scavs while using UNTAR helmet and armor, and 5.56x45 UN weapons on Woods or Reserve": "Éliminer des Scavs avec le casque et le gilet UNTAR et des armes 5.56x45 de l'ONU sur Bois ou Base militaire",
    "Eliminate Scavs while wearing a Scav vest on Lighthouse": "Éliminer des Scavs en portant un gilet Scav sur Phare",
    "Eliminate Scavs with 9x39 caliber weapons on Reserve": "Éliminer des Scavs avec des armes de calibre 9x39 sur Base militaire",
    "Eliminate Scavs with AKM series weapons on Shoreline": "Éliminer des Scavs avec des armes de la série AKM sur Littoral",
    "Eliminate Scavs with AKS-74U on Customs": "Éliminer des Scavs avec un AKS-74U sur Douanes",
    "Eliminate Scavs with Light machine guns": "Éliminer des Scavs avec des mitrailleuses légères",
    "Eliminate Scavs with an M4A1, M16, ADAR, or TX-15 on Shoreline": "Éliminer des Scavs avec un M4A1, M16, ADAR ou TX-15 sur Littoral",
    "Eliminate Scavs with an SVDS or TKPD on Lighthouse": "Éliminer des Scavs avec un SVDS ou un TKPD sur Phare",
    "Eliminate Sniper Scavs with a bolt-action rifle": "Éliminer des Scavs tireurs d'élite avec un fusil à verrou",
    "Eliminate any target": "Éliminer n'importe quelle cible",
    "Eliminate any target around the chalets on Lighthouse": "Éliminer n'importe quelle cible autour des chalets sur Phare",
    "Eliminate any target around the helicopter area": "Éliminer n'importe quelle cible autour de l'hélicoptère",
    "Eliminate any target at the smuggler bases on Shoreline or Interchange": "Éliminer n'importe quelle cible dans les bases des contrebandiers sur Littoral ou Échangeur",
    "Eliminate any target at the train station territory on Lighthouse": "Éliminer n'importe quelle cible autour de la gare sur Phare",
    "Eliminate any target during 21:00-06:00 on Streets or Tarkov, Lighthouse, Reserve, Ground Zero, or Shoreline": "Éliminer n'importe quelle cible entre 21 h et 6 h sur Rues de Tarkov, Phare, Base militaire, Point zéro ou Littoral",
    "Eliminate any target from less than 60 meters away while wearing a gas mask or respirator in The Lab": "Éliminer n'importe quelle cible à moins de 60 mètres en portant un masque à gaz ou un respirateur dans Le labo",
    "Eliminate any target in The Lab": "Éliminer n'importe quelle cible dans Le labo",
    "Eliminate any target in The Lab (in one raid)": "Éliminer n'importe quelle cible dans Le labo (en un seul raid)",
    "Eliminate any target in basement tunnel network on Factory": "Éliminer n'importe quelle cible dans les tunnels du sous-sol sur Usine",
    "Eliminate any target on Ground Zero": "Éliminer n'importe quelle cible sur Point zéro",
    "Eliminate any target on Interchange": "Éliminer n'importe quelle cible sur Échangeur",
    "Eliminate any target on Woods": "Éliminer n'importe quelle cible sur Bois",
    "Eliminate any target on Woods, Ground Zero, Customs, or Interchange": "Éliminer n'importe quelle cible sur Bois, Point zéro, Douanes ou Échangeur",
    "Eliminate any target with AK-74 series weapons on Reserve or Lighthouse": "Éliminer n'importe quelle cible avec des armes de la série AK-74 sur Base militaire ou Phare",
    "Eliminate any target with AR-15 weapons from over 100 meters away on Reserve, Lighthouse, Shoreline, or Ground Zero": "Éliminer n'importe quelle cible avec une arme AR-15 à plus de 100 mètres sur Base militaire, Phare, Littoral ou Point zéro",
    "Eliminate any target with Assault rifles or Assault carbines on Streets of Tarkov": "Éliminer n'importe quelle cible avec des fusils d'assaut ou des carabines d'assaut sur Rues de Tarkov",
    "Eliminate any target with SR-2M with suppressor and KP-SR2 sight on Reserve or Lighthouse": "Éliminer n'importe quelle cible avec un SR-2M équipé d'un silencieux et du viseur KP-SR2 sur Base militaire ou Phare",
    "Eliminate any target with Thorax or Stomach shots using 7.62x39 caliber weapons on Lighthouse (In one raid)": "Éliminer n'importe quelle cible par des tirs au thorax ou au ventre avec des armes de calibre 7.62x39 sur Phare (en un seul raid)",
    "Eliminate any target with Thorax or Stomach shots using 7.62x51 caliber weapons on Lighthouse (In one raid)": "Éliminer n'importe quelle cible par des tirs au thorax ou au ventre avec des armes de calibre 7.62x51 sur Phare (en un seul raid)",
    "Eliminate any target with a GP-25 grenade launcher": "Éliminer n'importe quelle cible avec un lance-grenades GP-25",
    "Eliminate any target with a bolt-action rifle": "Éliminer n'importe quelle cible avec un fusil à verrou",
    "Eliminate any target with a bolt-action rifle without dying": "Éliminer n'importe quelle cible avec un fusil à verrou sans mourir",
    "Eliminate any target with a suppressed 12ga shotgun on Reserve, Lighthouse, Ground Zero, or The Lab": "Éliminer n'importe quelle cible avec un fusil à pompe calibre 12 équipé d'un silencieux sur Base militaire, Phare, Point zéro ou Le labo",
    "Eliminate any target with an Aklys Defense Velociraptor on Lighthouse or The Lab": "Éliminer n'importe quelle cible avec un Aklys Defense Velociraptor sur Phare ou Le labo",
    "Eliminate any target with an M203 grenade launcher on Lighthouse or Reserve": "Éliminer n'importe quelle cible avec un lance-grenades M203 sur Phare ou Base militaire",
    "Eliminate any target with an RPDN with EKP-1S-03 sight on Shoreline, Lighthouse, or Reserve": "Éliminer n'importe quelle cible avec un RPDN équipé du viseur EKP-1S-03 sur Littoral, Phare ou Base militaire",
    "Eliminate any target with any 7.62x51 DMR from over 50 meters away on Shoreline or Lighthouse": "Éliminer n'importe quelle cible avec un fusil de tireur d'élite 7.62x51 à plus de 50 mètres sur Littoral ou Phare",
    "Eliminate any target with hand grenades or grenade launchers": "Éliminer n'importe quelle cible avec des grenades à main ou des lance-grenades",
    "Eliminate any target with headshots using a Steyr AUG on Factory": "Éliminer n'importe quelle cible d'une balle dans la tête avec un Steyr AUG sur Usine",
    "Eliminate any target with headshots with 7.62x51 assault rifles or DMRs on Reserve": "Éliminer n'importe quelle cible d'une balle dans la tête avec des fusils d'assaut ou de tireur d'élite 7.62x51 sur Base militaire",
    "Eliminate any target with pistols on Factory": "Éliminer n'importe quelle cible avec des pistolets sur Usine",
    "Eliminate any target with the golden TT-33 pistol": "Éliminer n'importe quelle cible avec le pistolet TT-33 doré",
    "Eliminate any target without wearing any armor and helmets on Woods": "Éliminer n'importe quelle cible sans gilet pare-balles ni casque sur Bois",
    "Eliminate enemies in Arena": "Éliminer des ennemis dans l'Arena",
    "Euros": "Euros",
    "Extract from Lighthouse or Reserve through the Armored Train": "S'extraire de Phare ou de Base militaire par le train blindé",
    "Extract from Lighthouse through the Armored Train while wearing a Kirasa-N or NFM THOR CRV body armor": "S'extraire de Phare par le train blindé en portant un gilet Kirasa-N ou NFM THOR CRV",
    "FORT Gladiator-S plate carrier (Gray)": "Porte-plaques FORT Gladiator-S (gris)",
    "FORT Redut-M body armor (Prisoner of the Arena)": "Gilet pare-balles FORT Redut-M (Prisonnier de l'Arena)",
    "Fall Ailment": "Mal d'automne",
    "Farming": "Récolte",
    "Ferro Concepts FCPC V5 Plate Carrier (Black Division)": "Porte-plaques Ferro Concepts FCPC V5 (Black Division)",
    "Figley sunglasses": "Lunettes de soleil Figley",
    "Figley sunglasses (Green)": "Lunettes de soleil Figley (vertes)",
    "Figley sunglasses (Red)": "Lunettes de soleil Figley (rouges)",
    "Find a Bottle of Fierce Hatchling moonshine": "Trouver une bouteille de gnôle Fierce Hatchling",
    "Find the item in raid Medical bloodset": "Trouver en raid : Kit de transfusion sanguine",
    "Find the item in raid: 3-(b-TG) stimulant injector": "Trouver en raid : Injecteur de stimulant 3-(b-TG)",
    "Find the item in raid: AHF1-M stimulant injector": "Trouver en raid : Injecteur de stimulant AHF1-M",
    "Find the item in raid: Aceso Xpress semi-automatic biochemical analyzer": "Trouver en raid : Analyseur biochimique semi-automatique Aceso Xpress",
    "Find the item in raid: Adrenaline injector": "Trouver en raid : Injecteur d'adrénaline",
    "Find the item in raid: Black Division plate carrier": "Trouver en raid : porte-plaques Black Division",
    "Find the item in raid: BlackRock chest rig": "Trouver en raid : gilet tactique BlackRock",
    "Find the item in raid: CPU Fan": "Trouver en raid : Ventilateur de processeur",
    "Find the item in raid: Colt M4A1 assault rifle": "Trouver en raid : fusil d'assaut Colt M4A1",
    "Find the item in raid: Disposable syringe": "Trouver en raid : Seringue jetable",
    "Find the item in raid: Golden 1GPhone smartphone": "Trouver en raid : Smartphone 1GPhone doré",
    "Find the item in raid: Golden neck chain": "Trouver en raid : Collier doré",
    "Find the item in raid: Golden rooster figurine": "Trouver en raid : Figurine de coq doré",
    "Find the item in raid: Graphics card": "Trouver en raid : Carte graphique",
    "Find the item in raid: Kinda Cowboy hat": "Trouver en raid : Chapeau de cowboy",
    "Find the item in raid: Lower half-mask": "Trouver en raid : Bandana",
    "Find the item in raid: Makarov PM pistol": "Trouver en raid : pistolet Makarov PM",
    "Find the item in raid: Malboro, Wilston, or Strike cigarettes": "Trouver en raid : cigarettes Malboro, Wilston ou Strike",
    "Find the item in raid: Medical bloodset": "Trouver en raid : Kit de transfusion sanguine",
    "Find the item in raid: P22 (Product 22) stimulant injector": "Trouver en raid : Injecteur de stimulant P22",
    "Find the item in raid: PC CPU": "Trouver en raid : Processeur d'ordinateur",
    "Find the item in raid: Pilgrim tourist backpack": "Trouver en raid : Sac à dos de tourisme Pilgrim",
    "Find the item in raid: Printed circuit board": "Trouver en raid : Circuit imprimé",
    "Find the item in raid: Rechargeable battery": "Trouver en raid : Batterie rechargeable",
    "Find the item in raid: Respirator": "Trouver en raid : Masque de protection respiratoire",
    "Find the item in raid: Simple wallet": "Trouver en raid : Portefeuille simple",
    "Find the item in raid: Ski hat with holes for eyes": "Trouver en raid : Bonnet de ski avec une ouverture pour les yeux",
    "Find the item in raid: TerraGroup Labs access keycard": "Trouver en raid : Carte d'accès TerraGroup Labs",
    "Find the item in raid: WARTECH TV-109 + TV-106 chest rig": "Trouver en raid : gilet tactique WARTECH TV-109 + TV-106",
    "Find the item in raid: WZ Wallet": "Trouver en raid : Portefeuille WZ",
    "Find the item in raid: any Kalashnikov AK-74 assault rifle": "Trouver en raid : n'importe quel fusil d'assaut Kalachnikov AK-74",
    "Find the item in raid: any Ushanka hat": "Trouver en raid : n'importe quelle chapka",
    "Find the item in raid: xTG-12 antidote injector": "Trouver en raid : Injecteur d'antidote xTG-12",
    "Find the item raid: UHF RFID Reader": "Trouver en raid : Lecteur RFID UHF",
    "Find the item raid: VPX Flash Storage Module": "Trouver en raid : Module de stockage flash VPX",
    "Find the item: 6-STEN-140-M military battery": "Trouver : Batterie militaire 6-STEN-140-M",
    "Find the items from the Injury treatment category in raid": "Trouver en raid des objets de la catégorie Soins des blessures",
    "Find the items from the Medkits category in raid": "Trouver en raid des objets de la catégorie Trousses de soins",
    "First Aid": "Premiers secours",
    "First Spear Siege-R Optimized M.A.S.S. Plate Carrier (Black Division)": "Porte-plaques First Spear Siege-R Optimized M.A.S.S. (Black Division)",
    "Flash drive with special software": "Clé USB avec un logiciel spécial",
    "French bakery baguette": "Baguette de boulangerie française",
    "Fresh Stock": "Stock frais",
    "Friend From the West": "L'Ami venant de l'Ouest",
    "From Hand to Hand": "De main en main",
    "Fuel Crisis": "Crise du carburant",
    "Fuel Shortage": "Pénurie de carburant",
    "Gatorz Specter MILSPEC ballistic glasses": "Lunettes balistiques Gatorz Specter MILSPEC",
    "Getting Some Air": "Prendre l'air",
    "Gifts from Tarkov": "Cadeaux de Tarkov",
    "Glory to CPSU": "Gloire au PCUS",
    "Golden rooster figurine": "Figurine de coq doré",
    "Gratitude": "Gratitude",
    "Grenadier": "Grenadier",
    "Gunsmith - AK-105": "Armurier - AK-105",
    "Gunsmith - AKM": "Armurier - AKM",
    "Gunsmith - AKS-74N": "Armurier - AKS-74N",
    "Gunsmith - AKS-74U": "Armurier - AKS-74U",
    "Gunsmith - AS VAL": "Armurier - AS VAL",
    "Gunsmith - HK MP5": "Armurier - HK MP5",
    "Gunsmith - M4A1": "Armurier - M4A1",
    "Gunsmith - MP-133": "Armurier - MP-133",
    "Gunsmith - MPX": "Armurier - MPX",
    "Gunsmith - Model 870": "Armurier - Model 870",
    "Gunsmith - OP-SKS": "Armurier - OP-SKS",
    "Gunsmith - P226R": "Armurier - P226R",
    "Gunsmith - Vector 9x19": "Armurier - Vector 9x19",
    "Hand over any found in raid Russian grenades": "Remettre des grenades russes trouvées en raid",
    "Hand over any found in raid drinking water items": "Remettre de l'eau potable trouvée en raid",
    "Hand over any found in raid items from the Body Armor category": "Remettre des objets de la catégorie Gilets pare-balles trouvés en raid",
    "Hand over any found in raid items from the Eyewear category": "Remettre des objets de la catégorie Lunettes trouvés en raid",
    "Hand over any found in raid items from the Facecovers category": "Remettre des objets de la catégorie Masques trouvés en raid",
    "Hand over any found in raid items from the Headgear category": "Remettre des objets de la catégorie Couvre-chefs trouvés en raid",
    "Hand over any found in raid items from the Headsets category": "Remettre des objets de la catégorie Casques audio trouvés en raid",
    "Hand over any found in raid items from the Tools category": "Remettre des objets de la catégorie Outils trouvés en raid",
    "Hand over any found in raid keys for the underground storage warehouse (RB-PSP and RB-PSV)": "Remettre des clés de l'entrepôt souterrain (RB-PSP et RB-PSV) trouvées en raid",
    "Hand over any found in raid medicine items": "Remettre des médicaments trouvés en raid",
    "Hand over any items from the Food category": "Remettre des objets de la catégorie Nourriture",
    "Hand over one of Reshala's guards' armor vests": "Remettre un gilet pare-balles d'un garde de Reshala",
    "Hand over the container": "Remettre le conteneur",
    "Hand over the found in raid Glukhar's guards' helmets": "Remettre les casques des gardes de Glukhar trouvés en raid",
    "Hand over the found in raid Reshala's Golden TT-33 pistol": "Remettre le pistolet TT-33 doré de Reshala trouvé en raid",
    "Hand over the found in raid Sanitar's bag": "Remettre le sac de Sanitar trouvé en raid",
    "Hand over the found in raid WARTECH brand equipment": "Remettre de l'équipement de marque WARTECH trouvé en raid",
    "Hand over the found in raid item: Antique teapot": "Remettre l'objet trouvé en raid : Théière antique",
    "Hand over the found in raid item: Antique vase": "Remettre l'objet trouvé en raid : Vase antique",
    "Hand over the found in raid item: Axel parrot figurine": "Remettre l'objet trouvé en raid : Figurine d'Axel le perroquet",
    "Hand over the found in raid item: Bottle of YXMC water": "Remettre l'objet trouvé en raid : Bouteille d'eau YMXC",
    "Hand over the found in raid item: Bronze lion figurine": "Remettre l'objet trouvé en raid : Figurine de lion en bronze",
    "Hand over the found in raid item: Can of GigaBeef meat": "Remettre l'objet trouvé en raid : Boîte de viande GigaBeef",
    "Hand over the found in raid item: Cat figurine": "Remettre l'objet trouvé en raid : Figurine de chat",
    "Hand over the found in raid item: Class 5 or 6 ballistic plate": "Remettre l'objet trouvé en raid : plaque balistique de classe 5 ou 6",
    "Hand over the found in raid item: DesmondPilak CD": "Remettre l'objet trouvé en raid : CD de DesmondPilak",
    "Hand over the found in raid item: Dunduk floppy disk": "Remettre l'objet trouvé en raid : Disquette de Dunduk",
    "Hand over the found in raid item: French bakery baguette": "Remettre l'objet trouvé en raid : Baguette de boulangerie française",
    "Hand over the found in raid item: Gas analyzer": "Remettre l'objet trouvé en raid : Analyseur de gaz",
    "Hand over the found in raid item: Gold skull ring": "Remettre l'objet trouvé en raid : Bague crâne en or",
    "Hand over the found in raid item: Golden egg": "Remettre l'objet trouvé en raid : Oeuf doré",
    "Hand over the found in raid item: Golden rooster figurine": "Remettre l'objet trouvé en raid : Figurine de coq doré",
    "Hand over the found in raid item: Horse figurine": "Remettre l'objet trouvé en raid : Figurine de cheval",
    "Hand over the found in raid item: LEDX Skin Transilluminator": "Remettre l'objet trouvé en raid : Trans-illuminateur de peau LEDX",
    "Hand over the found in raid item: LM KC-130 model aircraft": "Remettre l'objet trouvé en raid : Maquette d'avion LM KC-130",
    "Hand over the found in raid item: Metal fuel tank or Expeditionary fuel tank": "Remettre l'objet trouvé en raid : bidon de carburant en métal ou bidon de carburant expéditionnaire",
    "Hand over the found in raid item: P22 (Product 22) stimulant injector": "Remettre l'objet trouvé en raid : Injecteur de stimulant P22",
    "Hand over the found in raid item: Raven figurine": "Remettre l'objet trouvé en raid : Figurine de corbeau",
    "Hand over the found in raid item: Red Rebel ice pick": "Remettre l'objet trouvé en raid : Piolet Red Rebel",
    "Hand over the found in raid item: Roler Submariner gold wrist watch": "Remettre l'objet trouvé en raid : Montre bracelet en or Roler Submariner",
    "Hand over the found in raid item: SheefGG piggy bank": "Remettre l'objet trouvé en raid : Tirelire de SheefGG",
    "Hand over the found in raid item: Topographic survey maps, Intelligence folder, or TerraGroup \"Blue Folders\" materials": "Remettre l'objet trouvé en raid : cartes topographiques, dossier de renseignements ou documents « Dossiers bleus » de TerraGroup",
    "Hand over the found in raid item: xTG-12 antidote injector": "Remettre l'objet trouvé en raid : Injecteur d'antidote xTG-12",
    "Hand over the found in raid items from the Flammable materials category": "Remettre des objets de la catégorie Produits inflammables trouvés en raid",
    "Hand over the found in raid items from the Household goods category": "Remettre des objets de la catégorie Articles ménagers trouvés en raid",
    "Hand over the found item": "Remettre l'objet trouvé",
    "Hand over the gear found in the rooms": "Remettre l'équipement trouvé dans les pièces",
    "Hand over the item": "Remettre l'objet",
    "Hand over the item: 6-STEN-140-M military battery": "Remettre : Batterie militaire 6-STEN-140-M",
    "Hand over the item: 6B43 Zabralo-Sh body armor": "Remettre : gilet pare-balles 6B43 Zabralo-Sh",
    "Hand over the item: Chekannaya 15 apartment key": "Remettre : Clé d'un appartement du 15 Chekannaya",
    "Hand over the item: Dogtag BEAR or Dogtag USEC": "Remettre : plaque d'identité BEAR ou USEC",
    "Hand over the item: Iron gate key": "Remettre : Clé d'une porte en fer forgé",
    "Hand over the item: Lega Medal": "Remettre : Médaille Lega",
    "Hand over the items": "Remettre les objets",
    "Hand over the package": "Remettre le colis",
    "Hand over the vial": "Remettre la fiole",
    "Hangover": "Gueule de bois",
    "HighCom Striker ACHHC IIIA helmet (Coyote Brown)": "Casque HighCom Striker ACHHC IIIA (coyote)",
    "HighCom Striker ULACH IIIA helmet (Sand)": "Casque HighCom Striker ULACH IIIA (sable)",
    "Hiking": "Randonnée",
    "Hold the Lead [PVE ZONE]": "Garder la tête [JcE]",
    "House Arrest": "Assignation à résidence",
    "I Need More Power": "Il me faut plus de puissance",
    "Ill-Wisher": "Malveillant",
    "Infected Factory": "Usine infectée",
    "Infected Lab": "Labo infecté",
    "Install the hacking device in the central control station room on Icebreaker": "Installer l'appareil de piratage dans la salle de contrôle centrale sur Brise-glace",
    "Introduction": "Introduction",
    "Invasive Therapy": "Thérapie invasive",
    "Inventory Files": "Fichiers d'inventaire",
    "Investigate the roof of any water treatment plant facility on Lighthouse": "Inspecter le toit d'un bâtiment de la station d'épuration sur Phare",
    "Ironclad Proof": "Preuve irréfutable",
    "Job for a Patriot": "Un travail de patriote",
    "Key to the City": "Clé de la ville",
    "LBT-1961A Load Bearing Chest Rig (AOR1)": "Gilet tactique LBT-1961A (AOR1)",
    "LBT-1961A Load Bearing Chest Rig (MultiCam)": "Gilet tactique LBT-1961A (MultiCam)",
    "LM KC-130 model aircraft": "Maquette d'avion LM KC-130",
    "Launch a yellow signal flare at the pier on Lighthouse": "Tirer une fusée éclairante jaune sur la jetée sur Phare",
    "Launch a yellow signal flare at the train station on Lighthouse": "Tirer une fusée éclairante jaune à la gare sur Phare",
    "Launch a yellow signal flare at the train station warehouse on Lighthouse": "Tirer une fusée éclairante jaune à l'entrepôt de la gare sur Phare",
    "Living High is Not a Crime": "La richesse n'est pas un crime",
    "Local network hacking device": "Appareil de piratage de réseau local",
    "Locate and mark any UN Tigr vehicle with an MS2000 Marker on Customs": "Trouver et baliser un véhicule Tigr de l'ONU avec une balise MS2000 sur Douanes",
    "Locate and mark any fuel tank in the northern territory with an MS2000 Marker on Interchange": "Trouver et baliser une citerne de carburant dans la zone nord avec une balise MS2000 sur Échangeur",
    "Locate and mark any fuel tank near the power station with an MS2000 Marker on Interchange": "Trouver et baliser une citerne de carburant près de la centrale électrique avec une balise MS2000 sur Échangeur",
    "Locate and mark any of the fuel tank trucks with an MS2000 Marker on Customs": "Trouver et baliser un des camions-citernes avec une balise MS2000 sur Douanes",
    "Locate and mark any of the heat exchangers with an MS2000 Marker on Factory": "Trouver et baliser un des échangeurs de chaleur avec une balise MS2000 sur Usine",
    "Locate and mark the Rogue stash at the grotto with an MS2000 Marker on Lighthouse": "Trouver et baliser la cachette des Rogues dans la grotte avec une balise MS2000 sur Phare",
    "Locate and mark the first Rogue stash at the abandoned island village with an MS2000 Marker on Lighthouse": "Trouver et baliser la première cachette des Rogues au village abandonné de l'île avec une balise MS2000 sur Phare",
    "Locate and mark the fourth ambulance with an MS2000 Marker on Shoreline": "Trouver et baliser la quatrième ambulance avec une balise MS2000 sur Littoral",
    "Locate and mark the second Rogue stash at the abandoned island village with an MS2000 Marker on Lighthouse": "Trouver et baliser la deuxième cachette des Rogues au village abandonné de l'île avec une balise MS2000 sur Phare",
    "Locate and neutralize Big Pipe (in one raid)": "Trouver et neutraliser Big Pipe (en un seul raid)",
    "Locate and neutralize Birdeye (in one raid)": "Trouver et neutraliser Birdeye (en un seul raid)",
    "Locate and neutralize Knight (in one raid)": "Trouver et neutraliser Knight (en un seul raid)",
    "Locate and neutralize Reshala": "Trouver et neutraliser Reshala",
    "Locate and neutralize The Wedge's squad": "Trouver et neutraliser l'escouade de The Wedge",
    "Locate and neutralize any Boss": "Trouver et neutraliser n'importe quel boss",
    "Locate and neutralize any Boss or their guards on Streets of Tarkov": "Trouver et neutraliser n'importe quel boss ou ses gardes sur Rues de Tarkov",
    "Locate and neutralize any Boss with a bolt-action rifle": "Trouver et neutraliser n'importe quel boss avec un fusil à verrou",
    "Locate and neutralize the hooded men": "Trouver et neutraliser les hommes encapuchonnés",
    "Locate and obtain Sanitar's surgery kit on Shoreline": "Trouver et récupérer la trousse de chirurgie de Sanitar sur Littoral",
    "Locate and obtain any Russian gear in the armory rooms": "Trouver et récupérer de l'équipement russe dans les armureries",
    "Locate and obtain the cargo package at the Rogue chalets on Lighthouse": "Trouver et récupérer le colis aux chalets des Rogues sur Phare",
    "Locate and obtain the chemical container on Factory": "Trouver et récupérer le conteneur de produits chimiques sur Usine",
    "Locate and obtain the chemical vial on Customs": "Trouver et récupérer la fiole de produit chimique sur Douanes",
    "Locate and obtain the first smuggler case in the ZB-014 bunker on Woods": "Trouver et récupérer la première mallette des contrebandiers dans le bunker ZB-014 sur Bois",
    "Locate and obtain the golden Zibbo lighter from Dorm room 303 on Customs": "Trouver et récupérer le briquet Zibbo doré dans la chambre 303 du dortoir sur Douanes",
    "Locate and obtain the incriminating letter on Customs": "Trouver et récupérer la lettre compromettante sur Douanes",
    "Locate and obtain the motor controller on Woods": "Trouver et récupérer le contrôleur de moteur sur Bois",
    "Locate and obtain the nuclear power unit control log on Icebreaker": "Trouver et récupérer le journal de contrôle du réacteur nucléaire sur Brise-glace",
    "Locate and obtain the red vial at the TerraGroup office on Streets of Tarkov": "Trouver et récupérer la fiole rouge au bureau de TerraGroup sur Rues de Tarkov",
    "Locate and obtain the second smuggler case behind the shack at the USEC checkpoint on Woods": "Trouver et récupérer la deuxième mallette des contrebandiers derrière la cabane du poste de contrôle USEC sur Bois",
    "Locate and obtain the single-axis fiber optic gyroscope on Woods": "Trouver et récupérer le gyroscope à fibre optique à axe unique sur Bois",
    "Locate and obtain the souvenir key to the city on Streets of Tarkov": "Trouver et récupérer la clé de la ville souvenir sur Rues de Tarkov",
    "Locate one of the two hermetic doors leading to barracks #1 (Black Pawn) on Reserve": "Trouver une des deux portes hermétiques menant à la caserne n° 1 (Pion noir) sur Base militaire",
    "Locate one of the two hermetic doors leading to barracks #2 (White Pawn) on Reserve": "Trouver une des deux portes hermétiques menant à la caserne n° 2 (Pion blanc) sur Base militaire",
    "Locate one of the two hermetic doors leading to the academy building (Black Bishop) on Reserve": "Trouver une des deux portes hermétiques menant au bâtiment de l'académie (Fou noir) sur Base militaire",
    "Locate the apartment of Prapor's friend on Streets of Tarkov": "Trouver l'appartement de l'ami de Prapor sur Rues de Tarkov",
    "Locate the debtor on Streets of Tarkov": "Trouver le débiteur sur Rues de Tarkov",
    "Locate the debtor on Streets of tarkov": "Trouver le débiteur sur Rues de Tarkov",
    "Locate the fifth special TerraGroup cargo on Customs": "Trouver la cinquième cargaison spéciale de TerraGroup sur Douanes",
    "Locate the first ATM inside Klimov Shopping Mall on Streets of Tarkov": "Trouver le premier distributeur de billets dans le centre commercial Klimov sur Rues de Tarkov",
    "Locate the first group of ATMs inside Klimov Shopping Mall on Streets of Tarkov": "Trouver le premier groupe de distributeurs de billets dans le centre commercial Klimov sur Rues de Tarkov",
    "Locate the first special TerraGroup cargo on Customs": "Trouver la première cargaison spéciale de TerraGroup sur Douanes",
    "Locate the fourth special TerraGroup cargo on Customs": "Trouver la quatrième cargaison spéciale de TerraGroup sur Douanes",
    "Locate the hermetic door leading to the air control center building (King) on Reserve": "Trouver la porte hermétique menant au centre de contrôle aérien (Roi) sur Base militaire",
    "Locate the hermetic door leading to the hospital (White Bishop) on Reserve": "Trouver la porte hermétique menant à l'hôpital (Fou blanc) sur Base militaire",
    "Locate the hidden TerraGroup cargo in the Health Resort on Shoreline": "Trouver la cargaison cachée de TerraGroup dans la station thermale sur Littoral",
    "Locate the private prison warden's apartment on Streets of Tarkov": "Trouver l'appartement du directeur de la prison privée sur Rues de Tarkov",
    "Locate the room with gas analyzers on Factory": "Trouver la pièce avec les analyseurs de gaz sur Usine",
    "Locate the second ATM inside Klimov Shopping Mall on Streets of Tarkov": "Trouver le deuxième distributeur de billets dans le centre commercial Klimov sur Rues de Tarkov",
    "Locate the second ATM on Klimov Street on Streets of Tarkov": "Trouver le deuxième distributeur de billets de la rue Klimov sur Rues de Tarkov",
    "Locate the second group of ATMs inside Klimov Shopping Mall on Streets of Tarkov": "Trouver le deuxième groupe de distributeurs de billets dans le centre commercial Klimov sur Rues de Tarkov",
    "Locate the second special TerraGroup cargo on Customs": "Trouver la deuxième cargaison spéciale de TerraGroup sur Douanes",
    "Locate the secret underground bunker exit on Reserve": "Trouver la sortie secrète du bunker souterrain sur Base militaire",
    "Locate the seventh special TerraGroup cargo on Customs": "Trouver la septième cargaison spéciale de TerraGroup sur Douanes",
    "Locate the sixth special TerraGroup cargo on Customs": "Trouver la sixième cargaison spéciale de TerraGroup sur Douanes",
    "Locate the switch that activates the exit": "Trouver l'interrupteur qui active la sortie",
    "Locate the third ATM inside Klimov Shopping Mall on Streets of Tarkov": "Trouver le troisième distributeur de billets dans le centre commercial Klimov sur Rues de Tarkov",
    "Locate the third ATM on Klimov Street on Streets of Tarkov": "Trouver le troisième distributeur de billets de la rue Klimov sur Rues de Tarkov",
    "Locate the third group of ATMs inside Klimov Shopping Mall on Streets of Tarkov": "Trouver le troisième groupe de distributeurs de billets dans le centre commercial Klimov sur Rues de Tarkov",
    "Locate the third special TerraGroup cargo on Customs": "Trouver la troisième cargaison spéciale de TerraGroup sur Douanes",
    "Mark Artyom's car with an MS2000 Marker": "Baliser la voiture d'Artyom avec une balise MS2000",
    "Mark any ATM on Klimov Street with an MS2000 Marker on Streets of Tarkov": "Baliser un distributeur de billets de la rue Klimov avec une balise MS2000 sur Rues de Tarkov",
    "Mark any of the special TerraGroup cargo boxes with an MS2000 Marker on Customs": "Baliser une des caisses spéciales de TerraGroup avec une balise MS2000 sur Douanes",
    "Mark any of the weather stations with an MS2000 Marker on Woods": "Baliser une des stations météo avec une balise MS2000 sur Bois",
    "Mark the transit to Lighthouse with an MS2000 Marker on Woods": "Baliser le passage vers Phare avec une balise MS2000 sur Bois",
    "Mark the transit to Woods with an MS2000 Marker on Lighthouse": "Baliser le passage vers Bois avec une balise MS2000 sur Phare",
    "Marked dogtag BEAR": "Plaque d'identité marquée BEAR",
    "Marked dogtag USEC": "Plaque d'identité marquée USEC",
    "Master Key": "Passe-partout",
    "Mentor": "Mentor",
    "Metal Birds": "Oiseaux de métal",
    "Minibus": "Minibus",
    "Mirror glasses (Blue)": "Lunettes miroir (bleues)",
    "Mirror glasses (Green)": "Lunettes miroir (vertes)",
    "Mirror glasses (White)": "Lunettes miroir (blanches)",
    "NFM THOR Concealable Reinforced Vest body armor (Head Eyes)": "Gilet pare-balles discret renforcé NFM THOR (Head Eyes)",
    "New Paths": "Nouveaux chemins",
    "Nooby Shield potassium iodide tablets": "Comprimés d'iodure de potassium Nooby Shield",
    "Nut Sack balaclava": "Cagoule Nut Sack",
    "Obtain the IDEA cash register key": "Obtenir la clé de la caisse enregistreuse IDEA",
    "Obtain the OLI cash register key": "Obtenir la clé de la caisse enregistreuse OLI",
    "Obtain the item: BNTI Gzhel-K body armor": "Obtenir : Gilet pare-balles BNTI Gzhel-K",
    "Obtain the item: Dorm room 303 key": "Obtenir : Clé de la chambre 303 du dortoir",
    "Obtain the item: Gas station storage room key": "Obtenir : Clé du placard de la station-service",
    "Obtain the item: HighCom Trooper TFO body armor": "Obtenir : gilet pare-balles HighCom Trooper TFO",
    "Obtain the item: Military checkpoint key": "Obtenir : Clé du poste de contrôle militaire des douanes",
    "Obtain the item: ZB-014 key": "Obtenir : Clé ZB-014",
    "Obtain the unusual cultist knives": "Obtenir les couteaux inhabituels des sectateurs",
    "Oil Run": "Tournée de pétrole",
    "One-Way Ticket": "Aller simple",
    "Operation Aquarius": "Opération Aquarius",
    "Paramedic": "Ambulancier",
    "Pathfinder": "Éclaireur de passage",
    "Peltor ComTac VI headset (Black)": "Casque audio Peltor ComTac VI (noir)",
    "Peltor ComTac VI headset (Ranger Green)": "Casque audio Peltor ComTac VI (vert ranger)",
    "Peltor TEP-300 tactical earplug (Coyote Brown)": "Bouchon d'oreille tactique Peltor TEP-300 (coyote)",
    "Pets Won't Need It": "Les animaux n'en auront pas besoin",
    "Place a Signal jammer on the first signal source": "Poser un brouilleur de signal sur la première source de signal",
    "Place a Signal jammer on the second signal source": "Poser un brouilleur de signal sur la deuxième source de signal",
    "Plant the first Wi-Fi Camera at the smuggler train platform on Lighthouse": "Poser la première caméra Wi-Fi sur le quai de train des contrebandiers sur Phare",
    "Plant the second Wi-Fi Camera at the smuggler train platform on Lighthouse": "Poser la deuxième caméra Wi-Fi sur le quai de train des contrebandiers sur Phare",
    "Plant the third Wi-Fi Camera at the Woods transit on Lighthouse": "Poser la troisième caméra Wi-Fi au passage vers Bois sur Phare",
    "Play a match in CheckPoint or Last Hero mode": "Jouer un match en mode CheckPoint ou Last Hero",
    "Playing the Market": "Jouer en bourse",
    "Power of Persuasion": "Pouvoir de persuasion",
    "Professional Fitness - Part 1 [PVE ZONE]": "Forme professionnelle - Partie 1 [JcE]",
    "Professional Fitness - Part 2 [PVE ZONE]": "Forme professionnelle - Partie 2 [JcE]",
    "Provocation": "Provocation",
    "Rat Hunting": "Chasse aux rats",
    "Reconnaissance": "Reconnaissance",
    "Repair the equipment in the automation room leading to the engine room on Icebreaker": "Réparer l'équipement de la salle d'automatisme qui mène à la salle des machines sur Brise-glace",
    "Repair the equipment in the automation room near the storage room on Icebreaker": "Réparer l'équipement de la salle d'automatisme près de la réserve sur Brise-glace",
    "Repair the equipment in the automation room under the engine room on Icebreaker": "Réparer l'équipement de la salle d'automatisme sous la salle des machines sur Brise-glace",
    "Reserve Expert": "Expert de la base militaire",
    "Return to the BTR Driver and ask about the negotiations with the smugglers": "Retourner voir le conducteur du BTR et lui demander où en sont les négociations avec les contrebandiers",
    "Revision ShadowStrike tactical glasses (Gray)": "Lunettes tactiques Revision ShadowStrike (grises)",
    "Revision ShadowStrike tactical glasses (Tan)": "Lunettes tactiques Revision ShadowStrike (beiges)",
    "Roubles": "Roubles",
    "Safariland Liberator HP 2.0 Hearing Protection Headset (Black)": "Casque antibruit Safariland Liberator HP 2.0 (noir)",
    "Safariland Liberator HP 2.0 Hearing Protection Headset (Desert Tiger Stripe)": "Casque antibruit Safariland Liberator HP 2.0 (Desert Tiger Stripe)",
    "Safariland Liberator HP 2.0 Hearing Protection Headset (MultiCam Black)": "Casque antibruit Safariland Liberator HP 2.0 (MultiCam Black)",
    "Safariland Liberator HP 2.0 Hearing Protection Headset (MultiCam)": "Casque antibruit Safariland Liberator HP 2.0 (MultiCam)",
    "Sanitary Standards": "Normes sanitaires",
    "Saving Private Roman": "Sauver le soldat Roman",
    "Scope the Clearing": "Repérer la clairière",
    "Search Glukhar's guards and collect their helmets of Class 4 or higher": "Fouiller les gardes de Glukhar et prendre leurs casques de classe 4 ou plus",
    "Secret Message": "Message secret",
    "Semiconductor Crisis": "Crise des semi-conducteurs",
    "Setting Priorities": "Fixer les priorités",
    "Sew it Good - Part 2": "On ne vit qu'une fois - Partie 2",
    "Sew it Good - Part 3": "On ne vit qu'une fois - Partie 3",
    "Sew it Good - Part 4": "On ne vit qu'une fois - Partie 4",
    "SheefGG piggy bank": "Tirelire de SheefGG",
    "Shoot any target in the head from over 40 meters away with a bolt-action rifle": "Tirer dans la tête de n'importe quelle cible à plus de 40 mètres avec un fusil à verrou",
    "Shoot any target in the legs from over 40 meters away with a bolt-action rifle": "Tirer dans les jambes de n'importe quelle cible à plus de 40 mètres avec un fusil à verrou",
    "Shooter Born in Heaven": "Un tireur venu du ciel",
    "Shutter glasses (Black)": "Lunettes à grille (noires)",
    "Shutter glasses (Blue)": "Lunettes à grille (bleues)",
    "Shutter glasses (Green)": "Lunettes à grille (vertes)",
    "Shutter glasses (Red)": "Lunettes à grille (rouges)",
    "Shutter glasses (White)": "Lunettes à grille (blanches)",
    "Sisyphus": "Sisyphe",
    "Small Things, Big Help": "Petites choses, grande aide",
    "Special Order": "Commande spéciale",
    "Spiritus Systems LV-119 Plate Carrier (Black Division V1)": "Porte-plaques Spiritus Systems LV-119 (Black Division V1)",
    "Spiritus Systems LV-119 Plate Carrier (Black Division V2)": "Porte-plaques Spiritus Systems LV-119 (Black Division V2)",
    "Spiritus Systems LV-119 Plate Carrier (MultiCam Black)": "Porte-plaques Spiritus Systems LV-119 (MultiCam Black)",
    "Stash a 6B47 helmet (Olive Drab) in the specified place on Interchange": "Cacher un casque 6B47 (vert olive) à l'endroit indiqué sur Échangeur",
    "Stash a ComTac II headset in the specified place on Interchange": "Cacher un casque audio ComTac II à l'endroit indiqué sur Échangeur",
    "Stash a Corrugated hose in the med lab on Customs": "Cacher un tuyau annelé dans le labo médical sur Douanes",
    "Stash a Military COFDM Wireless Signal Transmitter inside the makeshift lab on Lighthouse": "Cacher un émetteur de signal sans fil COFDM militaire dans le labo de fortune sur Phare",
    "Stash a Military flash drive in the trash bags at the chalet tennis court on Lighthouse": "Cacher une clé USB militaire dans les sacs-poubelle du court de tennis des chalets sur Phare",
    "Stash a Roler Submariner gold wrist watch in the trash bags at the chalet tennis court on Lighthouse": "Cacher une montre en or Roler Submariner dans les sacs-poubelle du court de tennis des chalets sur Phare",
    "Stash a Trijicon REAP-IR scope behind the trash containers at the new gas station on Customs": "Cacher une lunette Trijicon REAP-IR derrière les poubelles de la nouvelle station-service sur Douanes",
    "Stash a Virtex programmable processor inside the makeshift lab on Lighthouse": "Cacher un processeur programmable Virtex dans le labo de fortune sur Phare",
    "Stash a regular Zibbo lighter at Dorm room 303 on Customs": "Cacher un briquet Zibbo ordinaire dans la chambre 303 du dortoir sur Douanes",
    "Stash an AXMC sniper rifle in the trash bags at the chalet tennis court on Lighthouse": "Cacher un fusil de précision AXMC dans les sacs-poubelle du court de tennis des chalets sur Phare",
    "Stash an MF-UNTAR body armor in the boat": "Cacher un gilet pare-balles MF-UNTAR dans le bateau",
    "Stash any Gunpowder in the designated spot": "Cacher de la poudre à canon à l'endroit indiqué",
    "Stash any Obdolbos cocktail injector in the ammo stockpile at the lower Rogue chalet on Lighthouse": "Cacher un injecteur de cocktail Obdolbos dans le dépôt de munitions du chalet des Rogues du bas sur Phare",
    "Stash any Obdolbos cocktail injector in the guest hall supplies at the upper Rogue chalet on Lighthouse": "Cacher un injecteur de cocktail Obdolbos dans les provisions de la salle des invités du chalet des Rogues du haut sur Phare",
    "Stash any Obdolbos cocktail injector in the med bay at the upper Rogue chalet on Lighthouse": "Cacher un injecteur de cocktail Obdolbos dans l'infirmerie du chalet des Rogues du haut sur Phare",
    "Stash the Goshan cash register key at the BIZARRO store fitting rooms on Interchange": "Cacher la clé de la caisse enregistreuse Goshan dans les cabines d'essayage du magasin BIZARRO sur Échangeur",
    "Stash the IDEA cash register key at Register #9 on Interchange": "Cacher la clé de la caisse enregistreuse IDEA à la caisse n° 9 sur Échangeur",
    "Stash the OLI cash register key at Register #7-8 on Interchange": "Cacher la clé de la caisse enregistreuse OLI aux caisses n° 7-8 sur Échangeur",
    "Stash the blood sample in Sanitar's office in The Lab": "Cacher l'échantillon de sang dans le bureau de Sanitar dans Le labo",
    "Stash the container by the police station on Streets of Tarkov": "Cacher le conteneur près du commissariat sur Rues de Tarkov",
    "Stash the first case in the guard booth near the Woods transit on Reserve": "Cacher la première mallette dans la guérite près du passage vers Bois sur Base militaire",
    "Stash the letter on the third floor of the military headquarters on Reserve": "Cacher la lettre au troisième étage du quartier général militaire sur Base militaire",
    "Stash the second case in the railcar with the Ural truck at the train platform on Lighthouse": "Cacher la deuxième mallette dans le wagon avec le camion Oural sur le quai de la gare sur Phare",
    "Stick to It": "Jusqu'au bout",
    "Stimulating Demand": "Stimuler la demande",
    "Sunglasses (Deal With It)": "Lunettes de soleil (Deal With It)",
    "Supplements": "Compléments alimentaires",
    "Surveillance": "Surveillance",
    "Survive and extract from Factory or Customs with the \"Survived\" exit status": "Survivre et s'extraire de Usine ou Douanes avec le statut « Survivant »",
    "Survive and extract from Ground Zero or Streets of Tarkov with the \"Survived\" exit status": "Survivre et s'extraire de Point zéro ou Rues de Tarkov avec le statut « Survivant »",
    "Survive and extract from Lighthouse": "Survivre et s'extraire de Phare",
    "Survive and extract from Lighthouse through Road to Military Base V-Ex": "Survivre et s'extraire de Phare par l'extraction en véhicule « Route vers la base militaire »",
    "Survive and extract from Shoreline or Reserve with the \"Survived\" exit status": "Survivre et s'extraire de Littoral ou Base militaire avec le statut « Survivant »",
    "Survive and extract from Shoreline through Road to North V-Ex": "Survivre et s'extraire de Littoral par l'extraction en véhicule « Route vers le nord »",
    "Survive and extract from The Lab or Lighthouse with the \"Survived\" exit status": "Survivre et s'extraire de Le labo ou Phare avec le statut « Survivant »",
    "Survive and extract from Woods or Interchange with the \"Survived\" exit status": "Survivre et s'extraire de Bois ou Échangeur avec le statut « Survivant »",
    "Swift": "Le rapide",
    "TW EXFIL Peltor ComTac VI headset (Black)": "Casque audio TW EXFIL Peltor ComTac VI (noir)",
    "TW EXFIL Peltor ComTac VI headset (Ranger Green)": "Casque audio TW EXFIL Peltor ComTac VI (vert ranger)",
    "Tarkov-Style Diplomacy": "Diplomatie à la Tarkov",
    "Terminal": "Terminal",
    "The Bunker": "Le Bunker",
    "The Cult": "Le Culte",
    "The Huntsman Path - Administrator": "La voie du chasseur - Administrateur",
    "The Huntsman Path - Control": "La voie du chasseur - Contrôle",
    "The Huntsman Path - Eraser": "La voie du chasseur - L'Effaceur",
    "The Huntsman Path - Liberation": "La voie du chasseur - Libération",
    "The Price of Independence": "Le prix de l'indépendance",
    "The Punisher - Part 1": "Le Punisher - Partie 1",
    "The Punisher - Part 2": "Le Punisher - Partie 2",
    "The Punisher - Part 3": "Le Punisher - Partie 3",
    "The Secret Recipe": "La recette secrète",
    "The Secret to Productivity": "Le secret de la productivité",
    "The Tarkov Import": "L'importation de Tarkov",
    "The Tarkov Shooter - Part 5": "Le tireur de Tarkov - Partie 5",
    "The Tarkov Shooter - Part 6": "Le tireur de Tarkov - Partie 6",
    "The Tarkov Shooter - Part 7": "Le tireur de Tarkov - Partie 7",
    "To Great Heights! - Part 6 [PVE ZONE]": "Vers les sommets ! - Partie 6 [JcE]",
    "Top Secret": "Top Secret",
    "Tracker": "Traqueur",
    "Unique Experience": "Expérience unique",
    "Use the transit from Customs to Reserve": "Prendre le passage de Douanes vers Base militaire",
    "Use the transit from Reserve to Woods": "Prendre le passage de Base militaire vers Bois",
    "Use the transit from Woods to Lighthouse": "Prendre le passage de Bois vers Phare",
    "Visit the Emercom Checkpoint exit on Interchange": "Passer par la sortie « Poste de contrôle Emercom » sur Échangeur",
    "Visit the Power Station V-Ex exit on Interchange": "Passer par la sortie en véhicule de la centrale électrique sur Échangeur",
    "Visit the Railway Exfil exit on Interchange": "Passer par la sortie « Voie ferrée » sur Échangeur",
    "Vitamins": "Vitamines",
    "Vulkan-5 LShZ-5 bulletproof helmet (Camouflage)": "Casque pare-balles Vulkan-5 LShZ-5 (camouflage)",
    "WARTECH MK3 TV-104 chest rig (Moss)": "Gilet tactique WARTECH MK3 TV-104 (mousse)",
    "Walker's Razor Digital headset (Molon Labe)": "Casque audio Walker's Razor Digital (Molon Labe)",
    "Walker's Razor Slim headset (Carbon Fiber)": "Casque audio Walker's Razor Slim (fibre de carbone)",
    "Walker's Razor Slim headset (Woodland)": "Casque audio Walker's Razor Slim (Woodland)",
    "Weapons Circulation": "Circulation des armes",
    "Wiley X SPEAR ballistic goggles (Black)": "Lunettes balistiques Wiley X SPEAR (noires)",
    "Wiley X SPEAR ballistic goggles (Tan)": "Lunettes balistiques Wiley X SPEAR (beiges)",
    "Win a match claiming at least 2nd place in the team in TeamFight, BlastGang, or CheckPoint mode": "Gagner un match en finissant au moins 2e de ton équipe en mode TeamFight, BlastGang ou CheckPoint",
    "Win two matches in a row in TeamFight, BlastGang, or CheckPoint mode": "Gagner deux matchs d'affilée en mode TeamFight, BlastGang ou CheckPoint",
    "Wiring the Vessel": "Câbler le navire",
    "You must not kill Rogues or The Goons on Lighthouse while the task is active": "Ne pas tuer de Rogues ni The Goons sur Phare tant que la quête est en cours",
}

_MODELES = [   # (début anglais, début français) suivi d'un nom d'objet, traduit par les noms de tarkov.dev
    (re.compile(r"^Hand over the found in raid item:\s*(.+)$"), "Remettre l'objet trouvé en raid : "),
    (re.compile(r"^Find the item in raid:?\s*(.+)$"), "Trouver en raid : "),
    (re.compile(r"^Find the item raid:?\s*(.+)$"), "Trouver en raid : "),
    (re.compile(r"^Find the item:\s*(.+)$"), "Trouver : "),
    (re.compile(r"^Hand over the item:\s*(.+)$"), "Remettre : "),
    (re.compile(r"^Obtain the item:\s*(.+)$"), "Obtenir : "),
]


def _noms_objets(brut):
    """Nom anglais (en minuscules) → nom français, pour tous les objets connus de tarkov.dev."""
    fr, en = brut.get("items_fr") or {}, brut.get("items_en") or {}
    r = {}
    for cle, nom in en.items():
        if isinstance(nom, str) and cle.endswith(" Name") and isinstance(fr.get(cle), str) and fr[cle] != nom:
            r.setdefault(nom.lower(), fr[cle])
    return r


def anglais(texte):
    """Texte resté en anglais dans les traductions françaises de tarkov.dev."""
    return isinstance(texte, str) and (texte in TRADUCTIONS or any(m.match(texte) for m, _ in _MODELES))


def traduire(texte, noms_objets=None):
    """Version française d'un texte anglais de tarkov.dev (le texte lui-même si on ne sait pas)."""
    if not isinstance(texte, str) or not texte:
        return texte
    if texte in TRADUCTIONS:
        return TRADUCTIONS[texte]
    noms_objets = noms_objets or {}
    for modele, debut in _MODELES:
        m = modele.match(texte)
        if m:
            nom = m.group(1).strip()
            fr = TRADUCTIONS.get(nom) or noms_objets.get(nom.lower())
            if fr:
                return debut + fr
    m = re.match(r"^Complete the task (.+)$", texte)
    if m:
        return "Terminer la quête « " + traduire(m.group(1), noms_objets) + " »"
    m = re.match(r"^Gunsmith Master - Part (\d+)$", texte)
    if m:
        return "Maître Armurier - Partie " + m.group(1)
    m = re.match(r"^Gunsmith - (.+)$", texte)
    if m:
        return "Armurier - " + m.group(1)
    t = re.sub(r" - Part (\d+)", r" - Partie \1", texte).replace("[PVE ZONE]", "[JcE]")
    if t != texte:
        base = re.match(r"^(.*?) - Partie \d+", t)
        if base and base.group(1) in TRADUCTIONS:
            t = TRADUCTIONS[base.group(1)] + t[len(base.group(1)):]
        return t
    return texte


if __name__ == "__main__":
    # python3 jeu.py DOSSIER [DOSSIER_SOURCE] : met à jour les données à la main.
    j = mettre_a_jour(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
    print(f"{len(j['quetes'])} quêtes, {len(j['objets'])} objets, {len(j['cartes'])} cartes, "
          f"{sum(1 for c in j['cartes'].values() if c.get('plan'))} plans")
