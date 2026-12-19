"""
Compenso di soccida: il conto del ciclo e le stime a ciclo aperto.

Questo modulo contiene SOLO calcolo: funzioni pure che ricevono numeri e
restituiscono numeri. Non legge il database, non conosce Flask e non importa
niente dal resto dell'applicazione, così si può provare da solo
(tests/test_soccida.py lo confronta con l'Excel dei cicli passati).
I dati glieli passa app/services/soccida_dati.py.

Il conto (contratto con Veronesi)
---------------------------------
1. Mangime consumato = bolle + giacenza iniziale − giacenza finale (il siero non conta).
2. Carne valida = peso morto dei grassi + peso morto degli scarti contato in quota
   (50%). Peso morto degli scarti = peso vivo × (1 − calo peso, 16,38%).
   Un carico di grassi senza riscontro vale peso vivo × resa media dei carichi
   riscontrati del ciclo (o la resa di partenza, 82%, se non ce ne sono). Se manca
   anche il peso vivo vale capi × peso morto medio degli ultimi 5 carichi riscontrati.
3. Indice di conversione = mangime consumato / carne valida.
4. Valore €/kg = percentuale della tabella di rapporto, interpolata tra le due
   righe vicine, × prezzo di partenza × (1 + premio su tabella) / 100.
   Le righe scritte sono quelle date da Veronesi, ma la tabella non ha limiti: sotto
   la prima riga (indici migliori, es. 2,8 o 2,62) prosegue con il passo delle prime
   due righe, sopra l'ultima (indici peggiori di 4,0) con il passo delle ultime due,
   senza scendere sotto zero. Lì vince quasi sempre il minimo, ma il conto si fa lo stesso.
5. Resa = valore × carne valida × (1 + premi da prontuario + premio extra).
6. Minimo = minimo annuo / 365 × giorni dall'ultimo giorno pagato del ciclo
   precedente all'ultimo carico (ogni giorno dell'anno è pagato una volta sola).
7. Veronesi paga il più alto tra «resa» e «minimo + siero». Il siero lo paga
   l'allevatore: al netto resta il più alto tra «resa − siero» e «minimo».
   Si arriva a premio quando resa − siero > minimo.
8. Saldo = pagato − anticipi.

Le stime
--------
A ciclo aperto quello che manca si prevede da uno Scenario (date del primo e
dell'ultimo carico, peso di uscita, resa, morti attesi, premi). Tra il primo e
l'ultimo carico i capi escono in modo regolare, quindi ogni capo mangia in media
fino a metà finestra: «giorni pieni equivalenti» = media tra i giorni che mancano
al primo carico e quelli che mancano all'ultimo.
Dalla 3.8.0 mangime e siero che restano vengono dalla razione della curva (la stessa del PC,
in kg di sostanza secca al giorno per capo, al 100%) giorno per giorno; la sostanza secca si
divide tra mangime e siero con la sostituzione media del ciclo scelta nello scenario. Il mangime
conta tutto come sostanza secca. L'indice si fa solo sul mangime: più siero, indice più basso.
La probabilità di premio viene da una simulazione: il conto rifatto molte volte
spostando i dati incerti (vedi Incertezze).
"""
from __future__ import annotations

import bisect
import math
import random
from dataclasses import dataclass, field, replace
from datetime import date

# Tabella di rapporto del contratto: (indice di conversione, percentuale).
TABELLA_RAPPORTO = (
    (2.9, 22.3), (3.0, 20.9), (3.1, 19.5), (3.2, 18.1), (3.3, 16.7), (3.4, 15.46),
    (3.5, 14.22), (3.6, 12.98), (3.7, 11.94), (3.8, 11.12), (3.9, 10.29), (4.0, 9.46),
)


@dataclass(frozen=True)
class Contratto:
    """I numeri del contratto. Nel gestionale stanno in Impostazioni › Soccida, uno per ciclo."""
    minimo_annuo: float = 98000.0
    giorni_anno: int = 365
    prezzo_partenza: float = 1.45          # €/kg
    premio_tabella_perc: float = 20.0      # maggiorazione del prezzo di partenza
    quota_scarti_perc: float = 50.0        # quanta carne degli scarti viene contata
    calo_scarti_perc: float = 16.38        # calo peso vivo → morto degli scarti
    resa_partenza_perc: float = 82.0       # resa dei grassi finché non c'è un riscontro
    tabella: tuple = TABELLA_RAPPORTO

    @property
    def prezzo_tabella(self):
        """Prezzo che moltiplica le percentuali della tabella (1,45 × 1,20 = 1,74)."""
        return self.prezzo_partenza * (1 + self.premio_tabella_perc / 100)

    @property
    def minimo_giornaliero(self):
        return self.minimo_annuo / self.giorni_anno


# ── Il conto ────────────────────────────────────────────────────────────────

def percentuale_tabella(indice, tabella=TABELLA_RAPPORTO):
    """Percentuale della tabella di rapporto per un indice di conversione (regola 4)."""
    righe = sorted(tabella)
    if len(righe) < 2:
        raise ValueError("La tabella di rapporto deve avere almeno due righe.")
    (i0, p0), (i1, p1) = righe[0], righe[1]
    if indice <= i0:                       # meglio della prima riga: stesso passo delle prime due, senza limite
        return p0 + (i0 - indice) * (p0 - p1) / (i1 - i0)
    (ip, pp), (iu, pu) = righe[-2], righe[-1]
    if indice >= iu:                       # peggio dell'ultima riga: stesso passo delle ultime due, mai sotto zero
        return max(0.0, pu - (indice - iu) * (pp - pu) / (iu - ip))
    for (a, pa), (b, pb) in zip(righe, righe[1:]):
        if a <= indice <= b:
            return pa + (pb - pa) * (indice - a) / (b - a)
    return righe[-1][1]


def righe_prolungate(tabella=TABELLA_RAPPORTO, sopra=3, sotto=2, passo=0.1):
    """Esempi di come la tabella prosegue oltre le righe scritte, per mostrarli in Impostazioni:
    ([(indice, percentuale)] migliori della prima riga, [(…)] peggiori dell'ultima)."""
    righe = sorted(tabella)
    primo, ultimo = righe[0][0], righe[-1][0]
    migliori = [(round(primo - passo * k, 3), percentuale_tabella(primo - passo * k, tabella)) for k in range(sopra, 0, -1)]
    peggiori = [(round(ultimo + passo * k, 3), percentuale_tabella(ultimo + passo * k, tabella)) for k in range(1, sotto + 1)]
    return migliori, peggiori


def valore_kg(indice, contratto):
    """€ per kg di carne valida, prima dei premi."""
    return percentuale_tabella(indice, contratto.tabella) * contratto.prezzo_tabella / 100


def minimo_ciclo(giorni, contratto):
    return contratto.minimo_giornaliero * giorni


@dataclass(frozen=True)
class Carico:
    """Un camion in uscita verso il macello (uno Spostamento di tipo uscita)."""
    capi: int
    peso_vivo_kg: float | None = None       # medio a capo, dalla bolla
    scarto: bool = False                    # categoria «scarto/sottopeso»
    capi_riscontrati: int | None = None     # dal riscontro del macello
    peso_morto_kg: float | None = None      # medio a capo, dal riscontro

    @property
    def riscontrato(self):
        return self.capi_riscontrati is not None and self.peso_morto_kg is not None


def resa_media(carichi):
    """Resa (peso morto / peso vivo) dei carichi di grassi riscontrati, o None se non ce ne sono."""
    vivo = morto = 0.0
    for c in carichi:
        if not c.scarto and c.riscontrato and c.peso_vivo_kg:
            vivo += c.capi * c.peso_vivo_kg
            morto += c.capi_riscontrati * c.peso_morto_kg
    return morto / vivo if vivo else None


@dataclass(frozen=True)
class CarnePartita:
    """Carne valida dei carichi già partiti, divisa per quanto è certa."""
    kg_riscontrati: float      # grassi con riscontro del macello: dato reale
    kg_da_riscontrare: float   # grassi senza riscontro: peso vivo × resa
    kg_scarti: float           # scarti, già in quota
    capi_grassi: int
    capi_scarti: int
    resa_usata: float          # frazione usata per i carichi da riscontrare

    @property
    def kg(self):
        return self.kg_riscontrati + self.kg_da_riscontrare + self.kg_scarti


ULTIMI_RISCONTRATI = 5     # carichi su cui si fa la media del peso morto per i camion senza peso vivo


def peso_morto_recente(carichi, ultimi=ULTIMI_RISCONTRATI):
    """Peso morto medio a capo (pesato sui capi) degli ultimi `ultimi` carichi di grassi riscontrati,
    nell'ordine in cui sono partiti, o None se non ce ne sono. Gli ultimi carichi sono di solito i più
    leggeri: per i camion ancora da riscontrare è la stima più prudente."""
    risc = [c for c in carichi if not c.scarto and c.riscontrato and c.capi_riscontrati][-ultimi:]
    capi = sum(c.capi_riscontrati for c in risc)
    return sum(c.capi_riscontrati * c.peso_morto_kg for c in risc) / capi if capi else None


def carne_partita(carichi, contratto, resa_perc=None):
    """Carne valida dei carichi partiti (regola 2). resa_perc forza la resa dei carichi
    senza riscontro; altrimenti si usa la media dei riscontrati o la resa di partenza.
    Un carico senza riscontro e senza peso vivo (bolla non ancora scritta) vale capi × peso morto
    medio degli ultimi carichi riscontrati (peso_morto_recente), finché non arriva il riscontro."""
    resa = resa_perc / 100 if resa_perc is not None else (resa_media(carichi) or contratto.resa_partenza_perc / 100)
    morto_medio = peso_morto_recente(carichi)
    risc = attesa = scarti = 0.0
    capi_g = capi_s = 0
    for c in carichi:
        if c.scarto:
            capi_s += c.capi
            scarti += c.capi * (c.peso_vivo_kg or 0) * (1 - contratto.calo_scarti_perc / 100) * contratto.quota_scarti_perc / 100
        elif c.riscontrato:
            capi_g += c.capi_riscontrati
            risc += c.capi_riscontrati * c.peso_morto_kg
        else:
            capi_g += c.capi
            if c.peso_vivo_kg:
                attesa += c.capi * c.peso_vivo_kg * resa
            elif morto_medio:
                attesa += c.capi * morto_medio
    return CarnePartita(risc, attesa, scarti, capi_g, capi_s, resa)


@dataclass(frozen=True)
class Conto:
    """Il conto del ciclo, passo per passo (stessi passaggi dell'Excel)."""
    mangime_kg: float
    carne_kg: float
    indice: float
    percentuale: float        # dalla tabella
    valore_kg: float          # €/kg
    premi_perc: float         # prontuario + extra
    resa_eur: float
    siero_eur: float
    giorni: float
    minimo_eur: float
    anticipi_eur: float

    @property
    def resa_netta_eur(self):
        """Resa meno siero: quello che si confronta con il minimo."""
        return self.resa_eur - self.siero_eur

    @property
    def margine_eur(self):
        """Quanto la resa netta supera il minimo (negativo = vince il minimo)."""
        return self.resa_netta_eur - self.minimo_eur

    @property
    def a_premio(self):
        return self.margine_eur > 0

    @property
    def pagato_eur(self):
        """Quello che paga Veronesi: il più alto tra resa e minimo + siero."""
        return max(self.resa_eur, self.minimo_eur + self.siero_eur)

    @property
    def netto_eur(self):
        """Pagato meno il siero, che resta a carico dell'allevatore."""
        return self.pagato_eur - self.siero_eur

    @property
    def saldo_eur(self):
        return self.pagato_eur - self.anticipi_eur


def conto(*, mangime_kg, carne_kg, siero_eur, giorni, contratto, premi_perc=0.0, premio_extra_perc=0.0, anticipi_eur=0.0):
    """Il conto del ciclo da mangime consumato, carne valida, siero e giorni pagati."""
    if carne_kg <= 0:
        raise ValueError("Senza carne valida il conto non si può fare.")
    indice = mangime_kg / carne_kg
    perc = percentuale_tabella(indice, contratto.tabella)
    val = perc * contratto.prezzo_tabella / 100
    premi = premi_perc + premio_extra_perc
    return Conto(
        mangime_kg=mangime_kg, carne_kg=carne_kg, indice=indice, percentuale=perc, valore_kg=val,
        premi_perc=premi, resa_eur=val * carne_kg * (1 + premi / 100), siero_eur=siero_eur,
        giorni=giorni, minimo_eur=minimo_ciclo(giorni, contratto), anticipi_eur=anticipi_eur,
    )


def indice_pareggio(c, contratto):
    """Indice di conversione sotto il quale si va a premio, a parità di carne, siero e giorni.
    None se nemmeno il miglior indice provato (2,0) basta."""
    def margine(indice):
        return valore_kg(indice, contratto) * c.carne_kg * (1 + c.premi_perc / 100) - c.siero_eur - c.minimo_eur
    basso, alto = 2.0, max(r[0] for r in contratto.tabella) + 2.0     # la tabella prosegue oltre l'ultima riga
    if margine(basso) <= 0:
        return None
    if margine(alto) > 0:
        return alto
    for _ in range(60):
        meta = (basso + alto) / 2
        if margine(meta) > 0:
            basso = meta
        else:
            alto = meta
    return basso


# ── Le stime a ciclo aperto ─────────────────────────────────────────────────

def peso_da_curva(curva, eta_giorni):
    """Peso vivo (kg) a una certa età dalla curva di accrescimento [(età, peso), …]:
    interpolato tra i punti, fermo oltre l'ultimo."""
    punti = sorted(curva)
    if not punti:
        return None
    if eta_giorni <= punti[0][0]:
        return punti[0][1]
    for (e0, p0), (e1, p1) in zip(punti, punti[1:]):
        if e0 <= eta_giorni <= e1:
            return p0 + (p1 - p0) * (eta_giorni - e0) / (e1 - e0)
    return punti[-1][1]


@dataclass(frozen=True)
class Situazione:
    """I dati del ciclo a oggi, come li raccoglie soccida_dati dal gestionale."""
    oggi: date
    ultimo_giorno_pagato_prec: date        # del ciclo precedente: da lì partono i giorni del minimo
    # mangime
    mangime_bolle_kg: float                # bolle del ciclo (Consegne)
    giacenza_iniziale_kg: float
    giacenza_oggi_kg: float                # silos oggi; a ciclo finito la giacenza finale comunicata
    consumo_mangime_giorno_kg: float       # media recente della cucina: solo per confronto (e se la curva non ha la razione)
    # animali
    carichi: tuple = ()                    # Carico già partiti (grassi e scarti di Veronesi)
    capi_presenti: int = 0                 # in stalla oggi, senza i suini di Fattoria Ca' Bianca
    eta_media_giorni: float = 0.0          # età media oggi, sulla scala della curva
    curva: tuple = ()                      # curva di accrescimento [(età, peso)]
    curva_razione: tuple = ()              # razione della curva del PC [(età, kg di s.s. al giorno per capo)]
    cabianca_in_stalla: int = 0            # suini di Fattoria Ca' Bianca: mangiano dal mangime di Veronesi, non contano nella carne
    # siero
    siero_fatturato_eur: float = 0.0       # fatture del ciclo, IVA compresa
    siero_da_fatturare_t: float = 0.0      # consegnato (bolle) e non ancora in fattura
    siero_prezzo_t: float = 0.0            # €/t dell'ultima fattura, gasolio e IVA compresi
    siero_giorno_t: float = 0.0            # media recente: solo se la curva non ha la razione
    siero_consegnato_t: float = 0.0        # tutto il siero consegnato nel ciclo finora (bolle)
    siero_ss_perc: float = 6.0             # sostanza secca del siero
    siero_prezzo_medio_t: float = 0.0      # €/t medio delle fatture del ciclo precedente: prezzo del siero futuro
    anticipi_eur: float = 0.0


@dataclass(frozen=True)
class Scenario:
    """Le previsioni: lo «scenario standard» di Impostazioni, o una prova fatta dalla scheda."""
    primo_carico: date
    ultimo_carico: date
    date_confermate: bool = False          # confermate da Veronesi: meno incertezza sulle date
    peso_extra_kg: float = 0.0             # kg di peso vivo in più (o in meno) rispetto alla curva
    resa_perc: float = 83.0                # resa al macello prevista per i capi ancora da riscontrare
    morti_giorno: float = 1.0
    premi_perc: float = 8.0                # premi da prontuario
    premio_extra_perc: float = 0.0
    capi_carico: int = 130                 # capi per camion (120–135)
    carichi_giorno: int = 2
    siero_sost_perc: float = 0.0           # sostituzione media della s.s. con il siero, su tutto il ciclo
    scarti_capi: int = 0                   # carico di scarti previsto (0 = nessuno, o già partito)
    scarti_peso_kg: float = 80.0           # peso vivo medio degli scarti
    scarti_data: date | None = None        # quando partono (passata o assente: oggi)


@dataclass(frozen=True)
class Variazione:
    """Spostamenti rispetto allo scenario: usati dalla simulazione e dalle «leve»."""
    giorni: float = 0.0            # tutte e due le date dei carichi, in giorni
    primo_giorni: float = 0.0      # solo il primo carico
    ultimo_giorni: float = 0.0     # solo l'ultimo carico
    peso_kg: float = 0.0
    resa_punti: float = 0.0
    capi: float = 0.0
    consumo_giorno_kg: float = 0.0  # solo se la curva non ha la razione
    razione_frazione: float = 0.0  # razione della curva in più o in meno (0,05 = +5%)
    mangime_kg: float = 0.0        # mangime in più, una tantum (errore su giacenze, o consumo extra)
    siero_t: float = 0.0           # solo se la curva non ha la razione
    siero_prezzo_t: float = 0.0
    siero_sost_punti: float = 0.0  # sostituzione media in più o in meno, in punti
    siero_ss_punti: float = 0.0    # sostanza secca del siero in più o in meno, in punti
    premi_punti: float = 0.0


@dataclass(frozen=True)
class Stima:
    """Il conto previsto a fine ciclo, con i pezzi separati per quanto sono certi."""
    conto: Conto
    giorni_equivalenti: float      # giorni pieni di consumo che restano
    capi_macello: float            # grassi ancora da caricare
    peso_uscita_kg: float | None
    carne: CarnePartita            # carichi già partiti
    carne_futura_kg: float
    mangime_finora_kg: float
    mangime_residuo_kg: float
    siero_da_fatturare_eur: float
    siero_futuro_eur: float
    carichi_previsti: int          # camion ancora da fare
    giorni_minimi_carico: int      # giorni che servono per farli
    finestra_giorni: int           # giorni tra primo e ultimo carico
    # dalla curva della razione (3.8.0); a zero se la curva non ha la razione
    da_curva: bool = False         # mangime e siero futuri dalla razione della curva
    ss_futura_kg: float = 0.0      # sostanza secca che i capi mangeranno ancora (mangime + siero)
    siero_ss_futuro_kg: float = 0.0
    siero_futuro_t: float = 0.0
    siero_prezzo_futuro_t: float = 0.0
    media_superata: bool = False   # il siero già usato basta per la sostituzione media scelta
    scarti_previsti: float = 0.0   # capi del carico di scarti ancora da fare
    carne_scarti_prevista_kg: float = 0.0


PASSO_GIORNI = 3.5      # passo della somma della razione futura


def _interpolatore(punti):
    """Funzione età → valore interpolata tra i punti (ferma oltre gli estremi), con i punti ordinati una volta sola."""
    punti = sorted(punti)
    xs = [p[0] for p in punti]
    ys = [p[1] for p in punti]

    def f(x):
        if x <= xs[0]:
            return ys[0]
        if x >= xs[-1]:
            return ys[-1]
        i = bisect.bisect_right(xs, x)
        x0, x1, y0, y1 = xs[i - 1], xs[i], ys[i - 1], ys[i]
        return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return f


def scarti_previsti(sit, sce):
    """Capi del carico di scarti previsto: nessuno se il ciclo ha già un carico di scarti o non ci sono capi."""
    if sce.scarti_capi <= 0 or sit.capi_presenti <= 0 or any(c.scarto for c in sit.carichi):
        return 0
    return sce.scarti_capi


def stima(sit, sce, contratto, var=Variazione()):
    """Proietta la situazione di oggi a fine ciclo secondo lo scenario e ne fa il conto.

    Con la razione nella curva (3.8.0) la sostanza secca che resta da mangiare si conta giorno
    per giorno: capi in stalla × razione della curva all'età di quel giorno, al 100%. I capi
    calano con i morti, con il carico di scarti e, tra il primo e l'ultimo carico, in modo
    regolare fino a zero; i suini di Fattoria Ca' Bianca mangiano fino all'ultimo carico.
    La sostanza secca si divide tra mangime e siero in modo che la sostituzione MEDIA di tutto
    il ciclo (passato reale + futuro) sia quella dello scenario."""
    al_primo = max(0.0, (sce.primo_carico - sit.oggi).days + var.giorni + var.primo_giorni)
    all_ultimo = max(al_primo, (sce.ultimo_carico - sit.oggi).days + var.giorni + var.ultimo_giorni)
    in_stalla = sit.capi_presenti > 0
    # giorni pieni equivalenti: tutti mangiano fino al primo carico, poi escono in modo regolare
    equivalenti = (al_primo + all_ultimo) / 2 if in_stalla else 0.0

    # scarti previsti: partono al giorno indicato (passato o assente: oggi), mai dopo il primo carico
    n_scarti = scarti_previsti(sit, sce)
    giorno_scarti = 0.0
    if n_scarti and sce.scarti_data:
        giorno_scarti = min(al_primo, max(0.0, (sce.scarti_data - sit.oggi).days))
    carne_scarti = n_scarti * sce.scarti_peso_kg * (1 - contratto.calo_scarti_perc / 100) * contratto.quota_scarti_perc / 100

    # animali
    capi = max(0.0, sit.capi_presenti - sce.morti_giorno * equivalenti - n_scarti + var.capi) if in_stalla else 0.0
    peso = None
    futura = 0.0
    resa = (sce.resa_perc + var.resa_punti) / 100
    if in_stalla:
        peso = (peso_da_curva(sit.curva, sit.eta_media_giorni + equivalenti) or 0.0) + sce.peso_extra_kg + var.peso_kg
        futura = capi * peso * resa
    partita = carne_partita(sit.carichi, contratto, resa_perc=None if resa_media(sit.carichi) else sce.resa_perc + var.resa_punti)

    # mangime e siero
    finora = sit.mangime_bolle_kg + sit.giacenza_iniziale_kg - sit.giacenza_oggi_kg
    prezzo = sit.siero_prezzo_t + var.siero_prezzo_t
    da_fatturare = sit.siero_da_fatturare_t * prezzo
    da_curva = bool(sit.curva_razione)
    ss_futura = siero_ss_fut = siero_t = 0.0
    prezzo_futuro = (sit.siero_prezzo_medio_t or sit.siero_prezzo_t) + var.siero_prezzo_t
    superata = False
    if not in_stalla:
        residuo = futuro = 0.0
    elif not da_curva:
        # curva senza razione: come prima della 3.8.0, consumo recente × giorni pieni equivalenti
        residuo = max(0.0, (sit.consumo_mangime_giorno_kg + var.consumo_giorno_kg) * equivalenti)
        futuro = max(0.0, sit.siero_giorno_t * equivalenti + var.siero_t) * prezzo
    else:
        fattore = 1 + var.razione_frazione
        finestra = all_ultimo - al_primo
        razione = _interpolatore(sit.curva_razione)
        # somma a passi di al massimo PASSO_GIORNI (punto medio), spezzata dove cambia l'andamento dei capi:
        # razione e capi sono lineari a tratti, quindi l'errore è trascurabile e la simulazione resta veloce
        bordi = sorted({0.0, all_ultimo, *(b for b in (giorno_scarti if n_scarti else 0.0, al_primo) if 0 < b < all_ultimo)})
        for da, a in zip(bordi, bordi[1:]):
            passi = max(1, math.ceil((a - da) / PASSO_GIORNI))
            dt = (a - da) / passi
            for i in range(passi):
                meta = da + (i + 0.5) * dt
                usciti = 0.0 if meta <= al_primo else (meta - al_primo) / finestra if finestra > 0 else 1.0
                vivi = max(0.0, sit.capi_presenti + var.capi - sce.morti_giorno * meta - (n_scarti if meta > giorno_scarti else 0))
                mangiano = vivi * (1 - usciti) + sit.cabianca_in_stalla
                ss_futura += mangiano * razione(sit.eta_media_giorni + meta) * fattore * dt
        media = min(0.95, max(0.0, (sce.siero_sost_perc + var.siero_sost_punti) / 100))
        ss_siero = max(0.005, (sit.siero_ss_perc + var.siero_ss_punti) / 100)
        siero_ss_passato = sit.siero_consegnato_t * 1000 * sit.siero_ss_perc / 100
        obiettivo = media * (finora + siero_ss_passato + ss_futura)
        superata = media > 0 and obiettivo < siero_ss_passato
        siero_ss_fut = min(ss_futura, max(0.0, obiettivo - siero_ss_passato))
        residuo = ss_futura - siero_ss_fut
        siero_t = siero_ss_fut / ss_siero / 1000
        futuro = siero_t * prezzo_futuro

    giorni = (sce.ultimo_carico - sit.ultimo_giorno_pagato_prec).days + var.giorni + var.ultimo_giorni
    c = conto(
        mangime_kg=finora + residuo + var.mangime_kg, carne_kg=partita.kg + futura + carne_scarti,
        siero_eur=sit.siero_fatturato_eur + da_fatturare + futuro, giorni=giorni, contratto=contratto,
        premi_perc=sce.premi_perc + var.premi_punti, premio_extra_perc=sce.premio_extra_perc,
        anticipi_eur=sit.anticipi_eur,
    )
    n_carichi = math.ceil(capi / sce.capi_carico) if capi > 0 and sce.capi_carico else 0
    return Stima(
        conto=c, giorni_equivalenti=equivalenti, capi_macello=capi, peso_uscita_kg=peso, carne=partita,
        carne_futura_kg=futura, mangime_finora_kg=finora, mangime_residuo_kg=residuo,
        siero_da_fatturare_eur=da_fatturare, siero_futuro_eur=futuro, carichi_previsti=n_carichi,
        giorni_minimi_carico=math.ceil(n_carichi / sce.carichi_giorno) if sce.carichi_giorno else 0,
        finestra_giorni=(sce.ultimo_carico - sce.primo_carico).days,
        da_curva=da_curva and in_stalla, ss_futura_kg=ss_futura, siero_ss_futuro_kg=siero_ss_fut, siero_futuro_t=siero_t,
        siero_prezzo_futuro_t=prezzo_futuro, media_superata=superata,
        scarti_previsti=n_scarti, carne_scarti_prevista_kg=carne_scarti,
    )


def sostituzione_reale(mangime_kg, siero_t, siero_ss_perc):
    """Sostituzione media della s.s. con il siero (%) da mangime e siero consumati: s.s. del siero /
    (mangime, contato tutto come s.s., + s.s. del siero). Come calcola_perc_siero della cucina."""
    ss_siero = siero_t * 1000 * siero_ss_perc / 100
    tot = mangime_kg + ss_siero
    return ss_siero / tot * 100 if tot > 0 else 0.0


def margine_per_sostituzione(sit, sce, contratto, valori=tuple(range(0, 31, 2))):
    """[(sostituzione media %, margine €)] per il grafico dello slider del siero."""
    return [(v, stima(sit, replace(sce, siero_sost_perc=v), contratto).conto.margine_eur) for v in valori]


def prezzo_pareggio_siero(sit, sce, contratto, punti=2.0):
    """Prezzo del siero (€/t) sopra il quale aumentare la sostituzione non conviene più: quanto cresce la
    resa per ogni tonnellata di siero in più, intorno alla sostituzione dello scenario. None se non si può dire
    (niente da prevedere o media già superata)."""
    a = stima(sit, sce, contratto)
    b = stima(sit, replace(sce, siero_sost_perc=sce.siero_sost_perc + punti), contratto)
    dt = b.siero_futuro_t - a.siero_futuro_t
    if not a.da_curva or dt <= 0:
        return None
    return (b.conto.resa_eur - a.conto.resa_eur) / dt


@dataclass(frozen=True)
class Incertezze:
    """Di quanto si spostano i dati incerti nella simulazione (scarto tipo).
    Partono da quanto queste grandezze sono cambiate nei cicli passati (Excel 2022–2026).
    Ognuna pesa solo sulla parte del conto ancora stimata: quando un dato diventa
    reale smette di muoversi da solo."""
    giorni: float = 5.0                 # date dei carichi presunte
    giorni_confermate: float = 1.0      # date confermate da Veronesi
    peso_kg: float = 4.0                # peso vivo medio di uscita
    resa_punti: float = 0.5             # resa al macello (cicli passati: 82,6–83,7%)
    capi: float = 15.0                  # morti in più o in meno del previsto
    consumo_giorno_frazione: float = 0.056   # consumo giornaliero, o razione della curva (±5,6%)
    giacenza_kg: float = 3000.0         # giacenza iniziale e silos di oggi
    siero_t: float = 100.0
    siero_prezzo_frazione: float = 0.027     # prezzo del siero non ancora fatturato
    premi_punti: float = 1.2            # premi da prontuario (cicli passati: 4,7–9,6%)
    siero_sost_punti: float = 1.5       # sostituzione media davvero raggiunta rispetto a quella scelta
    siero_ss_punti: float = 0.5         # sostanza secca del siero (consegne: 5–7%)


@dataclass(frozen=True)
class Simulazione:
    probabilita: float            # quota di scenari a premio
    sfavorevole_eur: float        # margine: 10° percentile
    atteso_eur: float             # mediana
    favorevole_eur: float         # 90° percentile
    margini: tuple = field(repr=False, default=())   # tutti i margini simulati, ordinati


def simula(sit, sce, contratto, n=4000, seme=7, inc=Incertezze(), premi_noti=False):
    """Rifà la stima n volte spostando i dati incerti. Il seme fisso dà lo stesso risultato
    a parità di dati: la probabilità cambia solo quando cambiano i dati.
    premi_noti: i premi da prontuario sono già quelli comunicati da Veronesi."""
    r = random.Random(seme)
    in_stalla = sit.capi_presenti > 0
    sd_giorni = (inc.giorni_confermate if sce.date_confermate else inc.giorni) if in_stalla else 0.0
    margini = []
    for _ in range(n):
        v = Variazione(
            giorni=r.gauss(0, sd_giorni),
            peso_kg=r.gauss(0, inc.peso_kg),
            resa_punti=r.gauss(0, inc.resa_punti),
            capi=r.gauss(0, inc.capi),
            consumo_giorno_kg=r.gauss(0, inc.consumo_giorno_frazione * sit.consumo_mangime_giorno_kg),
            razione_frazione=r.gauss(0, inc.consumo_giorno_frazione),
            mangime_kg=r.gauss(0, inc.giacenza_kg) if in_stalla else 0.0,
            siero_t=r.gauss(0, inc.siero_t),
            siero_prezzo_t=r.gauss(0, inc.siero_prezzo_frazione * (sit.siero_prezzo_medio_t or sit.siero_prezzo_t)),
            siero_sost_punti=r.gauss(0, inc.siero_sost_punti) if sce.siero_sost_perc > 0 else 0.0,
            siero_ss_punti=r.gauss(0, inc.siero_ss_punti),
            premi_punti=0.0 if premi_noti else r.gauss(0, inc.premi_punti),
        )
        margini.append(stima(sit, sce, contratto, v).conto.margine_eur)
    margini.sort()
    return Simulazione(
        probabilita=sum(1 for m in margini if m > 0) / n,
        sfavorevole_eur=margini[int(n * 0.1)], atteso_eur=margini[int(n * 0.5)], favorevole_eur=margini[int(n * 0.9)],
        margini=tuple(margini),
    )


# Le «leve» della scheda: una variazione alla volta, in peggio e in meglio.
LEVE = (
    ("Ultimo carico, 7 giorni", "7 giorni dopo", Variazione(ultimo_giorni=7), "7 giorni prima", Variazione(ultimo_giorni=-7)),
    ("Primo carico, 7 giorni", "7 giorni dopo", Variazione(primo_giorni=7), "7 giorni prima", Variazione(primo_giorni=-7)),
    ("Peso vivo medio, 2 kg", "2 kg in meno", Variazione(peso_kg=-2), "2 kg in più", Variazione(peso_kg=2)),
    ("Capi a macello, 20", "20 in meno", Variazione(capi=-20), "20 in più", Variazione(capi=20)),
    ("Mangime residuo, 10 t", "10 t in più", Variazione(mangime_kg=10000), "10 t in meno", Variazione(mangime_kg=-10000)),
    ("Razione della curva, 5%", "5% in più", Variazione(razione_frazione=0.05), "5% in meno", Variazione(razione_frazione=-0.05)),
    ("Siero, 3 punti di sostituzione media", "3 punti in meno", Variazione(siero_sost_punti=-3), "3 punti in più", Variazione(siero_sost_punti=3)),
    ("Resa al macello, 0,5 punti", "0,5 in meno", Variazione(resa_punti=-0.5), "0,5 in più", Variazione(resa_punti=0.5)),
    ("Siero residuo, 100 t", "100 t in più", Variazione(siero_t=100), "100 t in meno", Variazione(siero_t=-100)),
    ("Premi da prontuario, 1 punto", "1 in meno", Variazione(premi_punti=-1), "1 in più", Variazione(premi_punti=1)),
)


def leve(sit, sce, contratto):
    """Effetto sul margine di ogni leva: [(nome, etichetta peggio, € , etichetta meglio, €)],
    dalla più pesante. Con il primo carico già passato la leva delle date del primo sparisce."""
    base = stima(sit, sce, contratto).conto.margine_eur
    out = []
    for nome, et_a, var_a, et_b, var_b in LEVE:
        a = stima(sit, sce, contratto, var_a).conto.margine_eur - base
        b = stima(sit, sce, contratto, var_b).conto.margine_eur - base
        if abs(a) < 0.5 and abs(b) < 0.5:
            continue
        out.append((nome, et_a, a, et_b, b))
    out.sort(key=lambda x: -max(abs(x[2]), abs(x[4])))
    return out


def con_scenario(sce, **modifiche):
    """Copia dello scenario con alcuni valori cambiati (per le prove della scheda)."""
    return replace(sce, **modifiche)
