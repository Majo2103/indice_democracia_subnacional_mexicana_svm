"""
k_means.py
----------
Agrupa las observaciones estado-año de panel_analisis.csv (32 estados x 25
años = 800 observaciones) con centros comunes a todos los años. Así un
estado puede cambiar de grupo con el tiempo y se puede ver qué estados se
parecen en cada año y cómo se mueven entre grupos. Prueba varias
definiciones de "centro" (media) del cluster y elige el número de clusters.

Uso:
    python k_means.py                                  # 2000-2024, k = 2..8
    python k_means.py --inicio 2012 --fin 2024         # otra ventana
    python k_means.py --estandarizar por_anio          # quita la tendencia nacional
    python k_means.py --k 4                            # fuerza k = 4 para mediana y medoide

Leyes que quedan fuera por defecto
----------------------------------
- ley_fomento_federal_vigente: es igual para las 32 entidades (ley federal,
  1 desde 2004), así que se descarta automáticamente por no variar entre
  estados.
- ley_sistema_anticorrupcion: se excluye por defecto (EXCLUIR_POR_DEFECTO).
  31 de 32 estados publicaron su ley en 2016-2017 por el plazo de la Ley
  General, y repite la información de sistema_anticorrupcion
  (correlación 0.91), que sí refleja diferencias entre estados.
Con cualquiera de las dos, el agrupamiento concentra cambios en el año en
que entra la ley (ver prueba_variable_constante.py).

NOTA: para correrlo incluyendo ambas leyes (p. ej., para compararlo con
la versión por defecto):
    python k_means.py --salida resultados_con_leyes \
        --incluir ley_sistema_anticorrupcion \
        --conservar ley_fomento_federal_vigente
Para incluir solo una, usa solo la opción correspondiente.

Definiciones de centro que se comparan
--------------------------------------
1. media_aritmetica  k-means clásico. El centro es el promedio de las
                     observaciones del cluster. Distancia euclidiana.
2. mediana           k-medianas. El centro es la mediana variable por
                     variable. Distancia L1 (Manhattan). Menos sensible a
                     observaciones atípicas (p. ej., CDMX en protesta).
3. medoide           k-medoides. El centro es una observación real
                     (un estado en un año concreto): la que está más cerca
                     de las demás del cluster. Distancia euclidiana.

Cómo se elige k
---------------
Para cada método y cada k se calculan:
  - inercia: suma de distancias de cada observación a su centro
  - estabilidad: ARI promedio entre corridas con distintas semillas
  - número de estados distintos en el cluster más chico
  - Davies-Bouldin (euclidiana; bajo = mejor), solo como referencia
El k elegido es el del codo de la curva de inercia (el punto más alejado
de la recta que une el primer y el último k), siempre que cada cluster
incluya al menos MIN_ESTADOS_CLUSTER estados distintos y su estabilidad sea
>= MIN_ESTABILIDAD. Si el k del codo no cumple, se toma el k válido más
cercano a él (en empate, el menor). La media aritmética usa k = 3 fijo.
Con --k se fija el número de clusters de la mediana y el medoide.

Numeración de los clusters
--------------------------
En cada método los clusters se numeran por el año promedio de sus
observaciones: el cluster 1 es el que predomina en los primeros años y el
último el que predomina al final. Así los colores se leen igual en la
matriz, en los mapas y entre métodos.

Preparación de los datos (todo se documenta en preparacion.txt)
------------------------------------------------------------------
- Conteos (variables *_n) -> tasas por 100 mil habitantes, con poblacion.
- Se agrega el % de protestas con intervención si existen las columnas.
- Se descartan: claves, población, metadatos, montos absolutos cuando
  existe la versión por habitante, y variables sin variación entre
  estados (p. ej., ley_fomento_federal_vigente, igual para todos).
- Se descartan variables cuya cobertura en la ventana es menor que
  COBERTURA_MIN (celdas entre el primer y el último dato de cada estado).
- Vacíos restantes: interpolación lineal dentro de cada estado a lo largo
  del tiempo (útil para los Censos Económicos quinquenales) y, en los
  extremos, se repite el valor más cercano. Esto es solo para el
  agrupamiento; el panel original no se modifica.
- Variables no negativas muy sesgadas (asimetría > 1) -> log(1 + x).
- Estandarización z:
    global   (default) sobre todas las observaciones estado-año. Conserva
             la tendencia: los grupos reflejan tanto diferencias entre
             estados como el paso del tiempo.
    por_anio dentro de cada año. Quita la tendencia nacional: los grupos
             reflejan la posición de cada estado respecto a los demás en
             ese año.

Salidas (carpeta resultados_kmeans/)
------------------------------------
metricas_por_k.csv         todas las métricas por método y k
k_optimo.csv               k elegido por método y por qué
asignaciones.csv           cluster de cada estado en cada año, por método
centroides.csv             centro de cada cluster por variable, en z
perfil_clusters.csv        promedio de cada variable por cluster en sus
                           unidades originales (sin imputar), para interpretar
importancia_variables.csv  cuánto separa cada variable a los clusters (R² y
                           aporte % a la separación total), por método
ari_entre_metodos.csv      qué tanto coinciden los métodos entre sí
preparacion.txt            variables usadas, descartadas, imputadas y transformadas
graficas/
  metricas_por_k.png              inercia, estabilidad y Davies-Bouldin por k
  perfil_<metodo>.png             centro de cada cluster en todas las variables (z),
                                  ordenadas de la que más separa a la que menos
  perfil_top10_<metodo>.png       lo mismo, solo con las 10 variables que más separan
  matriz_estado_anio_<metodo>.png estados (y) x años (x), color = cluster
mapas_k_medias/<metodo>/
  mapa_<anio>.png                 mapa de México coloreado por cluster, un año por archivo

Mapa de estados
---------------
Se usa un GeoJSON de las 32 entidades (--geojson, default
mexico_estados.geojson). Si no existe, se descarga una vez de
URL_GEOJSON y se guarda. Se aceptan otros GeoJSON (p. ej., el Marco
Geoestadístico de INEGI convertido a GeoJSON) si sus entidades traen
CVE_ENT, un código ISO MX-XXX o el nombre de la entidad.
"""

import argparse
import itertools
import json
import sys
import unicodedata
import urllib.request
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.spatial.distance import cdist
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, davies_bouldin_score

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
from matplotlib.patches import Patch, Polygon
from matplotlib.collections import PatchCollection

warnings.filterwarnings("ignore", category=FutureWarning)

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
COBERTURA_MIN = 0.70        # fracción mínima de celdas con dato en la ventana
K_MEDIA_ARITMETICA = 3
MIN_ESTADOS_CLUSTER = 2     # un cluster de un solo estado no es un "grupo"
MIN_ESTABILIDAD = 0.60      # ARI promedio mínimo entre semillas
UMBRAL_ASIMETRIA = 1.0      # por encima, se aplica log(1 + x)
POR_HABITANTES = 100_000

# Variables que no entran al agrupamiento salvo que se pidan con --incluir
# (ver "Leyes que quedan fuera por defecto" arriba)
EXCLUIR_POR_DEFECTO = {"ley_sistema_anticorrupcion"}

NO_ANALIZAR = {"cve_ent", "entidad", "anio", "poblacion", "poblacion_mitad_anio",
               "fuente_auditorias"}
# Columnas auxiliares (banderas de calidad, columnas vacías de Excel) que no
# son variables de análisis
PREFIJOS_NO_ANALIZAR = ("fragil_", "cobertura_", "Unnamed")
# Montos absolutos que se reemplazan por su versión por habitante
ABSOLUTOS_CON_VERSION_PC = {"monto_observado_mdp_2024": "monto_observado_pc_2024"}

COLORES = ["#2f6db3", "#d9822b", "#3a9b5c", "#c2423f", "#7c5cb3",
           "#8c6a4f", "#c75fa3", "#6b6b6b", "#1a9e9e", "#b5a12f"]

URL_GEOJSON = ("https://raw.githubusercontent.com/angelnmara/geojson/"
               "master/mexicoHigh.json")
ISO_A_CVE = {
    "AGU": 1, "BCN": 2, "BCS": 3, "CAM": 4, "COA": 5, "COL": 6, "CHP": 7,
    "CHH": 8, "CMX": 9, "DIF": 9, "DUR": 10, "GUA": 11, "GRO": 12, "HID": 13,
    "JAL": 14, "MEX": 15, "MIC": 16, "MOR": 17, "NAY": 18, "NLE": 19,
    "OAX": 20, "PUE": 21, "QUE": 22, "ROO": 23, "SLP": 24, "SIN": 25,
    "SON": 26, "TAB": 27, "TAM": 28, "TLA": 29, "VER": 30, "YUC": 31, "ZAC": 32,
}


# ---------------------------------------------------------------------------
# 1. Preparación de los datos
# ---------------------------------------------------------------------------
def preparar(panel: pd.DataFrame, inicio: int, fin: int, estandarizar: str,
             conservar=(), excluir=()):
    """Devuelve (df_z, df_original, variables, log).
    df_z: claves + variables imputadas, transformadas y estandarizadas.
    df_original: claves + variables en unidades originales, sin imputar."""
    log = []
    df = panel[panel["anio"].between(inicio, fin)].copy()
    df = df.sort_values(["cve_ent", "anio"]).reset_index(drop=True)
    log.append(f"Ventana: {inicio}-{fin} ({df['anio'].nunique()} años, "
               f"{df['cve_ent'].nunique()} entidades, {len(df)} observaciones)")

    candidatas = [c for c in df.columns
                  if c not in NO_ANALIZAR and not c.startswith(PREFIJOS_NO_ANALIZAR)
                  and c not in excluir and pd.api.types.is_numeric_dtype(df[c])]
    for v in excluir:
        log.append(f"Excluida por decisión del análisis (--excluir): {v}")

    # Conteos que ya tienen su tasa o proporción en el panel: se usa esa y
    # se descarta el conteo, para no contar la misma información dos veces
    for v in [c for c in candidatas if c.endswith("_n")]:
        base = v[:-2]
        ya = [c for c in (base + "_tasa100k", "proporcion_" + base) if c in df.columns]
        if ya:
            candidatas.remove(v)
            log.append(f"Descartada: {v} (se usa {ya[0]})")

    # % de protestas con intervención (mide represión, no volumen), solo si
    # el panel no trae ya la proporción
    if ({"eventos_protesta_n", "protestas_con_intervencion_n"} <= set(candidatas)
            and "proporcion_protestas_con_intervencion" not in df.columns):
        ev = df["eventos_protesta_n"]
        df["pct_protestas_intervencion"] = np.where(
            ev > 0, 100 * df["protestas_con_intervencion_n"] / ev, np.nan)
        candidatas.append("pct_protestas_intervencion")
        log.append("Creada: pct_protestas_intervencion = intervención / protestas x 100")

    for absoluto, pc in ABSOLUTOS_CON_VERSION_PC.items():
        if absoluto in candidatas and pc in df.columns:
            candidatas.remove(absoluto)
            log.append(f"Descartada: {absoluto} (se usa {pc})")

    # Conteos -> tasas por 100 mil habitantes
    variables = []
    if "poblacion" not in df.columns:
        log.append("AVISO: no hay columna poblacion; los conteos se usan sin normalizar")
    for v in candidatas:
        if v.endswith("_n") and "poblacion" in df.columns:
            nueva = v[:-2] + "_por100k"
            df[nueva] = df[v] / df["poblacion"] * POR_HABITANTES
            variables.append(nueva)
            log.append(f"Tasa: {v} -> {nueva}")
        else:
            variables.append(v)

    # Cobertura: fracción de celdas entre el primer y el último dato de cada
    # estado (las que se pueden interpolar). Una serie quinquenal 2003-2023
    # cuenta como cubierta; una que empieza en 2018 no cubre 2000-2024.
    def cobertura(v):
        obs = df["anio"].where(df[v].notna())
        primero = obs.groupby(df["cve_ent"]).transform("min")
        ultimo = obs.groupby(df["cve_ent"]).transform("max")
        return df["anio"].between(primero, ultimo).mean()

    usadas = []
    for v in variables:
        cob = cobertura(v)
        if cob >= COBERTURA_MIN:
            usadas.append(v)
        else:
            log.append(f"Descartada por cobertura ({cob:.0%} < {COBERTURA_MIN:.0%}): {v}")
    variables = usadas

    # Unidades originales (sin imputar) para el perfil de los clusters
    df_original = df[["cve_ent", "entidad", "anio"] + variables].copy()

    # Imputación dentro de cada estado a lo largo del tiempo
    n_vacias = int(df[variables].isna().sum().sum())
    df[variables] = (df.groupby("cve_ent")[variables]
                       .transform(lambda s: s.interpolate(limit_direction="both")))
    resto = int(df[variables].isna().sum().sum())
    if resto:  # un estado sin ningún dato de una variable: mediana del año
        df[variables] = df.groupby("anio")[variables].transform(
            lambda s: s.fillna(s.median()))
    log.append(f"Imputadas {n_vacias} celdas por interpolación temporal "
               f"({resto} de ellas con la mediana del año)")

    sin_variacion = [v for v in variables
                     if (df.groupby("anio")[v].std(ddof=0).fillna(0) < 1e-12).all()]
    for v in [v for v in sin_variacion if v in conservar]:
        log.append(f"Conservada aunque no varía entre estados (--conservar): {v}")
    sin_variacion = [v for v in sin_variacion if v not in conservar]
    for v in sin_variacion:
        log.append(f"Descartada sin variación entre estados: {v}")
    variables = [v for v in variables if v not in sin_variacion]
    df_original = df_original.drop(columns=sin_variacion)
    if not variables:
        sys.exit("No quedó ninguna variable después de los filtros. Revisa la ventana.")

    for v in variables:
        x = df[v]
        if (x >= 0).all() and x.nunique() > 2 and x.skew() > UMBRAL_ASIMETRIA:
            df[v] = np.log1p(x)
            log.append(f"log(1+x): {v} (asimetría {x.skew():.2f})")

    if estandarizar == "por_anio":
        g = df.groupby("anio")[variables]
        desv = g.transform(lambda s: s.std(ddof=0)).replace(0, np.nan)
        df[variables] = ((df[variables] - g.transform("mean")) / desv).fillna(0)
        log.append("Estandarización z dentro de cada año (sin tendencia nacional)")
    else:
        df[variables] = (df[variables] - df[variables].mean()) / df[variables].std(ddof=0)
        log.append("Estandarización z sobre todas las observaciones estado-año")

    log.append(f"\nVariables usadas ({len(variables)}):")
    log.extend(f"  {v}" for v in variables)
    return df[["cve_ent", "entidad", "anio"] + variables], df_original, variables, log


# ---------------------------------------------------------------------------
# 2. Algoritmos (cada uno devuelve etiquetas, centros e inercia)
# ---------------------------------------------------------------------------
def kmeans_media(X, k, semilla):
    km = KMeans(n_clusters=k, n_init=10, random_state=semilla).fit(X)
    return km.labels_, km.cluster_centers_, km.inertia_


def kmedianas(X, k, semilla, max_iter=100):
    rng = np.random.default_rng(semilla)
    mejor = None
    for _ in range(10):  # 10 inicios, como n_init de KMeans
        centros = [X[rng.integers(len(X))]]
        for _ in range(1, k):  # inicio tipo k-means++ con distancia L1
            d = cdist(X, np.array(centros), "cityblock").min(axis=1)
            centros.append(X[rng.choice(len(X), p=d / d.sum())])
        centros = np.array(centros)
        for _ in range(max_iter):
            etiquetas = cdist(X, centros, "cityblock").argmin(axis=1)
            nuevos = np.array([np.median(X[etiquetas == c], axis=0)
                               if (etiquetas == c).any() else centros[c]
                               for c in range(k)])
            if np.allclose(nuevos, centros):
                break
            centros = nuevos
        dist = cdist(X, centros, "cityblock")
        etiquetas, inercia = dist.argmin(axis=1), dist.min(axis=1).sum()
        if mejor is None or inercia < mejor[2]:
            mejor = (etiquetas, centros, inercia)
    return mejor


def kmedoides(X, k, semilla, D, max_iter=100):
    rng = np.random.default_rng(semilla)
    n = len(D)
    mejor = None
    for _ in range(10):
        medoides = [int(rng.integers(n))]
        for _ in range(1, k):
            d = D[:, medoides].min(axis=1)
            medoides.append(int(rng.choice(n, p=d / d.sum())) if d.sum() > 0
                            else int(rng.integers(n)))
        medoides = np.array(medoides)
        for _ in range(max_iter):
            etiquetas = D[:, medoides].argmin(axis=1)
            nuevos = medoides.copy()
            for c in range(k):
                miembros = np.where(etiquetas == c)[0]
                if len(miembros):
                    nuevos[c] = miembros[D[np.ix_(miembros, miembros)].sum(axis=1).argmin()]
            if np.array_equal(nuevos, medoides):
                break
            medoides = nuevos
        etiquetas = D[:, medoides].argmin(axis=1)
        inercia = D[np.arange(n), medoides[etiquetas]].sum()
        if mejor is None or inercia < mejor[2]:
            mejor = (etiquetas, medoides, inercia)
    etiquetas, medoides, inercia = mejor
    return etiquetas, X[medoides], inercia


# ---------------------------------------------------------------------------
# 3. Evaluación de k
# ---------------------------------------------------------------------------
def k_codo(ks, inercias):
    """Punto más alejado de la recta entre el primer y el último k."""
    x, y = np.array(ks, float), np.array(inercias, float)
    if len(x) < 3:
        return int(x[0])
    xn = (x - x.min()) / (x.max() - x.min())
    yn = (y - y.min()) / (y.max() - y.min() + 1e-12)
    return int(x[np.abs(yn - (yn[0] + (yn[-1] - yn[0]) * xn)).argmax()])


def evaluar(X, estado_de_obs, metodos, ks, semillas):
    filas, ajustes = [], {}
    for nombre, funcion in metodos.items():
        print(f"\n== {nombre} ==")
        ks_metodo = ks
        if nombre == "media_aritmetica" and K_MEDIA_ARITMETICA not in ks:
            ks_metodo = sorted([*ks, K_MEDIA_ARITMETICA])
        for k in ks_metodo:
            corridas = [funcion(X, k, s) for s in semillas]
            etiquetas, centros, inercia = min(corridas, key=lambda r: r[2])
            ajustes[(nombre, k)] = (etiquetas, centros, inercia)
            # Estados distintos en el cluster más chico
            estados_min = min(len(np.unique(estado_de_obs[etiquetas == c]))
                              for c in range(k))
            db = (davies_bouldin_score(X, etiquetas)
                  if len(np.unique(etiquetas)) > 1 else np.nan)
            aris = [adjusted_rand_score(a[0], b[0])
                    for a, b in itertools.combinations(corridas, 2)]
            estab = float(np.mean(aris)) if aris else np.nan
            filas.append({"metodo": nombre, "k": k, "inercia": inercia,
                          "estabilidad_ari": estab, "estados_cluster_min": estados_min,
                          "davies_bouldin": db})
            print(f"  k={k}: inercia={inercia:.1f}  estabilidad={estab:.2f}  "
                  f"estados en el cluster más chico={estados_min}")
    return pd.DataFrame(filas), ajustes


def elegir_k(metricas, k_forzado=None):
    filas = []
    for metodo, g in metricas.groupby("metodo", sort=False):
        codo = k_codo(g["k"].tolist(), g["inercia"].tolist())
        validos = g[(g["estados_cluster_min"] >= MIN_ESTADOS_CLUSTER)
                    & (g["estabilidad_ari"] >= MIN_ESTABILIDAD)]
        if metodo == "media_aritmetica":
            k_opt, razon = K_MEDIA_ARITMETICA, "k fijo para la media aritmética"
        elif k_forzado is not None:
            k_opt, razon = k_forzado, "k fijado con --k"
        elif codo in validos["k"].values:
            k_opt, razon = codo, "codo de la inercia; cumple tamaño mínimo y estabilidad"
        elif len(validos):
            k_opt = int(min(validos["k"], key=lambda k: (abs(k - codo), k)))
            razon = (f"el codo (k={codo}) no cumple tamaño mínimo o estabilidad; "
                     "se usa el k válido más cercano")
        else:
            k_opt = codo
            razon = "ningún k cumple tamaño mínimo y estabilidad; se usa el codo (revisar)"
        fila = g[g["k"] == k_opt].iloc[0]
        filas.append({"metodo": metodo, "k_optimo": int(k_opt), "k_codo": codo,
                      "estabilidad_ari": round(fila["estabilidad_ari"], 2),
                      "estados_cluster_min": int(fila["estados_cluster_min"]),
                      "davies_bouldin": round(fila["davies_bouldin"], 3),
                      "criterio": razon})
    return pd.DataFrame(filas)


def ordenar_por_anio(etiquetas, centros, anios):
    """Renumera los clusters por el año promedio de sus observaciones."""
    k = len(centros)
    anio_medio = [anios[etiquetas == c].mean() if (etiquetas == c).any() else np.inf
                  for c in range(k)]
    orden = np.argsort(anio_medio)            # orden[nuevo] = viejo
    nuevo_de_viejo = np.empty(k, int)
    nuevo_de_viejo[orden] = np.arange(k)
    return nuevo_de_viejo[etiquetas], centros[orden]


# ---------------------------------------------------------------------------
# 4. Gráficas
# ---------------------------------------------------------------------------
def color(c):
    return COLORES[c % len(COLORES)]


def leyenda(k, conteos=None):
    return [Patch(facecolor=color(c), edgecolor="none",
                  label=f"Cluster {c + 1}" + (f" ({conteos[c]})" if conteos else ""))
            for c in range(k)]


def graficar_metricas(metricas, carpeta):
    fig, ejes = plt.subplots(1, 3, figsize=(15, 4.2))
    for i, (metodo, g) in enumerate(metricas.groupby("metodo", sort=False)):
        ejes[0].plot(g["k"], g["inercia"] / g["inercia"].iloc[0], "o-",
                     color=color(i), label=metodo)
        ejes[1].plot(g["k"], g["estabilidad_ari"], "o-", color=color(i), label=metodo)
        ejes[2].plot(g["k"], g["davies_bouldin"], "o-", color=color(i), label=metodo)
    titulos = ["Inercia (relativa a k mínimo)", "Estabilidad (ARI entre semillas)",
               "Davies-Bouldin (referencia; bajo = mejor)"]
    for eje, t in zip(ejes, titulos):
        eje.set_title(t, fontsize=11)
        eje.set_xlabel("Número de clusters (k)")
        eje.set_xticks(sorted(metricas["k"].unique()))
        eje.grid(alpha=0.3)
        eje.spines[["top", "right"]].set_visible(False)
    ejes[1].axhline(MIN_ESTABILIDAD, color="grey", ls="--", lw=1)
    ejes[0].legend(fontsize=8, frameon=False)
    fig.tight_layout()
    fig.savefig(carpeta / "metricas_por_k.png", dpi=200)
    plt.close(fig)


def importancia_variables(X, etiquetas, variables):
    """Cuánto separa cada variable a los clusters: R² de la variable explicada
    por la pertenencia al cluster (suma de cuadrados entre clusters / suma de
    cuadrados total) y su aporte a la separación total entre clusters.
    Como k-medias minimiza la suma de cuadrados dentro de los clusters, la
    suma de cuadrados entre clusters se reparte exactamente entre variables."""
    media = X.mean(axis=0)
    total = ((X - media) ** 2).sum(axis=0)
    entre = np.zeros(X.shape[1])
    for c in np.unique(etiquetas):
        miembros = X[etiquetas == c]
        entre += len(miembros) * (miembros.mean(axis=0) - media) ** 2
    r2 = np.where(total > 0, entre / total, 0.0)
    tabla = pd.DataFrame({"variable": variables, "r2": r2,
                          "aporte_separacion_pct": 100 * entre / entre.sum()})
    tabla = tabla.sort_values("r2", ascending=False).reset_index(drop=True)
    tabla.insert(0, "rango", np.arange(1, len(tabla) + 1))
    return tabla


# Nombres legibles de las variables para las gráficas. Una variable que no
# esté aquí se muestra con su nombre de columna.
POR100K = "por 100 mil hab."
ETIQUETAS = {
    # Libertad de asociación
    "asociaciones_organizaciones_tasa100k": f"Asociaciones y organizaciones ({POR100K})",
    "organizaciones_laborales_sindicales_tasa100k": f"Organizaciones laborales y sindicales ({POR100K})",
    "organizaciones_civiles_tasa100k": f"Organizaciones civiles ({POR100K})",
    "emplazamientos_huelga_tasa100k": f"Emplazamientos a huelga ({POR100K})",
    "huelgas_estalladas_tasa100k": f"Huelgas estalladas ({POR100K})",
    "proporcion_huelgas_estalladas": "Proporción de emplazamientos que estallan en huelga",
    "eventos_protesta_tasa100k": f"Eventos de protesta ({POR100K})",
    "proporcion_protestas_con_intervencion": "Proporción de protestas con intervención del Estado",
    "pct_protestas_intervencion": "Protestas con intervención del Estado (%)",
    "ley_fomento_federal_vigente": "Ley federal de fomento a las OSC vigente",
    # Libertad de expresión e información
    "num_periodistas_desaparecidos": "Periodistas desaparecidos",
    "num_periodistas_asesinados": "Periodistas asesinados",
    "ley_transparencia": "Ley estatal de transparencia vigente",
    "difamacion_penal": "Difamación tipificada como delito",
    "injurias_penal": "Injurias tipificadas como delito",
    "ultrajes_autoridad": "Delito de ultrajes a la autoridad",
    "pct_electricidad": "Hogares con electricidad (%)",
    "pct_internet": "Hogares con internet (%)",
    "pct_radio": "Hogares con radio (%)",
    "pct_television": "Hogares con televisión (%)",
    # Elecciones de gobernador
    "term_length_in_years_sub_exe": "Duración del periodo del gobernador (años)",
    "turnover_head_sub_exe": "Cambio de gobernador",
    "consecutive_reelection_sub_exe": "Reelección consecutiva del gobernador",
    "cumulative_years_in_power_sub_exe": "Años del gobernador en el cargo",
    "cumulative_years_in_power_party_sub_exe": "Años del partido en la gubernatura",
    "ideo_party_sub_exe": "Ideología del partido del gobernador",
    "concurrent_with_nat_election_sub_exe": "Elección de gobernador concurrente con la federal",
    "perc_voter_sub_exe": "Participación electoral, gubernatura (%)",
    "perc_valid_votes_sub_exe": "Votos válidos, gubernatura (%)",
    "perc_invalid_votes_sub_exe": "Votos nulos, gubernatura (%)",
    "perc_votes_winner_candidate_sub_exe": "Votos del candidato ganador (%)",
    "perc_second_place_sub_exe": "Votos del segundo lugar (%)",
    "margin_victory_sub_exe": "Margen de victoria (puntos)",
    "num_parties_election_contest_sub_exe": "Partidos en la contienda por la gubernatura",
    "snap_election_sub_exe": "Elección extraordinaria de gobernador",
    "enp_sub_exe": "Número efectivo de partidos, gubernatura",
    # Políticas que dependen del voto
    "ley_participacion_ciudadana": "Ley de participación ciudadana vigente",
    "sistema_anticorrupcion": "Comité Coordinador anticorrupción instalado",
    "ley_sistema_anticorrupcion": "Ley estatal del sistema anticorrupción",
    "auditorias_asf_por100k": f"Auditorías de la ASF ({POR100K})",
    "auditorias_asf_directas": "Auditorías directas de la ASF",
    "auditorias_asf_coordinadas": "Auditorías de la ASF coordinadas con los estados",
    "auditorias_asf_gob_estatal": "Auditorías de la ASF al gobierno estatal",
    "monto_observado_pc_2024": "Monto observado por la ASF por habitante (pesos de 2024)",
    "proporcion_observada_muestra": "Proporción observada de la muestra auditada",
}
NOMBRES_METODO = {"media_aritmetica": "media aritmética", "mediana": "mediana",
                  "medoide": "medoide"}
NOTA_LOG = "† En las variables transformadas con log(1 + x), el puntaje z corresponde al logaritmo."


def etiqueta(v):
    return ETIQUETAS.get(v, v)


def graficar_perfil(metodo, centros, conteos, variables, importancia, carpeta,
                    top=None, log_vars=()):
    """Mapa de calor variable x cluster con el valor z del centro. Las
    variables van en filas, ordenadas de la que más separa a la que menos.
    Con top=n solo se grafican las n que más separan. Las variables de
    log_vars (transformadas con log(1 + x)) se marcan con † y una nota."""
    k = len(centros)
    orden = importancia["variable"].tolist()[:top] if top else importancia["variable"].tolist()
    r2 = dict(zip(importancia["variable"], importancia["r2"]))
    idx = [variables.index(v) for v in orden]
    datos = centros[:, idx].T                    # filas = variables
    lim = max(1.0, float(np.nanmax(np.abs(datos))))
    fig, eje = plt.subplots(figsize=(2.2 * k + 5.5, 0.38 * len(orden) + 1.8))
    im = eje.imshow(datos, cmap="RdBu_r", vmin=-lim, vmax=lim, aspect="auto")
    for i in range(len(orden)):
        for c in range(k):
            v = datos[i, c]
            texto = "0.0" if round(v, 1) == 0 else f"{v:+.1f}"   # evita "-0.0"
            eje.text(c, i, texto, ha="center", va="center", fontsize=8,
                     color="white" if abs(v) > 0.6 * lim else "black")
    eje.set_yticks(range(len(orden)),
                   [f"{etiqueta(v)}{' †' if v in log_vars else ''}  (R² = {r2[v]:.2f})"
                    for v in orden], fontsize=8)
    eje.set_xticks(range(k), [f"Cluster {c + 1}\n(n={conteos[c]})" for c in range(k)],
                   fontsize=9)
    eje.xaxis.tick_top()
    for c, rotulo in enumerate(eje.get_xticklabels()):
        rotulo.set_color(color(c))
    for lado in eje.spines.values():
        lado.set_visible(False)
    fig.colorbar(im, ax=eje, shrink=0.8, label="Centro del cluster (z)")
    nombre_metodo = NOMBRES_METODO.get(metodo, metodo)
    titulo = (f"Las {top} variables que más separan a los clusters ({nombre_metodo})" if top
              else f"Perfil de los clusters ({nombre_metodo})")
    eje.set_title(titulo + "\nOrdenadas por R² (varianza de la variable explicada por el cluster)",
                  fontsize=10, pad=8)
    if any(v in log_vars for v in orden):
        fig.text(0.01, 0.01, NOTA_LOG, fontsize=8, ha="left", va="bottom")
        fig.tight_layout(rect=(0, 0.045 if top else 0.015, 1, 1))
    else:
        fig.tight_layout()
    nombre = f"perfil_top{top}_{metodo}.png" if top else f"perfil_{metodo}.png"
    fig.savefig(carpeta / nombre, dpi=200)
    plt.close(fig)


def graficar_matriz(metodo, asign, k, carpeta):
    """Estados en el eje y, años en el eje x, color = cluster."""
    tabla = asign.pivot(index="cve_ent", columns="anio", values=metodo).sort_index()
    nombres = asign.drop_duplicates("cve_ent").set_index("cve_ent")["entidad"]
    anios = tabla.columns.tolist()
    fig, eje = plt.subplots(figsize=(0.38 * len(anios) + 4, 0.3 * len(tabla) + 1.5))
    eje.imshow(tabla.to_numpy() - 1, cmap=ListedColormap([color(c) for c in range(k)]),
               vmin=-0.5, vmax=k - 0.5, aspect="auto", interpolation="nearest")
    eje.set_xticks(range(len(anios)), anios, rotation=90, fontsize=8)
    eje.set_yticks(range(len(tabla)), nombres.loc[tabla.index], fontsize=8)
    # Líneas blancas entre celdas
    eje.set_xticks(np.arange(-0.5, len(anios)), minor=True)
    eje.set_yticks(np.arange(-0.5, len(tabla)), minor=True)
    eje.grid(which="minor", color="white", lw=0.8)
    eje.tick_params(which="minor", length=0)
    for lado in eje.spines.values():
        lado.set_visible(False)
    eje.set_xlabel("Año")
    eje.set_title(f"Cluster de cada estado por año ({NOMBRES_METODO.get(metodo, metodo)})",
                  fontsize=11)
    eje.legend(handles=leyenda(k), loc="upper left", bbox_to_anchor=(1.01, 1),
               frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(carpeta / f"matriz_estado_anio_{metodo}.png", dpi=200)
    plt.close(fig)


# ---------------------------------------------------------------------------
# 5. Mapas
# ---------------------------------------------------------------------------
def _normalizar_nombre(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return " ".join(s.replace("de ", " ").split())


def cargar_geojson(ruta: Path, nombres_cve: dict):
    """Devuelve {cve_ent: [anillos exteriores como arreglos (n, 2)]}."""
    if not ruta.exists():
        print(f"Descargando el mapa de estados a {ruta} ...")
        try:
            urllib.request.urlretrieve(URL_GEOJSON, ruta)
        except Exception as e:
            print(f"AVISO: no se pudo descargar el mapa ({e}). Se omiten los mapas. "
                  f"Descarga un GeoJSON de estados y pásalo con --geojson.")
            return None
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    por_nombre = {_normalizar_nombre(n): c for c, n in nombres_cve.items()}
    por_nombre.update({"estado mexico": 15, "mexico": 15, "distrito federal": 9,
                       "coahuila zaragoza": 5, "michoacan ocampo": 16,
                       "veracruz ignacio llave": 30})
    formas = {}
    for f in datos["features"]:
        p = {k.lower(): v for k, v in f.get("properties", {}).items()}
        cve = None
        for campo in ("cve_ent", "cvegeo", "cve_edo"):
            if campo in p and str(p[campo]).strip().isdigit():
                cve = int(str(p[campo])[:2])
                break
        if cve is None and str(p.get("id", f.get("id", ""))).upper().startswith("MX-"):
            cve = ISO_A_CVE.get(str(p.get("id", f.get("id"))).upper()[3:])
        if cve is None:
            for campo in ("name", "nomgeo", "nom_ent", "entidad", "estado"):
                if campo in p:
                    cve = por_nombre.get(_normalizar_nombre(p[campo]))
                    if cve:
                        break
        if cve is None:
            print(f"AVISO: no se reconoció la entidad {f.get('properties')}")
            continue
        g = f["geometry"]
        poligonos = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        formas.setdefault(cve, []).extend(np.array(pol[0])[:, :2] for pol in poligonos)
    faltan = set(range(1, 33)) - set(formas)
    if faltan:
        print(f"AVISO: el mapa no tiene las entidades {sorted(faltan)}")
    return formas


def graficar_mapas(metodo, asign, k, formas, carpeta):
    carpeta.mkdir(parents=True, exist_ok=True)
    todos = np.vstack([a for anillos in formas.values() for a in anillos])
    geografico = np.abs(todos).max() <= 360  # grados vs. coordenadas proyectadas
    for anio, g in asign.groupby("anio"):
        cluster_de = dict(zip(g["cve_ent"], g[metodo] - 1))
        parches, colores = [], []
        for cve, anillos in formas.items():
            for anillo in anillos:
                parches.append(Polygon(anillo, closed=True))
                colores.append(color(cluster_de[cve]) if cve in cluster_de else "#e0e0e0")
        fig, eje = plt.subplots(figsize=(9, 6.2))
        eje.add_collection(PatchCollection(parches, facecolor=colores,
                                           edgecolor="white", linewidth=0.5))
        eje.set_xlim(todos[:, 0].min(), todos[:, 0].max())
        eje.set_ylim(todos[:, 1].min(), todos[:, 1].max())
        # En grados, se corrige la deformación a la latitud de México
        eje.set_aspect(1 / np.cos(np.radians(todos[:, 1].mean())) if geografico else 1)
        eje.axis("off")
        conteos = [int((g[metodo] == c + 1).sum()) for c in range(k)]
        eje.legend(handles=leyenda(k, conteos), loc="lower left", frameon=False,
                   fontsize=9, title="Estados por cluster", title_fontsize=9)
        eje.set_title(f"{anio} ({NOMBRES_METODO.get(metodo, metodo)})", fontsize=13)
        fig.tight_layout()
        fig.savefig(carpeta / f"mapa_{anio}.png", dpi=200)
        plt.close(fig)


# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description="Clusters de observaciones estado-año.")
    p.add_argument("--panel", default="panel_analisis.csv")
    p.add_argument("--inicio", type=int, default=2000)
    p.add_argument("--fin", type=int, default=2024)
    p.add_argument("--kmin", type=int, default=2)
    p.add_argument("--kmax", type=int, default=8)
    p.add_argument("--k", type=int, default=None,
                   help="Fuerza este k para mediana y medoide. La media aritmética usa k = 3.")
    p.add_argument("--semillas", type=int, default=20,
                   help="Corridas con distintas semillas para medir estabilidad")
    p.add_argument("--estandarizar", choices=["global", "por_anio"], default="global")
    p.add_argument("--conservar", nargs="*", default=[],
                   help="Variables que se conservan aunque no varíen entre estados "
                        "(p. ej. ley_fomento_federal_vigente), para probar su efecto")
    p.add_argument("--excluir", nargs="*", default=[],
                   help="Variables adicionales que no entran al agrupamiento")
    p.add_argument("--incluir", nargs="*", default=[],
                   help="Variables excluidas por defecto que sí deben entrar "
                        f"(por defecto se excluyen: {', '.join(sorted(EXCLUIR_POR_DEFECTO))})")
    p.add_argument("--geojson", default="mexico_estados.geojson")
    p.add_argument("--salida", default="resultados_kmeans")
    args = p.parse_args()

    salida = Path(args.salida)
    (salida / "graficas").mkdir(parents=True, exist_ok=True)

    panel = pd.read_csv(args.panel)
    excluir = (EXCLUIR_POR_DEFECTO | set(args.excluir)) - set(args.incluir)
    excluir = sorted(v for v in excluir if v in panel.columns)
    df, df_original, variables, log = preparar(panel, args.inicio, args.fin,
                                               args.estandarizar, args.conservar,
                                               excluir)
    (salida / "preparacion.txt").write_text("\n".join(log), encoding="utf-8")
    # Variables transformadas con log(1 + x), según el registro de preparación
    log_vars = {l.split(":")[1].split("(")[0].strip()
                for l in log if l.startswith("log(1+x):")}
    print("\n".join(log))

    X = df[variables].to_numpy()
    estado_de_obs = df["cve_ent"].to_numpy()
    anio_de_obs = df["anio"].to_numpy()
    print(f"\nMatriz: {X.shape[0]} observaciones estado-año x {X.shape[1]} variables")

    D = cdist(X, X)  # para k-medoides
    metodos = {
        "media_aritmetica": kmeans_media,
        "mediana": kmedianas,
        "medoide": lambda X, k, s: kmedoides(X, k, s, D),
    }

    ks = list(range(args.kmin, args.kmax + 1))
    if args.k is not None and args.k not in ks:
        ks = sorted(set(ks) | {args.k})
    metricas, ajustes = evaluar(X, estado_de_obs, metodos, ks, list(range(args.semillas)))
    metricas.to_csv(salida / "metricas_por_k.csv", index=False)

    elegidos = elegir_k(metricas, args.k)
    elegidos.to_csv(salida / "k_optimo.csv", index=False)
    print("\nk elegido por método:")
    print(elegidos.to_string(index=False))

    nombres_cve = dict(zip(df["cve_ent"], df["entidad"]))
    formas = cargar_geojson(Path(args.geojson), nombres_cve)

    asign = df[["cve_ent", "entidad", "anio"]].copy()
    centros_largos, perfiles, importancias = [], [], []
    for _, fila in elegidos.iterrows():
        metodo, k = fila["metodo"], int(fila["k_optimo"])
        etiquetas, centros, _ = ajustes[(metodo, k)]
        etiquetas, centros = ordenar_por_anio(etiquetas, centros, anio_de_obs)
        asign[metodo] = etiquetas + 1
        conteos = np.bincount(etiquetas, minlength=k).tolist()

        for c in range(k):
            miembros = df_original[etiquetas == c]
            for j, v in enumerate(variables):
                centros_largos.append({"metodo": metodo, "cluster": c + 1,
                                       "n_obs": conteos[c],
                                       "n_estados": miembros["cve_ent"].nunique(),
                                       "variable": v, "valor_z": centros[c, j]})
                perfiles.append({"metodo": metodo, "cluster": c + 1, "variable": v,
                                 "media_original": miembros[v].mean(),
                                 "mediana_original": miembros[v].median(),
                                 "n_con_dato": int(miembros[v].notna().sum())})

        imp = importancia_variables(X, etiquetas, variables)
        imp.insert(0, "metodo", metodo)
        imp.insert(3, "etiqueta", imp["variable"].map(etiqueta))
        imp.insert(4, "transformada_log", imp["variable"].isin(log_vars))
        importancias.append(imp)
        graficar_perfil(metodo, centros, conteos, variables, imp, salida / "graficas",
                        log_vars=log_vars)
        graficar_perfil(metodo, centros, conteos, variables, imp, salida / "graficas",
                        top=min(10, len(variables)), log_vars=log_vars)
        graficar_matriz(metodo, asign, k, salida / "graficas")
        if formas:
            graficar_mapas(metodo, asign, k, formas, salida / "mapas_k_medias" / metodo)

    asign.to_csv(salida / "asignaciones.csv", index=False)
    pd.DataFrame(centros_largos).to_csv(salida / "centroides.csv", index=False)
    pd.DataFrame(perfiles).to_csv(salida / "perfil_clusters.csv", index=False)
    pd.concat(importancias).round(4).to_csv(salida / "importancia_variables.csv", index=False)

    nombres = list(elegidos["metodo"])
    ari = pd.DataFrame(index=nombres, columns=nombres, dtype=float)
    for a, b in itertools.product(nombres, repeat=2):
        ari.loc[a, b] = adjusted_rand_score(asign[a], asign[b])
    ari.round(3).to_csv(salida / "ari_entre_metodos.csv")

    graficar_metricas(metricas, salida / "graficas")

    print("\nCoincidencia entre métodos (ARI):")
    print(ari.round(2).to_string())
    print(f"\nResultados en {salida.resolve()}")


if __name__ == "__main__":
    main()
