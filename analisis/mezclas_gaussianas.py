"""
mezclas_gaussianas.py
---------------------
Clustering basado en modelos (mezclas gaussianas) de las observaciones
estado-año de panel_analisis.csv, con la misma estructura que k_means.py.
Sigue la idea de Jang y Hitchcock (2011): los grupos salen de un modelo
estadístico y cada observación recibe una PROBABILIDAD de pertenecer a cada
cluster, no una asignación rígida.

Usa exactamente la misma preparación de datos que k_means.py (mismas
variables, exclusiones, imputación, log y estandarización), por lo que este
archivo debe estar en la misma carpeta que k_means.py.

Uso:
    python mezclas_gaussianas.py                          # 2000-2024, k = 2..8
    python mezclas_gaussianas.py --estandarizar por_anio  # quita la tendencia nacional
    python mezclas_gaussianas.py --k 3                    # fuerza k = 3 en todos los métodos
    python mezclas_gaussianas.py --kmeans resultados_kmeans/asignaciones.csv

Formas de covarianza que se comparan (los "métodos")
----------------------------------------------------
Así como k_means.py compara tres definiciones de centro, aquí se comparan
cuatro formas que pueden tomar los clusters:
1. esferica    cada cluster es una esfera de tamaño propio. Es la versión
               probabilística de k-medias.
2. diagonal    cada variable tiene su propia varianza en cada cluster, sin
               correlaciones entre variables.
3. compartida  todos los clusters tienen la misma forma (elipses iguales),
               con correlaciones entre variables.
4. completa    cada cluster tiene su propia forma, tamaño y orientación.

Cómo se elige k
---------------
Para cada método y cada k se calculan:
  - BIC (criterio de información bayesiano; más bajo = mejor ajuste
    penalizando la complejidad)
  - estabilidad: ARI promedio entre ajustes con distintas semillas
  - número de estados distintos en el cluster más chico
  - % de asignaciones frontera (probabilidad máxima < UMBRAL_FRONTERA)
Con la misma regla que k-medias, el k elegido es el del codo de la curva de
BIC, siempre que cada cluster incluya al menos MIN_ESTADOS_CLUSTER estados y
la estabilidad sea >= MIN_ESTABILIDAD; si no, el k válido más cercano.

Por qué el codo y no el mínimo del BIC: el BIC supone observaciones
independientes, pero aquí cada estado aparece 25 veces y se parece mucho a
sí mismo de un año a otro. Con este panel, el BIC sigue bajando al agregar
clusters y no tiene mínimo dentro del rango probado. k_optimo.csv reporta
también el k de BIC mínimo, para documentarlo.

Numeración de los clusters
--------------------------
Igual que en k-medias: por el año promedio de sus observaciones (el cluster 1
predomina al inicio del periodo y el último al final).

Notas de método
---------------
- Varias variables son binarias (leyes) y el modelo supone normalidad; es
  una aproximación habitual, pero conviene mencionarla como limitación.
- Para evitar covarianzas singulares (p. ej., una ley que vale 1 en todo un
  cluster) se agrega una pequeña regularización (REG_COVAR).
- Semillas fijas 0..(semillas-1), cada una con N_INIT arranques; se reporta
  el ajuste de menor BIC.

Salidas (carpeta resultados_gmm/)
---------------------------------
metricas_por_k.csv           BIC, estabilidad, tamaño y % frontera por método y k
k_optimo.csv                 k elegido por método y por qué (y el k de BIC mínimo)
asignaciones.csv             cluster de cada estado-año por método y su probabilidad
probabilidades.csv           probabilidad de cada cluster, por método (formato largo)
estados_frontera.csv         estado-años con probabilidad máxima < UMBRAL_FRONTERA
incertidumbre_por_estado.csv probabilidad promedio y años frontera por estado y método
centroides.csv               centro (media) de cada cluster por variable, en z
perfil_clusters.csv          promedio de cada variable por cluster en unidades originales
importancia_variables.csv    R² de cada variable (cuánto separa a los clusters)
ari_entre_metodos.csv        qué tanto coinciden los métodos entre sí
comparacion_kmeans.csv       ARI de cada método contra k-medias (si se encuentra su archivo)
preparacion.txt              igual que en k_means.py
graficas/
  metricas_por_k.png                BIC, estabilidad y % frontera por k
  perfil_<metodo>.png               centro de cada cluster en todas las variables (z)
  perfil_top10_<metodo>.png         lo mismo, con las 10 variables que más separan
  matriz_estado_anio_<metodo>.png   estados x años, color = cluster
  matriz_incertidumbre_<metodo>.png lo mismo, más claro cuanto menos segura es la asignación
mapas_gmm/<metodo>/mapa_<anio>.png  mapa de México coloreado por cluster, un año por archivo
"""

import argparse
import itertools
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import adjusted_rand_score
from sklearn.mixture import GaussianMixture

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import to_rgb

import k_means as km   # misma preparación, gráficas, etiquetas y criterios que k-medias

warnings.filterwarnings("ignore", category=FutureWarning)

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
METODOS = {"esferica": "spherical", "diagonal": "diag",
           "compartida": "tied", "completa": "full"}
NOMBRES = {"esferica": "covarianza esférica", "diagonal": "covarianza diagonal",
           "compartida": "covarianza compartida", "completa": "covarianza completa"}
for m, n in NOMBRES.items():
    km.NOMBRES_METODO[m] = f"mezcla gaussiana, {n}"
REG_COVAR = 1e-3
N_INIT = 5
UMBRAL_FRONTERA = 0.80
MIN_ESTABILIDAD = km.MIN_ESTABILIDAD          # 0.60, igual que k-medias
MIN_ESTADOS_CLUSTER = km.MIN_ESTADOS_CLUSTER  # 2, igual que k-medias


# ---------------------------------------------------------------------------
# Ajuste
# ---------------------------------------------------------------------------
def ajustar(X, k, cov, semilla):
    g = GaussianMixture(n_components=k, covariance_type=cov, n_init=N_INIT,
                        reg_covar=REG_COVAR, max_iter=500, random_state=semilla).fit(X)
    return g.predict(X), g.predict_proba(X), g.means_, g.bic(X)


def evaluar(X, estado_de_obs, ks, semillas):
    filas, ajustes = [], {}
    for metodo, cov in METODOS.items():
        print(f"\n== {metodo} ({cov}) ==")
        for k in ks:
            try:
                corridas = [ajustar(X, k, cov, s) for s in semillas]
            except Exception as e:  # covarianza singular u otro error numérico
                print(f"  k={k}: no se pudo ajustar ({e.__class__.__name__})")
                continue
            etiquetas, probs, medias, bic = min(corridas, key=lambda r: r[3])
            ajustes[(metodo, k)] = (etiquetas, probs, medias, bic)
            estados_min = min(len(np.unique(estado_de_obs[etiquetas == c]))
                              for c in np.unique(etiquetas))
            aris = [adjusted_rand_score(a[0], b[0]) for a, b in itertools.combinations(corridas, 2)]
            estab = float(np.mean(aris)) if aris else np.nan
            frontera = float((probs.max(axis=1) < UMBRAL_FRONTERA).mean())
            filas.append({"metodo": metodo, "k": k, "bic": bic, "estabilidad_ari": estab,
                          "estados_cluster_min": int(estados_min),
                          "pct_frontera": 100 * frontera})
            print(f"  k={k}: BIC={bic:,.0f}  estabilidad={estab:.2f}  "
                  f"estados en el cluster más chico={estados_min}  frontera={frontera:.1%}")
    return pd.DataFrame(filas), ajustes


def elegir_k(metricas, k_forzado=None):
    filas = []
    for metodo, g in metricas.groupby("metodo", sort=False):
        codo = km.k_codo(g["k"].tolist(), g["bic"].tolist())
        k_bic_min = int(g.loc[g["bic"].idxmin(), "k"])
        validos = g[(g["estados_cluster_min"] >= MIN_ESTADOS_CLUSTER)
                    & (g["estabilidad_ari"] >= MIN_ESTABILIDAD)]
        if k_forzado is not None:
            k_opt, razon = k_forzado, "k fijado con --k"
        elif codo in validos["k"].values:
            k_opt, razon = codo, "codo del BIC; cumple tamaño mínimo y estabilidad"
        elif len(validos):
            k_opt = int(min(validos["k"], key=lambda k: (abs(k - codo), k)))
            razon = (f"el codo (k={codo}) no cumple tamaño mínimo o estabilidad; "
                     "se usa el k válido más cercano")
        else:
            k_opt = codo
            razon = "ningún k cumple tamaño mínimo y estabilidad; se usa el codo (revisar)"
        if k_opt not in g["k"].values:
            continue
        fila = g[g["k"] == k_opt].iloc[0]
        filas.append({"metodo": metodo, "k_optimo": int(k_opt), "k_codo": codo,
                      "k_bic_minimo": k_bic_min,
                      "bic_minimo_en_el_limite": k_bic_min == g["k"].max(),
                      "estabilidad_ari": round(fila["estabilidad_ari"], 2),
                      "estados_cluster_min": int(fila["estados_cluster_min"]),
                      "pct_frontera": round(fila["pct_frontera"], 1),
                      "criterio": razon})
    return pd.DataFrame(filas)


def ordenar(etiquetas, probs, medias, anios):
    """Renumera los clusters por el año promedio de sus observaciones."""
    k = medias.shape[0]
    anio_medio = [anios[etiquetas == c].mean() if (etiquetas == c).any() else np.inf
                  for c in range(k)]
    orden = np.argsort(anio_medio)            # orden[nuevo] = viejo
    nuevo_de_viejo = np.empty(k, int)
    nuevo_de_viejo[orden] = np.arange(k)
    return nuevo_de_viejo[etiquetas], probs[:, orden], medias[orden]


# ---------------------------------------------------------------------------
# Gráficas propias de la mezcla
# ---------------------------------------------------------------------------
def graficar_metricas(metricas, carpeta):
    fig, ejes = plt.subplots(1, 3, figsize=(15, 4.2))
    for i, (metodo, g) in enumerate(metricas.groupby("metodo", sort=False)):
        c = km.color(i)
        ejes[0].plot(g["k"], g["bic"] / 1000, "o-", color=c, label=NOMBRES[metodo])
        ejes[1].plot(g["k"], g["estabilidad_ari"], "o-", color=c, label=NOMBRES[metodo])
        ejes[2].plot(g["k"], g["pct_frontera"], "o-", color=c, label=NOMBRES[metodo])
    titulos = ["BIC (miles; más bajo = mejor)", "Estabilidad (ARI entre semillas)",
               f"Asignaciones frontera (% con probabilidad < {UMBRAL_FRONTERA:.0%})"]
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


def graficar_matriz_incertidumbre(metodo, asign, k, carpeta):
    """Matriz estado x año: color del cluster, más claro cuanto menor es la
    probabilidad de la asignación; un punto marca las celdas frontera."""
    tabla = asign.pivot(index="cve_ent", columns="anio", values=metodo).sort_index()
    prob = asign.pivot(index="cve_ent", columns="anio",
                       values=f"{metodo}_prob").loc[tabla.index]
    nombres = asign.drop_duplicates("cve_ent").set_index("cve_ent")["entidad"]
    anios = tabla.columns.tolist()
    img = np.ones((*tabla.shape, 3))
    for i in range(tabla.shape[0]):
        for j in range(tabla.shape[1]):
            base = np.array(to_rgb(km.color(int(tabla.iat[i, j]) - 1)))
            peso = (prob.iat[i, j] - 1 / k) / (1 - 1 / k)   # 1/k -> claro; 1 -> pleno
            img[i, j] = 1 - (1 - base) * (0.25 + 0.75 * np.clip(peso, 0, 1))
    fig, eje = plt.subplots(figsize=(0.38 * len(anios) + 4, 0.3 * len(tabla) + 1.8))
    eje.imshow(img, aspect="auto", interpolation="nearest")
    fi, co = np.where(prob.to_numpy() < UMBRAL_FRONTERA)
    eje.scatter(co, fi, s=6, color="black")
    eje.set_xticks(range(len(anios)), anios, rotation=90, fontsize=8)
    eje.set_yticks(range(len(tabla)), nombres.loc[tabla.index], fontsize=8)
    eje.set_xticks(np.arange(-0.5, len(anios)), minor=True)
    eje.set_yticks(np.arange(-0.5, len(tabla)), minor=True)
    eje.grid(which="minor", color="white", lw=0.8)
    eje.tick_params(which="minor", length=0)
    for lado in eje.spines.values():
        lado.set_visible(False)
    eje.set_xlabel("Año")
    eje.set_title(f"Cluster de cada estado por año y certeza de la asignación "
                  f"({km.NOMBRES_METODO[metodo]})", fontsize=11)
    manijas = km.leyenda(k) + [plt.Line2D([], [], ls="", marker="o", ms=3, color="black",
                                          label=f"Probabilidad < {UMBRAL_FRONTERA:.0%}")]
    eje.legend(handles=manijas, loc="upper left", bbox_to_anchor=(1.01, 1),
               frameon=False, fontsize=8)
    fig.text(0.01, 0.01, "Colores más claros = asignación menos segura.", fontsize=8)
    fig.tight_layout(rect=(0, 0.02, 1, 1))
    fig.savefig(carpeta / f"matriz_incertidumbre_{metodo}.png", dpi=200)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description="Mezclas gaussianas sobre observaciones estado-año.")
    p.add_argument("--panel", default="panel_analisis.csv")
    p.add_argument("--inicio", type=int, default=2000)
    p.add_argument("--fin", type=int, default=2024)
    p.add_argument("--kmin", type=int, default=2)
    p.add_argument("--kmax", type=int, default=8)
    p.add_argument("--k", type=int, default=None,
                   help="Fuerza este k en todos los métodos (se evalúan igual todos)")
    p.add_argument("--semillas", type=int, default=10,
                   help="Ajustes con distintas semillas para medir estabilidad")
    p.add_argument("--estandarizar", choices=["global", "por_anio"], default="global")
    p.add_argument("--conservar", nargs="*", default=[])
    p.add_argument("--excluir", nargs="*", default=[])
    p.add_argument("--incluir", nargs="*", default=[])
    p.add_argument("--kmeans", default="resultados_kmeans/asignaciones.csv",
                   help="Asignaciones de k-medias para comparar (si existe)")
    p.add_argument("--geojson", default="mexico_estados.geojson")
    p.add_argument("--salida", default="resultados_gmm")
    args = p.parse_args()

    salida = Path(args.salida)
    (salida / "graficas").mkdir(parents=True, exist_ok=True)

    # ------------------------------------------- preparación (igual que k-medias)
    panel = pd.read_csv(args.panel)
    excluir = (km.EXCLUIR_POR_DEFECTO | set(args.excluir)) - set(args.incluir)
    excluir = sorted(v for v in excluir if v in panel.columns)
    df, df_original, variables, log = km.preparar(panel, args.inicio, args.fin,
                                                  args.estandarizar, args.conservar, excluir)
    (salida / "preparacion.txt").write_text("\n".join(log), encoding="utf-8")
    log_vars = {l.split(":")[1].split("(")[0].strip() for l in log if l.startswith("log(1+x):")}
    print("\n".join(log))

    X = df[variables].to_numpy()
    estado_de_obs = df["cve_ent"].to_numpy()
    anio_de_obs = df["anio"].to_numpy()
    print(f"\nMatriz: {X.shape[0]} observaciones estado-año x {X.shape[1]} variables")

    # ------------------------------------------- evaluación y elección de k
    ks = list(range(args.kmin, args.kmax + 1))
    if args.k is not None and args.k not in ks:
        ks = sorted(set(ks) | {args.k})
    metricas, ajustes = evaluar(X, estado_de_obs, ks, list(range(args.semillas)))
    metricas.round(4).to_csv(salida / "metricas_por_k.csv", index=False)
    elegidos = elegir_k(metricas, args.k)
    elegidos.to_csv(salida / "k_optimo.csv", index=False)
    print("\nk elegido por método:")
    print(elegidos.to_string(index=False))

    nombres_cve = dict(zip(df["cve_ent"], df["entidad"]))
    formas = km.cargar_geojson(Path(args.geojson), nombres_cve)

    # ------------------------------------------- resultados por método
    asign = df[["cve_ent", "entidad", "anio"]].copy()
    centros_largos, perfiles, importancias, prob_largo = [], [], [], []
    for _, fila in elegidos.iterrows():
        metodo, k = fila["metodo"], int(fila["k_optimo"])
        etiquetas, probs, medias, _ = ajustes[(metodo, k)]
        etiquetas, probs, medias = ordenar(etiquetas, probs, medias, anio_de_obs)
        asign[metodo] = etiquetas + 1
        asign[f"{metodo}_prob"] = probs.max(axis=1).round(4)
        for c in range(k):
            pl = df[["cve_ent", "entidad", "anio"]].copy()
            pl["metodo"], pl["cluster"], pl["probabilidad"] = metodo, c + 1, probs[:, c].round(4)
            prob_largo.append(pl)
        conteos = np.bincount(etiquetas, minlength=k).tolist()

        imp = km.importancia_variables(X, etiquetas, variables)
        imp.insert(0, "metodo", metodo)
        imp.insert(3, "etiqueta", imp["variable"].map(km.etiqueta))
        imp.insert(4, "transformada_log", imp["variable"].isin(log_vars))
        importancias.append(imp)

        for c in range(k):
            miembros = df_original[etiquetas == c]
            for j, v in enumerate(variables):
                centros_largos.append({"metodo": metodo, "cluster": c + 1, "n_obs": conteos[c],
                                       "n_estados": miembros["cve_ent"].nunique(),
                                       "variable": v, "valor_z": medias[c, j]})
                perfiles.append({"metodo": metodo, "cluster": c + 1, "variable": v,
                                 "etiqueta": km.etiqueta(v),
                                 "media_original": miembros[v].mean(),
                                 "mediana_original": miembros[v].median(),
                                 "n_con_dato": int(miembros[v].notna().sum())})

        graf = salida / "graficas"
        km.graficar_perfil(metodo, medias, conteos, variables, imp, graf, log_vars=log_vars)
        km.graficar_perfil(metodo, medias, conteos, variables, imp, graf,
                           top=min(10, len(variables)), log_vars=log_vars)
        km.graficar_matriz(metodo, asign, k, graf)
        graficar_matriz_incertidumbre(metodo, asign, k, graf)
        if formas:
            km.graficar_mapas(metodo, asign, k, formas, salida / "mapas_gmm" / metodo)

    asign.to_csv(salida / "asignaciones.csv", index=False)
    pd.concat(prob_largo).to_csv(salida / "probabilidades.csv", index=False)
    pd.DataFrame(centros_largos).to_csv(salida / "centroides.csv", index=False)
    pd.DataFrame(perfiles).to_csv(salida / "perfil_clusters.csv", index=False)
    pd.concat(importancias).round(4).to_csv(salida / "importancia_variables.csv", index=False)

    # ------------------------------------------- incertidumbre
    nombres = list(elegidos["metodo"])
    frontera, por_estado = [], []
    for m in nombres:
        f = asign.loc[asign[f"{m}_prob"] < UMBRAL_FRONTERA,
                      ["cve_ent", "entidad", "anio", m, f"{m}_prob"]].copy()
        f.columns = ["cve_ent", "entidad", "anio", "cluster", "prob_max"]
        f.insert(0, "metodo", m)
        frontera.append(f)
        e = (asign.groupby(["cve_ent", "entidad"])
             .agg(prob_promedio=(f"{m}_prob", "mean"),
                  anios_frontera=(f"{m}_prob", lambda s: int((s < UMBRAL_FRONTERA).sum())))
             .reset_index())
        e.insert(0, "metodo", m)
        por_estado.append(e)
    pd.concat(frontera).to_csv(salida / "estados_frontera.csv", index=False)
    pd.concat(por_estado).round(3).sort_values(["metodo", "prob_promedio"]) \
        .to_csv(salida / "incertidumbre_por_estado.csv", index=False)

    # ------------------------------------------- coincidencia entre métodos y con k-medias
    ari = pd.DataFrame(index=nombres, columns=nombres, dtype=float)
    for a, b in itertools.product(nombres, repeat=2):
        ari.loc[a, b] = adjusted_rand_score(asign[a], asign[b])
    ari.round(3).to_csv(salida / "ari_entre_metodos.csv")

    ruta_km = Path(args.kmeans)
    if ruta_km.exists():
        akm = pd.read_csv(ruta_km)
        m_km = [c for c in ("media_aritmetica", "mediana", "medoide") if c in akm.columns]
        mm = asign.merge(akm[["cve_ent", "anio"] + m_km], on=["cve_ent", "anio"],
                         suffixes=("", "_km"))
        comp = pd.DataFrame(index=nombres, columns=m_km, dtype=float)
        for a in nombres:
            for b in m_km:
                comp.loc[a, b] = adjusted_rand_score(mm[a], mm[b])
        comp.index.name = "mezcla_gaussiana"
        comp.round(3).to_csv(salida / "comparacion_kmeans.csv")
        print(f"\nCoincidencia con k-medias (ARI; {ruta_km}):")
        print(comp.round(2).to_string())
        print("(Compara solo contra una corrida de k-medias con la misma estandarización.)")

    graficar_metricas(metricas, salida / "graficas")

    print("\nCoincidencia entre métodos (ARI):")
    print(ari.round(2).to_string())
    print(f"\nResultados en {salida.resolve()}")


if __name__ == "__main__":
    main()
