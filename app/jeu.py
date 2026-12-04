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
    def tr(fr_en, cle, repli=""):
        fr, en = brut.get(fr_en + "_fr") or {}, brut.get(fr_en + "_en") or {}
        e = en.get(cle)
        f = fr.get(cle) or e
        return (f if isinstance(f, str) else repli), (e if isinstance(e, str) else repli)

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


if __name__ == "__main__":
    # python3 jeu.py DOSSIER [DOSSIER_SOURCE] : met à jour les données à la main.
    j = mettre_a_jour(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
    print(f"{len(j['quetes'])} quêtes, {len(j['objets'])} objets, {len(j['cartes'])} cartes, "
          f"{sum(1 for c in j['cartes'].values() if c.get('plan'))} plans")
