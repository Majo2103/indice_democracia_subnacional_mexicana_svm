"""
graficas_contrapesos.py
-----------------------
Gráficas de las variables de contrapesos al gobernador construidas con
construir_contrapesos.py (panel_analisis_v3.csv).

Uso:
    python graficas_contrapesos.py --panel panel_analisis_v3.csv --salida graficas_contrapesos

Gráficas
1. contrapesos_municipios_tendencia.png
   Promedio de los 32 estados del % de municipios
   gobernados por el partido del gobernador y por su coalición.
2. contrapesos_municipios_mapa_calor.png
   % de municipios de la coalición del gobernador, estado por año.
3. contrapesos_partido_gobernador.png
   Partido del gobernador en cada estado y año; el punto blanco marca los
   años en que coincide con el partido del presidente.
4. contrapesos_alineacion_presidente.png
   Número de estados cuyo gobernador es del partido del presidente.
5. contrapesos_congreso_local.png   (solo si el panel ya trae la SLED)
   Promedio de escaños del partido del gobernador y número de estados con
   gobierno dividido.
"""

import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import ListedColormap
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

ANCHO = 6.3            # ancho de texto de una página carta con márgenes de 1 pulgada
GRIS = "#6b6b6b"
AZUL = "#2a6fb0"
NARANJA = "#d9822b"

# Colores convencionales de cada partido
COLORES_PARTIDO = {
    "pri": "#d7263d", "pan": "#1f4e9c", "prd": "#f2c14e", "morena": "#7a1f3d",
    "mc": "#f28c28", "pvem": "#3a9d5d", "pes": "#8e6bbf", "ind": "#9e9e9e",
}
NOMBRES_PARTIDO = {
    "pri": "PRI", "pan": "PAN", "prd": "PRD", "morena": "Morena", "mc": "MC",
    "pvem": "PVEM", "pes": "PES", "ind": "Independiente",
}


def estilo():
    plt.rcParams.update({
        "font.size": 9, "axes.titlesize": 9, "axes.labelsize": 9,
        "legend.fontsize": 8, "xtick.labelsize": 7, "ytick.labelsize": 7,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.titlelocation": "left", "legend.frameon": False,
        "savefig.dpi": 400, "savefig.bbox": "tight",
    })


def orden_estados(v, col):
    """Estados ordenados por el promedio de la variable (mayor arriba)."""
    return v.groupby("entidad")[col].mean().sort_values(ascending=False).index.tolist()


def fig_tendencia_municipios(v):
    g = v.groupby("anio")
    fig, ax = plt.subplots(figsize=(ANCHO - 1.0, 2.9))
    for col, color, etiqueta in [("pct_mun_coalicion_gob", NARANJA, "Coalición del gobernador"),
                                 ("pct_mun_partido_gob", AZUL, "Partido del gobernador")]:
        med = g[col].mean()
        ax.plot(med.index, med, color=color, lw=1.8, marker="o", ms=3)
        ax.text(med.index[-1] + 0.4, med.iloc[-1], etiqueta, color=color,
                va="center", fontsize=8)
    ax.set_xlim(1999.5, 2024.5)
    ax.set_ylim(0, 100)
    ax.set_xticks(range(2000, 2025, 3))
    ax.set_ylabel("Municipios (%)")
    ax.set_title("Entre 2016 y 2023 el partido del gobernador perdió ayuntamientos")
    return fig


def fig_mapa_calor_municipios(v, col="pct_mun_coalicion_gob"):
    estados = orden_estados(v, col)
    m = v.pivot(index="entidad", columns="anio", values=col).loc[estados]
    fig, ax = plt.subplots(figsize=(ANCHO - 0.3, 6.4))
    im = ax.imshow(m.values, aspect="auto", cmap="viridis", vmin=0, vmax=100,
                   interpolation="nearest")
    ax.set_yticks(range(len(estados)))
    ax.set_yticklabels(estados)
    anios = m.columns.tolist()
    ax.set_xticks(range(0, len(anios), 3))
    ax.set_xticklabels(anios[::3])
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(length=0)
    cb = fig.colorbar(im, ax=ax, fraction=0.035, pad=0.02)
    cb.set_label("Municipios de la coalición del gobernador (%)")
    cb.outline.set_visible(False)
    ax.set_title("Control de los ayuntamientos por la coalición del gobernador")
    return fig


def fig_partido_gobernador(v):
    partidos = [p for p in COLORES_PARTIDO if p in set(v.partido_gob.dropna())]
    codigo = {p: i for i, p in enumerate(partidos)}
    estados = sorted(v.entidad.unique())
    m = v.pivot(index="entidad", columns="anio", values="partido_gob").loc[estados]
    al = v.pivot(index="entidad", columns="anio", values="alineacion_gob_presidente").loc[estados]
    fig, ax = plt.subplots(figsize=(ANCHO, 6.6))
    cmap = ListedColormap([COLORES_PARTIDO[p] for p in partidos])
    ax.imshow(m.replace(codigo).astype(float).values, aspect="auto", cmap=cmap,
              vmin=-0.5, vmax=len(partidos) - 0.5, interpolation="nearest")
    filas, cols = np.where(al.values == 1)
    ax.scatter(cols, filas, s=7, marker="o", fc="white", ec="black", lw=0.5, zorder=3)
    ax.set_yticks(range(len(estados)))
    ax.set_yticklabels(estados)
    anios = m.columns.tolist()
    ax.set_xticks(range(0, len(anios), 3))
    ax.set_xticklabels(anios[::3])
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(length=0)
    manijas = [Patch(fc=COLORES_PARTIDO[p], label=NOMBRES_PARTIDO[p]) for p in partidos]
    manijas.append(Line2D([], [], ls="", marker="o", ms=3.5, mfc="white", mec="black", mew=0.5,
                          label="Mismo partido que el presidente"))
    ax.legend(handles=manijas, ncol=5, loc="upper left", bbox_to_anchor=(-0.02, -0.04),
              handlelength=1.2, columnspacing=1.0)
    ax.set_title("Partido del gobernador al 31 de diciembre")
    return fig


def fig_alineacion(v):
    n = v.groupby("anio").alineacion_gob_presidente.sum()
    pres = v.groupby("anio").partido_presidente.first()
    fig, ax = plt.subplots(figsize=(ANCHO, 2.6))
    ax.bar(n.index, n.values, color=[COLORES_PARTIDO[p] for p in pres], width=0.75)
    ax.set_xlim(1999.4, 2024.6)
    ax.set_ylim(0, 32)
    ax.set_xticks(range(2000, 2025, 3))
    ax.set_ylabel("Estados")
    manijas = [Patch(fc=COLORES_PARTIDO[p], label=("Presidente de Morena" if p == "morena"
                                                    else f"Presidente del {NOMBRES_PARTIDO[p]}"))
               for p in dict.fromkeys(pres)]
    ax.legend(handles=manijas, loc="upper left", ncol=3)
    ax.set_title("Estados cuyo gobernador es del partido del presidente")
    return fig


def fig_congreso_local(v):
    g = v.groupby("anio")
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(ANCHO, 2.6))
    med = g.pct_escanos_partido_gob.mean()
    a1.fill_between(med.index, g.pct_escanos_partido_gob.quantile(0.25),
                    g.pct_escanos_partido_gob.quantile(0.75), color=AZUL, alpha=0.15, lw=0)
    a1.plot(med.index, med, color=AZUL, lw=1.8, marker="o", ms=3)
    a1.axhline(50, color=GRIS, lw=0.7, ls="--")
    a1.set_ylim(0, 100)
    a1.set_ylabel("Escaños del partido del gobernador (%)")
    a1.set_title("Escaños del partido del gobernador")
    n = g.gobierno_dividido.sum()
    a2.bar(n.index, n.values, color=GRIS, width=0.75)
    a2.set_ylim(0, 32)
    a2.set_ylabel("Estados")
    a2.set_title("Estados con gobierno dividido")
    for a in (a1, a2):
        a.set_xticks(range(2000, 2025, 6))
    return fig


FIGURAS = {
    "contrapesos_municipios_tendencia.png": fig_tendencia_municipios,
    "contrapesos_municipios_mapa_calor.png": fig_mapa_calor_municipios,
    "contrapesos_partido_gobernador.png": fig_partido_gobernador,
    "contrapesos_alineacion_presidente.png": fig_alineacion,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", default="panel_analisis_v3.csv")
    ap.add_argument("--salida", default="graficas_contrapesos")
    a = ap.parse_args()
    estilo()
    v = pd.read_csv(a.panel)
    out = Path(a.salida)
    out.mkdir(parents=True, exist_ok=True)
    figuras = dict(FIGURAS)
    if "pct_escanos_partido_gob" in v:
        figuras["contrapesos_congreso_local.png"] = fig_congreso_local
    for nombre, f in figuras.items():
        fig = f(v)
        fig.savefig(out / nombre)
        plt.close(fig)
        print("guardada", out / nombre)


if __name__ == "__main__":
    main()
