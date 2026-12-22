"""Measure ``ruby.secrets``: how many made-up secrets it catches and how much ordinary text it stops by mistake.

Everything is invented or generated at run time from a fixed seed, so a run is repeatable and no credential is stored
here. From ``core/``::

    python tests/secret_rates.py [--seed N] [--module FILE] [--words FILE ...]

``--module`` measures another copy of ``secrets.py`` (for example an older version). ``--words`` adds a check of long
words, and of words glued together, from a local word list with one word per line.
"""
from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import importlib.util
import json
import random
import string
import sys
import uuid
from pathlib import Path

SEED = 12
LOWER, UPPER, DIGITS = string.ascii_lowercase, string.ascii_uppercase, string.digits
BASE32 = UPPER + "234567"
CORE = Path(__file__).resolve().parents[1]
#: Files whose texts are secrets on purpose.
SECRET_TESTS = {"secret_rates.py", "test_secret_rates.py", "test_secrets.py", "test_secrets_split.py",
                "test_secrets_sources.py", "test_remed_T4.py", "test_community_redaction.py"}


def pick(rnd: random.Random, alphabet: str, n: int) -> str:
    return "".join(rnd.choice(alphabet) for _ in range(n))


def fours(s: str, sep: str = " ") -> str:
    return sep.join(s[i:i + 4] for i in range(0, len(s), 4))


# --- made-up secrets ---------------------------------------------------------------------------------------------

LABELLED = ("My 2FA seed is {s}", "authenticator setup key: {s}", "TOTP secret {s} for the invented router",
            "Setup key\n{s}\nthen type the code", "{s} is the seed for the invented mail account",
            "Two-factor backup for the invented bank app: {s}", "TOTP_SECRET={s}", "MFA key `{s}` (invented)")
PLAIN = ("Please keep {s} for later", "note to self: {s}", "{s}", "the invented app gave me {s} today")


def secret_texts(n: int = 2000, seed: int = SEED) -> dict[str, list[str]]:
    """``{kind: n texts, each holding one made-up secret}``."""
    rnd = random.Random(seed)

    def make(frames, alphabet, length, form=str):
        return [rnd.choice(frames).format(s=form(pick(rnd, alphabet, length))) for _ in range(n)]

    out = {}
    for length in (16, 26):
        out[f"base32 {length}, labelled"] = make(LABELLED, BASE32, length)
        out[f"base32 {length}, labelled, lower case"] = make(LABELLED, BASE32.lower(), length)
        out[f"base32 {length}, labelled, groups of four"] = make(LABELLED, BASE32, length, fours)
        out[f"base32 {length}, groups of four, no label"] = make(PLAIN, BASE32, length, fours)
        out[f"base32 {length}, no label"] = make(PLAIN, BASE32, length)
    out["base32 16, labelled, lower case, groups of four"] = make(LABELLED, BASE32.lower(), 16, fours)
    out["base32 32, groups of four, no label"] = make(PLAIN, BASE32, 32, fours)
    out["base32 32"] = make(PLAIN, BASE32, 32)
    out["base32 32, lower case"] = make(PLAIN, BASE32.lower(), 32)
    for length in (32, 40):
        out[f"lower-case letters {length}"] = make(PLAIN, LOWER, length)
        out[f"upper-case letters {length}"] = make(PLAIN, UPPER, length)
    out["lower-case letters and digits 40"] = make(PLAIN, LOWER + DIGITS, 40)
    return out


#: Places where a secret is written; ``{v}`` is a value of several joined pieces, ``{w}`` a second one.
FRAMES = (
    "secret={v}", "secret: {v}", "client_secret: {v}", "client_secret={v} and more", "2FA password: {v}", "password = {v}",
    "token={v};next={w}", "TOTP_SECRET={v}", "api_key: '{v}'", '{{"secret": "{v}", "id": 7}}', '{{\\"password\\": \\"{v}\\"}}',
    'password="{v} {w}"', "passwd: {v}, seed {w}", "secret header Bearer {v}", "Authorization: Bearer {v}", "seed Basic {v}",
    "2FA Bearer ab.{v}", "https://a.example/x?secret={v}&b=1", "https://a.example/x?b=1&sig={v}#top",
    "https://a.example/otp/{v}?code={w}", "https://hooks.example.com/services/{v}", "https://a.example/webhook/{v}/{w}",
    "https://a.example/share/{v}", "password=https://a.example/share/{v}/{w}", "secret=https://a.example/webhooks/{v}",
    "my 2FA seed is {v}", "setup key {v} or {w}", "authenticator {v}\n{w}", "note {v}", "{v}", "sk-{v}", "seed AKIA{v}",
    "password={v} {w}", "secret {v}password={w}", "token: Bearer {v}", "secret=Bearer {v}")


def mixed_texts(n: int = 20000, seed: int = SEED) -> list[str]:
    """Secrets of mixed shapes (seeds, groups of four, long keys, short tails, joined by punctuation) in every frame."""
    rnd = random.Random(seed)
    alnum = string.ascii_letters + DIGITS

    def piece() -> str:
        return rnd.choice((
            lambda: pick(rnd, BASE32, rnd.choice((16, 20, 26, 31, 32))), lambda: pick(rnd, BASE32.lower(), rnd.choice((16, 26, 32))),
            lambda: fours(pick(rnd, rnd.choice((BASE32, BASE32.lower())), rnd.choice((16, 24, 32))), rnd.choice(" -")),
            lambda: pick(rnd, rnd.choice((LOWER, UPPER)), rnd.choice((32, 40))), lambda: pick(rnd, alnum, rnd.choice((4, 10, 20, 40))),
            lambda: rnd.choice(("secret", "seed", "2FA", "the", "order"))))()

    def value() -> str:
        out = piece()
        for _ in range(rnd.randint(0, 3)):
            out += rnd.choice(".!~=/+-_:@$%&") + piece()
        return out
    return [rnd.choice(FRAMES).format(v=value(), w=value()) for _ in range(n)]


def only_removes_more(reference: str, out: str, marker: str) -> bool:
    """Whether the text left in ``out`` is all left in ``reference`` too, in the same order."""
    pos = 0
    for part in out.split(marker):
        at = reference.find(part, pos)
        if at < 0:
            return False
        pos = at + len(part)
    return True


# --- ordinary text -----------------------------------------------------------------------------------------------

#: Everyday words without accents, by language, for messages, compounds and slugs.
WORDS = {
    "English": """appointment reminder dentist birthday grocery library insurance passport delivery kitchen meeting
        quarterly budget review project window garden school holiday airport station package invoice renewal medicine
        weather breakfast yoga football workshop landlord plumber electricity subscription physics rhythm jazz""",
    "German": """Termin Erinnerung Zahnarzt Geburtstag Einkauf Bibliothek Versicherung Reisepass Lieferung Rechnung
        Besprechung Haushalt Projekt Garten Schule Urlaub Flughafen Bahnhof Paket Verlaengerung Medikament Wetter
        Werkstatt Vermieter Klempner Strom Gesellschaft Krankenkasse Steuer Erklaerung Wohnung Schluessel Uebergabe""",
    "Dutch": """afspraak herinnering tandarts verjaardag boodschappen bibliotheek verzekering paspoort levering keuken
        vergadering begroting tuin school vakantie luchthaven station pakket rekening verlenging medicijn schoonmaak""",
    "French": """rendez rappel dentiste anniversaire courses bibliotheque assurance passeport livraison cuisine
        reunion budget jardin ecole vacances aeroport gare colis facture renouvellement medicament aujourdhui""",
    "Spanish": """cita recordatorio dentista cumpleanos compras biblioteca seguro pasaporte entrega cocina reunion
        presupuesto jardin escuela vacaciones aeropuerto estacion paquete factura renovacion medicina desayuno""",
    "Italian": """appuntamento promemoria dentista compleanno spesa biblioteca assicurazione passaporto consegna cucina
        riunione bilancio giardino scuola vacanza aeroporto stazione pacco fattura rinnovo medicina colazione""",
    "Polish": """spotkanie przypomnienie dentysta urodziny zakupy biblioteka ubezpieczenie paszport dostawa kuchnia
        zebranie budzet ogrod szkola wakacje lotnisko dworzec paczka faktura przedluzenie lekarstwo sniadanie""",
    "Swedish": """mote paminnelse tandlakare fodelsedag inkop bibliotek forsakring pass leverans kok sammantrade budget
        tradgard skola semester flygplats jarnvagsstation paket faktura fornyelse medicin frukost""",
    "Finnish": """tapaaminen muistutus hammaslaakari syntymapaiva ostokset kirjasto vakuutus passi toimitus keittio
        kokous talousarvio puutarha koulu loma lentokentta rautatieasema paketti lasku uusiminen laake aamiainen""",
    "Turkish": """randevu hatirlatma disci dogumgunu alisveris kutuphane sigorta pasaport teslimat mutfak toplanti
        butce bahce okul tatil havaalani istasyon paket fatura yenileme ilac kahvalti""",
    "Czech": """schuzka pripominka zubar narozeniny nakup knihovna pojisteni cestovni dorucovani kuchyne porada
        rozpocet zahrada skola prazdniny letiste nadrazi balicek faktura prodlouzeni lekarstvi snidane ctvrtek""",
    "Hungarian": """talalkozo emlekezteto fogorvos szuletesnap bevasarlas konyvtar biztositas utlevel szallitas konyha
        ertekezlet koltsegvetes kert iskola nyaralas repuloter palyaudvar csomag szamla megujitas gyogyszer reggeli""",
    "Indonesian": """janji pengingat dokter gigi ulangtahun belanja perpustakaan asuransi paspor pengiriman dapur rapat
        anggaran kebun sekolah liburan bandara stasiun paket tagihan perpanjangan obat sarapan""",
    "Romanised Japanese": """yakusoku oshirase haisha tanjoubi kaimono toshokan hoken ryoken haitatsu daidokoro kaigi
        yosan niwa gakkou yasumi kuukou eki nimotsu seikyuusho koushin kusuri choushoku shinkansen""",
}
WORDS = {k: v.split() for k, v in WORDS.items()}
LONG_WORDS = """Rindfleischetikettierungsueberwachungsaufgabenuebertragungsgesetz Donaudampfschifffahrtsgesellschaft
    Donaudampfschifffahrtsgesellschaftskapitaen Kraftfahrzeughaftpflichtversicherung Arbeiterunfallversicherungsgesetz
    Rechtsschutzversicherungsgesellschaften Betaeubungsmittelverschreibungsverordnung Bezirksschornsteinfegermeister
    Grundstuecksverkehrsgenehmigungszustaendigkeit Arbeitsunfaehigkeitsbescheinigung Geschwindigkeitsbegrenzung
    Massenkommunikationsdienstleistungsunternehmen Lebensmittelunvertraeglichkeitstest Jahreshauptversammlung
    Aufmerksamkeitsdefizithyperaktivitaetsstoerung Verkehrsinfrastrukturfinanzierungsgesellschaft
    kindercarnavalsoptochtvoorbereidingswerkzaamheden meervoudigepersoonlijkheidsstoornis arbeidsongeschiktheid
    aansprakelijkheidswaardevaststellingsveranderingen hottentottententententoonstelling internationalization
    pneumonoultramicroscopicsilicovolcanoconiosis pseudopseudohypoparathyroidism antidisestablishmentarianism
    floccinaucinihilipilification supercalifragilisticexpialidocious electroencephalographically
    otorhinolaryngologist dichlorodiphenyltrichloroethane hippopotomonstrosesquippedaliophobia
    anticonstitutionnellement hexakosioihexekontahexaphobie electroencefalografista esternocleidomastoideo
    precipitevolissimevolmente psiconeuroendocrinoimmunologia Konstantynopolitanczykowianeczka
    nejneobhospodarovavatelnejsimi megszentsegtelenithetetlensegeskedeseitekert speciallaegepraksisplanlaegning
    nordvastersjokustartilleriflygspaningssimulatoranlaggningsmaterielunderhallsuppfoljningssystem
    lentokonesuihkuturbiinimoottoriapumekaanikkoaliupseerioppilas epajarjestelmallistyttamattomyydellaan
    muvaffakiyetsizlestiricilestiriveremeyebileceklerimizdenmissinizcesine kawalipoteknikangpambansangpamantasan
    llanfairpwllgwyngyllgogerychwyrndrobwllllantysiliogogogoch menneskerettighedsorganisationsarbejde
    taumatawhakatangihangakoauauotamateaturipukakapikimaungahoronukupokaiwhenuakitanatahu""".split()
FOUR = """call mama this week then text back when they come home from work with milk eggs rice fish soup cake open door
    lock gate feed bird walk dogs wash cars book room five nine team sync lead time plan trip pack bags take pill help
    dad move sofa sell bike send mail read book pick kids meet anna june july noon tent rain coat blue shoe size bus2
    bay4 desk gift card bank loan rent paid""".split()
NAMES = "Ada Ben Carla Dmitri Elif Farid Greta Hugo Ines Jonas Keiko Lars Mina Noor Otto Priya".split()
MESSAGES = (
    "Hi {name}, can we move the {w} to {day} at {h}:30?", "Don't forget the {w} for {name} on {day}.",
    "Re: {W} and {w2} - {day}", "FWD: {W} {year}: final numbers", "{name} asked about the {w} again, reply tonight",
    "Pay the {w} by {day}, it was {n} euros", "{W} with {name} ({h}:00-{h2}:15), bring the {w2}",
    "[{W}] Weekly update #{n}", "Lunch, then {w}, then {w2}. Room {n}, floor {h}.")
#: Ordinary sentences that also use one of the words a seed is recognised by.
NEAR = (
    "2FA reminder: {t}", "Turn on two-factor for the {t} account", "The authenticator app is on the old phone, {t}",
    "Secret Santa list: {t}", "Seed order for spring: {t}", "secret recipe, see {t}", "seed potatoes and {t} on {day}",
    "Ask {name} about the TOTP rollout ({t})", "New setup key cabinet: {t}", "MFA training: {t}",
    "{t} is a secret until {day}", "OTP from the bank never came, ref {t}")
AIRPORTS = "EGLL KJFK EDDF LFPG KLAX RJTT WSSS OMDB EHAM LEMD LIRF KORD CYYZ YSSY VHHH EDDM".split()


def _codes(rnd: random.Random) -> dict:
    num = lambda n: pick(rnd, DIGITS, n)  # noqa: E731
    up = lambda n: pick(rnd, UPPER, n)    # noqa: E731
    mix = lambda n: pick(rnd, UPPER + DIGITS, n)  # noqa: E731
    return {
        "orders and tracking": lambda: rnd.choice((
            f"Order {num(3)}-{num(7)}-{num(7)} ships today", f"Tracking 1Z{mix(6)}{num(10)}", f"Parcel {up(2)}{num(9)}DE",
            f"Invoice INV-{rnd.randint(2019, 2027)}-{num(6)}", f"Tracking {num(4)} {num(4)} {num(4)} {num(4)} {num(4)} {num(2)}",
            f"Return label {num(20)}", f"Order no. {up(3)}{num(13)}", f"Ref {mix(8)}/{num(4)}")),
        "flights and bookings": lambda: rnd.choice((
            f"Flight {up(2)}{num(3)} {rnd.choice(AIRPORTS)}-{rnd.choice(AIRPORTS)}, booking {mix(6)}",
            f"Seat {rnd.randint(1, 60)}{rnd.choice('ABCDEF')}, ticket {num(3)}-{num(10)}",
            "Route " + " ".join(rnd.choice(AIRPORTS) for _ in range(6)), f"Hotel confirmation {num(10)}",
            f"Gates {' '.join(up(1) + num(2) for _ in range(5))}", f"Train ICE {num(3)}, coach {num(2)}, PNR {mix(6)}",
            f"{rnd.choice(AIRPORTS)} RW{num(2)} {rnd.choice(AIRPORTS)} RW{num(2)}")),
        "serial and model numbers": lambda: rnd.choice((
            f"Serial C02{mix(9)}", f"S/N {mix(12)}", f"IMEI {num(15)}", f"VIN W{pick(rnd, 'ABCDEFGHJKLMNPRSTUVWXYZ' + DIGITS, 16)}",
            f"Model {up(2)}-{num(4)}{up(1)}/{num(2)}", f"MAC {':'.join(pick(rnd, '0123456789ABCDEF', 2) for _ in range(6))}",
            f"Part {mix(4)}-{mix(4)}-{mix(3)}", f"Meter {num(2)} {num(3)} {num(3)}")),
        "bank and card numbers": lambda: rnd.choice((
            f"IBAN DE{num(2)} {num(4)} {num(4)} {num(4)} {num(4)} {num(2)}",
            f"IBAN GB{num(2)} {up(4)} {num(4)} {num(4)} {num(4)} {num(2)}", f"IBAN NL{num(2)} {up(4)} {num(4)} {num(4)} {num(2)}",
            f"IBAN FR{num(2)}{num(10)}{mix(11)}{num(2)}", f"IBAN MT{num(2)}{up(4)}{num(5)}{mix(18)}",
            f"Card ending {num(4)}", f"Reference RF{num(2)} {num(4)} {num(4)} {num(4)}")),
        "ids and hashes": lambda: rnd.choice((
            str(uuid.UUID(int=rnd.getrandbits(128))), hashlib.sha256(num(9).encode()).hexdigest(),
            hashlib.md5(num(9).encode()).hexdigest().upper(), "commit " + hashlib.sha1(num(9).encode()).hexdigest(),
            "scan:" + hashlib.sha256(num(9).encode()).hexdigest()[:24], f"req_{pick(rnd, LOWER + DIGITS, 14)}",
            "01" + pick(rnd, "0123456789ABCDEFGHJKMNPQRSTVWXYZ", 24), f"PROJ-{num(4)}", pick(rnd, "0123456789abcdef", 16))),
    }


def ordinary_texts(n: int = 3000, seed: int = SEED) -> dict[str, list[str]]:
    """``{kind: texts}``: invented everyday text, ``n`` per kind (fixed lists are shorter)."""
    rnd = random.Random(seed)
    every = [w for ws in WORDS.values() for w in ws]
    day = lambda: rnd.choice("Monday Tuesday Freitag jeudi Samstag tomorrow".split())  # noqa: E731

    def glued(least: int) -> str:
        ws, out = rnd.choice(list(WORDS.values())), ""
        while len(out) < least:
            out += rnd.choice(ws).lower()
        return out

    def message() -> str:
        return rnd.choice(MESSAGES).format(
            name=rnd.choice(NAMES), w=rnd.choice(every), w2=rnd.choice(every), W=rnd.choice(every).capitalize(),
            day=day(), h=rnd.randint(7, 11), h2=rnd.randint(12, 19), n=rnd.randint(2, 999), year=rnd.randint(2019, 2027))

    def url() -> str:
        slug = "-".join(rnd.choice(every).lower() for _ in range(rnd.randint(2, 7)))
        return rnd.choice((
            f"https://example.com/{rnd.choice(every).lower()}/{slug}", f"https://www.example.org/{slug}?page={rnd.randint(1, 9)}",
            f"see https://docs.example.org/d/{pick(rnd, LOWER, 32)}/edit", f"{glued(24)}.example.com",
            f"https://example.com/2fa/{pick(rnd, LOWER, 20)}", f"https://{glued(32)}.example.net/"))

    def filename() -> str:
        a, b = rnd.choice(every), rnd.choice(every)
        return rnd.choice((
            f"{a}_{b}_{rnd.randint(2019, 2027)}-0{rnd.randint(1, 9)}-1{rnd.randint(0, 9)}.pdf", f"IMG_{pick(rnd, DIGITS, 8)}_{pick(rnd, DIGITS, 6)}.jpg",
            f"{glued(34)}.docx", f"{a}-{b}-final-v{rnd.randint(2, 9)}(1).xlsx", f"~/Documents/{a}/{b}/{glued(20)}.txt",
            f"{a}{b}{rnd.randint(2019, 2027)}.key", f"Scan {day()} {rnd.randint(1, 60)}.png"))

    codes = _codes(rnd)

    def near() -> str:
        t = rnd.choice((
            lambda: glued(16), lambda: glued(16).upper(), lambda: glued(16) + str(rnd.randint(22, 77)),
            lambda: glued(32), lambda: rnd.choice(LONG_WORDS).lower(), message,
            lambda: " ".join(rnd.choice(FOUR) for _ in range(rnd.randint(4, 9))),
            *codes.values()))()
        return rnd.choice(NEAR).format(t=t, name=rnd.choice(NAMES), day=day())

    out = {
        "messages, subjects, calendar titles": [message() for _ in range(n)],
        "long words, 15 languages": [f(w) for w in LONG_WORDS for f in (str, str.lower, str.upper)],
        "words glued together, 32 letters or more": [glued(rnd.randint(32, 60)) for _ in range(n)],
        "words glued together with a year": [glued(32) + str(rnd.randint(1999, 2027)) for _ in range(n)],
        "words glued together, upper case": [glued(rnd.randint(32, 60)).upper() for _ in range(n)],
        "runs of four-letter words": [" ".join(rnd.choice(FOUR) for _ in range(8)) for _ in range(n)],
        "URLs and host names": [url() for _ in range(n)],
        "file names": [filename() for _ in range(n)],
        **{k: [f() for _ in range(n)] for k, f in codes.items()},
        "ordinary text next to 2FA, secret, seed ...": [near() for _ in range(2 * n)],
        "repeats and alphabets": [
            "ha" * 20, "z" * 48, "-" * 60, "=" * 40, "asdf" * 9, LOWER + DIGITS, LOWER * 2, UPPER + "234567",
            "acgt" * 10, "lorem ipsum dolor sit amet consectetur", "na na na na na na na na", "ABCD EFGH IJKL MNOP"],
    }
    return out


def lookalike_texts(n: int = 3000, seed: int = SEED) -> dict[str, list[str]]:
    """Text that no rule can tell from a secret, measured apart so its cost is visible."""
    rnd = random.Random(seed)
    mix = UPPER + DIGITS
    return {
        "voucher codes, four spaced groups": ["Gift card " + fours(pick(rnd, mix, 16)) for _ in range(n)],
        "voucher codes, four dashed groups": ["Gift card " + fours(pick(rnd, mix, 16), "-") for _ in range(n)],
        "random 16-character references": ["Ref " + pick(rnd, mix, 16) for _ in range(n)],
        "random 26-character references": ["Ref " + pick(rnd, mix, 26) for _ in range(n)],
        "base64 file checksums": ["sha256-" + base64.b64encode(rnd.randbytes(32)).decode() for _ in range(n)],
    }


def repository_texts() -> dict[str, list[str]]:
    """This repository's own documentation lines and the texts inside its tests and fixtures."""
    docs = [ln for p in sorted([*CORE.parent.glob("*.md"), *CORE.parent.glob("docs/**/*.md"), *CORE.glob("**/*.md"),
                                *CORE.parent.glob("controls/**/*.md")])
            for ln in p.read_text("utf-8").splitlines() if ln.strip()]
    tests = []
    for p in sorted(CORE.glob("tests/**/*.py")):
        if p.name not in SECRET_TESTS:
            tests += [node.value for node in ast.walk(ast.parse(p.read_text("utf-8")))
                      if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) >= 16]
    for p in sorted(CORE.glob("tests/**/*.json*")):
        tests += [ln for ln in p.read_text("utf-8").splitlines() if len(ln) >= 16]
    return {"documentation lines": sorted(set(docs)), "test and fixture texts": sorted(set(tests))}


def word_list_texts(paths, n: int = 20000, seed: int = SEED) -> dict[str, list[str]]:
    rnd, out = random.Random(seed), {}
    for path in paths:
        words = [w for w in (ln.split("/")[0].strip() for ln in open(path, encoding="utf-8", errors="ignore"))
                 if w.isascii() and w.isalpha() and len(w) >= 4]
        glued = []
        for _ in range(n):
            s = ""
            while len(s) < 32:
                s += rnd.choice(words).lower()
            glued.append(s)
        name = Path(path).name
        out[f"{name}: words of 16 letters or more, after '2FA'"] = [f"2FA {w}" for w in words if len(w) >= 16]
        out[f"{name}: words glued together"] = glued
    return out


def rates(module, texts: dict[str, list[str]]) -> dict[str, tuple[int, int]]:
    """``{kind: (texts flagged, texts)}``."""
    return {kind: (sum(module.contains(t) for t in rows), len(rows)) for kind, rows in texts.items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--module", help="measure this copy of secrets.py")
    ap.add_argument("--words", nargs="*", default=[], help="local word lists, one word per line")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--show", type=int, default=0, help="print up to this many flagged ordinary texts per kind")
    args = ap.parse_args(argv)
    if args.module:
        spec = importlib.util.spec_from_file_location("measured_secrets", args.module)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    else:
        from ruby import secrets as module
    parts = {"caught (higher is better)": secret_texts(seed=args.seed),
             "ordinary text stopped (lower is better)": {**ordinary_texts(seed=args.seed),
                                                         **word_list_texts(args.words, seed=args.seed)},
             "looks like a secret, is not": lookalike_texts(seed=args.seed), "this repository": repository_texts()}
    result = {part: rates(module, texts) for part, texts in parts.items()}
    if args.json:
        print(json.dumps(result, indent=1))
        return 0
    for part, rows in result.items():
        print(part)
        for kind, (hit, total) in rows.items():
            print(f"  {kind:<62}{hit:>6} /{total:>6}  {100 * hit / max(total, 1):7.2f} %")
            if args.show and not part.startswith("caught"):
                for t in [t for t in parts[part][kind] if module.contains(t)][:args.show]:
                    print("      ", repr(t[:150]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
