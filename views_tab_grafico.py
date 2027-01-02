# =============================================================================
# views_tab_grafico.py — v2.8 (Fase 2: refactorización incremental)
# =============================================================================
# CAMBIOS vs v2.7:
#   [F2-5 fix3] Tracking de contexto por (atleta, prueba, bounds):
#     - t_intermedia: resetea a midpoint(t0, t_peak) al cambiar atleta,
#       prueba o bounds (antes solo usuario_id -> no reseteaba al cambiar
#       de prueba).
#     - zoom Micro (fechas): tracking ampliado incluyendo prueba, min_date,
#       max_date, default_start/end -> resetea a año actual al cambiar
#       prueba/atleta o bounds. Antes podía quedar "toda la carrera".
#     - zoom Micro (edad fallback): tracking ampliado idem.
#
# CAMBIOS vs v2.6:
#   [F2-5 fix2] Layout Opción B + t_intermedia en equipo:
#     - Individual Macro: 3 cols (h, t_int, vista) — sin cambios
#     - Individual Micro: 4 cols [1,1,1,1.3] (h, t_int, vista, zoom fecha/edad)
#     - Peek en session_state["graf_vista"] para decidir columnas antes de
#       renderizar el selectbox. Fallback defensivo a st.container() si
#       race entre peek y render (improbable).
#     - Equipo: 2 cols (h, t_int) — t_intermedia visible para paridad con
#       sidebar v2.2 original (no afecta team graph, es per-atleta).
#
# CAMBIOS vs v2.5:
#   [F2-5 fix] Ajustes de UX en sliders inline:
#     - t_intermedia: default = midpoint(t0, t_peak); reset al cambiar
#       atleta; validación contra t0 (evita quedar pegado al inicio).
#     - zoom Micro: default = año actual (01/01-31/12); tracking por
#       (usuario_id, tipo_vista) para resetear al cambiar atleta o
#       entrar a Micro.
#
# CAMBIOS vs v2.4:
#   [F2-5] @st.fragment en bloque gráfico + sliders inline:
#     - Sliders h, t_intermedia, vista+zoom movidos del sidebar a tab
#     - Nuevo @st.fragment _bloque_grafico_fragment() que envuelve:
#       * Sliders inline (3 cols: h, t_intermedia, vista + zoom condicional)
#       * Motor matemático (k, curva) recalculado con sliders
#       * Métricas, gráfico, tabla, export
#     - Live update: mover slider → fragment rerunea → gráfico se actualiza
#     - Session state keys: graf_h, graf_t_int, graf_vista,
#       graf_zoom_fechas, graf_zoom_edad
#     - Import añadido: get_usuario_por_id (zoom condicional)
#     - renderizar_tab_grafico ahora solo hace: extract + refs + load data
#       + llamada al fragment (fragment hace el render pesado)
#     - Sliders h y t_intermedia + vista/zoom gestionados con reset
#       automático si quedan fuera de bounds al cambiar atleta/prueba
#
# CAMBIOS vs v2.3:
#   [F2-1] Carga de historial y cálculo de PB movidos del sidebar al gráfico:
#     - Modo individual (no simulación): carga get_marcas_historicas() +
#       procesar_mejor_marca_historica() aquí.
#     - Antes: sidebar §7 hacía la carga + cálculo, y el gráfico recomputaba
#       el cálculo (redundante).
#     - Beneficio: modo equipo y simulación externa ya no cargan historial
#       individual innecesariamente; modo individual: 1 carga + 1 cálculo
#       (antes 2 cálculos).
#
# CAMBIOS vs v2.2:
#   [F2-11] Vectorización de calcular_puntos_wa en tabla inferior:
#     - .apply(lambda x: calcular_puntos_wa(x, wr)) → calcular_puntos_wa_vectorizado
#     - Import de calcular_puntos_wa_vectorizado añadido
#
# CAMBIOS vs v2.1:
#   [F2-47] Comentado import obtener_datos_hitos_atleta (C1)
#           (función comentada en formulas_lib_funciones.py)
#
# CAMBIOS vs v2.0:
#   43 - Reemplazo uniforme: use_container_width=True → width="stretch"
#
# CAMBIOS vs v1.0:
#   4.1 — Eliminada la triple llamada a get_marcas_referencia. Ahora UNA
#         sola query al inicio del render, reutilizada en todo el cuerpo.
#   4.2 — Fix N+1 en modo equipo: get_marcas_historicas_bulk reemplaza el
#         bucle `for atleta in lista: get_marcas_historicas(...)`.
#   4.3 — plt.close(fig) al final para evitar memory leak.
#   4.4 — Imports migrados a funciones get_* (con compatibilidad hacia atrás).
#   4.5 — calcular_puntos_wa ya no tiene @st.cache_data (era trivial).
#
# NO TOCADO (deliberadamente):
#   - Estructura visual de matplotlib (colores, posiciones, layouts)
#   - Firma renderizar_tab_grafico(datos_sidebar) — misma del contrato
#   - Lógica de proyección (resolver_k_individual, calcular_curva_atleta)
#   - Tabla inferior (matplotlib table)
#   - Bloque de exportación (CSV, PNG)
#
# PENDIENTE FASE 2:
#   [F2-5] Aplicar @st.fragment al bloque del gráfico.
# =============================================================================
import streamlit as st
import io
import pandas as pd
import numpy as np
import datetime
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
import matplotlib
matplotlib.use('Agg')

# 📦 IMPORTACIONES DE FUNCIONES LOCALES
from formulas_lib_funciones import (
    resolver_k_individual,
    calcular_curva_atleta,
    formatear_a_minutos,
    procesar_mejor_marca_historica,
    calcular_puntos_wa,
    calcular_puntos_wa_vectorizado,
    # [F2-47-COM] Comentado 2026-12-27 — función comentada en formulas_lib_funciones.py
    # obtener_datos_hitos_atleta,
    dibujar_lineas_referencia,
)

# 🚀 IMPORTACIÓN DESDE TU CAPA DE CACHÉ (v2.0)
from conections_supabase_cache import (
    get_marcas_referencia,
    get_marcas_historicas,
    get_marcas_historicas_bulk,
    get_marcas_equipo,
    get_hitos_atleta,
    get_usuario_por_id,  # [F2-5] para zoom condicional (Micro)
)

# =============================================================================
# [F2-5] FRAGMENT — Bloque gráfico (sliders + math + plot + tabla + export)
# =============================================================================
# Al mover un slider dentro del fragment, solo esta función rerunea.
# El sidebar no se toca. El graph se actualiza en vivo.
#
# Datos pre-computados en renderizar_tab_grafico (fuera del fragment):
# - df_procesado, atletas_filtrados, df_bulk: cargados de BD (cache)
# - ref_wr_data, m_wr: referencias de marcas_referencia
# - t0, T0, t_pb, T_pb: derivados de historial o simulador
#
# Variables del scope capturadas en cada llamada (args):
# - datos_sidebar: dict completo (para extraer más parámetros)
# =============================================================================
@st.fragment
def _bloque_grafico_fragment(
    datos_sidebar,
    df_procesado,
    atletas_filtrados,
    df_bulk,
    ref_wr_data,
    m_wr,
    t0, T0, t_pb, T_pb,
):
    # Extraer más cosas del dict
    modo_equipo = datos_sidebar.get("modo_equipo", False)
    simulacion_externa = datos_sidebar.get("simulacion_externa", False)
    titulo_grafico = datos_sidebar.get(
        "titulo_grafico", "Proyección de Rendimiento"
    )
    t_peak = float(datos_sidebar.get("t_peak", 23.0))
    T_target = float(datos_sidebar.get("T_target", 0.0))
    prueba = datos_sidebar.get(
        "prueba_seleccionada", datos_sidebar.get("titulo_grafico", "")
    )
    genero = datos_sidebar.get(
        "genero", datos_sidebar.get("genero_atleta", "M")
    )
    categoria = datos_sidebar.get(
        "categoria", datos_sidebar.get("categoria_atleta", "")
    )
    usuario_id = datos_sidebar.get("usuario_id", datos_sidebar.get("id", ""))
    es_preinfantil = "Preinfantil" in categoria
    m_ano = float(datos_sidebar.get("m_ano", 0.0) or 0.0)
    m_panam_b = float(datos_sidebar.get("m_panam_b", 0.0) or 0.0)
    m_panam_a = float(datos_sidebar.get("m_panam_a", 0.0) or 0.0)
    m_wa_b = float(datos_sidebar.get("m_wa_b", 0.0) or 0.0)
    m_wa_a = float(datos_sidebar.get("m_wa_a", 0.0) or 0.0)
    if not m_wr:
        m_wr = float(datos_sidebar.get("m_wr", 0.0) or 0.0)

    # =====================================================================
    # SLIDERS INLINE (antes en sidebar §10 y §9)
    # =====================================================================
    st.markdown("#### ⚙️ Ajustes de proyección")

    # h — siempre visible (afecta individual + equipo + simulación)
    if "graf_h" not in st.session_state:
        st.session_state["graf_h"] = 0.35

    # [F2-5 fix] Default t_intermedia = midpoint(t0, t_peak).
    # Además: reset por cambio de atleta + validación contra t0
    # (evita que quede pegado al inicio, superponiendo etiquetas).
    t0_f = float(t0) if t0 > 0 else 10.0
    t_peak_f = float(t_peak)
    default_t_int = round((t0_f + t_peak_f) / 2.0, 1)
    if default_t_int <= t0_f:
        default_t_int = round(min(t0_f + 1.0, t_peak_f), 1)

    # t_intermedia y vista — visibles en individual/simulación
    if not modo_equipo:
        # [F2-5 fix2 - Opción B] 3 cols en Macro (h, t_int, vista) /
        # 4 cols en Micro (h, t_int, vista, zoom en col4).
        # Peek en session_state["graf_vista"] para decidir columnas antes
        # de renderizar el selectbox (que vive en col_v).
        _vista_actual = st.session_state.get(
            "graf_vista", "Macro (Historial Completo)"
        )
        _es_micro = (_vista_actual == "Micro (Ventana Anual)")

        if _es_micro:
            col_h, col_t, col_v, col_z = st.columns([1, 1, 1, 1.3])
        else:
            col_h, col_t, col_v = st.columns(3)
            col_z = None

        with col_h:
            h = st.slider(
                "Factor de rapidez de deriva (h)",
                min_value=0.1,
                max_value=1.0,
                step=0.05,
                key="graf_h",
                help="Rapidez de la deriva post-PB. Mayor = curva desciende más rápido.",
            )
        with col_t:
            # [F2-5 fix3] Tracking por (atleta, prueba, t0, t_peak):
            # reset a default_t_int al cambiar de prueba o bounds.
            _tint_ctx = (
                usuario_id,
                prueba,
                round(t0_f, 2),
                round(t_peak_f, 2),
            )
            _tint_ctx_prev = st.session_state.get("graf_t_int_ctx")
            if (
                _tint_ctx_prev != _tint_ctx
                or "graf_t_int" not in st.session_state
            ):
                st.session_state["graf_t_int"] = default_t_int
                st.session_state["graf_t_int_ctx"] = _tint_ctx
            else:
                _cur = st.session_state["graf_t_int"]
                if _cur < t0_f + 0.2 or _cur > t_peak_f - 0.2:
                    st.session_state["graf_t_int"] = default_t_int
            t_intermedia = st.slider(
                "Edad intermedia a consultar",
                min_value=t0_f,
                max_value=t_peak_f,
                step=0.1,
                key="graf_t_int",
            )
        with col_v:
            tipo_vista = st.selectbox(
                "Enfoque del Gráfico",
                ["Macro (Historial Completo)", "Micro (Ventana Anual)"],
                key="graf_vista",
            )

        # Zoom condicional si vista == Micro
        edad_min_zoom = 10.0
        edad_max_zoom = 25.0
        if tipo_vista == "Micro (Ventana Anual)":
            # [F2-5 fix2 - Opción B] Zoom en col_z (col4) si _es_micro.
            # Fallback a container si col_z es None (race improbable entre
            # peek y render).
            _zoom_ctx = col_z if col_z is not None else st.container()
            with _zoom_ctx:
                user = get_usuario_por_id(usuario_id) if usuario_id else None
                if user and user.get("fecha_nacimiento"):
                    birth_date = datetime.date.fromisoformat(
                        str(user["fecha_nacimiento"])[:10]
                    )
                    min_date = birth_date + datetime.timedelta(
                        days=int(float(t0) * 365.25)
                    )
                    max_date = birth_date + datetime.timedelta(
                        days=int(float(t_peak) * 365.25)
                    )
                    año_actual = datetime.date.today().year
                    if año_actual < min_date.year:
                        año_actual = min_date.year
                    elif año_actual > max_date.year:
                        año_actual = max_date.year
                    default_start = max(min_date, datetime.date(año_actual, 1, 1))
                    default_end = min(max_date, datetime.date(año_actual, 12, 31))

                    # [F2-5 fix3] Tracking ampliado por (atleta, prueba, vista,
                    # bounds, default). Resetea a "año actual" al cambiar
                    # prueba/atleta o si cambiaron min/max/default.
                    _zoom_ctx = (
                        usuario_id,
                        prueba,
                        tipo_vista,
                        min_date.isoformat(),
                        max_date.isoformat(),
                        default_start.isoformat(),
                        default_end.isoformat(),
                    )
                    _zoom_ctx_prev = st.session_state.get("graf_zoom_ctx")
                    if (
                        _zoom_ctx_prev != _zoom_ctx
                        or "graf_zoom_fechas" not in st.session_state
                    ):
                        st.session_state["graf_zoom_fechas"] = (
                            default_start, default_end,
                        )
                        st.session_state["graf_zoom_ctx"] = _zoom_ctx
                    else:
                        _cur = st.session_state["graf_zoom_fechas"]
                        if not (
                            isinstance(_cur, tuple)
                            and len(_cur) == 2
                            and min_date <= _cur[0] <= _cur[1] <= max_date
                        ):
                            st.session_state["graf_zoom_fechas"] = (
                                default_start, default_end,
                            )

                    rango_fechas = st.slider(
                        "🔎 Rango de la Ventana (Fechas)",
                        min_value=min_date,
                        max_value=max_date,
                        step=datetime.timedelta(days=1),
                        format="DD/MM/YYYY",
                        key="graf_zoom_fechas",
                    )
                    edad_min_zoom = (rango_fechas[0] - birth_date).days / 365.25
                    edad_max_zoom = (rango_fechas[1] - birth_date).days / 365.25
                else:
                    limite_inf_abs = float(t0)
                    limite_sup_abs = float(t_peak)
                    rango_def_min = max(
                        limite_inf_abs, min(float(t_pb), limite_sup_abs)
                    )
                    rango_def_max = min(rango_def_min + 1.0, limite_sup_abs)

                    # [F2-5 fix3] Tracking ampliado para zoom fallback por edad.
                    _zoom_edad_ctx = (
                        usuario_id,
                        prueba,
                        tipo_vista,
                        round(limite_inf_abs, 2),
                        round(limite_sup_abs, 2),
                        round(rango_def_min, 2),
                        round(rango_def_max, 2),
                    )
                    _zoom_edad_ctx_prev = st.session_state.get(
                        "graf_zoom_edad_ctx"
                    )
                    if (
                        _zoom_edad_ctx_prev != _zoom_edad_ctx
                        or "graf_zoom_edad" not in st.session_state
                    ):
                        st.session_state["graf_zoom_edad"] = (
                            rango_def_min, rango_def_max,
                        )
                        st.session_state["graf_zoom_edad_ctx"] = _zoom_edad_ctx
                    else:
                        _cur = st.session_state["graf_zoom_edad"]
                        if not (
                            isinstance(_cur, tuple)
                            and len(_cur) == 2
                            and limite_inf_abs <= _cur[0] <= _cur[1] <= limite_sup_abs
                        ):
                            st.session_state["graf_zoom_edad"] = (
                                rango_def_min, rango_def_max,
                            )

                    edad_min_zoom, edad_max_zoom = st.slider(
                        "🔎 Rango de la Ventana (Edad)",
                        min_value=limite_inf_abs,
                        max_value=limite_sup_abs,
                        step=0.1,
                        format="%.2f años",
                        key="graf_zoom_edad",
                    )
    else:
        # [F2-5 fix] Equipo: h + t_intermedia visibles (paridad con sidebar
        # original v2.2 donde t_intermedia era visible siempre).
        # t_intermedia no afecta el gráfico de equipo (métrica per-atleta),
        # pero mantiene consistencia visual con modo Individual.
        col1, col2 = st.columns(2)
        with col1:
            h = st.slider(
                "Factor de rapidez de deriva (h)",
                min_value=0.1,
                max_value=1.0,
                step=0.05,
                key="graf_h",
                help="Rapidez de la deriva post-PB. Mayor = curva desciende más rápido.",
            )
        with col2:
            _tint_ctx = (
                usuario_id,
                prueba,
                round(t0_f, 2),
                round(t_peak_f, 2),
            )
            _tint_ctx_prev = st.session_state.get("graf_t_int_ctx")
            if (
                _tint_ctx_prev != _tint_ctx
                or "graf_t_int" not in st.session_state
            ):
                st.session_state["graf_t_int"] = default_t_int
                st.session_state["graf_t_int_ctx"] = _tint_ctx
            else:
                _cur = st.session_state["graf_t_int"]
                if _cur < t0_f + 0.2 or _cur > t_peak_f - 0.2:
                    st.session_state["graf_t_int"] = default_t_int
            t_intermedia = st.slider(
                "Edad intermedia a consultar",
                min_value=t0_f,
                max_value=t_peak_f,
                step=0.1,
                key="graf_t_int",
                help="No afecta el gráfico de equipo (métrica per-atleta).",
            )
        tipo_vista = "Macro (Historial Completo)"
        edad_min_zoom = 10.0
        edad_max_zoom = 25.0

    # =====================================================================
    # MOTOR MATEMÁTICO (individual)
    # =====================================================================
    if not modo_equipo:
        val_T0 = T0
        val_T_pb = T_pb
        k = resolver_k_individual(t0, T0, t_pb, T_pb, t_peak, T_target)
        if k is None:
            k = 1e6
        edades_curva = np.linspace(t0, t_peak, 300)
        tiempos_curva = calcular_curva_atleta(
            edades_curva, t0, T0, t_pb, T_pb, t_peak, T_target, k, h
        )
        T_intermedia_val = np.interp(t_intermedia, edades_curva, tiempos_curva)

    # =====================================================================
    # ENCABEZADOS Y MÉTRICAS
    # =====================================================================
    if simulacion_externa:
        st.warning(
            "⚠️ Modo Simulación Activo: Proyecciones basadas estrictamente "
            "en los parámetros ingresados."
        )
        st.subheader("Modo Simulación Externa (Proyección Aislada)")
    elif modo_equipo:
        st.subheader(f"Modo Equipo: {titulo_grafico}")
    else:
        st.subheader(f"Modo Individual - Vista {tipo_vista}: {titulo_grafico}")

    if not modo_equipo and T0 != 0.0 and T_pb != 0.0:
        D_principal = T_pb - T_target
        c1, c2, c3 = st.columns(3)
        with c1:
            st.metric(label="Factor de Ajuste (k)", value=f"{k:.4f}")
        with c2:
            st.metric(
                label="Margen de Deriva (D)",
                value=f"{formatear_a_minutos(D_principal)}",
            )
        with c3:
            st.metric(
                label=f"Proyección a los {t_intermedia} años",
                value=formatear_a_minutos(T_intermedia_val),
            )

    # =====================================================================
    # LIENZO Y DIBUJO
    # =====================================================================
    fig = plt.figure(figsize=(8.5, 11.0))
    ax = fig.add_axes([0.14, 0.58, 0.72, 0.33])
    formateador_eje_y = FuncFormatter(lambda x, pos: formatear_a_minutos(x))
    ax.yaxis.set_major_formatter(formateador_eje_y)

    df_global_marcas_reconstruido = []

    if modo_equipo:
        # --- MODO EQUIPO ---
        colores = plt.get_cmap("tab10", max(1, len(atletas_filtrados)))
        hay_datos_visibles = False
        linea_fisiologica_anotada = False
        todas_las_edades_0 = []
        todos_los_tiempos_colectivo = []
        datos_atletas_cargados = []

        for idx, atl in enumerate(atletas_filtrados):
            a_id = atl.get("usuario_id") or atl.get("id")
            a_nom = atl.get("nombre", f"Atleta {idx+1}")
            df_atl_m = df_bulk[df_bulk["usuario_id"] == a_id].copy()
            if df_atl_m.empty:
                continue
            df_atl_m = df_atl_m.rename(
                columns={"nota": "Evento / Fecha"}
            )[["Edad", "Tiempo", "Evento / Fecha"]].sort_values(
                by="Edad"
            ).reset_index(drop=True)
            if df_atl_m.empty:
                continue
            hay_datos_visibles = True
            todas_las_edades_0.append(float(df_atl_m.iloc[0]["Edad"]))
            todos_los_tiempos_colectivo.extend(df_atl_m["Tiempo"].tolist())
            datos_atletas_cargados.append(
                {"nom": a_nom, "df": df_atl_m, "color": colores(idx)}
            )
            df_export = df_atl_m.copy()
            df_export["Atleta"] = a_nom
            df_global_marcas_reconstruido.append(df_export)

        if hay_datos_visibles:
            edad_0_min_colectivo = min(todas_las_edades_0)
            lim_x_min = max(4.0, edad_0_min_colectivo - 0.5)
            lim_x_max = t_peak + 1.0
            ax.set_xlim(lim_x_min, lim_x_max)
            peor_tiempo = max(todos_los_tiempos_colectivo)
            mejor_tiempo = min(todos_los_tiempos_colectivo)
            lim_y_inferior = m_wr * 0.92 if m_wr else mejor_tiempo * 0.95
            lim_y_superior = peor_tiempo * 1.05
            ax.set_ylim(lim_y_inferior, lim_y_superior)

            for item in datos_atletas_cargados:
                df_atl_m = item["df"]
                color_curr = item["color"]
                a_nom = item["nom"]
                t0_i, T0_i, t_pb_i, T_pb_i = procesar_mejor_marca_historica(
                    df_atl_m
                )
                k_i = resolver_k_individual(
                    t0_i, T0_i, t_pb_i, T_pb_i, t_peak, T_target
                )
                if k_i is None:
                    k_i = 1e6
                edades_curva_i = np.linspace(t0_i, t_peak, 300)
                tiempos_curva_i = calcular_curva_atleta(
                    edades_curva_i, t0_i, T0_i, t_pb_i, T_pb_i,
                    t_peak, T_target, k_i, h
                )
                ax.plot(
                    edades_curva_i, tiempos_curva_i,
                    color="#7F8C8D", linestyle=":", linewidth=1.2,
                    label="Proyección" if not linea_fisiologica_anotada else ""
                )
                linea_fisiologica_anotada = True
                ax.plot(
                    df_atl_m["Edad"], df_atl_m["Tiempo"],
                    color=color_curr, linestyle="-", linewidth=1.5,
                    label=f"{a_nom}"
                )
                ax.scatter(
                    df_atl_m["Edad"], df_atl_m["Tiempo"],
                    color=color_curr, edgecolor="black", s=25,
                    linewidths=0.5, zorder=3
                )
                ax.scatter(
                    t_pb_i, T_pb_i, color=color_curr, marker="*",
                    edgecolor="black", s=80, linewidths=0.5, zorder=5
                )

            dibujar_lineas_referencia(
                ax, ref_wr_data, lim_x_min, lim_x_max, peor_tiempo
            )
            ax.set_title(
                f"Análisis Comparativo de Equipo - {titulo_grafico}",
                fontsize=12, pad=10
            )
            ax.set_xlabel("Edad del Atleta (Años)", fontsize=9.5)
            ax.set_ylabel("Tiempo de Carrera (Segundos)", fontsize=9.5)
            ax.grid(
                True, which="both", axis="both", linestyle=":",
                color="#CCD1D1", linewidth=0.5
            )
            ax.set_axisbelow(True)
            ax.legend(loc="upper right", fontsize=8, framealpha=0.8)
            st.pyplot(fig, width="stretch")
        else:
            st.info(
                f"Ninguno de los atletas seleccionados tiene marcas "
                f"registradas para: {prueba}."
            )
            plt.close(fig)
            return
    else:
        # --- MODO INDIVIDUAL O SIMULACIÓN ---
        todos_los_tiempos_ind = [T0, T_pb, T_target]
        if not simulacion_externa and len(df_procesado) > 0:
            todos_los_tiempos_ind.extend(df_procesado["Tiempo"].tolist())

        if tipo_vista == "Micro (Ventana Anual)":
            edades_ventana = np.linspace(edad_min_zoom, edad_max_zoom, 300)
            tiempos_curva_ventana = calcular_curva_atleta(
                edades_ventana, t0, T0, t_pb, T_pb, t_peak, T_target, k, h
            ).tolist()
            tiempos_reales_ventana = []
            if not simulacion_externa and len(df_procesado) > 0:
                for _, row in df_procesado.iterrows():
                    if edad_min_zoom <= row["Edad"] <= edad_max_zoom:
                        tiempos_reales_ventana.append(row["Tiempo"])
            todos_tiempos_v = tiempos_curva_ventana + tiempos_reales_ventana
            if todos_tiempos_v:
                t_min_v = min(todos_tiempos_v)
                t_max_v = max(todos_tiempos_v)
            else:
                t_min_v = min(tiempos_curva)
                t_max_v = max(tiempos_curva)
            margen_y = max(0.5, (t_max_v - t_min_v) * 0.15)
            lim_y_inferior = t_min_v - margen_y
            lim_y_superior = t_max_v + margen_y
            lim_x_min = edad_min_zoom
            lim_x_max = edad_max_zoom
        else:
            peor_tiempo_ind = max(todos_los_tiempos_ind)
            lim_y_inferior = (
                m_wr * 0.92 if m_wr > 0
                else min(todos_los_tiempos_ind) * 0.90
            )
            lim_y_superior = peor_tiempo_ind + (peor_tiempo_ind * 0.08)
            if len(df_procesado) > 0:
                min_edad_real = float(df_procesado["Edad"].min())
                lim_x_min = min(float(t0), min_edad_real) - 0.5
            else:
                lim_x_min = max(4.0, float(t0) - 0.5)
            lim_x_max = t_peak + 1.0

        ax.set_xlim(lim_x_min, lim_x_max)
        ax.set_ylim(lim_y_inferior, lim_y_superior)
        ax.set_autoscale_on(False)

        datos_tabla_micro = []
        if usuario_id and tipo_vista == "Micro (Ventana Anual)":
            datos_atleta = get_hitos_atleta(usuario_id)
            if datos_atleta:
                fecha_nac_str = st.session_state.get(
                    "nadador_seleccionado_fecha_nacimiento"
                )
                if not fecha_nac_str:
                    fecha_nac_str = datos_sidebar.get("fecha_nacimiento")
                if fecha_nac_str:
                    try:
                        fecha_nacimiento_real = datetime.date.fromisoformat(
                            str(fecha_nac_str)[:10]
                        )
                    except Exception:
                        fecha_nacimiento_real = None
                else:
                    fecha_nacimiento_real = None
                if fecha_nacimiento_real:
                    for hito in datos_atleta.get("hitos", []):
                        try:
                            comp_info = hito.get("catalogo_competencias")
                            if not comp_info:
                                continue
                            fecha_comp_str = (
                                comp_info.get("fecha_inicio")
                                or comp_info.get("fecha")
                            )
                            if not fecha_comp_str:
                                continue
                            if isinstance(fecha_comp_str, str):
                                fecha_evento_real = datetime.date.fromisoformat(
                                    fecha_comp_str[:10]
                                )
                            elif isinstance(
                                fecha_comp_str, (datetime.date, datetime.datetime)
                            ):
                                fecha_evento_real = (
                                    fecha_comp_str
                                    if isinstance(fecha_comp_str, datetime.date)
                                    else fecha_comp_str.date()
                                )
                            else:
                                continue
                            dias_de_vida = (
                                fecha_evento_real - fecha_nacimiento_real
                            ).days
                            edad_hito_calculada = dias_de_vida / 365.25
                            if lim_x_min <= edad_hito_calculada <= lim_x_max:
                                es_elegible = hito.get("elegible", True)
                                color_linea = (
                                    "#2ECC71" if es_elegible else "#E74C3C"
                                )
                                estilo_linea = "--" if es_elegible else ":"
                                ax.axvline(
                                    x=edad_hito_calculada, color=color_linea,
                                    linestyle=estilo_linea, linewidth=0.7,
                                    alpha=0.6, zorder=5
                                )
                                y_pos = lim_y_inferior + (
                                    (lim_y_superior - lim_y_inferior) * 0.03
                                )
                                nombre_evento = (
                                    comp_info.get("nombre_evento")
                                    or "Competencia"
                                )
                                nombre_corto = (
                                    nombre_evento[:18] + "..."
                                    if len(nombre_evento) > 18
                                    else nombre_evento
                                )
                                ax.text(
                                    x=edad_hito_calculada + 0.015,
                                    y=y_pos,
                                    s=f"{nombre_corto} "
                                      f"{fecha_evento_real.strftime('%d/%m/%Y')}",
                                    color=color_linea, fontsize=7.5,
                                    weight="light", rotation=90,
                                    va="bottom", ha="left", alpha=0.85, zorder=6
                                )
                                tiempo_proyectado_val = calcular_curva_atleta(
                                    [edad_hito_calculada], t0, T0, t_pb, T_pb,
                                    t_peak, T_target, k, h
                                )[0]
                                datos_tabla_micro.append({
                                    "Competencia / Evento": nombre_evento,
                                    "Fecha": fecha_evento_real.strftime('%d/%m/%Y'),
                                    "Edad": f"{edad_hito_calculada:.2f} a",
                                    "Marca Proyectada": (
                                        f"{formatear_a_minutos(tiempo_proyectado_val)} s"
                                    ),
                                })
                        except Exception:
                            pass
        if datos_tabla_micro:
            datos_tabla_micro.sort(
                key=lambda x: float(x["Edad"].replace(" a", "").strip())
            )

        ax.plot(
            edades_curva, tiempos_curva,
            color="#007A87", linewidth=1.8, label="Proyección Fisiológica"
        )
        if not simulacion_externa and len(df_procesado) > 0:
            ax.plot(
                df_procesado["Edad"], df_procesado["Tiempo"],
                color="#D55E00", linestyle="--", linewidth=1.0, alpha=0.6,
                label="Evolución Real (PBs)"
            )
            ax.scatter(
                df_procesado["Edad"], df_procesado["Tiempo"],
                color="#D55E00", edgecolor="black", s=25, linewidths=0.6,
                zorder=3
            )

        offset_y = (lim_y_superior - lim_y_inferior) * 0.025
        estilo_bbox = dict(
            boxstyle="round,pad=0.25", fc="#F8F9F9", ec="#BDC3C7",
            alpha=0.9, linewidth=0.5
        )

        if lim_x_min <= t0 <= lim_x_max and lim_y_inferior <= T0 <= lim_y_superior:
            ax.scatter(
                t0, T0, color="#7F8C8D", edgecolor="black", s=35,
                linewidths=0.6, zorder=4
            )
            ax.text(
                t0 + 0.1, T0,
                f"P. Start\n{t0:.2f}a\n{formatear_a_minutos(val_T0)}",
                fontsize=8, va="bottom", ha="left", bbox=estilo_bbox
            )
            ax.axvline(
                x=t0, color="#7F8C8D", linestyle=":", linewidth=0.7, alpha=0.5
            )
        if lim_x_min <= t_pb <= lim_x_max and lim_y_inferior <= T_pb <= lim_y_superior:
            ax.scatter(
                t_pb, T_pb, color="#F1C40F", marker="*", edgecolor="black",
                s=100, linewidths=0.6, zorder=5, label="PB Actual de Control"
            )
            ax.text(
                t_pb + 0.15, T_pb,
                f"PB Actual\n{t_pb:.2f}a\n{formatear_a_minutos(val_T_pb)}",
                fontsize=8, va="center", ha="left", bbox=estilo_bbox
            )
            ax.axvline(
                x=t_pb, color="red", linestyle="--", linewidth=0.7, alpha=0.4
            )
        if (
            lim_x_min <= t_intermedia <= lim_x_max
            and lim_y_inferior <= T_intermedia_val <= lim_y_superior
        ):
            ax.scatter(
                t_intermedia, T_intermedia_val, color="red", marker="o",
                s=30, zorder=5, label="Punto Consultado"
            )
            ax.text(
                t_intermedia, T_intermedia_val + offset_y,
                f"Consulta: {t_intermedia:.1f}a\n"
                f"{formatear_a_minutos(T_intermedia_val)}",
                fontsize=8, va="bottom", ha="center", bbox=estilo_bbox
            )
            ax.axvline(
                x=t_intermedia, color="red", linestyle=":",
                linewidth=0.7, alpha=0.4
            )
        if lim_x_min <= t_peak <= lim_x_max and lim_y_inferior <= T_target <= lim_y_superior:
            ax.scatter(
                t_peak, T_target, color="#2ECC71", marker="s",
                edgecolor="black", s=35, linewidths=0.6, zorder=4,
                label="Meta Peak"
            )
            ax.text(
                t_peak - 0.1, T_target,
                f"Meta Peak\n{t_peak:.2f}a\n{formatear_a_minutos(T_target)}",
                fontsize=8, va="bottom", ha="right", bbox=estilo_bbox
            )
            ax.axvline(
                x=t_peak, color="#2ECC71", linestyle=":", linewidth=0.7,
                alpha=0.5
            )

        if not es_preinfantil:
            dibujar_lineas_referencia(ax, ref_wr_data, lim_x_min, lim_x_max)

        if simulacion_externa:
            ax.set_title(
                f"Simulación de Escenarios - {titulo_grafico}",
                fontsize=12, pad=10
            )
        else:
            ax.set_title(
                f"Curva de Rendimiento Asintótica - {titulo_grafico}\n"
                f"Atleta: {st.session_state.nadador_seleccionado_nombre} | "
                f"Categoría: {st.session_state.nadador_seleccionado_categoria}",
                fontsize=12, pad=10
            )
        ax.set_xlabel("Edad del Atleta (Años)", fontsize=9.5)
        ax.set_ylabel("Tiempo de Carrera (Segundos)", fontsize=9.5)
        ax.grid(
            True, which="both", axis="both", linestyle=":",
            color="#CCD1D1", linewidth=0.5
        )
        ax.set_axisbelow(True)
        tamano_leyenda = 6.5 if tipo_vista == "Micro (Ventana Anual)" else 8
        ax.legend(loc="upper right", fontsize=tamano_leyenda, framealpha=0.8)

        # Tabla inferior
        df_table_render = None
        es_modo_micro_tabla = (tipo_vista == "Micro (Ventana Anual)")
        if es_modo_micro_tabla:
            if datos_tabla_micro:
                df_table_render = pd.DataFrame(datos_tabla_micro)
                anchos_columnas = [0.46, 0.18, 0.16, 0.20]
            else:
                df_table_render = pd.DataFrame([{
                    "Competencia / Evento": (
                        "No hay hitos o competencias en este rango de edad"
                    ),
                    "Fecha": "-",
                    "Edad": "-",
                    "Tiempo Prog.": "-",
                }])
                anchos_columnas = [0.52, 0.16, 0.16, 0.16]
        else:
            if not simulacion_externa and len(df_procesado) > 0:
                df_table_render = df_procesado[
                    ["Edad", "Tiempo", "Evento / Fecha"]
                ].copy()
                wr_referencia_real = m_wr
                if wr_referencia_real and wr_referencia_real > 0:
                    df_table_render["WA"] = calcular_puntos_wa_vectorizado(
                        df_table_render["Tiempo"].values,
                        wr_referencia_real,
                    )
                    df_table_render = df_table_render[
                        ["Edad", "Tiempo", "WA", "Evento / Fecha"]
                    ]
                    df_table_render["WA"] = df_table_render["WA"].map(
                        lambda x: f"{x} pts" if x > 0 else "-"
                    )
                else:
                    df_table_render["WA"] = "-"
                    df_table_render = df_table_render[
                        ["Edad", "Tiempo", "WA", "Evento / Fecha"]
                    ]
                df_table_render["Edad"] = df_table_render["Edad"].map(
                    lambda x: f"{x:.2f} a"
                )
                df_table_render["Tiempo"] = df_table_render["Tiempo"].apply(
                    formatear_a_minutos
                )
                anchos_columnas = [0.13, 0.13, 0.14, 0.60]
            else:
                df_table_render = pd.DataFrame([{
                    "Edad": "-",
                    "Tiempo": "-",
                    "WA": "-",
                    "Evento / Fecha": "Sin marcas históricas registradas",
                }])
                anchos_columnas = [0.13, 0.13, 0.14, 0.60]

        if df_table_render is not None and not df_table_render.empty:
            total_filas = len(df_table_render)
            limite_filas_por_bloque = 18

            def estilizar_tabla_nativo(instancia_tabla):
                instancia_tabla.auto_set_font_size(False)
                instancia_tabla.set_fontsize(8.5)
                instancia_tabla.scale(1.0, 1.3)
                for (row, col), cell in instancia_tabla.get_celld().items():
                    cell.set_linewidth(0.5)
                    cell.set_edgecolor('#E5E7EB')
                    if row == 0:
                        cell.set_text_props(color='black', weight='light')
                        cell.set_facecolor('#C0C0C0')
                    else:
                        cell.set_facecolor(
                            '#F8F9F9' if row % 2 == 0 else 'white'
                        )

            if total_filas <= limite_filas_por_bloque:
                ax_table = fig.add_axes([0.14, 0.054, 0.72, 0.48])
                ax_table.axis('off')
                mpl_table = ax_table.table(
                    cellText=df_table_render.values,
                    colLabels=df_table_render.columns,
                    cellLoc='center',
                    loc='upper center',
                    colWidths=anchos_columnas,
                )
                estilizar_tabla_nativo(mpl_table)
            else:
                if total_filas > 36:
                    df_table_render = df_table_render.iloc[:32]
                df_bloque_izq = df_table_render.iloc[:limite_filas_por_bloque]
                df_bloque_der = df_table_render.iloc[limite_filas_por_bloque:]
                anchos_doble = (
                    anchos_columnas if es_modo_micro_tabla
                    else [0.15, 0.15, 0.16, 0.54]
                )
                ax_table1 = fig.add_axes([0.14, 0.054, 0.34, 0.48])
                ax_table1.axis('off')
                mpl_table1 = ax_table1.table(
                    cellText=df_bloque_izq.values,
                    colLabels=df_bloque_izq.columns,
                    cellLoc='center',
                    loc='upper center',
                    colWidths=anchos_doble,
                )
                estilizar_tabla_nativo(mpl_table1)
                ax_table2 = fig.add_axes([0.52, 0.054, 0.34, 0.54])
                ax_table2.axis('off')
                mpl_table2 = ax_table2.table(
                    cellText=df_bloque_der.values,
                    colLabels=df_bloque_der.columns,
                    cellLoc='center',
                    loc='upper center',
                    colWidths=anchos_doble,
                )
                estilizar_tabla_nativo(mpl_table2)

        st.pyplot(fig, width="stretch")

    # =====================================================================
    # CENTRO DE EXPORTACIÓN (dentro del fragment)
    # =====================================================================
    st.markdown("---")
    st.markdown("### 🖨️ Centro de Exportación de Reportes y Gráficos")

    tiene_datos_export = (
        (not modo_equipo and len(df_procesado) > 0)
        or (modo_equipo and df_global_marcas_reconstruido)
    )

    if tiene_datos_export:
        if modo_equipo:
            export_df = pd.concat(
                df_global_marcas_reconstruido, ignore_index=True
            )
        else:
            export_df = df_procesado.copy()
            export_df["Atleta"] = st.session_state.nadador_seleccionado_nombre

        csv_data = export_df.to_csv(index=False).encode('utf-8')

        c1, c2, c3 = st.columns(3)
        with c1:
            st.download_button(
                label="⬇️ Descargar Datos Históricos (CSV)",
                data=csv_data,
                file_name=f"historial_{prueba}_{genero}_{categoria}.csv",
                mime="text/csv",
                help=(
                    "Exporta la base de datos de las marcas utilizadas para "
                    "generar este gráfico en formato CSV para Excel."
                ),
            )
        with c2:
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=300, bbox_inches='tight')
            buf.seek(0)
            nombre_archivo = (
                f"Grafico_Equipo_{prueba}_{categoria}.png"
                if modo_equipo
                else f"Grafico_{st.session_state.nadador_seleccionado_nombre}_{prueba}.png"
            )
            st.download_button(
                label="⬇️ Descargar Gráfico (Alta Resolución)",
                data=buf,
                file_name=nombre_archivo,
                mime="image/png",
                help=(
                    "Exporta el gráfico completo con la tabla y referencias "
                    "fisiológicas integradas en calidad lista para impresión."
                ),
            )
        with c3:
            st.button(
                label="📥 Generar Reporte PDF (En Desarrollo)",
                disabled=True,
                help=(
                    "Próximamente: Exportación de informe técnico detallado "
                    "con curvas asintóticas y variables de stress (TSB) incluidas."
                ),
            )
    else:
        st.info(
            "Opciones de exportación desactivadas: No se encontraron marcas "
            "reales para exportar en este modo."
        )

    plt.close(fig)

def renderizar_tab_grafico(datos_sidebar):
    """
    [F2-5] Renderiza tab Gráfico.
    Sliders graph-only (h, t_intermedia, vista+zoom) ahora inline en tab,
    gestionados por @st.fragment _bloque_grafico_fragment().
    renderizar_tab_grafico solo: extrae vars, refs, carga datos, llama fragment.
    """
    # =====================================================================
    # 1. EXTRACCIÓN DE VARIABLES Y CONTEXTO
    # =====================================================================
    modo_equipo = datos_sidebar.get("modo_equipo", False)
    simulacion_externa = datos_sidebar.get("simulacion_externa", False)
    # [F2-5] tipo_vista, factor_h, t_intermedia, edad_min_zoom, edad_max_zoom
    # → gestionados por sliders en el fragment.
    titulo_grafico = datos_sidebar.get(
        "titulo_grafico", "Proyección de Rendimiento"
    )
    t_peak = float(datos_sidebar.get("t_peak", 23.0))
    T_target = float(datos_sidebar.get("T_target", 0.0))

    prueba = datos_sidebar.get(
        "prueba_seleccionada", datos_sidebar.get("titulo_grafico", "")
    )
    genero = datos_sidebar.get(
        "genero", datos_sidebar.get("genero_atleta", "M")
    )
    categoria = datos_sidebar.get(
        "categoria", datos_sidebar.get("categoria_atleta", "")
    )
    usuario_id = datos_sidebar.get("usuario_id", datos_sidebar.get("id", ""))
    es_preinfantil = "Preinfantil" in categoria

    st.session_state.nadador_seleccionado_nombre = datos_sidebar.get(
        "nombre", "Atleta"
    )
    st.session_state.nadador_seleccionado_categoria = categoria
    st.session_state.nadador_seleccionado_id = usuario_id

    # =====================================================================
    # 2. EXTRACCIÓN DE REFERENCIAS
    # =====================================================================
    ref_wr_data = (
        get_marcas_referencia(prueba=prueba, genero=genero, categoria=categoria)
        or []
    )
    m_wr = 0.0
    if ref_wr_data and isinstance(ref_wr_data[0], dict):
        val_wr = ref_wr_data[0].get("m_wr")
        if val_wr is not None:
            try:
                m_wr = float(val_wr)
            except (ValueError, TypeError):
                m_wr = 0.0

    m_ano = float(datos_sidebar.get("m_ano", 0.0) or 0.0)
    m_panam_b = float(datos_sidebar.get("m_panam_b", 0.0) or 0.0)
    m_panam_a = float(datos_sidebar.get("m_panam_a", 0.0) or 0.0)
    m_wa_b = float(datos_sidebar.get("m_wa_b", 0.0) or 0.0)
    m_wa_a = float(datos_sidebar.get("m_wa_a", 0.0) or 0.0)
    if not m_wr:
        m_wr = float(datos_sidebar.get("m_wr", 0.0) or 0.0)

    # =====================================================================
    # 3. CARGA DE DATOS (checks + DB; fragment hace el render pesado)
    # =====================================================================
    df_procesado = pd.DataFrame()
    atletas_filtrados = []
    df_bulk = None
    t0, T0, t_pb, T_pb = 0.0, 0.0, 0.0, 0.0

    if modo_equipo:
        atletas_filtrados = datos_sidebar.get("lista_atletas_filtrados", [])
        if not atletas_filtrados:
            st.warning(
                "No se encontraron atletas activos con los criterios de "
                "segmentación elegidos."
            )
            return
        ids_tuple = tuple(
            a.get("usuario_id") or a.get("id")
            for a in atletas_filtrados
            if a.get("usuario_id") or a.get("id")
        )
        if not ids_tuple:
            st.warning("No hay atletas válidos con IDs para consultar.")
            return
        df_bulk = get_marcas_historicas_bulk(ids_tuple, prueba)
        if df_bulk.empty:
            st.info(
                f"Ninguno de los atletas seleccionados tiene marcas "
                f"registradas para: {prueba}."
            )
            return
        if "prueba" in df_bulk.columns:
            df_bulk = df_bulk[
                df_bulk["prueba"].astype(str).str.strip().str.lower()
                == prueba.strip().lower()
            ].copy()
        if df_bulk.empty:
            st.info(
                f"Ninguno de los atletas seleccionados tiene marcas "
                f"registradas para: {prueba}."
            )
            return
        df_bulk["Tiempo"] = pd.to_numeric(df_bulk["tiempo"], errors="coerce")
        df_bulk["Edad"] = pd.to_numeric(df_bulk["edad"], errors="coerce")
        df_bulk = df_bulk.dropna(subset=["Tiempo", "Edad"])
    else:
        if simulacion_externa:
            t0 = float(datos_sidebar.get("t0", 10.0))
            T0 = float(datos_sidebar.get("T0", 0.0))
            t_pb = float(datos_sidebar.get("t_pb", 12.0))
            T_pb = float(datos_sidebar.get("T_pb", 0.0))
            if T0 == 0.0 or T_pb == 0.0:
                st.info(
                    "Ingrese valores válidos en el simulador del panel "
                    "lateral (T0 y T_pb)."
                )
                return
        else:
            datos_hist = get_marcas_historicas(usuario_id, prueba)
            if not datos_hist:
                st.info(
                    "No hay marcas históricas registradas para este nadador "
                    "en la prueba seleccionada."
                )
                return
            df_procesado = pd.DataFrame(datos_hist).rename(
                columns={
                    "edad": "Edad",
                    "tiempo": "Tiempo",
                    "nota": "Evento / Fecha",
                }
            )
            t0, T0, t_pb, T_pb = procesar_mejor_marca_historica(df_procesado)

    # =====================================================================
    # 4. LLAMADA AL FRAGMENT (sliders + math + plot + tabla + export)
    # =====================================================================
    _bloque_grafico_fragment(
        datos_sidebar=datos_sidebar,
        df_procesado=df_procesado,
        atletas_filtrados=atletas_filtrados,
        df_bulk=df_bulk,
        ref_wr_data=ref_wr_data,
        m_wr=m_wr,
        t0=t0, T0=T0, t_pb=t_pb, T_pb=T_pb,
    )

# === FIN DEL ARCHIVO views_tab_grafico.py (v2.8) ===
