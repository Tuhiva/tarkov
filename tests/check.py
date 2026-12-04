#!/usr/bin/env python3
"""Vérifications avant chaque mise en ligne (lancées par deploy/tarkov-update.sh, en utilisateur tarkov).

Affiche « Vérifications OK » si tout va bien, sinon la liste des problèmes (code de sortie 1).
"""
import http.server
import json
import os
import py_compile
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(RACINE, "app")
SERVEUR = os.path.join(APP, "server.py")
EXEMPLE = os.path.join(RACINE, "tests", "exemple")   # quelques quêtes de tarkov.dev, pour ne pas dépendre d'internet
FICHIERS = ["index.html", "server.py", "jeu.py", "icon-180.png", "icon-512.png", "icon-180-test.png", "icon-512-test.png"]
problemes = []


def verifier(cond, msg):
    if not cond:
        problemes.append(msg)


TUHIVA = {"Remote-User": "tuhiva", "Remote-Email": "tuhiva@exemple.pf", "Remote-Name": "Tuhiva", "Remote-Groups": "admins,tarkov"}
NAEA = {"Remote-User": "naea", "Remote-Email": "naea@exemple.pf", "Remote-Name": "Naea", "Remote-Groups": "tarkov"}
TEVA = {"Remote-User": "teva", "Remote-Email": "teva@exemple.pf", "Remote-Name": "Teva", "Remote-Groups": "tarkov"}


def appel(port, chemin, methode="GET", corps=None, entetes=None, cookies=None, ecriture=True, brut=None, type_=None):
    """Renvoie (code, corps, cookies posés {nom: valeur}, lignes Set-Cookie)."""
    data = json.dumps(corps).encode() if corps is not None else brut
    h = {}
    if data is not None:
        h["Content-Type"] = type_ or "application/json"
        if ecriture:
            h["X-Tarkov"] = "1"
    elif ecriture and methode not in ("GET", "HEAD"):
        h["X-Tarkov"] = "1"
    h.update(entetes or {})
    if cookies:
        h["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    req = urllib.request.Request(f"http://127.0.0.1:{port}{chemin}", data=data, method=methode, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            code, texte, poses = r.status, r.read(), r.headers.get_all("Set-Cookie") or []
    except urllib.error.HTTPError as e:
        code, texte, poses = e.code, e.read(), e.headers.get_all("Set-Cookie") or []
    recus = {}
    for c in poses:
        k, _, reste = c.partition("=")
        recus[k.strip()] = reste.split(";", 1)[0]
    return code, texte, recus, poses


def port_libre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def lancer(env):
    proc = subprocess.Popen([sys.executable, SERVEUR], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    port = int(env["TARKOV_PORT"])
    for _ in range(50):
        try:
            if appel(port, "/api/sante")[0] == 200:
                return proc, True
        except OSError:
            pass
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    return proc, False


def arreter(proc):
    proc.terminate()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.kill()


def base_env(env, donnees, **plus):
    e = dict(os.environ, TARKOV_ENV=env, TARKOV_PORT=str(port_libre()), TARKOV_HOST="127.0.0.1",
             TARKOV_STATIC_DIR=APP, TARKOV_DATA_DIR=donnees)
    for k in ("TARKOV_PORTAIL", "TARKOV_LOCAL", "TARKOV_SOURCE_DIR"):
        e.pop(k, None)
    e["TARKOV_SOURCE_DIR"] = EXEMPLE
    e.update(plus)
    return e


def donnees_de(port, entetes=None, cookies=None):
    code, corps, _, _ = appel(port, "/api/data", entetes=entetes, cookies=cookies)
    return code, (json.loads(corps) if code == 200 else {})


# 1. Fichiers présents
for f in FICHIERS:
    verifier(os.path.isfile(os.path.join(APP, f)), f"fichier manquant : app/{f}")
for script in ("tarkov.sh", os.path.join("deploy", "tarkov-update.sh")):
    try:
        with open(os.path.join(RACINE, script), encoding="utf-8") as fh:
            liste = re.search(r"^FICHIERS=\(([^)]*)\)", fh.read(), re.M)
        verifier(liste and liste.group(1).split() == FICHIERS, f"{script} : la liste FICHIERS n'est pas la même que celle des vérifications")
    except OSError:
        problemes.append(f"fichier manquant : {script}")

# 2. Le serveur Python se compile
with tempfile.TemporaryDirectory() as tmp:
    for f in ("server.py", "jeu.py"):
        try:
            py_compile.compile(os.path.join(APP, f), cfile=os.path.join(tmp, "s.pyc"), doraise=True)
        except py_compile.PyCompileError as e:
            problemes.append(f"{f} ne se compile pas : {e.msg}")

# 3. La page : un seul script, JavaScript valide (si node est installé), rien de personnel dedans
html = open(os.path.join(APP, "index.html"), encoding="utf-8").read()
scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
verifier(len(scripts) == 1, "index.html doit contenir un seul bloc <script>")
ids = re.findall(r'\sid="([^"]+)"', html)
verifier(len(ids) == len(set(ids)), "deux éléments de la page ont le même id : " + ", ".join(sorted({i for i in ids if ids.count(i) > 1})))
verifier(not re.search(r"[\w.-]+@[\w-]+\.(com|fr|pf)", html), "la page contient une adresse e-mail : elle se lit sans connexion")
verifier("ecran-connexion" in html and "X-Tarkov" in html, "écran de connexion introuvable dans index.html")
for vue in ("quetes", "raid", "objets", "planque", "equipe"):
    verifier(f'id="vue-{vue}"' in html and f'href="#{vue}"' in html, f"onglet manquant : {vue}")
if scripts and shutil.which("node"):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(scripts[0])
        js = f.name
    r = subprocess.run(["node", "--check", js], capture_output=True, text=True)
    os.unlink(js)
    verifier(r.returncode == 0, "erreur dans le JavaScript de index.html :\n" + (r.stderr or "")[-800:])

# 4. Les données de tarkov.dev sont bien rangées (exemple dans tests/exemple, sans internet)
sys.path.insert(0, APP)
import jeu  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    try:
        j = jeu.mettre_a_jour(tmp, EXEMPLE, journal=open(os.devnull, "w"))
        q = {x["e"]: x for x in j["quetes"]}
        verifier(len(j["quetes"]) == 7, f"[jeu] 7 quêtes attendues dans l'exemple, {len(j['quetes'])} trouvées")
        d = q.get("Delivery From the Past")
        verifier(d and d["n"] == "Livraison du passé" and d["m"] in j["marchands"], "[jeu] noms français ou marchand manquants")
        verifier(d and any(o.get("q") and o.get("p") for o in d["o"]), "[jeu] objet de quête ou points sur le plan manquants")
        h2, h1 = q.get("Health Care Privacy - Part 2"), q.get("Health Care Privacy - Part 1")
        verifier(h1 and h2 and h2.get("r") == [[h1["id"], "c"]], "[jeu] prérequis mal rangés")
        usine = [c for c in j["cartes"].values() if c["nn"] == "factory"]
        verifier(usine and usine[0].get("plan", {}).get("vb") and usine[0]["n"] == "Usine", "[jeu] plan de l'Usine manquant")
        douanes = [c for c in j["cartes"].values() if c["nn"] == "customs"]
        verifier(douanes and "plan" not in douanes[0], "[jeu] un plan introuvable devrait être ignoré, pas inventé")
        svg = open(os.path.join(tmp, "plans", "Factory.svg"), encoding="utf-8").read()
        verifier("<script" not in svg and 'display:none' in svg, "[jeu] le plan n'est pas nettoyé (étages cachés, rien d'actif)")
        verifier(j["planque"] and all(n["it"] is not None for s in j["planque"] for n in s["nv"]), "[jeu] planque mal rangée")
        sale = jeu.preparer_plan(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" onload="x()"><script>alert(1)</script><g id="Ground_Level"><a href="https://exemple.pf"><rect width="1" height="1"/></a></g><g id="Second_Floor"/></svg>', "Ground_Level")[0].decode()
        verifier(jeu.traduire("Sanitary Standards") == "Normes sanitaires"
                 and jeu.traduire("Hand over the found in raid item: Gas analyzer", {"gas analyzer": "Analyseur de gaz"}) == "Remettre l'objet trouvé en raid : Analyseur de gaz"
                 and jeu.traduire("Gunsmith Master - Part 3") == "Maître Armurier - Partie 3"
                 and jeu.traduire("Texte inconnu") == "Texte inconnu", "[jeu] les traductions des textes restés en anglais ne marchent pas")
        verifier("script" not in sale and "onload" not in sale and "exemple.pf" not in sale and "Second_Floor" in sale, "[jeu] un plan piégé n'est pas nettoyé")
    except Exception as e:
        problemes.append(f"[jeu] les données de l'exemple ne se rangent pas : {e!r}")

# 4 bis. Cartes du wiki français : un faux wiki (même API que MediaWiki) sur la machine
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


class FauxWiki(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path.startswith("/img/"):
            corps, type_ = PNG, "image/png"
        else:
            pages = []
            for t in q.get("titles", "").split("|"):
                if q.get("prop") == "images":
                    if t == "Customs" and u.path == "/api.php":    # le wiki anglais
                        pages.append({"ns": 0, "title": "Customs", "images": [{"title": "File:Customs map.png"}]})
                    elif t == "Usine" and u.path != "/api.php":
                        pages.append({"ns": 0, "title": "Usine", "images": [{"title": "Fichier:Usine carte.png"}, {"title": "Fichier:Icône usine.png"},
                                                                          {"title": "Fichier:Petit plan.png"}, {"title": "Fichier:Vue 3D.jpg"}]})
                    else:
                        pages.append({"ns": 0, "title": t, "missing": True})
                else:
                    taille = (200, 200) if "Petit" in t else (2000, 1500)
                    pages.append({"ns": 6, "title": t, "imageinfo": [{"width": taille[0], "height": taille[1], "mime": "image/jpeg" if t.endswith("jpg") else "image/png",
                                                                       "url": f"http://127.0.0.1:{self.server.server_port}/img/{len(pages)}",
                                                                       "descriptionurl": "https://exemple.pf/" + t}]})
            corps, type_ = json.dumps({"query": {"pages": pages}}).encode(), "application/json"
        self.send_response(200)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)


wiki = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FauxWiki)
threading.Thread(target=wiki.serve_forever, daemon=True).start()
WIKI_API = f"http://127.0.0.1:{wiki.server_port}/fr/api.php"
WIKI_API_EN = f"http://127.0.0.1:{wiki.server_port}/api.php"
with tempfile.TemporaryDirectory() as tmp:
    try:
        idx = jeu.wiki_cartes(tmp, [{"nn": "factory", "n": "Usine", "e": "Factory"}, {"nn": "night-factory", "n": "Usine de nuit"},
                                    {"nn": "customs", "n": "Douanes", "e": "Customs"}], WIKI_API, journal=open(os.devnull, "w"))
        u = idx.get("factory") or {}
        noms = [i["titre"] for i in u.get("images", [])]
        verifier(list(idx) == ["factory"] and noms == ["Usine carte", "Vue 3D"], f"[wiki] mauvaises images gardées : {idx}")
        verifier(sorted(os.listdir(os.path.join(tmp, "wiki"))) == ["factory-1.png", "factory-2.jpg", "index.json"], "[wiki] fichiers mal rangés")
        jeu.wiki_cartes(tmp, [{"nn": "factory", "n": "Usine"}], WIKI_API, journal=open(os.devnull, "w"))
        verifier(not os.path.exists(os.path.join(tmp, "wiki.tmp")) and not os.path.exists(os.path.join(tmp, "wiki.ancien")), "[wiki] dossiers de passage restés")
        notes = []
        try:
            jeu.wiki_cartes(tmp, [{"nn": "customs", "n": "Douanes"}], WIKI_API, journal=open(os.devnull, "w"), notes=notes)
            problemes.append("[wiki] rien trouvé, mais pas d'erreur")
        except RuntimeError:
            pass
        verifier(notes and "Douanes" in notes[0] and "introuvable" in notes[0], f"[wiki] la raison d'un échec n'est pas notée : {notes}")
        verifier(os.path.exists(os.path.join(tmp, "wiki", "factory-1.png")), "[wiki] un échec efface l'ancienne version")
        idx = jeu.wiki_cartes(tmp, [{"nn": "customs", "n": "Douanes", "e": "Customs"}], WIKI_API, journal=open(os.devnull, "w"), api_en=WIKI_API_EN)
        verifier(idx.get("customs", {}).get("langue") == "en", f"[wiki] pas de repli sur le wiki anglais : {idx}")
    except Exception as e:
        problemes.append(f"[wiki] les cartes du wiki ne se rangent pas : {e!r}")

# 5. Sans portail et sans TARKOV_LOCAL, le serveur refuse de démarrer (personne ne doit entrer sans mot de passe)
donnees = tempfile.mkdtemp(prefix="tarkov-check-")
try:
    r = subprocess.run([sys.executable, SERVEUR], env=base_env("prod", donnees), capture_output=True, text=True, timeout=10)
    verifier(r.returncode != 0, "le serveur démarre sans portail de comptes")
except subprocess.TimeoutExpired:
    problemes.append("le serveur démarre sans portail de comptes")
finally:
    shutil.rmtree(donnees, ignore_errors=True)

PROG = {"version": 1, "niveau": 15, "faction": "USEC", "q": {"5936d90786f7742b1420ba5b": {"e": "a", "o": {"5967530a86f77462ba22226b": 1}}}, "pl": {}, "st": {"590c5f0d86f77413997acfab": 2}}

# 6. Essai local (TARKOV_LOCAL=1, comptes dans les en-têtes Remote-*) : progression, conflits, amis, données du jeu
donnees = tempfile.mkdtemp(prefix="tarkov-check-")
env_local = base_env("test", donnees, TARKOV_LOCAL="1", TARKOV_WIKI_API=WIKI_API, TARKOV_WIKI_API_EN=WIKI_API_EN)
port = int(env_local["TARKOV_PORT"])
proc, pret = lancer(env_local)
try:
    verifier(pret, "[local] le serveur ne démarre pas")
    if pret:
        e = "[local] "
        for _ in range(50):                      # les données du jeu se rangent au démarrage
            if json.loads(appel(port, "/api/sante")[1]).get("jeu"):
                break
            time.sleep(0.1)
        code, corps, _, _ = appel(port, "/api/jeu")
        verifier(code == 200 and len(json.loads(corps).get("quetes", [])) == 7, e + f"/api/jeu ne renvoie pas les quêtes ({code})")
        for _ in range(50):                      # puis les cartes du wiki
            if donnees_de(port, TUHIVA)[1].get("jeu", {}).get("wiki", {}).get("etat") in ("ok", "erreur"):
                break
            time.sleep(0.1)
        idx = json.loads(appel(port, "/api/wiki")[1])
        code, corps, _, _ = appel(port, "/api/wiki/factory-1.png")
        verifier(code == 200 and corps == PNG, e + f"la carte téléchargée de l'Usine ne s'affiche pas ({code})")
        verifier(set(idx) >= {"factory", "customs", "woods", "the-lab"}, e + f"cartes du wiki attendues (dépôt + téléchargées), reçu {list(idx)}")
        verifier(idx.get("woods", {}).get("images", [{}])[0].get("url", "").startswith("api/cartes/"), e + "les cartes du dépôt ne passent pas devant")
        code, corps, _, _ = appel(port, "/" + idx["woods"]["images"][0]["url"])
        verifier(code == 200 and corps[:4] == b"RIFF", e + f"la carte des Bois du dépôt ne s'affiche pas ({code})")
        for nn, w in json.load(open(os.path.join(APP, "cartes", "cartes.json"), encoding="utf-8")).items():
            for im in w["images"]:
                verifier(os.path.isfile(os.path.join(APP, "cartes", im["f"])) and im.get("source"), f"[cartes] {nn} : image ou source manquante")
        _, corps = donnees_de(port, TUHIVA)
        verifier(corps.get("jeu", {}).get("wiki", {}).get("etat") == "ok", e + f"l'état du wiki n'est pas donné : {corps.get('jeu')}")
        verifier(appel(port, "/api/admin/wiki", "POST", {}, entetes=NAEA)[0] == 403, e + "un ami peut relancer le wiki")
        verifier(appel(port, "/api/admin/wiki", "POST", {}, entetes=TUHIVA)[0] == 200, e + "Tuhiva ne peut pas relancer le wiki")
        verifier(appel(port, "/api/wiki/..%2Fjeu.json")[0] == 404 and appel(port, "/api/wiki/index.json")[0] == 404, e + "/api/wiki/ sert d'autres fichiers que les images")
        code, corps, _, _ = appel(port, "/api/plan/Factory.svg")
        verifier(code == 200 and corps.startswith(b"<svg"), e + f"le plan de l'Usine ne s'affiche pas ({code})")
        code, _, _, _ = appel(port, "/api/plan/..%2Fjeu.json")
        verifier(code == 404, e + "un chemin piégé passe pour un plan")
        code, d = donnees_de(port, TUHIVA)
        verifier(code == 200 and len(d["joueurs"]) == 1 and d["joueurs"][0]["moi"] and d["joueurs"][0]["rev"] == 0, e + "progression de départ incorrecte")
        dep = d.get("depart") or {}
        verifier(len(dep.get("actives", [])) >= 40 and dep.get("faction") == "USEC", e + "les quêtes de départ de Tuhiva (depart.json) ne sont pas données")
        code, corps, _, _ = appel(port, "/api/progression", "PUT", {"rev": 0, "data": PROG}, TUHIVA)
        verifier(code == 200 and json.loads(corps)["rev"] == 1, e + f"Tuhiva ne peut pas enregistrer ({code} {corps[:200]!r})")
        code, _, _, _ = appel(port, "/api/progression", "PUT", {"rev": 0, "data": PROG}, TUHIVA)
        verifier(code == 409, e + f"une modification faite ailleurs n'est pas détectée ({code})")
        code, _, _, _ = appel(port, "/api/progression", "PUT", {"rev": 1, "data": PROG}, TUHIVA, ecriture=False)
        verifier(code == 403, e + f"écriture acceptée sans l'en-tête X-Tarkov ({code})")
        for faux, quoi in ((dict(PROG, niveau=0), "niveau 0"), (dict(PROG, q={"x": {"e": "z"}}), "état inconnu"),
                           (dict(PROG, autre=1), "clé inconnue"), (dict(PROG, st={"a": -1}), "nombre négatif")):
            code, _, _, _ = appel(port, "/api/progression", "PUT", {"rev": 1, "data": faux}, TUHIVA)
            verifier(code == 400, e + f"progression fausse acceptée ({quoi})")
        # Naea : sa propre progression, voit celle de Tuhiva, ne peut pas la modifier
        code, d = donnees_de(port, NAEA)
        moi_n = [x for x in d.get("joueurs", []) if x["moi"]]
        tuh = [x for x in d.get("joueurs", []) if x["nom"] == "Tuhiva"]
        verifier(code == 200 and moi_n and moi_n[0]["data"]["q"] == {} and tuh and tuh[0]["data"]["niveau"] == 15 and not tuh[0]["moi"],
                 e + "un ami ne voit pas la progression de Tuhiva à côté de la sienne")
        verifier("tuhiva@exemple.pf" not in json.dumps(d), e + "les e-mails des autres joueurs sont envoyés")
        verifier("depart" not in d, e + "un ami (pas admin) reçoit les quêtes de départ de Tuhiva")
        code, _, _, _ = appel(port, "/api/progression", "PUT", {"rev": 0, "data": dict(PROG, niveau=3)}, NAEA)
        _, d = donnees_de(port, TUHIVA)
        tuh = [x for x in d["joueurs"] if x["moi"]][0]
        verifier(code == 200 and tuh["data"]["niveau"] == 15 and len(d["joueurs"]) == 2, e + "l'enregistrement d'un ami touche la progression de Tuhiva")
        verifier("depart" not in d, e + "les quêtes de départ reviennent alors que Tuhiva a déjà des quêtes")
        code, _, _, _ = appel(port, "/api/admin/jeu", "POST", {}, NAEA)
        verifier(code == 403, e + f"un ami peut relancer la lecture de tarkov.dev ({code})")
        code, _, _, _ = appel(port, "/api/admin/jeu", "POST", {}, TUHIVA)
        verifier(code == 200, e + f"Tuhiva ne peut pas relancer la lecture de tarkov.dev ({code})")
finally:
    arreter(proc)
    shutil.rmtree(donnees, ignore_errors=True)

# 6. Connexion par l'appli (TARKOV_PORTAIL) : face à un faux portail de comptes
COMPTES = {"tuhiva@exemple.pf": ("mdp-tuhiva", "Tuhiva", "admins,tarkov,pret"), "naea@exemple.pf": ("mdp-naea", "Naea Chérie", "tarkov"),
           "maman@exemple.pf": ("mdp-maman", "Maman", "pret")}
JETONS = {}
RETIRES = set()


class FauxPortail(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _rep(self, code, corps=b"{}", entetes=()):
        self.send_response(code)
        for k, v in entetes:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def _jeton(self):
        for bout in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = bout.strip().partition("=")
            if k == "authelia_session":
                return v
        return ""

    def do_POST(self):
        corps = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
        if self.path == "/api/firstfactor":
            c = COMPTES.get(corps.get("username"))
            if not c or c[0] != corps.get("password"):
                return self._rep(401)
            j = "jeton" + str(len(JETONS) + 1) + "abc"
            JETONS[j] = corps["username"]
            return self._rep(200, entetes=[("Set-Cookie", f"authelia_session={j}; Domain=tuhiva.fr; Path=/; HttpOnly; Secure")])
        if self.path == "/api/logout":
            JETONS.pop(self._jeton(), None)
            return self._rep(200, entetes=[("Set-Cookie", "authelia_session=; Domain=tuhiva.fr; Path=/; Max-Age=0")])
        self._rep(404)

    def do_GET(self):
        if self.path != "/api/authz/forward-auth":
            return self._rep(404)
        email = JETONS.get(self._jeton())
        if not email:
            return self._rep(401)
        _, nom, groupes = COMPTES[email]
        if "tarkov" not in groupes.split(",") or email in RETIRES or self.headers.get("X-Forwarded-Host") != "tarkov-essai.exemple.pf":
            return self._rep(403)
        self._rep(200, entetes=[("Remote-User", email.split("@")[0]), ("Remote-Email", email),
                                ("Remote-Name", nom.encode("utf-8").decode("latin-1")), ("Remote-Groups", groupes)])


faux = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FauxPortail)
threading.Thread(target=faux.serve_forever, daemon=True).start()
donnees = tempfile.mkdtemp(prefix="tarkov-check-")
env_portail = base_env("prod", donnees, TARKOV_PORTAIL=f"http://127.0.0.1:{faux.server_address[1]}",
                       TARKOV_HOTE="tarkov-essai.exemple.pf", TARKOV_PORTAIL_CACHE="0")
port = int(env_portail["TARKOV_PORT"])
proc, pret = lancer(env_portail)
try:
    verifier(pret, "[connexion] le serveur ne démarre pas avec TARKOV_PORTAIL")
    if pret:
        e = "[connexion] "
        code, corps, _, _ = appel(port, "/api/sante")
        verifier(json.loads(corps).get("connexion") == "appli", e + "/api/sante ne dit pas que l'appli vérifie la connexion")
        code, corps, _, _ = appel(port, "/")
        verifier(code == 200 and b"ecran-connexion" in corps, e + "la page (écran de connexion) ne s'affiche pas sans compte")
        code, corps, _, _ = appel(port, "/api/data")
        verifier(code == 401 and json.loads(corps).get("connexion") is True, e + f"la progression est lisible sans connexion ({code})")
        code, _, _, _ = appel(port, "/api/data", entetes=TUHIVA)
        verifier(code == 401, e + f"de faux en-têtes Remote-* suffisent pour entrer ({code})")
        code, _, _, _ = appel(port, "/api/progression", "PUT", {"rev": 0, "data": PROG}, TUHIVA)
        verifier(code in (401, 403), e + f"écriture possible sans connexion ({code})")
        code, _, recus, _ = appel(port, "/api/connexion", "POST", {"email": "tuhiva@exemple.pf", "motDePasse": "faux"})
        verifier(code == 401 and "tq" not in recus, e + f"un mauvais mot de passe n'est pas refusé ({code})")
        code, _, recus, _ = appel(port, "/api/connexion", "POST", {"email": "maman@exemple.pf", "motDePasse": "mdp-maman"})
        verifier(code == 403 and "tq" not in recus, e + f"un compte sans accès à Quêtes Tarkov peut entrer ({code})")
        code, _, _, _ = appel(port, "/api/connexion", "POST", {"email": "tuhiva@exemple.pf", "motDePasse": "mdp-tuhiva"}, ecriture=False)
        verifier(code == 403, e + f"connexion acceptée sans l'en-tête X-Tarkov ({code})")
        code, _, t, poses = appel(port, "/api/connexion", "POST", {"email": "Tuhiva@Exemple.PF", "motDePasse": "mdp-tuhiva"})
        verifier(code == 200 and t.get("tq") and t.get("authelia_session"), e + f"Tuhiva ne peut pas se connecter ({code})")
        verifier(any(c.startswith("tq=") and "HttpOnly" in c and "Secure" in c and "SameSite=Lax" in c for c in poses),
                 e + "le cookie de session n'est pas protégé (HttpOnly, Secure, SameSite)")
        code, d = donnees_de(port, cookies={"tq": t.get("tq", "")})
        verifier(code == 200 and (d.get("moi") or {}).get("nom") == "Tuhiva" and d.get("connexion") == "appli",
                 e + f"Tuhiva connecté n'a pas sa progression ({code})")
        if code == 200:
            code, _, _, _ = appel(port, "/api/progression", "PUT", {"rev": 0, "data": PROG}, cookies={"tq": t.get("tq", "")})
            verifier(code == 200, e + f"Tuhiva connecté ne peut pas enregistrer ({code})")
        code, _, n, _ = appel(port, "/api/connexion", "POST", {"email": "naea@exemple.pf", "motDePasse": "mdp-naea"})
        code2, d = donnees_de(port, cookies={"tq": n.get("tq", "")})
        moi_naea = [j for j in d.get("joueurs", []) if j.get("moi")]
        verifier(code == 200 and code2 == 200 and d.get("moi", {}).get("nom") == "Naea Chérie" and moi_naea and moi_naea[0]["data"]["niveau"] == 1
                 and any(j["nom"] == "Tuhiva" and not j["moi"] for j in d.get("joueurs", [])),
                 e + "un ami connecté n'a pas sa propre progression, ou ne voit pas celle de Tuhiva")
        # déjà connecté au portail (cookie du portail seul) : pas de mot de passe à retaper
        code, _, auto, _ = appel(port, "/api/data", cookies={"authelia_session": n.get("authelia_session", "")})
        verifier(code == 200 and auto.get("tq"), e + f"le cookie du portail seul n'ouvre pas de session ({code})")
        # le portail retire l'accès : la session est fermée
        RETIRES.add("naea@exemple.pf")
        code, _, _, _ = appel(port, "/api/data", cookies={"tq": n.get("tq", ""), "authelia_session": n.get("authelia_session", "")})
        code2, _, _, _ = appel(port, "/api/data", cookies={"tq": n.get("tq", "")})
        verifier(code == 401 and code2 == 401, e + f"accès retiré sur le portail, mais la session reste ouverte ({code}, {code2})")
        RETIRES.clear()
        # les sessions survivent à un redémarrage, et le portail en panne ne déconnecte pas
        arreter(proc)
        faux.shutdown()
        faux.server_close()
        proc, _ = lancer(env_portail)
        code, _, _, _ = appel(port, "/api/data", cookies={"tq": t.get("tq", ""), "authelia_session": t.get("authelia_session", "")})
        verifier(code == 200, e + f"après un redémarrage (portail en panne), Tuhiva est déconnecté ({code})")
        code, _, _, _ = appel(port, "/api/connexion", "POST", {"email": "tuhiva@exemple.pf", "motDePasse": "mdp-tuhiva"})
        verifier(code == 503, e + f"portail en panne : la connexion ne dit pas de réessayer ({code})")
        droits = oct(os.stat(os.path.join(donnees, "sessions.json")).st_mode & 0o777)
        verifier(droits == "0o600", e + f"le fichier des sessions est lisible par d'autres ({droits})")
        verifier(t.get("tq", "x") not in open(os.path.join(donnees, "sessions.json")).read(), e + "le jeton de session est gardé en clair")
        code, _, _, _ = appel(port, "/api/deconnexion", "POST", {}, cookies={"tq": t.get("tq", "")})
        code2, _, _, _ = appel(port, "/api/data", cookies={"tq": t.get("tq", "")})
        verifier(code == 200 and code2 == 401, e + f"« Se déconnecter » ne ferme pas la session ({code}, {code2})")
        # trop de mauvais mots de passe depuis le même appareil
        for _ in range(11):
            code, _, _, _ = appel(port, "/api/connexion", "POST", {"email": "x@exemple.pf", "motDePasse": ""})
        verifier(code == 429, e + f"les mauvais mots de passe ne sont pas limités ({code})")
finally:
    arreter(proc)
    shutil.rmtree(donnees, ignore_errors=True)


if problemes:
    print("Vérifications ÉCHOUÉES :")
    for p in problemes:
        print(" - " + p)
    sys.exit(1)
print("Vérifications OK")
