"""
construir_contrapesos.py
------------------------
Construye variables de contrapesos al gobernador (entidad x año, 2000-2024)
y las une a panel_analisis_v2.csv.

Uso:
    python construir_contrapesos.py --panel panel_analisis_v2.csv \
        --magar ruta/a/elecRetrns --salida panel_analisis_v3.csv \
        [--sled ruta/a/SLED.csv]

Variables que agrega
1. partido_gob             Partido del gobernador al 31 de diciembre
                           (abreviatura: pri, pan, prd, morena, mc, pvem, pes, ind).
2. partido_presidente      Partido del presidente al 31 de diciembre.
3. alineacion_gob_presidente  1 si el gobernador es del partido del presidente.
4. pct_mun_partido_gob     % de municipios gobernados por el partido del
                           gobernador (solo o en coalición) al 31 de diciembre.
5. pct_mun_coalicion_gob   % de municipios gobernados por algún partido de la
                           coalición con la que fue electo el gobernador
                           (p. ej. Morena, PT o PVEM si ganó con los tres).
6. coalicion_gob           Partidos de esa coalición.
7. n_mun_partidos          Municipios con elección por partidos (denominador).
8. Si se da --sled:
   pct_escanos_partido_gob   perc_seats_incumbent_sub_leg de la SLED,
                             mantenido durante cada legislatura.
   gobierno_dividido         1 si pct_escanos_partido_gob < 50.
   nep_legislativo           enp_sub_leg de la SLED (calculado con votos).

Fuentes
- Ayuntamientos: Magar, E. elecRetrns, data/aymu1970-on.coalAgg.csv
  (https://github.com/emagar/elecRetrns). Una fila por elección municipal;
  la columna `win` da el partido o la coalición ganadora (p. ej. "pan-prd").
- Gobernador: head_party_sub_exe del Subnational Politics Project (ya en el
  panel). Los años vacíos se completan con data/goed1970-on.incumbents.csv
  de Magar (ver RELLENO_GOB).
- Legislaturas: Subnational Legislative Elections Database (SLED), SPP,
  doi:10.7910/DVN/084FXF.

Decisiones
- Regla del 31 de diciembre: igual que el resto del panel. Para los
  ayuntamientos se toma la elección más reciente con año <= t. En los
  estados donde el ayuntamiento electo toma posesión el 1 de enero del
  año siguiente (p. ej. Veracruz, Estado de México, Coahuila) esto adelanta
  un año el cambio.
- Un municipio cuenta como gobernado por el partido del gobernador si ese
  partido aparece en la etiqueta ganadora (solo o en coalición).
- Municipios por usos y costumbres (la mayoría de Oaxaca) no tienen
  partido: quedan fuera del denominador.
- Se descartan elecciones anuladas, canceladas, sin datos o concejos
  designados; si una elección se anuló, vale la extraordinaria.
- Gobernador independiente (Nuevo León 2015-2021): 0 % de municipios
  y alineación 0, igual que la SLED codifica sus escaños.
"""

import argparse
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

ANIOS = range(2000, 2025)

PARTIDOS_SPP = {
    "PARTIDO REVOLUCIONARIO INSTITUCIONAL": "pri",
    "PARTIDO ACCIÓN NACIONAL": "pan",
    "PARTIDO DE LA REVOLUCIÓN DEMOCRÁTICA": "prd",
    "MOVIMIENTO DE REGENERACIÓN NACIONAL": "morena",
    "MOVIMIENTO CIUDADANO": "mc",
    "PARTIDO VERDE ECOLOGISTA DE MÉXICO": "pvem",
    "PARTIDO ENCUENTRO SOCIAL": "pes",
    "PARTIDO INDEPENDIENTE": "ind",
}

# Años sin dato en el SPP, completados con goed1970-on.incumbents.csv (Magar)
# y la fecha de toma de posesión de cada gobernador.
RELLENO_GOB = {
    ("Oaxaca", a): "pri" for a in range(2000, 2004)          # José Murat 1998-2004
} | {
    ("Queretaro", a): "pan" for a in range(2000, 2009)       # Loyola 1997-2003, Garrido 2003-2009
} | {
    ("San Luis Potosi", a): "pri" for a in range(2000, 2003)  # Silva Nieto 1997-2003
} | {
    ("Sonora", a): "pri" for a in range(2000, 2003)          # López Nogales 1997-2003
} | {
    ("Veracruz", a): "pri" for a in range(2000, 2004)        # Alemán 1998-2004
} | {
    ("Yucatan", 2000): "pri",                                # Cervera hasta agosto de 2001
} | {
    ("Yucatan", a): "pan" for a in range(2001, 2007)         # Patrón 2001-2007
}


def partido_presidente(anio):
    """Partido del presidente al 31 de diciembre (toma de posesión: 1 de diciembre;
    1 de octubre en 2024)."""
    if anio <= 2011:
        return "pan"      # Fox (dic. 2000) y Calderón (dic. 2006)
    if anio <= 2017:
        return "pri"      # Peña Nieto (dic. 2012)
    return "morena"       # López Obrador (dic. 2018) y Sheinbaum (oct. 2024)


ESTATUS_VALIDOS = {"ok", "extra", "new", "new--extra", "ok--to-runoff", "from-uyc-18yrs"}

# Coaliciones de las elecciones de gobernador de 2024 que goed1970-on.incumbents.csv
# aún no registra (edon: coalición).
COALICIONES_2024 = {7: "morena-pt-pvem", 11: "pan-pri-prd", 14: "mc", 17: "morena-pt-pvem",
                    27: "morena-pt-pvem", 30: "morena-pt-pvem", 31: "morena-pt-pvem"}


def _partidos(etiqueta):
    """Etiqueta de Magar ("pan-prd-conve") -> conjunto de partidos con nombres del panel."""
    eq = {"conve": "mc", "convergencia": "mc", "indep": "ind", "panal": "pna"}
    return {eq.get(x.strip(), x.strip()) for x in str(etiqueta).lower().split("-") if x.strip()}


def coalicion_gobernador(magar_dir, gob):
    """Coalición con la que fue electo el gobernador en funciones al 31 de diciembre.
    Se toma la elección de gobernador más reciente (año <= t). Si su partido no
    coincide con el partido del gobernador en el panel pero el de la elección
    anterior sí, el electo aún no tomaba posesión y se usa la anterior."""
    g = pd.read_csv(Path(magar_dir) / "data" / "goed1970-on.incumbents.csv")
    g = g[g.yr >= 1990].copy()
    for e, c in COALICIONES_2024.items():
        sel = (g.edon == e) & (g.yr == 2024)
        g.loc[sel, "part.elec"] = c
        g.loc[sel, "part"] = c.split("-")[0]
    g["part.elec"] = g["part.elec"].fillna(g["part"])
    g = g.sort_values(["edon", "yr"])
    coal = {}
    for (edon, anio), p in gob.items():
        h = g[(g.edon == edon) & (g.yr <= anio)]
        if h.empty:
            continue
        fila = h.iloc[-1]
        if p not in _partidos(fila.part) and len(h) > 1 and p in _partidos(h.iloc[-2].part):
            fila = h.iloc[-2]
        coal[(edon, anio)] = _partidos(fila["part.elec"]) | ({p} if p else set())
    return coal


def municipios(magar_dir, gob):
    """% de municipios gobernados por el partido del gobernador y por su coalición."""
    coal = coalicion_gobernador(magar_dir, gob)
    ay = pd.read_csv(Path(magar_dir) / "data" / "aymu1970-on.coalAgg.csv", low_memory=False)
    ay = ay[(ay.yr >= 1990) & ay.status.isin(ESTATUS_VALIDOS)]
    ay = ay[ay.win.notna() & (ay.win.astype(str) != "0")].copy()
    ay["date"] = pd.to_numeric(ay["date"], errors="coerce").fillna(ay.yr * 10000)
    # mc se llamó Convergencia ("conve") hasta 2011
    ay["partidos"] = ay.win.str.lower().str.replace("conve", "mc").str.split("-")
    ay = ay.sort_values(["inegi", "yr", "date"])

    filas = []
    for anio in ANIOS:
        vig = ay[ay.yr <= anio].groupby("inegi").tail(1)       # elección vigente
        # municipio extinto o fusionado: su última elección queda muy atrás
        vig = vig[vig.yr > anio - 6]
        for edon, d in vig.groupby("edon"):
            p = gob.get((int(edon), anio))
            n = len(d)
            k = 0 if p in (None, "ind") else int(d.partidos.apply(lambda s: p in s).sum())
            c = coal.get((int(edon), anio), set()) - {"ind"}
            kc = int(d.partidos.apply(lambda s: bool(c & set(s))).sum())
            filas.append({"cve_ent": int(edon), "anio": anio,
                          "n_mun_partidos": n,
                          "pct_mun_partido_gob": 100 * k / n if p else np.nan,
                          "pct_mun_coalicion_gob": 100 * kc / n if p else np.nan,
                          "coalicion_gob": "-".join(sorted(c)) if c else ("ind" if p == "ind" else None)})
    return pd.DataFrame(filas)


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()
    return {"cdmx": "ciudad de mexico", "distrito federal": "ciudad de mexico"}.get(s, s)


# Nombres de partido de la SLED -> abreviaturas del panel
PARTIDOS_SLED = {
    "PARTIDO ACCION NACIONAL": "pan", "PARTIDO REVOLUCIONARIO INSTITUCIONAL": "pri",
    "PARTIDO DE LA REVOLUCION DEMOCRATICA": "prd", "MORENA": "morena",
    "MOVIMIENTO CIUDADANO": "mc", "CONVERGENCIA": "mc",
    "PARTIDO VERDE ECOLOGISTA DE MEXICO": "pvem", "PARTIDO DEL TRABAJO": "pt",
    "NUEVA ALIANZA": "pna", "PARTIDO ENCUENTRO SOCIAL": "pes",
}
SIGLAS_SLED = {"NA": "pna", "C": "mc", "CONVERGENCIA": "mc"}


def _partidos_sled(nombre):
    """'PRI - PVEM - NA' -> {'pri','pvem','pna'}; nombre completo -> {abreviatura}."""
    nombre = str(nombre).strip().upper()
    if nombre in PARTIDOS_SLED:
        return {PARTIDOS_SLED[nombre]}
    if " - " in nombre:
        return {SIGLAS_SLED.get(x.strip(), x.strip().lower()) for x in nombre.split(" - ")}
    return {nombre.lower()}


def sled(ruta, panel):
    """Composición del congreso local al 31 de diciembre, a partir de la SLED
    (una fila por partido y elección). Para cada estado y año se toma la
    legislatura electa más reciente (año <= t). Los escaños de una coalición
    cuentan para el partido del gobernador si ese partido forma parte de ella."""
    s = pd.read_csv(ruta, low_memory=False)
    s = s[s.country_name.str.upper() == "MEXICO"].copy()
    clave = {_norm(e): int(c) for c, e in panel[["cve_ent", "entidad"]].drop_duplicates().values}
    s["cve_ent"] = s.state_name.map(_norm).map(clave)
    if s.cve_ent.isna().any():
        raise ValueError(f"Estados sin clave: {s.loc[s.cve_ent.isna(), 'state_name'].unique()}")
    s["partidos"] = s.party_name_sub_leg.map(_partidos_sled)
    s = s[(s.year >= 1990) & (s.year <= 2024)]
    elecciones = {k: d for k, d in s.groupby(["cve_ent", "year"])}

    filas = []
    for _, r in panel[["cve_ent", "anio", "partido_gob", "coalicion_gob"]].iterrows():
        anios = [y for (c, y) in elecciones if c == r.cve_ent and y <= r.anio]
        if not anios:
            continue
        d = elecciones[(r.cve_ent, max(anios))]
        total = d.total_seats_party_sub_leg.sum()      # escaños registrados
        p = r.partido_gob
        coal = set(str(r.coalicion_gob).split("-")) - {"ind", "nan", "None"}
        e_p = d.loc[d.partidos.apply(lambda x: p in x), "total_seats_party_sub_leg"].sum() if p not in (None, "ind") else 0
        e_c = d.loc[d.partidos.apply(lambda x: bool(coal & x)), "total_seats_party_sub_leg"].sum()
        filas.append({"cve_ent": r.cve_ent, "anio": r.anio,
                      "anio_eleccion_legislativa": max(anios),
                      "pct_escanos_partido_gob": 100 * e_p / total,
                      "pct_escanos_coalicion_gob": 100 * e_c / total,
                      "nep_legislativo": d.enp_seats_sub_leg.iloc[0]})
    out = pd.DataFrame(filas)
    out["gobierno_dividido"] = (out.pct_escanos_partido_gob < 50).astype(int)
    out["mayoria_calificada_coalicion_gob"] = (out.pct_escanos_coalicion_gob >= 200 / 3).astype(int)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", default="panel_analisis_v2.csv")
    ap.add_argument("--magar", default="elecRetrns")
    ap.add_argument("--sled", default=None)
    ap.add_argument("--salida", default="panel_analisis_v3.csv")
    a = ap.parse_args()

    panel = pd.read_csv(a.panel)
    nuevas = ["partido_gob", "partido_presidente", "alineacion_gob_presidente",
              "pct_mun_partido_gob", "pct_mun_coalicion_gob", "coalicion_gob", "n_mun_partidos",
              "anio_eleccion_legislativa", "pct_escanos_partido_gob", "pct_escanos_coalicion_gob",
              "gobierno_dividido", "mayoria_calificada_coalicion_gob", "nep_legislativo"]
    panel = panel.drop(columns=[c for c in nuevas if c in panel])

    panel["partido_gob"] = panel.head_party_sub_exe.map(PARTIDOS_SPP)
    rel = panel.apply(lambda r: RELLENO_GOB.get((r.entidad, r.anio)), axis=1)
    panel["partido_gob"] = panel.partido_gob.fillna(rel)
    panel["partido_presidente"] = panel.anio.map(partido_presidente)
    panel["alineacion_gob_presidente"] = (panel.partido_gob == panel.partido_presidente).astype(float)
    panel.loc[panel.partido_gob.isna(), "alineacion_gob_presidente"] = np.nan

    gob = {(int(c), int(y)): p for c, y, p in panel[["cve_ent", "anio", "partido_gob"]].values}
    panel = panel.merge(municipios(a.magar, gob), on=["cve_ent", "anio"], how="left")

    if a.sled:
        panel = panel.merge(sled(a.sled, panel), on=["cve_ent", "anio"], how="left")

    panel.to_csv(a.salida, index=False)
    print(f"{a.salida}: {panel.shape[0]} filas, {panel.shape[1]} columnas")
    for v in nuevas:
        if v in panel:
            print(f"  {v:28s} cobertura {panel[v].notna().mean():.0%}")


if __name__ == "__main__":
    main()
