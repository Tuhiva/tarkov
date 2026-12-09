#!/usr/bin/env python3
"""Serveur de l'appli « Quêtes Tarkov » (suivi des quêtes d'Escape from Tarkov, mode PvE, pour Tuhiva et ses amis).

Bibliothèque standard Python uniquement (aucune installation nécessaire).
Il sert la page, les données du jeu (prises chez tarkov.dev, voir jeu.py) et la progression de chaque joueur
(un fichier JSON par compte). Chaque joueur ne modifie que la sienne, mais tous les joueurs voient celle des autres
(pour préparer un raid ensemble). Une instance par environnement (prod ou test), chacune avec son dossier de données.

Variables d'environnement :
  TARKOV_ENV           prod | test            (défaut : test)
  TARKOV_PORT          port d'écoute          (défaut : 8718)
  TARKOV_HOST          adresse d'écoute       (défaut : 127.0.0.1, Caddy se charge de l'extérieur)
  TARKOV_STATIC_DIR    dossier de index.html  (défaut : dossier de ce fichier)
  TARKOV_DATA_DIR      dossier des données    (défaut : <STATIC_DIR>/donnees)
  TARKOV_SAUVEGARDES   nombre de sauvegardes gardées par joueur (défaut : 100)
  TARKOV_PORTAIL       adresse interne du portail de comptes (http://127.0.0.1:9091) : l'appli a son propre écran
                       de connexion et demande elle-même au portail (comme le ferry et « Prêt de maman »).
  TARKOV_PORTAIL_URL   adresse publique du portail (défaut : https://compte.tuhiva.fr)
  TARKOV_HOTE          adresse publique de cette appli (défaut : tarkov.tuhiva.fr, ou tarkov-test.tuhiva.fr en test)
  TARKOV_LOCAL=1       essai sur un ordinateur, sans portail : le compte est lu dans les en-têtes Remote-* (ou
                       c'est Tuhiva s'il n'y en a pas). Sans TARKOV_PORTAIL ni TARKOV_LOCAL, le serveur refuse
                       de démarrer : sur le VPS, personne ne doit pouvoir entrer sans mot de passe.
  TARKOV_SOURCE_DIR    essais : fichiers de tarkov.dev déjà téléchargés (au lieu d'internet)
  TARKOV_MAJ_HEURES    les données du jeu sont relues toutes les … heures (défaut : 12 ; 0 = jamais toutes seules)
"""
import datetime
import hashlib
import http.client
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jeu  # noqa: E402

ENV = "prod" if os.environ.get("TARKOV_ENV", "test").strip().lower() == "prod" else "test"
PORT = int(os.environ.get("TARKOV_PORT", "8718"))
HOST = os.environ.get("TARKOV_HOST", "127.0.0.1")
STATIC = Path(os.environ.get("TARKOV_STATIC_DIR") or Path(__file__).resolve().parent).resolve()
DATA_DIR = Path(os.environ.get("TARKOV_DATA_DIR") or STATIC / "donnees").resolve()
JOUEURS = DATA_DIR / "joueurs"
SAUVEGARDES = DATA_DIR / "sauvegardes"
JEU_DIR = DATA_DIR / "jeu"
GARDER = int(os.environ.get("TARKOV_SAUVEGARDES", "100"))
TAILLE_MAX = 2_000_000           # la progression d'un joueur (JSON)
LOCAL = os.environ.get("TARKOV_LOCAL") == "1"
LOCAL_EMAIL = "tuhiva@exemple.pf"   # le compte utilisé en essai local quand il n'y a pas d'en-têtes Remote-*
SOURCE_DIR = os.environ.get("TARKOV_SOURCE_DIR") or None
MAJ_HEURES = float(os.environ.get("TARKOV_MAJ_HEURES", "12"))
# Cartes du wiki français : relues tous les WIKI_JOURS jours (0 = jamais). En essai (SOURCE_DIR), seulement avec TARKOV_WIKI_API.
WIKI_API = os.environ.get("TARKOV_WIKI_API") or ("" if SOURCE_DIR else jeu.WIKI_API)
# Cartes du wiki mises dans le dépôt (app/cartes/, envoyées par Tuhiva le 04/12/2026). La mise à jour automatique
# n'installe que les fichiers de FICHIERS : sur le VPS, on les lit donc dans la copie du dépôt (…/repo/app/cartes).
CARTES_DIR = next((d for d in (STATIC / "cartes", STATIC.parent / "repo" / "app" / "cartes") if (d / "cartes.json").is_file()),
                  STATIC / "cartes")
WIKI_JOURS = float(os.environ.get("TARKOV_WIKI_JOURS", "7"))

PORTAIL = (os.environ.get("TARKOV_PORTAIL") or "").strip().rstrip("/")
PORTAIL_URL = (os.environ.get("TARKOV_PORTAIL_URL") or "https://compte.tuhiva.fr").strip().rstrip("/")
PORTAIL_HOTE = urllib.parse.urlsplit(PORTAIL_URL).netloc
PORTAIL_COOKIE = os.environ.get("TARKOV_PORTAIL_COOKIE") or "authelia_session"
HOTE = (os.environ.get("TARKOV_HOTE") or ("tarkov.tuhiva.fr" if ENV == "prod" else "tarkov-test.tuhiva.fr")).strip()
COOKIE = "tq"
SESSION_JOURS = 90
FICHIER_SESSIONS = DATA_DIR / "sessions.json"
PORTAIL_CACHE = float(os.environ.get("TARKOV_PORTAIL_CACHE", "60"))   # le portail n'est réinterrogé qu'une fois par minute
PORTAIL_KO = "Le portail de comptes ne répond pas, réessaie dans un moment"
MAUVAIS = "E-mail ou mot de passe incorrect"
SANS_ACCES = "Ce compte n'a pas accès à Quêtes Tarkov : demande-le à Tuhiva."
ESSAIS_MAX, ESSAIS_FENETRE = 10, 15 * 60                              # mauvais mots de passe par appareil

VERROU_SESSIONS = threading.Lock()
SESSIONS = {}          # empreinte du jeton → {email, nom, admin, exp}
VUS = {}               # empreinte du cookie du portail → (heure, réponse)
ESSAIS = {}            # adresse → heures des mauvais mots de passe
portail_en_panne = 0.0


class Refus(Exception):
    """Réponse d'erreur à renvoyer telle quelle (401 : connexion requise, 403, 429, 503…)."""

    def __init__(self, code, message, **plus):
        super().__init__(message)
        self.code, self.message, self.plus = code, message, plus


def empreinte(texte):
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def charger_sessions():
    try:
        with open(FICHIER_SESSIONS, encoding="utf-8") as f:
            lues = json.load(f)
    except (OSError, ValueError):
        return
    maintenant = time.time()
    for k, v in (lues.items() if isinstance(lues, dict) else []):
        if isinstance(v, dict) and isinstance(v.get("exp"), (int, float)) and v["exp"] > maintenant and v.get("email"):
            SESSIONS[k] = v


def garder_sessions():
    """À appeler avec VERROU_SESSIONS pris. Fichier lisible par l'appli seulement."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = FICHIER_SESSIONS.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(SESSIONS, f, ensure_ascii=False)
    os.replace(tmp, FICHIER_SESSIONS)


def cookie_correct(v):
    return bool(v) and len(v) <= 4096 and all(0x21 <= ord(c) <= 0x7e and c not in '",;\\' for c in v)


def appel_portail(methode, chemin, entetes, corps=None):
    """Appelle le portail en interne. Renvoie (code, en-têtes [(nom, valeur)], texte)."""
    u = urllib.parse.urlsplit(PORTAIL)
    cx = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=8)
    try:
        h = {"X-Forwarded-Proto": "https", "Accept": "application/json"}
        h.update(entetes)
        donnees = None
        if corps is not None:
            donnees = json.dumps(corps).encode("utf-8")
            h["Content-Type"] = "application/json"
        cx.request(methode, chemin, body=donnees, headers=h)
        r = cx.getresponse()
        return r.status, r.getheaders(), r.read(200000).decode("utf-8", "replace")
    finally:
        cx.close()


def entete(liste, nom):
    return next((v for k, v in liste if k.lower() == nom), "")


def cookies_poses(liste):
    return [v for k, v in liste if k.lower() == "set-cookie"]


def qui_au_portail(valeur, ip, frais=False):
    """Qui est connecté au portail avec ce cookie : {email, nom, admin}, "refus" (compte sans accès à l'appli) ou None."""
    global portail_en_panne
    if not cookie_correct(valeur):
        return None
    cle, maintenant = empreinte(valeur), time.time()
    vu = VUS.get(cle)
    if vu and not frais and maintenant - vu[0] < PORTAIL_CACHE:
        return vu[1]
    if not frais and maintenant - portail_en_panne < min(PORTAIL_CACHE, 30):
        raise Refus(503, PORTAIL_KO)       # portail en panne : on ne le réinterroge pas à chaque requête
    try:
        code, h, texte = appel_portail("GET", "/api/authz/forward-auth", {
            "Cookie": f"{PORTAIL_COOKIE}={valeur}", "X-Forwarded-Method": "GET", "X-Forwarded-Host": HOTE,
            "X-Forwarded-Uri": "/", "X-Forwarded-For": ip})
    except (OSError, http.client.HTTPException) as e:
        portail_en_panne = maintenant
        sys.stderr.write(f"[{ENV}] portail : {e}\n")
        raise Refus(503, PORTAIL_KO)
    portail_en_panne = 0.0
    r = None
    if code == 200:
        email = entete(h, "remote-email").strip().lower()
        nom = entete(h, "remote-name")
        try:
            nom = nom.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
        nom = "".join(c for c in nom if c not in "\r\n<>").strip()[:60]
        groupes = [g.strip() for g in entete(h, "remote-groups").split(",") if g.strip()]
        if "@" in email:
            r = {"email": email, "nom": nom, "admin": "admins" in groupes}
        else:
            sys.stderr.write(f"[{ENV}] portail : vérification sans e-mail\n")
    elif code == 403:
        r = "refus"
    elif code >= 500:
        sys.stderr.write(f"[{ENV}] portail : réponse {code}\n")
        raise Refus(503, PORTAIL_KO)
    elif frais:
        sys.stderr.write(f"[{ENV}] portail : vérification juste après la connexion, réponse {code} {texte[:200]!r}\n")
    if len(VUS) > 2000:
        VUS.clear()
    VUS[cle] = (maintenant, r)
    return r


def compter_essai(cle):
    """Mauvais mot de passe : compté par appareil. Trop d'erreurs → cet appareil attend."""
    maintenant = time.time()
    if len(ESSAIS) > 5000:
        ESSAIS.clear()
    ESSAIS[cle] = [t for t in ESSAIS.get(cle, []) if maintenant - t < ESSAIS_FENETRE] + [maintenant]


def trop_d_essais(cle):
    maintenant = time.time()
    return len([t for t in ESSAIS.get(cle, []) if maintenant - t < ESSAIS_FENETRE]) >= ESSAIS_MAX


VERROU = threading.Lock()

ENTETES_SECU = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "X-Robots-Tag": "noindex, nofollow",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; font-src data:; "
        "img-src 'self' data: https://assets.tarkov.dev; connect-src 'self'; manifest-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
}

# ----- Données du jeu (tarkov.dev), relues toutes les MAJ_HEURES heures -----------------------------------------------
ETAT_JEU = {"etat": "attente", "message": "", "depuis": 0.0}
VERROU_JEU = threading.Lock()


def fichier_jeu():
    return JEU_DIR / "jeu.json"


def age_jeu():
    try:
        return time.time() - fichier_jeu().stat().st_mtime
    except OSError:
        return None


def maj_jeu():
    """Relit les données de tarkov.dev. Renvoie True si c'est fait. Une seule à la fois."""
    if not VERROU_JEU.acquire(blocking=False):
        return False
    try:
        ETAT_JEU.update(etat="encours", message="", depuis=time.time())
        JEU_DIR.mkdir(parents=True, exist_ok=True)
        j = jeu.mettre_a_jour(JEU_DIR, SOURCE_DIR)
        ETAT_JEU.update(etat="ok", message=f"{len(j['quetes'])} quêtes", depuis=time.time())
        sys.stderr.write(f"[{ENV}] données du jeu à jour : {len(j['quetes'])} quêtes, {len(j['objets'])} objets\n")
        return True
    except Exception as e:      # pas de réseau, tarkov.dev en panne, format changé : on garde l'ancienne version
        ETAT_JEU.update(etat="erreur", message=str(e)[:300], depuis=time.time())
        sys.stderr.write(f"[{ENV}] mise à jour des données du jeu impossible : {e}\n")
        return False
    finally:
        VERROU_JEU.release()


def jeu_plus_ancien_que_le_code():
    """Vrai si jeu.json a été fait par une version d'avant de jeu.py (nouvelles traductions, par exemple)."""
    try:
        return fichier_jeu().stat().st_mtime < Path(jeu.__file__).stat().st_mtime
    except OSError:
        return False


ETAT_WIKI = {"essai": 0.0, "etat": "attente", "message": "", "manque": []}
VERROU_WIKI = threading.Lock()


def maj_wiki():
    """Télécharge les cartes du wiki (jeu.wiki_cartes). En cas d'échec, l'ancienne version reste."""
    if not VERROU_WIKI.acquire(blocking=False):
        return
    ETAT_WIKI.update(essai=time.time(), etat="encours", message="")
    try:
        cartes = list((json.loads(fichier_jeu().read_text(encoding="utf-8")).get("cartes") or {}).values())
        notes = []
        api_en = os.environ.get("TARKOV_WIKI_API_EN") or (jeu.WIKI_API_EN if WIKI_API == jeu.WIKI_API else None)
        index = jeu.wiki_cartes(JEU_DIR, cartes, WIKI_API, api_en=api_en, notes=notes)
        ETAT_WIKI.update(etat="ok", message=f"{len(index)} cartes", manque=notes[:20])
        sys.stderr.write(f"[{ENV}] cartes du wiki à jour : {len(index)} cartes\n")
    except Exception as e:
        ETAT_WIKI.update(etat="erreur", message=str(e)[:400])
        sys.stderr.write(f"[{ENV}] cartes du wiki impossibles : {e}\n")
    finally:
        VERROU_WIKI.release()


def age_wiki():
    try:
        return time.time() - (JEU_DIR / "wiki" / "index.json").stat().st_mtime
    except OSError:
        return None


def boucle_jeu():
    while True:
        age = age_jeu()
        if age is None or (MAJ_HEURES > 0 and age > MAJ_HEURES * 3600) or jeu_plus_ancien_que_le_code():
            if not maj_jeu() and age is None:
                time.sleep(600)       # rien du tout : on réessaie dans 10 minutes
                continue
        aw = age_wiki()
        if WIKI_API and WIKI_JOURS > 0 and fichier_jeu().exists() and (aw is None or aw > WIKI_JOURS * 86400) \
                and time.time() - ETAT_WIKI["essai"] > 6 * 3600:
            maj_wiki()                # un échec : nouvel essai dans 6 heures
        time.sleep(1800)


# ----- Progression des joueurs ---------------------------------------------------------------------------------------
ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
ID_JOUEUR = re.compile(r"^j[0-9a-f]{16}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FACTIONS = ("", "BEAR", "USEC")


# Quêtes en cours de Tuhiva (captures d'écran du 03/12/2026), mises d'office à la première ouverture
# d'un compte admin qui n'a encore aucune quête (la page les marque « en cours », et terminées celles d'avant).
DEPART_FACTION = "USEC"
DEPART_QUETES = [
    "675c047fa46173572a0bd878",  # Shipment Tracking
    "639135d89444fb141f4e6eea",  # Population Census
    "59689ee586f7740d1570bbd5",  # Sanitary Standards
    "64f3176921045e77405d63b5",  # Paramedic
    "596a1e6c86f7741ddc2d3206",  # General Wares
    "639135e0fa894f0a866afde6",  # Urban Medicine
    "666314b696a9349baa021bac",  # Quality Standard
    "5a68665c86f774255929b4c7",  # Health Care Privacy - Part 3
    "5b47926a86f7747ccc057c15",  # Informed Means Armed
    "64f5e20652fc01298e2c61e3",  # Beyond the Red Meat
    "64f6aafd67e11a7c6206e0d0",  # The Secret Recipe
    "5b4795fb86f7745876267770",  # Chumming
    "639135c3744e452011470807",  # House Arrest
    "597a0b2986f77426d66c0633",  # Chemical - Part 2
    "675c1d6d59b0575973008fc7",  # Seizing the Initiative
    "5a27b7a786f774579c3eb376",  # Tigr Safari
    "5a27bafb86f7741c73584017",  # Chemical Experiments
    "6a5ccda873f06065630d61b0",  # Secret Message
    "5a03296886f774569778596a",  # I Need More Power
    "639135f286e646067c176a87",  # Revision - Streets of Tarkov
    "639282134ed9512be67647ed",  # Road Closed
    "639135534b15ca31f76bc317",  # Your Car Needs a Service
    "5ac3475486f7741d6224abd3",  # Bad Habit
    "60e71d6d7fcf9c556f325055",  # The Courier
    "639135e8c115f907b14700aa",  # Surveillance
    "5ac345dc86f774288030817f",  # Playing the Market
    "6573382e557ff128bf3da536",  # The Secret to Productivity
    "66aa74571e5e199ecd094f18",  # Secrets of Polikhim
    "5ac3477486f7741d651d6885",  # Scout
    "639136fa9444fb141f4e6eee",  # Watching You
    "6089732b59b92115597ad789",  # Surplus Goods
    "6089736efa70fc097863b8f6",  # Back Door
    "6179b3bdc7560e13d23eeb8d",  # Corporate Secrets
    "64ee9df4496db64f9b7a4432",  # The Door
    "5ae4490786f7744ca822adcc",  # Dressed to Kill
    "65734c186dc1e402c80dc19e",  # Dandies
    "675c085d59b0575973005f52",  # Break the Deal
    "638fcd23dc65553116701d33",  # Audit
    "5ae4495086f77443c122bc40",  # Sew it Good - Part 1
    "5d25e2c386f77443e7549029",  # The Huntsman Path - Trophy
    "66b38c7bf85b8bf7250f9cb6",  # Rough Tarkov
    "639136e84ed9512be67647db",  # Cease Fire!
    "64e7b971f9d6fa49d6769b44",  # The Huntsman Path - Big Game
    "66b38e144f2ab7cc530c3fe7",  # Every Hunter Knows This
    "5bc4776586f774512d07cf05",  # The Tarkov Shooter - Part 1
    "5d25aed386f77442734d25d2",  # The Survivalist Path - Unprotected but Dangerous
    "665eeacf5d86b6c8aa03c79b",  # Thirsty - Hounds
    "675c15fbf7da9792a4059871",  # Provide Viewership
    "697878057aa1273126030fb0",  # Arena Business [PVE ZONE]
    "69788d4e963f08d9140bce19",  # Professional Fitness - Part 1 [PVE ZONE]
    "68341d7d7559f4e6d50bc0db",  # Create a Distraction - Part 2 [PVE ZONE]
]


def depart():
    """Quêtes de départ (DEPART_QUETES), pour un compte admin qui n'a encore aucune quête."""
    return {"faction": DEPART_FACTION, "actives": list(DEPART_QUETES)}


def id_joueur(email):
    return "j" + hashlib.sha256(("tarkov:" + email).encode("utf-8")).hexdigest()[:16]


def progression_neuve():
    return {"version": 1, "niveau": 1, "faction": "", "q": {}, "pl": {}, "st": {}}


def lire_joueur(jid):
    f = JOUEURS / f"{jid}.json"
    if not f.exists():
        return None
    with open(f, encoding="utf-8") as fh:
        c = json.load(fh)
    return {"rev": int(c.get("rev", 0)), "nom": c.get("nom") or "", "maj": c.get("maj") or "", "data": c.get("data")}


def tous_les_joueurs():
    r = []
    if JOUEURS.is_dir():
        for f in sorted(JOUEURS.glob("*.json")):
            if ID_JOUEUR.match(f.stem):
                try:
                    lu = lire_joueur(f.stem)
                except (OSError, ValueError) as e:
                    sys.stderr.write(f"[{ENV}] progression illisible {f.name} : {e}\n")
                    continue
                if lu and isinstance(lu.get("data"), dict):
                    r.append((f.stem, lu))
    return r


def ecrire_joueur(jid, rev, nom, data):
    JOUEURS.mkdir(parents=True, exist_ok=True)
    SAUVEGARDES.mkdir(parents=True, exist_ok=True)
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    contenu = json.dumps({"rev": rev, "nom": nom, "maj": maintenant.isoformat(timespec="seconds"), "env": ENV, "data": data},
                         ensure_ascii=False, separators=(",", ":"))
    f = JOUEURS / f"{jid}.json"
    tmp = f.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(contenu)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, f)
    # Une copie au plus toutes les 10 minutes par joueur (on coche souvent), on garde les plus récentes.
    anciennes = sorted(SAUVEGARDES.glob(f"{jid}-*.json"))
    derniere = anciennes[-1].stat().st_mtime if anciennes else 0
    if time.time() - derniere > 600:
        (SAUVEGARDES / f"{jid}-{maintenant:%Y%m%d-%H%M%S}.json").write_text(contenu, encoding="utf-8")
        anciennes = sorted(SAUVEGARDES.glob(f"{jid}-*.json"))
    for vieux in anciennes[:-GARDER] if GARDER > 0 else []:
        try:
            vieux.unlink()
        except OSError:
            pass


def entier_ok(v, mini, maxi):
    return isinstance(v, int) and not isinstance(v, bool) and mini <= v <= maxi


def valide(data):
    """Renvoie None si la progression est correcte, sinon la raison."""
    if not isinstance(data, dict) or set(data) - {"version", "niveau", "faction", "q", "pl", "st"}:
        return "progression invalide"
    if not entier_ok(data.get("niveau"), 1, 100):
        return "niveau invalide"
    if data.get("faction") not in FACTIONS:
        return "faction invalide"
    q = data.get("q")
    if not isinstance(q, dict) or len(q) > 2000:
        return "quêtes invalides"
    for tid, v in q.items():
        if not ID.match(tid) or not isinstance(v, dict) or set(v) - {"e", "o", "d"}:
            return f"quête invalide : {tid!r}"
        if v.get("e") not in ("a", "t"):
            return f"état de quête invalide : {tid}"
        o = v.get("o", {})
        if not isinstance(o, dict) or len(o) > 60 or any(not ID.match(k) or not entier_ok(n, 0, 1_000_000) for k, n in o.items()):
            return f"étapes invalides : {tid}"
        if "d" in v and (not isinstance(v["d"], str) or not DATE.match(v["d"])):
            return f"date invalide : {tid}"
    pl = data.get("pl")
    if not isinstance(pl, dict) or len(pl) > 100 or any(not ID.match(k) or not entier_ok(n, 0, 20) for k, n in pl.items()):
        return "planque invalide"
    st = data.get("st")
    if not isinstance(st, dict) or len(st) > 5000 or any(not ID.match(k) or not entier_ok(n, 0, 10_000_000) for k, n in st.items()):
        return "objets gardés invalides"
    return None


def nettoyer(data):
    """Retire ce qui ne sert à rien (compteurs à zéro) et range les clés."""
    q = {}
    for tid, v in data["q"].items():
        w = {"e": v["e"]}
        o = {k: n for k, n in (v.get("o") or {}).items() if n > 0}
        if o and v["e"] == "a":
            w["o"] = o
        if v.get("d"):
            w["d"] = v["d"]
        q[tid] = w
    return {"version": 1, "niveau": data["niveau"], "faction": data["faction"], "q": q,
            "pl": {k: n for k, n in data["pl"].items() if n > 0}, "st": {k: n for k, n in data["st"].items() if n > 0}}


def manifeste():
    return json.dumps({
        "name": "Quêtes Tarkov" + (" (test)" if ENV == "test" else ""),
        "short_name": "Tarkov" + (" test" if ENV == "test" else ""),
        "lang": "fr",
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "background_color": "#EDF3F5",
        "theme_color": "#0a4d68",
        "icons": [
            {"src": "icon-180.png", "sizes": "180x180", "type": "image/png"},
            {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    }, ensure_ascii=False).encode("utf-8")


class Gestionnaire(BaseHTTPRequestHandler):
    server_version = "tarkov"
    sys_version = ""

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s %s\n" % (ENV, self.address_string(), fmt % args))

    def _envoyer(self, code, corps, type_, cache="no-cache", plus=None):
        etag = None
        if code == 200 and type_.startswith("text/html"):
            # La page porte ses polices (plus rien chez Google) : un téléphone qui l'a déjà ne la retélécharge pas.
            etag = '"' + hashlib.sha256(corps).hexdigest()[:24] + '"'
            if etag in (self.headers.get("If-None-Match") or ""):
                code, corps = 304, b""
        self.send_response(code)
        if etag:
            self.send_header("ETag", etag)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", cache)
        for k, v in (plus or {}).items():
            self.send_header(k, v)
        for k, v in ENTETES_SECU.items():
            self.send_header(k, v)
        for c in getattr(self, "_a_poser", []):
            self.send_header("Set-Cookie", c)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corps)

    def _json(self, code, obj):
        self._envoyer(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                      "application/json; charset=utf-8", "no-store")

    def _chemin(self):
        return self.path.split("?", 1)[0].split("#", 1)[0]

    def _compte(self):
        """{email, nom, admin} de la personne connectée."""
        if PORTAIL:                        # seule la session de l'appli compte
            s = self._session()
            return {"email": s["email"], "nom": s.get("nom") or "", "admin": bool(s.get("admin"))}
        # Essai en local (TARKOV_LOCAL=1) : en-têtes Remote-*, ou Tuhiva s'il n'y en a pas.
        email = (self.headers.get("Remote-Email") or "").strip().lower()
        nom = (self.headers.get("Remote-Name") or "").strip()[:60]
        if "@" not in email:
            return {"email": LOCAL_EMAIL, "nom": nom or "Tuhiva", "admin": True}
        groupes = [g.strip() for g in (self.headers.get("Remote-Groups") or "").split(",")]
        return {"email": email, "nom": nom, "admin": "admins" in groupes}

    # ----- connexion par l'appli -----
    def _ip(self):
        loin = self.client_address[0] if self.client_address else ""
        suivi = self.headers.get("X-Forwarded-For")
        if loin in ("127.0.0.1", "::1", "::ffff:127.0.0.1") and suivi:
            return suivi.split(",")[0].strip()[:60]
        return loin

    def _cookies(self):
        r = {}
        for bout in (self.headers.get("Cookie") or "").split(";"):
            k, sep, v = bout.strip().partition("=")
            if sep and k:
                r[k] = v.strip().strip('"')
        return r

    def _poser(self, cookie):
        if not hasattr(self, "_a_poser"):
            self._a_poser = []
        self._a_poser.append(cookie)

    def _ouvrir_session(self, qui):
        jeton = secrets.token_urlsafe(32)
        s = {"email": qui["email"], "nom": qui.get("nom") or "", "admin": bool(qui.get("admin")),
             "exp": time.time() + SESSION_JOURS * 86400}
        with VERROU_SESSIONS:
            for k in [k for k, v in SESSIONS.items() if v["exp"] < time.time()]:
                del SESSIONS[k]
            SESSIONS[empreinte(jeton)] = s
            garder_sessions()
        self._poser(f"{COOKIE}={jeton}; HttpOnly; Secure; Path=/; SameSite=Lax; Max-Age={SESSION_JOURS * 86400}")
        return s

    def _fermer_session(self):
        jeton = self._cookies().get(COOKIE)
        if jeton:
            with VERROU_SESSIONS:
                if SESSIONS.pop(empreinte(jeton), None) is not None:
                    garder_sessions()
        self._poser(f"{COOKIE}=; HttpOnly; Secure; Path=/; SameSite=Lax; Max-Age=0")

    def _session(self):
        """La session de la personne connectée, sinon Refus(401). Gardée pour la durée de la requête."""
        if hasattr(self, "_s"):
            return self._s
        cookies = self._cookies()
        jeton = cookies.get(COOKIE)
        s = SESSIONS.get(empreinte(jeton)) if jeton else None
        if s and s["exp"] < time.time():
            s = None
        du_portail = cookies.get(PORTAIL_COOKIE)
        if du_portail:
            # Portail en panne ou en train de redémarrer : la session de l'appli suffit, l'appli reste utilisable.
            qui = None
            try:
                qui = qui_au_portail(du_portail, self._ip())
            except Refus:
                if not s:
                    raise
            if qui == "refus":             # le portail a retiré l'accès à l'appli : la session est fermée
                self._fermer_session()
                raise Refus(401, SANS_ACCES, connexion=True)
            if isinstance(qui, dict):
                if not s or s["email"] != qui["email"]:
                    s = self._ouvrir_session(qui)          # déjà connecté au portail : pas de mot de passe à retaper
                elif s.get("nom") != qui["nom"] or bool(s.get("admin")) != qui["admin"]:
                    with VERROU_SESSIONS:
                        s["nom"], s["admin"] = qui["nom"], qui["admin"]
                        garder_sessions()
        if not s:
            raise Refus(401, "Connexion requise", connexion=True)
        self._s = s
        return s

    def _connexion(self):
        corps, refus = self._corps()
        if refus:
            raise Refus(refus[0], refus[1])
        email = str(corps.get("email") or "").strip().lower()[:200]
        ip = self._ip()
        cle = "ip:" + ip
        if trop_d_essais(cle):
            raise Refus(429, "Trop d'essais : attends un quart d'heure avant de réessayer.")
        if "@" not in email or not corps.get("motDePasse"):
            compter_essai(cle)
            raise Refus(401, MAUVAIS)
        try:
            code, h, texte = appel_portail("POST", "/api/firstfactor", {"X-Forwarded-Host": PORTAIL_HOTE, "X-Forwarded-For": ip},
                                           {"username": email, "password": str(corps["motDePasse"])[:500], "keepMeLoggedIn": True})
        except (OSError, http.client.HTTPException) as e:
            self.log_message("portail : %s", e)
            raise Refus(503, PORTAIL_KO)
        if code in (401, 403):
            compter_essai(cle)
            raise Refus(401, MAUVAIS)
        poses = cookies_poses(h)
        valeur = ""
        for c in poses:
            nom, _, reste = c.partition("=")
            v = reste.split(";", 1)[0].strip().strip('"')
            if nom.strip() == PORTAIL_COOKIE and v:
                valeur = v
        if code != 200 or not cookie_correct(valeur):
            self.log_message("portail : connexion, réponse %s, %d cookie(s)", code, len(poses))
            raise Refus(503, PORTAIL_KO)
        qui = qui_au_portail(valeur, ip, frais=True)
        if qui == "refus":
            raise Refus(403, SANS_ACCES)
        if not qui:
            self.log_message("portail : connexion acceptée mais pas reconnue ensuite")
            raise Refus(503, PORTAIL_KO)
        self._ouvrir_session(qui)
        for c in poses:                    # cookie du portail (domaine tuhiva.fr) : connecté aussi à « Mes applis »
            self._poser(c)
        return self._json(200, {"ok": True, "nom": qui["nom"]})

    def _deconnexion(self):
        """Ferme la session de l'appli et celle du portail (donc de toutes les applis), comme le ferry."""
        valeur = self._cookies().get(PORTAIL_COOKIE) or ""
        self._fermer_session()
        if cookie_correct(valeur):
            VUS.pop(empreinte(valeur), None)
            try:
                _, h, _ = appel_portail("POST", "/api/logout", {"Cookie": f"{PORTAIL_COOKIE}={valeur}", "X-Forwarded-Host": PORTAIL_HOTE}, {})
                for c in cookies_poses(h):
                    self._poser(c)
            except (OSError, http.client.HTTPException) as e:
                self.log_message("portail : %s", e)
        return self._json(200, {"ok": True})

    def _aiguiller(self, suite):
        """En-tête X-Tarkov exigé pour écrire, connexion et déconnexion, erreurs en clair."""
        self._a_poser = []
        if hasattr(self, "_s"):
            del self._s
        try:
            if self._chemin().startswith("/api/"):
                if self.command not in ("GET", "HEAD") and self.headers.get("X-Tarkov") != "1":
                    raise Refus(403, "requête refusée")
                if PORTAIL and self.command == "POST" and self._chemin() == "/api/connexion":
                    return self._connexion()
                if PORTAIL and self.command == "POST" and self._chemin() == "/api/deconnexion":
                    return self._deconnexion()
            return suite()
        except Refus as e:
            return self._json(e.code, dict({"erreur": e.message}, **e.plus))

    def do_GET(self):
        self._aiguiller(self._get)

    def do_HEAD(self):
        self._aiguiller(self._get)

    def do_PUT(self):
        self._aiguiller(self._put)

    def do_POST(self):
        self._aiguiller(self._post)

    def _longueur(self, maxi):
        try:
            longueur = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            longueur = -1
        if longueur <= 0 or longueur > maxi:
            raise Refus(413, "taille de requête refusée")
        return longueur

    def _corps(self):
        """Lit le JSON envoyé. Renvoie (objet, None) ou (None, (code, message))."""
        try:
            longueur = self._longueur(TAILLE_MAX)
        except Refus as e:
            return None, (e.code, e.message)
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return None, (415, "JSON attendu")
        try:
            corps = json.loads(self.rfile.read(longueur).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None, (400, "JSON illisible")
        if not isinstance(corps, dict):
            return None, (400, "objet attendu")
        return corps, None

    def _corps_json(self):
        corps, refus = self._corps()
        if refus:
            raise Refus(refus[0], refus[1])
        return corps

    # ----- lecture -----
    def _etat_jeu(self):
        age = age_jeu()
        maj = None
        if age is not None:
            maj = datetime.datetime.fromtimestamp(fichier_jeu().stat().st_mtime, datetime.timezone.utc).isoformat(timespec="seconds")
        aw = age_wiki()
        wiki = {"maj": datetime.datetime.fromtimestamp(time.time() - aw, datetime.timezone.utc).isoformat(timespec="seconds") if aw is not None else None,
                "etat": ETAT_WIKI["etat"], "message": ETAT_WIKI["message"], "manque": ETAT_WIKI["manque"], "actif": bool(WIKI_API)}
        return {"maj": maj, "etat": ETAT_JEU["etat"], "message": ETAT_JEU["message"], "wiki": wiki}

    def _get(self):
        chemin = self._chemin()
        if chemin == "/api/data":
            moi = self._compte()
            mon_id = id_joueur(moi["email"])
            with VERROU:
                try:
                    lus = tous_les_joueurs()
                except OSError as e:
                    self.log_message("lecture impossible : %s", e)
                    return self._json(500, {"erreur": "lecture des données impossible"})
            joueurs = []
            for jid, lu in lus:
                joueurs.append({"id": jid, "nom": lu["nom"] or "Joueur", "rev": lu["rev"], "maj": lu["maj"], "data": lu["data"], "moi": jid == mon_id})
            if not any(j["moi"] for j in joueurs):
                joueurs.append({"id": mon_id, "nom": moi["nom"] or "Moi", "rev": 0, "maj": "", "data": progression_neuve(), "moi": True})
            joueurs.sort(key=lambda j: (not j["moi"], j["nom"].lower()))
            reponse = {"env": ENV, "connexion": "appli" if PORTAIL else "local",
                       "moi": {"id": mon_id, "nom": moi["nom"], "admin": moi["admin"]},
                       "joueurs": joueurs, "jeu": self._etat_jeu()}
            mienne = next(j for j in joueurs if j["moi"])["data"]
            if moi["admin"] and not (mienne.get("q") if isinstance(mienne, dict) else None):
                dep = depart()
                if dep:
                    reponse["depart"] = dep   # quêtes de départ de Tuhiva (app/depart.json), mises par la page
            return self._json(200, reponse)
        if chemin == "/api/jeu":
            # Données publiques du jeu : lisibles sans connexion (rien de personnel), gardées en cache par le téléphone.
            f = fichier_jeu()
            if not f.exists():
                return self._json(503, {"erreur": "Les données du jeu ne sont pas encore arrivées de tarkov.dev, réessaie dans quelques minutes.",
                                        **self._etat_jeu()})
            st = f.stat()
            etiquette = f'"{int(st.st_mtime)}-{st.st_size}"'
            if self.headers.get("If-None-Match") == etiquette:
                self.send_response(304)
                self.send_header("ETag", etiquette)
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                return None
            return self._envoyer(200, f.read_bytes(), "application/json; charset=utf-8", "no-cache", {"ETag": etiquette})
        m = re.fullmatch(r"/api/plan/([A-Za-z0-9_-]+\.svg)", chemin)
        if m:
            f = JEU_DIR / "plans" / m.group(1)
            if not f.is_file():
                return self._json(404, {"erreur": "plan introuvable"})
            return self._envoyer(200, f.read_bytes(), "image/svg+xml", "public, max-age=86400",
                                 {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
        if chemin == "/api/wiki":
            index = {}
            for f, dossier in ((JEU_DIR / "wiki" / "index.json", "api/wiki/"), (CARTES_DIR / "cartes.json", "api/cartes/")):
                try:
                    lu = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                for nn, w in lu.items():
                    for im in w.get("images") or []:
                        im["url"] = dossier + im.get("f", "")
                    index[nn] = w          # les cartes du dépôt passent devant celles téléchargées
            return self._json(200, index)
        m = re.fullmatch(r"/api/cartes/([a-z0-9-]{1,40}-[0-9]{1,2})\.webp", chemin)
        if m:
            f = CARTES_DIR / f"{m.group(1)}.webp"
            if not f.is_file():
                return self._json(404, {"erreur": "image introuvable"})
            return self._envoyer(200, f.read_bytes(), "image/webp", "public, max-age=86400")
        m = re.fullmatch(r"/api/wiki/([a-z0-9-]{1,40}-[0-9]{1,2})\.(png|jpg|webp)", chemin)
        if m:
            f = JEU_DIR / "wiki" / f"{m.group(1)}.{m.group(2)}"
            if not f.is_file():
                return self._json(404, {"erreur": "image introuvable"})
            type_ = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}[m.group(2)]
            return self._envoyer(200, f.read_bytes(), type_, "public, max-age=86400")
        if chemin == "/api/sante":
            return self._json(200, {"ok": True, "env": ENV, "connexion": "appli" if PORTAIL else "local", "jeu": age_jeu() is not None})
        if chemin in ("/", "/index.html"):
            html = (STATIC / "index.html").read_text(encoding="utf-8")
            if ENV == "test":
                html = html.replace('content="Tarkov"', 'content="Tarkov test"', 1)
                html = html.replace('content="#0a4d68">', 'content="#FFEFC7">', 1)
            return self._envoyer(200, html.encode("utf-8"), "text/html; charset=utf-8")
        if chemin == "/manifest.webmanifest":
            return self._envoyer(200, manifeste(), "application/manifest+json; charset=utf-8")
        if chemin in ("/icon-180.png", "/icon-512.png", "/favicon.ico"):
            base = "icon-180" if chemin == "/favicon.ico" else chemin[1:-4]
            fichier_icone = STATIC / f"{base}-test.png" if ENV == "test" else STATIC / f"{base}.png"
            if not fichier_icone.exists():
                fichier_icone = STATIC / f"{base}.png"
            if fichier_icone.exists():
                return self._envoyer(200, fichier_icone.read_bytes(), "image/png", "public, max-age=86400")
        return self._json(404, {"erreur": "introuvable"})

    # ----- écriture : chacun ne modifie que sa propre progression -----
    def _put(self):
        if self._chemin() != "/api/progression":
            return self._json(404, {"erreur": "introuvable"})
        moi = self._compte()
        corps = self._corps_json()
        if not isinstance(corps.get("rev"), int) or isinstance(corps.get("rev"), bool):
            return self._json(400, {"erreur": "« rev » manquant"})
        data = corps.get("data")
        probleme = valide(data)
        if probleme:
            return self._json(400, {"erreur": probleme})
        jid = id_joueur(moi["email"])
        with VERROU:
            try:
                lu = lire_joueur(jid)
            except (OSError, ValueError) as e:
                self.log_message("lecture impossible : %s", e)
                return self._json(500, {"erreur": "lecture des données impossible"})
            rev = lu["rev"] if lu else 0
            if corps["rev"] != rev:
                return self._json(409, {"erreur": "modifié ailleurs", "rev": rev})
            nom = moi["nom"] or (lu["nom"] if lu else "") or moi["email"].split("@")[0][:30]
            data = nettoyer(data)
            try:
                ecrire_joueur(jid, rev + 1, nom, data)
            except OSError as e:
                self.log_message("écriture impossible : %s", e)
                return self._json(500, {"erreur": "écriture des données impossible"})
        return self._json(200, {"rev": rev + 1, "data": data})

    def _post(self):
        if self._chemin() == "/api/admin/wiki":
            moi = self._compte()
            if not moi.get("admin"):
                return self._json(403, {"erreur": "réservé aux administrateurs"})
            if not WIKI_API or not fichier_jeu().exists():
                return self._json(409, {"erreur": "pas de wiki dans cette version"})
            if ETAT_WIKI["etat"] != "encours":
                threading.Thread(target=maj_wiki, daemon=True).start()
                time.sleep(0.2)
            return self._json(200, self._etat_jeu())
        if self._chemin() == "/api/admin/jeu":
            moi = self._compte()
            if not moi.get("admin"):
                return self._json(403, {"erreur": "réservé aux administrateurs"})
            if ETAT_JEU["etat"] == "encours":
                return self._json(200, self._etat_jeu())
            threading.Thread(target=maj_jeu, daemon=True).start()
            time.sleep(0.2)
            return self._json(200, self._etat_jeu())
        return self._json(404, {"erreur": "introuvable"})


def main():
    if not PORTAIL and not LOCAL:
        sys.exit("Quêtes Tarkov : TARKOV_PORTAIL n'est pas réglé. Sur le VPS, l'appli doit vérifier les comptes avec le "
                 "portail (voir tarkov.sh). Pour un essai sur un ordinateur : TARKOV_LOCAL=1.")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if PORTAIL:
        charger_sessions()
    threading.Thread(target=boucle_jeu, daemon=True).start()
    serveur = ThreadingHTTPServer((HOST, PORT), Gestionnaire)
    serveur.daemon_threads = True
    print(f"Quêtes Tarkov [{ENV}] sur http://{HOST}:{PORT}  données : {DATA_DIR}  connexion : "
          + (f"par l'appli (portail {PORTAIL}, adresse {HOTE})" if PORTAIL else "essai local, sans portail"), flush=True)
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
