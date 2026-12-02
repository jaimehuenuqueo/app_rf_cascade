"""
Simulador Interactivo de Cascada de RF para Front-End Receiver (FER) - Versión 7.1
Autor: Jaime | Libro: Fundamentos y Diseño de Sistemas de Guerra Electrónica / ESM

Mejoras v7.1:
1. Separación de componentes de protección/control en dos etapas distintas: 'Diodo Limitador' y 'Diodo PIN'.
2. Modelado físico de saturación propagada etapa por etapa (Psig Real y SNR Real).
3. Exportación CSV compatible con Excel en español (sep=';', decimal=',', utf-8-sig) e importación de CSV.
4. Claves dinámicas por plantilla en 'Añadir Etapa' y diagrama esquemático síncrono.
"""

import io
import re
import uuid
import qrcode
import streamlit as st
import numpy as np
import pandas as pd
import plotly.graph_objects as go

st.set_page_config(
    page_title="Simulador FER v7.1 - Jaime",
    page_icon="📡",
    layout="wide"
)

K_BOLTZMANN = 1.380649e-23  # J/K

PASSIVE_KEYWORDS = [
    "cable", "atenuador", "divisor", "divider", "filtro",
    "switch", "spdt", "sp3t", "sp4t", "diplexer", "triplexer",
    "diodo limitador", "diodo pin", "limitador"
]


def is_passive_component(comp_type: str, comp_name: str = "") -> bool:
    target = f"{comp_type} {comp_name}".lower()
    return any(k in target for k in PASSIVE_KEYWORDS)


def db_to_lin(val_db):
    return 10.0 ** (val_db / 10.0)


def lin_to_db(val_lin):
    return 10.0 * np.log10(np.maximum(val_lin, 1e-20))


def dbm_to_mw(val_dbm):
    return 10.0 ** (val_dbm / 10.0)


def mw_to_dbm(val_mw):
    return 10.0 * np.log10(np.maximum(val_mw, 1e-20))


def compute_noise_power_density_dbm_mhz(temp_kelvin):
    p_noise_w_per_hz = K_BOLTZMANN * temp_kelvin
    p_noise_mw_per_hz = p_noise_w_per_hz * 1e3
    p_noise_dbm_per_hz = 10.0 * np.log10(np.maximum(p_noise_mw_per_hz, 1e-30))
    return p_noise_dbm_per_hz + 60.0


def generate_qr_code_bytes(url: str):
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#1A365D", back_color="#FFFFFF").convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def parse_uploaded_csv(uploaded_file):
    """Lee un CSV exportado por el simulador (soporta ';' o ',' y decimales ',' o '.') y reconstruye las etapas."""
    raw_bytes = uploaded_file.getvalue()
    text = raw_bytes.decode("utf-8-sig", errors="replace")

    first_line = text.splitlines()[0] if text.splitlines() else ""
    sep = ";" if first_line.count(";") >= first_line.count(",") else ","
    decimal = "," if sep == ";" else "."

    df = pd.read_csv(io.StringIO(text), sep=sep, decimal=decimal)

    required_cols = {"Etapa", "Tipo", "G [dB]", "NF Etapa [dB]"}
    if not required_cols.issubset(set(df.columns)):
        raise ValueError(f"El CSV no contiene las columnas esperadas: {required_cols}")

    new_stages = []
    for _, row in df.iterrows():
        raw_name = str(row["Etapa"]).strip()
        clean_name = re.sub(r"^\d+\.\s*", "", raw_name)
        comp_type = str(row["Tipo"]).strip()
        pn = str(row["PN"]).strip() if "PN" in df.columns and pd.notna(row["PN"]) else "N/A"

        gain_db = float(row["G [dB]"])
        nf_db = float(row["NF Etapa [dB]"])
        op1 = float(row["OP1 [dBm]"]) if "OP1 [dBm]" in df.columns and pd.notna(row["OP1 [dBm]"]) else 30.0
        oip3 = float(row["OIP3 [dBm]"]) if "OIP3 [dBm]" in df.columns and pd.notna(row["OIP3 [dBm]"]) else 249.0
        oip2 = float(row["OIP2 [dBm]"]) if "OIP2 [dBm]" in df.columns and pd.notna(row["OIP2 [dBm]"]) else 249.0
        opmax = float(row["OPmax [dBm]"]) if "OPmax [dBm]" in df.columns and pd.notna(row["OPmax [dBm]"]) else 249.0

        if is_passive_component(comp_type, clean_name):
            gain_db = -abs(gain_db)
            nf_db = abs(gain_db)

        new_stages.append({
            "id": str(uuid.uuid4())[:8],
            "name": clean_name,
            "pn": pn,
            "type": comp_type,
            "gain_db": gain_db,
            "nf_db": nf_db,
            "op1db_dbm": op1,
            "oip3_dbm": oip3,
            "oip2_dbm": oip2,
            "opmax_dbm": opmax,
        })

    loaded_f_ghz = float(df["Frecuencia (GHz)"].iloc[0]) if "Frecuencia (GHz)" in df.columns and len(df) > 0 else None
    loaded_temp_k = float(df["Temp (K)"].iloc[0]) if "Temp (K)" in df.columns and len(df) > 0 else None

    return new_stages, loaded_f_ghz, loaded_temp_k


def compute_cascade_v4(stages, b_rf_mhz, b_video_mhz, snr_min_db, pin_rf_dbm, temp_kelvin, f_calc_ghz):
    if not stages:
        return pd.DataFrame(), {}

    n = len(stages)
    cum_gain_db = np.zeros(n)
    cum_nf_db = np.zeros(n)
    cum_iip3_dbm = np.zeros(n)
    cum_oip3_dbm = np.zeros(n)
    cum_iip2_dbm = np.zeros(n)
    cum_oip2_dbm = np.zeros(n)
    cum_ip1db_dbm = np.zeros(n)
    cum_op1db_dbm = np.zeros(n)

    sig_level_dbm = np.zeros(n)       # Respuesta teórica lineal (pequeña señal)
    sig_real_dbm = np.zeros(n)        # Respuesta física con saturación/limitación propagada
    noise_floor_dbm = np.zeros(n)
    snr_stage_db = np.zeros(n)        # SNR teórica lineal
    snr_real_db = np.zeros(n)         # SNR física con saturación propagada
    pmax_limited_dbm = np.zeros(n)
    is_saturated = [False] * n

    calc_ip1_list = np.zeros(n)
    calc_iip3_list = np.zeros(n)
    calc_iip2_list = np.zeros(n)

    kt0_dbm_mhz = compute_noise_power_density_dbm_mhz(temp_kelvin)

    g_lin_cum = 1.0
    f_lin_cum = 0.0
    inv_iip3_mw = 0.0
    inv_iip2_mw = 0.0
    inv_ip1db_mw = 0.0
    running_pmax_limited = 999.0
    current_sig_real = pin_rf_dbm

    for i, stg in enumerate(stages):
        g_i_db = float(stg["gain_db"])

        if is_passive_component(stg.get("type", ""), stg.get("name", "")):
            if g_i_db > 0:
                g_i_db = -abs(g_i_db)
                stg["gain_db"] = g_i_db
            nf_i_db = abs(g_i_db)
            stg["nf_db"] = nf_i_db
        else:
            nf_i_db = float(stg["nf_db"])

        op1_i_dbm = float(stg.get("op1db_dbm", 30.0))
        oip3_i_dbm = float(stg.get("oip3_dbm", 249.0))
        oip2_i_dbm = float(stg.get("oip2_dbm", 249.0))
        opmax_stage = float(stg.get("opmax_dbm", 249.0))

        ip1db_i_dbm = op1_i_dbm - g_i_db
        iip3_i_dbm = oip3_i_dbm - g_i_db
        iip2_i_dbm = oip2_i_dbm - g_i_db

        calc_ip1_list[i] = ip1db_i_dbm
        calc_iip3_list[i] = iip3_i_dbm
        calc_iip2_list[i] = iip2_i_dbm

        g_i_lin = db_to_lin(g_i_db)
        f_i_lin = db_to_lin(nf_i_db)
        iip3_i_mw = dbm_to_mw(iip3_i_dbm)
        iip2_i_mw = dbm_to_mw(iip2_i_dbm)
        ip1db_i_mw = dbm_to_mw(ip1db_i_dbm)

        if i == 0:
            g_lin_cum = g_i_lin
            f_lin_cum = f_i_lin
            inv_iip3_mw = 1.0 / iip3_i_mw
            inv_iip2_mw = 1.0 / iip2_i_mw
            inv_ip1db_mw = 1.0 / ip1db_i_mw
        else:
            f_lin_cum += (f_i_lin - 1.0) / g_lin_cum
            inv_iip3_mw += g_lin_cum / iip3_i_mw
            inv_iip2_mw += (g_lin_cum ** 2) / iip2_i_mw
            inv_ip1db_mw += g_lin_cum / ip1db_i_mw
            g_lin_cum *= g_i_lin

        cum_gain_db[i] = lin_to_db(g_lin_cum)
        cum_nf_db[i] = lin_to_db(f_lin_cum)
        cum_iip3_dbm[i] = mw_to_dbm(1.0 / inv_iip3_mw)
        cum_oip3_dbm[i] = cum_iip3_dbm[i] + cum_gain_db[i]
        cum_iip2_dbm[i] = mw_to_dbm(1.0 / inv_iip2_mw)
        cum_oip2_dbm[i] = cum_iip2_dbm[i] + cum_gain_db[i]
        cum_ip1db_dbm[i] = mw_to_dbm(1.0 / inv_ip1db_mw)
        cum_op1db_dbm[i] = cum_ip1db_dbm[i] + cum_gain_db[i]

        # 1. Señal lineal teórica (pequeña señal sin recorte)
        sig_level_dbm[i] = pin_rf_dbm + cum_gain_db[i]

        # 2. Propagación física de potencia con techo de salida por etapa
        p_out_unclipped = current_sig_real + g_i_db
        stage_ceiling = min(op1_i_dbm, opmax_stage) if opmax_stage < 200.0 else op1_i_dbm

        if p_out_unclipped >= stage_ceiling:
            is_saturated[i] = True
            current_sig_real = stage_ceiling
        else:
            current_sig_real = p_out_unclipped

        sig_real_dbm[i] = current_sig_real

        # Piso de ruido y SNR (teórica vs real)
        noise_floor_dbm[i] = kt0_dbm_mhz + 10.0 * np.log10(b_rf_mhz) + cum_nf_db[i] + cum_gain_db[i]
        snr_stage_db[i] = sig_level_dbm[i] - noise_floor_dbm[i]
        snr_real_db[i] = sig_real_dbm[i] - noise_floor_dbm[i]

        if opmax_stage < 200.0:
            running_pmax_limited = min(running_pmax_limited + g_i_db, opmax_stage)
        else:
            running_pmax_limited = running_pmax_limited + g_i_db
        pmax_limited_dbm[i] = min(running_pmax_limited, cum_op1db_dbm[i])

    total_nf = cum_nf_db[-1]
    total_gain = cum_gain_db[-1]
    total_iip3 = cum_iip3_dbm[-1]
    total_oip3 = cum_oip3_dbm[-1]
    total_iip2 = cum_iip2_dbm[-1]
    total_oip2 = cum_oip2_dbm[-1]
    total_ip1db = cum_ip1db_dbm[-1]
    total_op1db = cum_op1db_dbm[-1]

    mds_rf_dbm = kt0_dbm_mhz + 10.0 * np.log10(b_rf_mhz) + total_nf + snr_min_db

    # Ecuación Tsui/Lucas para TSS en receptores DLVA/detector
    term_inside = 2.5 * b_video_mhz + 4.0 * np.sqrt(np.maximum(2.0 * b_rf_mhz * b_video_mhz - (b_video_mhz ** 2), 1e-6))
    tss_video_dbm = kt0_dbm_mhz + total_nf + 10.0 * np.log10(np.maximum(term_inside, 1e-6))

    sfdr_db = (2.0 / 3.0) * (total_iip3 - (kt0_dbm_mhz + 10.0 * np.log10(b_rf_mhz) + total_nf))
    idr_db = total_ip1db - mds_rf_dbm

    df_results = pd.DataFrame({
        "Etapa": [f"{i + 1}. {s['name']}" for i, s in enumerate(stages)],
        "PN": [s.get("pn", "N/A") for s in stages],
        "Tipo": [s["type"] for s in stages],
        "Frecuencia (GHz)": [f_calc_ghz] * n,
        "Temp (K)": [temp_kelvin] * n,
        "G [dB]": [s["gain_db"] for s in stages],
        "NF Etapa [dB]": [s["nf_db"] for s in stages],
        "OP1 [dBm]": [s.get("op1db_dbm", 30.0) for s in stages],
        "OIP3 [dBm]": [s.get("oip3_dbm", 249.0) for s in stages],
        "OIP2 [dBm]": [s.get("oip2_dbm", 249.0) for s in stages],
        "OPmax [dBm]": [s.get("opmax_dbm", 249.0) for s in stages],
        "IP1dB Entrada [dBm]": np.round(calc_ip1_list, 2),
        "IIP3 Entrada [dBm]": np.round(calc_iip3_list, 2),
        "IIP2 Entrada [dBm]": np.round(calc_iip2_list, 2),
        "Gain Acum [dB]": np.round(cum_gain_db, 2),
        "NF Acum Friis [dB]": np.round(cum_nf_db, 2),
        "OP1 Acum [dBm]": np.round(cum_op1db_dbm, 2),
        "OIP3 Acum [dBm]": np.round(cum_oip3_dbm, 2),
        "OIP2 Acum [dBm]": np.round(cum_oip2_dbm, 2),
        "Psig Lineal [dBm]": np.round(sig_level_dbm, 2),
        "Psig Real (Sat) [dBm]": np.round(sig_real_dbm, 2),
        "Pnoise [dBm]": np.round(noise_floor_dbm, 2),
        "SNR Lineal [dB]": np.round(snr_stage_db, 2),
        "SNR Real (Sat) [dB]": np.round(snr_real_db, 2),
        "PMaxLimited [dBm]": np.round(pmax_limited_dbm, 2),
        "Estado": ["⚠️ SATURADO" if sat else "✅ Lineal" for sat in is_saturated]
    })

    summary = {
        "f_calc_ghz": f_calc_ghz,
        "temp_kelvin": temp_kelvin,
        "total_gain_db": total_gain,
        "total_nf_db": total_nf,
        "total_ip1db_dbm": total_ip1db,
        "total_op1db_dbm": total_op1db,
        "total_iip3_dbm": total_iip3,
        "total_oip3_dbm": total_oip3,
        "total_iip2_dbm": total_iip2,
        "total_oip2_dbm": total_oip2,
        "mds_rf_dbm": mds_rf_dbm,
        "tss_video_dbm": tss_video_dbm,
        "sfdr_db": sfdr_db,
        "idr_db": idr_db,
        "cum_gain_db": cum_gain_db,
        "cum_nf_db": cum_nf_db,
        "cum_op1db_dbm": cum_op1db_dbm,
        "cum_oip3_dbm": cum_oip3_dbm,
        "cum_oip2_dbm": cum_oip2_dbm,
        "sig_level_dbm": sig_level_dbm,
        "sig_real_dbm": sig_real_dbm,
        "noise_floor_dbm": noise_floor_dbm,
        "snr_stage_db": snr_stage_db,
        "snr_real_db": snr_real_db,
        "pmax_limited_dbm": pmax_limited_dbm,
        "calc_ip1_list": calc_ip1_list,
        "is_saturated": is_saturated,
    }

    return df_results, summary


def render_block_diagram_v4(stages, is_saturated, f_calc_ghz, temp_kelvin):
    if not stages:
        return

    cards = []
    for i, s in enumerate(stages):
        sat = is_saturated[i] if i < len(is_saturated) else False
        bg = "#4A1515" if sat else "#1A365D"
        border = "#E53E3E" if sat else "#3182CE"
        badge = "⚠️ SATURADO" if sat else "✅ Lineal"
        bcolor = "#FEB2B2" if sat else "#9AE6B4"

        stype = s["type"]
        pn_val = s.get("pn", "")
        pn_str = f"<div style='font-size:10px; color:#F6AD55; font-weight:bold;'>PN: {pn_val}</div>" if pn_val else ""
        icon = (
            "📡" if "antena" in stype.lower() else
            "🔄" if "converter" in stype.lower() else
            "🔀" if "plexer" in stype.lower() or "divider" in stype.lower() or "divisor" in stype.lower() else
            "🛡️" if "limitador" in stype.lower() else
            "🎛️" if "diodo pin" in stype.lower() or "switch" in stype.lower() else
            "〰️" if "cable" in stype.lower() else "📦"
        )

        card_html = (
            f'<div style="display:inline-block; vertical-align:top; background:{bg}; '
            f'border:2px solid {border}; border-radius:8px; padding:10px 12px; min-width:145px; '
            f'text-align:center; box-shadow:0 4px 6px rgba(0,0,0,0.3); margin:0 4px;">'
            f'<div style="font-size:10px; color:#A0AEC0; font-weight:bold; text-transform:uppercase;">ETAPA {i + 1}</div>'
            f'<div style="font-size:13px; color:#FFFFFF; font-weight:bold; margin:3px 0;">{icon} {s["name"]}</div>'
            f'{pn_str}'
            f'<div style="font-size:10px; color:#CBD5E0; background:rgba(0,0,0,0.25); padding:2px 4px; border-radius:4px; margin-bottom:4px;">{s["type"]}</div>'
            f'<div style="font-size:11px; color:#90CDF4; font-family:monospace;">G:{s["gain_db"]:+.1f}dB | NF:{s["nf_db"]:.1f}dB</div>'
            f'<div style="font-size:10px; font-weight:bold; color:{bcolor}; margin-top:4px;">{badge}</div>'
            f'</div>'
        )
        cards.append(card_html)

    arrow_html = '<div style="display:inline-block; vertical-align:middle; color:#63B3ED; font-weight:bold; font-size:16px; margin:0 2px;">▶</div>'

    diagram_html = (
        '<div style="display:block; overflow-x:auto; white-space:nowrap; padding:15px; '
        'background:#1A202C; border-radius:10px; border:1px solid #2D3748; margin-bottom:20px;">'
        + arrow_html.join(cards) +
        arrow_html +
        '<div style="display:inline-block; vertical-align:top; background:#2D3748; border:1px solid #4A5568; '
        'border-radius:8px; padding:10px 14px; min-width:110px; text-align:center;">'
        '<div style="font-size:10px; color:#A0AEC0; font-weight:bold;">DESTINO</div>'
        '<div style="font-size:13px; color:#FFFFFF; font-weight:bold; margin-top:3px;">🎯 Salida FER</div>'
        f'<div style="font-size:10px; color:#90CDF4;">@{f_calc_ghz:.2f}GHz, {temp_kelvin:.1f}K</div>'
        '</div>'
        '</div>'
    )
    st.markdown(diagram_html, unsafe_allow_html=True)


def sync_stage_field(idx: int, field: str, widget_key: str, is_passive: bool = False):
    """Callback síncrono: actualiza st.session_state.stages antes de renderizar el diagrama."""
    val = st.session_state[widget_key]
    if field == "gain_db" and is_passive:
        val = float(val)
        if val > 0:
            val = -abs(val)
            st.session_state[widget_key] = val
            st.session_state["warn_passive_gain"] = True
        st.session_state.stages[idx]["gain_db"] = val
        st.session_state.stages[idx]["nf_db"] = abs(val)
        stg_id = st.session_state.stages[idx]["id"]
        st.session_state[f"nf_{stg_id}"] = abs(val)
    else:
        st.session_state.stages[idx][field] = val


def main():
    st.title("📡 Simulador de Cascada de RF - Front-End Receiver (FER) v7.1")
    st.caption("Autor: **Jaime Huenuqueo Salazar** | *Libro: Fundamentos y Diseño de Sistemas de Guerra Electrónica / ESM*")

    if "warn_passive_gain" not in st.session_state:
        st.session_state["warn_passive_gain"] = False
    if "f_calc_val" not in st.session_state:
        st.session_state["f_calc_val"] = 10.0
    if "temp_kelvin_val" not in st.session_state:
        st.session_state["temp_kelvin_val"] = 290.0

    # --- IMPORTAR / CARGAR CADENA CSV ---
    st.sidebar.header("📂 Cargar Cadena Guardada")
    uploaded_csv = st.sidebar.file_uploader(
        "Importar CSV de cascada:",
        type=["csv"],
        help="Carga un archivo CSV exportado previamente desde este simulador."
    )
    if uploaded_csv is not None:
        if st.sidebar.button("🔄 Aplicar CSV Cargado", use_container_width=True):
            try:
                imported_stages, imp_f, imp_t = parse_uploaded_csv(uploaded_csv)
                st.session_state.stages = imported_stages
                if imp_f is not None and 0.01 <= imp_f <= 110.0:
                    st.session_state["f_calc_val"] = imp_f
                if imp_t is not None and 1.0 <= imp_t <= 600.0:
                    st.session_state["temp_kelvin_val"] = imp_t
                st.sidebar.success(f"✅ {len(imported_stages)} etapas cargadas.")
                st.rerun()
            except Exception as e:
                st.sidebar.error(f"Error al leer CSV: {e}")

    st.sidebar.markdown("---")
    st.sidebar.header("🌐 Cobertura Espectral")
    col_f1, col_f2 = st.sidebar.columns(2)
    with col_f1:
        f_min_ghz = st.number_input("F_min (GHz)", min_value=0.01, max_value=100.0, value=2.0, step=0.5)
    with col_f2:
        f_max_ghz = st.number_input("F_max (GHz)", min_value=0.02, max_value=110.0, value=18.0, step=0.5)

    if f_max_ghz <= f_min_ghz:
        st.sidebar.error("F_max debe ser mayor a F_min")
        b_rf_mhz = 1000.0
    else:
        b_rf_ghz = f_max_ghz - f_min_ghz
        b_rf_mhz = b_rf_ghz * 1000.0
        st.sidebar.success(f"**B_RF:** {b_rf_mhz:,.0f} MHz ({b_rf_ghz:.2f} GHz)")

    st.sidebar.markdown("---")
    st.sidebar.header("⚙️ Parámetros de Operación")

    default_f_calc = float(min(max(st.session_state["f_calc_val"], f_min_ghz), f_max_ghz))
    col_op1, col_op2 = st.sidebar.columns(2)
    with col_op1:
        f_calc_ghz = st.number_input("Frecuencia f_calc (GHz)", min_value=float(f_min_ghz), max_value=float(f_max_ghz),
                                     value=default_f_calc, step=0.5, format="%.2f")
        st.session_state["f_calc_val"] = f_calc_ghz
    with col_op2:
        st.metric("Frecuencia (MHz)", f"{f_calc_ghz * 1000.0:,.0f} MHz")

    col_t1, col_t2 = st.sidebar.columns(2)
    with col_t1:
        temp_kelvin = st.number_input("Temperatura T (K)", min_value=1.0, max_value=600.0,
                                      value=float(st.session_state["temp_kelvin_val"]), step=5.0)
        st.session_state["temp_kelvin_val"] = temp_kelvin
    with col_t2:
        st.metric("Temp (°C)", f"{temp_kelvin - 273.15:+.1f} °C")

    kt_val = compute_noise_power_density_dbm_mhz(temp_kelvin)
    st.sidebar.caption(f"Densidad k*T: **{kt_val:.2f} dBm/MHz** (a {temp_kelvin:.1f} K)")

    b_video_mhz = st.sidebar.number_input("Ancho Banda Video, B_v (MHz)", min_value=0.1, max_value=200.0, value=10.0,
                                          step=1.0, help="Ancho de banda post-detección de envolvente (DLVA)")
    snr_min_db = st.sidebar.number_input("SNR mínimo de detección (dB)", min_value=0.0, max_value=30.0, value=12.0,
                                         step=0.5)
    pin_rf_dbm = st.sidebar.number_input("Potencia Entrada Pin (dBm)", min_value=-130.0, max_value=30.0, value=-40.0,
                                         step=5.0)

    # Catálogo con separación explícita entre Diodo Limitador y Diodo PIN
    component_templates = {
        "Cable Coaxial RF": {"type": "Cable RF", "pn": "RG-142", "gain_db": -2.5, "nf_db": 2.5, "op1db_dbm": 45.0,
                             "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Atenuador Fijo/Variable": {"type": "Atenuador", "pn": "PE4302", "gain_db": -6.0, "nf_db": 6.0,
                                    "op1db_dbm": 35.0, "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Power Divider 1:2": {"type": "Divisor 1:2", "pn": "PE2000", "gain_db": -3.5, "nf_db": 3.5, "op1db_dbm": 40.0,
                              "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Power Divider 1:4": {"type": "Divisor 1:4", "pn": "PE2002", "gain_db": -7.0, "nf_db": 7.0, "op1db_dbm": 40.0,
                              "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Conmutador SPDT": {"type": "Switch SPDT", "pn": "PE42420", "gain_db": -1.2, "nf_db": 1.2, "op1db_dbm": 30.0,
                            "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Conmutador SP3T": {"type": "Switch SP3T", "pn": "HMC245A", "gain_db": -1.6, "nf_db": 1.6, "op1db_dbm": 28.0,
                            "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Conmutador SP4T": {"type": "Switch SP4T", "pn": "PE42441", "gain_db": -2.0, "nf_db": 2.0, "op1db_dbm": 27.0,
                            "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Diplexer (Multiplexor 2 Vías)": {"type": "Diplexer", "pn": "DPX-2000", "gain_db": -1.5, "nf_db": 1.5,
                                          "op1db_dbm": 40.0, "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Triplexer (Multiplexor 3 Vías)": {"type": "Triplexer", "pn": "TPX-3000", "gain_db": -2.2, "nf_db": 2.2,
                                           "op1db_dbm": 40.0, "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Filtro Preselector": {"type": "Filtro", "pn": "BPF-0218", "gain_db": -2.0, "nf_db": 2.0, "op1db_dbm": 35.0,
                               "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Diodo Limitador": {"type": "Diodo Limitador", "pn": "LM-0218", "gain_db": -1.0, "nf_db": 1.0,
                            "op1db_dbm": 24.0, "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 15.0},
        "Diodo PIN": {"type": "Diodo PIN", "pn": "MA4P7104F", "gain_db": -1.2, "nf_db": 1.2,
                      "op1db_dbm": 33.0, "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Antena ESM (Espiral / Bocina)": {"type": "Antena", "pn": "ANT-ESM-01", "gain_db": 6.0, "nf_db": 0.0,
                                          "op1db_dbm": 50.0, "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
        "Amplificador LNA (GaN/GaAs)": {"type": "LNA", "pn": "CMD283C3", "gain_db": 20.0, "nf_db": 2.2,
                                        "op1db_dbm": 20.0, "oip3_dbm": 32.0, "oip2_dbm": 52.0, "opmax_dbm": 249.0},
        "Módulo Downconverter (Activo)": {"type": "Downconverter", "pn": "HMC7044-DC", "gain_db": 12.0, "nf_db": 6.5,
                                          "op1db_dbm": 7.0, "oip3_dbm": 17.0, "oip2_dbm": 37.0, "opmax_dbm": 10.0},
        "Módulo UpConverter": {"type": "UpConverter", "pn": "HMC7044-UC", "gain_db": 10.0, "nf_db": 7.0,
                               "op1db_dbm": 8.0, "oip3_dbm": 18.0, "oip2_dbm": 38.0, "opmax_dbm": 12.0},
    }

    # --- SECCIÓN AÑADIR ETAPA ---
    st.sidebar.markdown("---")
    st.sidebar.header("➕ Añadir Etapa")
    sel_template = st.sidebar.selectbox("Seleccionar Plantilla:", list(component_templates.keys()))
    t_vals = component_templates[sel_template]
    is_tmpl_passive = is_passive_component(t_vals["type"], sel_template)

    c_name = st.sidebar.text_input("Nombre de la Etapa:", value=sel_template, key=f"add_name_{sel_template}")
    c_pn = st.sidebar.text_input("Part Number (PN):", value=t_vals.get("pn", "N/A"), key=f"add_pn_{sel_template}")
    c_type = t_vals["type"]

    if is_tmpl_passive:
        st.sidebar.caption("ℹ️ *Pasivo: G debe ser <= 0 dB. La NF se autocalcula como |G|.*")
        raw_gain = st.sidebar.number_input(
            "Pérdida / Ganancia G (dB):",
            value=float(t_vals["gain_db"]),
            max_value=0.0,
            step=0.5,
            key=f"add_g_pas_{sel_template}"
        )
        if raw_gain > 0:
            raw_gain = -abs(raw_gain)
            st.sidebar.warning("⚠️ Valor forzado a negativo")
        c_gain = float(raw_gain)
        c_nf = abs(c_gain)
        st.sidebar.number_input(
            "Figura de Ruido NF (dB):",
            value=float(c_nf),
            disabled=True,
            key=f"add_nf_pas_{sel_template}_{c_nf}"
        )
    else:
        c_gain = float(st.sidebar.number_input(
            "Ganancia G (dB):",
            value=float(t_vals["gain_db"]),
            step=0.5,
            key=f"add_g_act_{sel_template}"
        ))
        c_nf = float(st.sidebar.number_input(
            "Figura de Ruido NF (dB):",
            value=float(t_vals["nf_db"]),
            min_value=0.0,
            step=0.5,
            key=f"add_nf_act_{sel_template}"
        ))

    c_op1 = float(st.sidebar.number_input("OP1dB de Salida (dBm):", value=float(t_vals["op1db_dbm"]), step=1.0, key=f"add_op1_{sel_template}"))
    c_oip3 = float(st.sidebar.number_input("OIP3 de Salida (dBm):", value=float(t_vals.get("oip3_dbm", 249.0)), step=1.0, key=f"add_oip3_{sel_template}"))
    c_oip2 = float(st.sidebar.number_input("OIP2 de Salida (dBm):", value=float(t_vals.get("oip2_dbm", 249.0)), step=1.0, key=f"add_oip2_{sel_template}"))
    c_opmax = float(st.sidebar.number_input("OPmax Límite (dBm):", value=float(t_vals.get("opmax_dbm", 249.0)), step=1.0, key=f"add_opmax_{sel_template}"))

    if st.sidebar.button("➕ Insertar Etapa en la Cadena", use_container_width=True):
        if "stages" not in st.session_state:
            st.session_state.stages = []
        st.session_state.stages.append({
            "id": str(uuid.uuid4())[:8],
            "name": c_name, "pn": c_pn, "type": c_type, "gain_db": c_gain, "nf_db": c_nf,
            "op1db_dbm": c_op1, "oip3_dbm": c_oip3, "oip2_dbm": c_oip2,
            "opmax_dbm": c_opmax
        })
        st.rerun()

    # Estado por defecto actualizado con Diodo Limitador
    if "stages" not in st.session_state:
        st.session_state.stages = [
            {"id": "s1", "name": "Antena Espiral ESM", "pn": "ANT-ESM-01", "type": "Antena", "gain_db": 6.0,
             "nf_db": 0.0, "op1db_dbm": 50.0, "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
            {"id": "s2", "name": "Cable Coaxial Entrada", "pn": "RG-142", "type": "Cable RF", "gain_db": -2.5,
             "nf_db": 2.5, "op1db_dbm": 45.0, "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
            {"id": "s3", "name": "Diodo Limitador", "pn": "LM-0218", "type": "Diodo Limitador", "gain_db": -1.0,
             "nf_db": 1.0, "op1db_dbm": 24.0, "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 15.0},
            {"id": "s4", "name": "LNA GaN Banda Ancha", "pn": "CMD283C3", "type": "LNA", "gain_db": 20.0, "nf_db": 2.2,
             "op1db_dbm": 20.0, "oip3_dbm": 32.0, "oip2_dbm": 52.0, "opmax_dbm": 249.0},
            {"id": "s5", "name": "Diplexer Sub-Bandas", "pn": "DPX-2000", "type": "Diplexer", "gain_db": -1.5,
             "nf_db": 1.5, "op1db_dbm": 40.0, "oip3_dbm": 249.0, "oip2_dbm": 249.0, "opmax_dbm": 249.0},
            {"id": "s6", "name": "Módulo Downconverter", "pn": "HMC7044-DC", "type": "Downconverter", "gain_db": 12.0,
             "nf_db": 6.5, "op1db_dbm": 7.0, "oip3_dbm": 17.0, "oip2_dbm": 37.0, "opmax_dbm": 10.0},
        ]
    else:
        for s in st.session_state.stages:
            if "id" not in s:
                s["id"] = str(uuid.uuid4())[:8]
            if "pn" not in s:
                s["pn"] = "N/A"

    # QR
    st.sidebar.markdown("---")
    st.sidebar.subheader("📱 Acceso Móvil / QR")
    app_url = "https://apprfcascade-e2yarkcbf6pohnlcedr5mx.streamlit.app/"
    try:
        qr_buf = generate_qr_code_bytes(app_url)
        st.sidebar.image(qr_buf, caption="Escanea para abrir el simulador", use_container_width=True)
        st.sidebar.markdown(f"[🔗 Enlace Directo]({app_url})")
    except Exception:
        st.sidebar.markdown(f"**URL:** {app_url}")

    # Cálculo y Diagrama Esquemático (siempre actualizado vía callbacks on_change)
    _, temp_summary = compute_cascade_v4(
        st.session_state.stages, b_rf_mhz, b_video_mhz, snr_min_db, pin_rf_dbm, temp_kelvin, f_calc_ghz
    )
    is_saturated_list = temp_summary.get("is_saturated", [False] * len(st.session_state.stages))

    st.subheader(f"🧩 Diagrama Esquemático de la Cadena [f_calc = {f_calc_ghz:.2f} GHz | T = {temp_kelvin:.1f} K]")
    render_block_diagram_v4(st.session_state.stages, is_saturated_list, f_calc_ghz, temp_kelvin)

    st.subheader("🔀 Reordenamiento y Configuración de Componentes")
    st.caption(
        "💡 **Reactividad Síncrona:** En componentes pasivas, al cambiar G la NF se actualiza en tiempo real (|G|) y la ganancia se fuerza a negativa.")

    col_w = [0.5, 2.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.5]
    h0, h1, h2, h3, h4, h5, h6, h7, h8, h9 = st.columns(col_w)
    h0.markdown("**#**")
    h1.markdown("**Nombre / PN**")
    h2.markdown("**G (dB)**")
    h3.markdown("**NF (dB)**")
    h4.markdown("**OP1 / IP1**")
    h5.markdown("**OIP3 / IIP3**")
    h6.markdown("**OIP2 / IIP2**")
    h7.markdown("**OPmax**")
    h8.markdown("**Tipo**")
    h9.markdown("**Mover / Quitar**")

    for i in range(len(st.session_state.stages)):
        stg = st.session_state.stages[i]
        stg_id = stg["id"]
        is_stg_passive = is_passive_component(stg.get("type", ""), stg.get("name", ""))

        if f"name_{stg_id}" not in st.session_state:
            st.session_state[f"name_{stg_id}"] = stg["name"]
        if f"pn_{stg_id}" not in st.session_state:
            st.session_state[f"pn_{stg_id}"] = stg.get("pn", "N/A")
        if f"g_{stg_id}" not in st.session_state:
            st.session_state[f"g_{stg_id}"] = float(stg["gain_db"])
        if f"nf_{stg_id}" not in st.session_state:
            st.session_state[f"nf_{stg_id}"] = float(stg["nf_db"])
        if f"op1_{stg_id}" not in st.session_state:
            st.session_state[f"op1_{stg_id}"] = float(stg.get("op1db_dbm", 30.0))
        if f"oip3_{stg_id}" not in st.session_state:
            st.session_state[f"oip3_{stg_id}"] = float(stg.get("oip3_dbm", 249.0))
        if f"oip2_{stg_id}" not in st.session_state:
            st.session_state[f"oip2_{stg_id}"] = float(stg.get("oip2_dbm", 249.0))
        if f"opmax_{stg_id}" not in st.session_state:
            st.session_state[f"opmax_{stg_id}"] = float(stg.get("opmax_dbm", 249.0))

        c0, c1, c2, c3, c4, c5, c6, c7, c8, c9 = st.columns(col_w)
        c0.markdown(f"**E{i + 1}**")

        c1.text_input(
            "Nombre", key=f"name_{stg_id}", label_visibility="collapsed",
            on_change=sync_stage_field, args=(i, "name", f"name_{stg_id}")
        )
        c1.text_input(
            "PN", key=f"pn_{stg_id}", label_visibility="collapsed",
            on_change=sync_stage_field, args=(i, "pn", f"pn_{stg_id}")
        )

        if is_stg_passive:
            st.session_state[f"nf_{stg_id}"] = float(abs(stg["gain_db"]))
            c2.number_input(
                "G", key=f"g_{stg_id}", label_visibility="collapsed",
                on_change=sync_stage_field, args=(i, "gain_db", f"g_{stg_id}", True)
            )
            c3.number_input("NF", key=f"nf_{stg_id}", disabled=True, label_visibility="collapsed")
        else:
            c2.number_input(
                "G", key=f"g_{stg_id}", label_visibility="collapsed",
                on_change=sync_stage_field, args=(i, "gain_db", f"g_{stg_id}", False)
            )
            c3.number_input(
                "NF", min_value=0.0, key=f"nf_{stg_id}", label_visibility="collapsed",
                on_change=sync_stage_field, args=(i, "nf_db", f"nf_{stg_id}", False)
            )

        c4.number_input(
            "OP1", key=f"op1_{stg_id}", label_visibility="collapsed",
            on_change=sync_stage_field, args=(i, "op1db_dbm", f"op1_{stg_id}")
        )
        calc_ip1_val = stg['op1db_dbm'] - stg['gain_db']
        c4.caption(f"IP1: {calc_ip1_val:+.1f}dBm")

        c5.number_input(
            "OIP3", key=f"oip3_{stg_id}", label_visibility="collapsed",
            on_change=sync_stage_field, args=(i, "oip3_dbm", f"oip3_{stg_id}")
        )
        calc_iip3_val = stg['oip3_dbm'] - stg['gain_db']
        c5.caption(f"IIP3: {calc_iip3_val:+.1f}dBm")

        c6.number_input(
            "OIP2", key=f"oip2_{stg_id}", label_visibility="collapsed",
            on_change=sync_stage_field, args=(i, "oip2_dbm", f"oip2_{stg_id}")
        )
        calc_iip2_val = stg['oip2_dbm'] - stg['gain_db']
        c6.caption(f"IIP2: {calc_iip2_val:+.1f}dBm")

        c7.number_input(
            "OPmax", key=f"opmax_{stg_id}", label_visibility="collapsed",
            on_change=sync_stage_field, args=(i, "opmax_dbm", f"opmax_{stg_id}")
        )

        tag_color = "#4FD1C5" if is_stg_passive else "#F6AD55"
        tag_label = "Pasivo" if is_stg_passive else "Activo"
        c8.markdown(f"<span style='font-size:11px;color:{tag_color}'>[{tag_label}]<br>{stg['type']}</span>",
                    unsafe_allow_html=True)

        btn_col1, btn_col2, btn_col3 = c9.columns(3)
        if i > 0:
            if btn_col1.button("⬅️", key=f"up_{stg_id}", help="Mover hacia Antena"):
                st.session_state.stages[i], st.session_state.stages[i - 1] = st.session_state.stages[i - 1], \
                    st.session_state.stages[i]
                st.rerun()
        if i < len(st.session_state.stages) - 1:
            if btn_col2.button("➡️", key=f"down_{stg_id}", help="Mover hacia Salida"):
                st.session_state.stages[i], st.session_state.stages[i + 1] = st.session_state.stages[i + 1], \
                    st.session_state.stages[i]
                st.rerun()
        if btn_col3.button("❌", key=f"del_{stg_id}", help="Eliminar etapa"):
            st.session_state.stages.pop(i)
            st.rerun()

    if st.session_state.get("warn_passive_gain", False):
        st.warning(
            "⚠️ **Aviso de signo:** En componentes pasivas la ganancia se forzó a negativa (-X.X dB) y la NF se actualizó síncronamente a |G|.")
        st.session_state["warn_passive_gain"] = False

    if st.button("🗑️ Vaciar Toda la Cadena"):
        st.session_state.stages = []
        st.rerun()

    if not st.session_state.stages:
        st.info("La cadena está vacía. Añade componentes para calcular.")
        return

    results_df, summary = compute_cascade_v4(
        st.session_state.stages, b_rf_mhz, b_video_mhz, snr_min_db, pin_rf_dbm, temp_kelvin, f_calc_ghz
    )

    st.markdown("---")
    st.subheader(f"📌 Métricas Clave [@ f_calc = {f_calc_ghz:.2f} GHz | T = {temp_kelvin:.1f} K]")

    if any(summary["is_saturated"]):
        sat_names = [results_df.loc[i, "Etapa"] for i, sat in enumerate(summary["is_saturated"]) if sat]
        pout_real_final = summary["sig_real_dbm"][-1]
        st.error(
            f"🚨 **¡SATURACIÓN / LIMITACIÓN DETECTADA!** Con Pin = {pin_rf_dbm} dBm entran en recorte: **{', '.join(sat_names)}**. "
            f"La potencia real de salida queda limitada en **{pout_real_final:.1f} dBm**."
        )
    else:
        st.success(f"✅ **Operación Lineal Verificada:** Sin compresión ni recorte para Pin = {pin_rf_dbm} dBm.")

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Frecuencia f_calc", f"{f_calc_ghz:.2f} GHz")
    m2.metric("Temperatura T", f"{temp_kelvin:.1f} K")
    m3.metric("Ganancia Total", f"{summary['total_gain_db']:.2f} dB")
    m4.metric("NF Friis Total", f"{summary['total_nf_db']:.2f} dB")
    m5.metric("I-P1dB Calc Acum", f"{summary['total_ip1db_dbm']:.1f} dBm")

    m6, m7, m8, m9, m10 = st.columns(5)
    m6.metric("O-P1dB Salida", f"{summary['total_op1db_dbm']:.1f} dBm")
    m7.metric("OIP3 Salida", f"{summary['total_oip3_dbm']:.1f} dBm")
    m8.metric("OIP2 Salida", f"{summary['total_oip2_dbm']:.1f} dBm")
    m9.metric("Sensibilidad MDS (RF)", f"{summary['mds_rf_dbm']:.1f} dBm", help="MDS para canal de RF superheterodino")
    m10.metric("TSS (Salida DLVA)", f"{summary['tss_video_dbm']:.1f} dBm",
               help="Sensibilidad de Señal Tangencial a la salida del diodo detector/DLVA")

    st.markdown("---")
    st.subheader("📈 Gráfica de Cascada con Parámetro Seleccionable")

    param_options = {
        "Psig": {"col": "Psig Lineal [dBm]", "y_label": "Nivel de Señal de RF (dBm)", "color": "#29B6F6", "unit": "dBm"},
        "Psig Real (Sat)": {"col": "Psig Real (Sat) [dBm]", "y_label": "Nivel de Señal Real con Saturación (dBm)", "color": "#00E676", "unit": "dBm"},
        "NF Friis": {"col": "NF Acum Friis [dB]", "y_label": "Figura de Ruido Acumulada Friis (dB)", "color": "#FF5252", "unit": "dB"},
        "NF Etapa": {"col": "NF Etapa [dB]", "y_label": "Figura de Ruido Nominal de la Etapa (dB)", "color": "#FF7A00", "unit": "dB"},
        "Gain": {"col": "Gain Acum [dB]", "y_label": "Ganancia Acumulada (dB)", "color": "#00E676", "unit": "dB"},
        "OIP2": {"col": "OIP2 Acum [dBm]", "y_label": "Punto de Intercepción OIP2 Acumulado (dBm)", "color": "#E040FB", "unit": "dBm"},
        "OIP3": {"col": "OIP3 Acum [dBm]", "y_label": "Punto de Intercepción OIP3 Acumulado (dBm)", "color": "#AB47BC", "unit": "dBm"},
        "Pnoise": {"col": "Pnoise [dBm]", "y_label": "Piso de Ruido Térmico Integrado (dBm)", "color": "#90A4AE", "unit": "dBm"},
        "SNR": {"col": "SNR Lineal [dB]", "y_label": "Relación Señal a Ruido SNR (dB)", "color": "#FFD600", "unit": "dB"},
        "SNR Real (Sat)": {"col": "SNR Real (Sat) [dB]", "y_label": "SNR Real con Saturación Propagada (dB)", "color": "#00E676", "unit": "dB"},
        "OP1db": {"col": "OP1 Acum [dBm]", "y_label": "Límite de Compresión OP1dB (dBm)", "color": "#FF9800", "unit": "dBm"},
        "PMaxLimited": {"col": "PMaxLimited [dBm]", "y_label": "Potencia Máxima Limitada (dBm)", "color": "#D50000", "unit": "dBm"}
    }

    col_sel1, col_sel2 = st.columns(2)
    with col_sel1:
        selected_param = st.selectbox("Selecciona el parámetro a graficar:", options=list(param_options.keys()),
                                      index=0)
    with col_sel2:
        param_info = param_options[selected_param]
        st.info(f"Visualizando: **{param_info['y_label']}** | @ **{f_calc_ghz:.2f} GHz, {temp_kelvin:.1f} K**")

    stage_names = [f"E{i + 1}: {s['name']}" for i, s in enumerate(st.session_state.stages)]
    y_values = results_df[param_info["col"]].values

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=stage_names, y=y_values, mode="lines+markers+text",
        name="Psig Lineal (Pequeña Señal)" if selected_param == "Psig" else selected_param,
        text=[f"{v:.1f} {param_info['unit']}" for v in y_values], textposition="top center",
        marker=dict(size=12, color=param_info["color"], line=dict(width=2, color="#FFFFFF")),
        line=dict(color=param_info["color"], width=3)
    ))

    if selected_param == "Psig":
        fig.add_trace(go.Scatter(
            x=stage_names, y=results_df["Psig Real (Sat) [dBm]"], mode="lines+markers+text",
            name="Psig Real (con Saturación)",
            text=[f"{v:.1f}" for v in results_df["Psig Real (Sat) [dBm]"]], textposition="bottom center",
            marker=dict(size=10, color="#00E676", symbol="diamond"),
            line=dict(color="#00E676", width=3)
        ))
        fig.add_trace(go.Scatter(
            x=stage_names, y=results_df["OP1 Acum [dBm]"], mode="lines+markers",
            name="Límite OP1dB Salida", line=dict(color="#FF9800", width=2, dash="dash")
        ))
        fig.add_trace(go.Scatter(
            x=stage_names, y=results_df["IP1dB Entrada [dBm]"], mode="lines+markers",
            name="Saturación IP1dB Entrada (Etapa)", line=dict(color="#E53E3E", width=2, dash="dot")
        ))
        fig.add_trace(go.Scatter(
            x=stage_names, y=results_df["Pnoise [dBm]"], mode="lines",
            name="Piso Ruido Pnoise", line=dict(color="#90A4AE", width=2, dash="dot")
        ))

    if selected_param == "SNR":
        fig.add_trace(go.Scatter(
            x=stage_names, y=results_df["SNR Real (Sat) [dB]"], mode="lines+markers",
            name="SNR Real (con Saturación)",
            marker=dict(size=9, color="#00E676", symbol="diamond"),
            line=dict(color="#00E676", width=3)
        ))

    if selected_param == "NF Friis":
        fig.add_trace(go.Scatter(
            x=stage_names, y=results_df["NF Etapa [dB]"], mode="lines+markers",
            name="NF Nominal Etapa", line=dict(color="#FFB300", width=2, dash="dash")
        ))

    fig.update_layout(
        title=f"Evolución de {param_info['y_label']} en la Cadena [f_calc = {f_calc_ghz:.2f} GHz | T = {temp_kelvin:.1f} K | Pin = {pin_rf_dbm} dBm]",
        xaxis_title="Etapas del Front-End Receiver",
        yaxis_title=param_info['y_label'],
        hovermode="x unified",
        template="plotly_dark",
        height=500,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    st.plotly_chart(fig, use_container_width=True)

    st.markdown("---")
    st.subheader(f"📑 Tabla Resumen de Etapas [@ f_calc = {f_calc_ghz:.2f} GHz | T = {temp_kelvin:.1f} K]")
    st.dataframe(results_df, use_container_width=True)

    # Exportación CSV compatible directamente con Excel en configuración regional en español (';' y ',')
    csv_data = results_df.to_csv(index=False, sep=';', decimal=',').encode('utf-8-sig')
    st.download_button(
        label=f"📥 Exportar Tabla Completa con PNs @ {f_calc_ghz:.2f}GHz & {temp_kelvin:.0f}K (CSV Excel)",
        data=csv_data,
        file_name=f"cascada_fer_{f_calc_ghz:.2f}GHz_{temp_kelvin:.0f}K.csv",
        mime="text/csv"
    )

    # --- SECCIÓN DE RESUMEN DE FÓRMULAS ---
    st.markdown("---")
    with st.expander("📚 Resumen de Fórmulas y Fundamentos Teóricos de Cascada"):
        st.markdown(r"""
        ### Ecuaciones y Fundamentos del Motor de Cálculo

        #### 1. Figura de Ruido Acumulada (Fórmula de Friis)
        La Figura de Ruido acumulada de $N$ etapas en cascada se calcula en escala lineal ($f = 10^{NF/10}$, $g = 10^{G/10}$):
        $$f_{\text{acum}} = f_1 + \frac{f_2 - 1}{g_1} + \frac{f_3 - 1}{g_1 \cdot g_2} + \dots + \frac{f_N - 1}{\prod_{k=1}^{N-1} g_k}$$
        $$NF_{\text{acum (dB)}} = 10 \log_{10}(f_{\text{acum}})$$

        *Nota en Pasivos:* Para componentes disipativas a $T_0 = 290\text{ K}$, $f_i = 1/g_i \implies NF_{i\text{ (dB)}} = -G_{i\text{ (dB)}} = |G_{i\text{ (dB)}}|$.

        #### 2. Parámetros de Linealidad Referidos a la Entrada (IP1dB, IIP3, IIP2)
        Cada componente $i$ con ganancia $G_i$ y parámetros de salida $OP_{1\text{dB},i}$, $OIP_{3,i}$, $OIP_{2,i}$ tiene equivalentes de entrada:
        $$IP_{1\text{dB}, i} = OP_{1\text{dB}, i} - G_i, \quad IIP_{3, i} = OIP_{3, i} - G_i, \quad IIP_{2, i} = OIP_{2, i} - G_i$$

        La degradación en cascada de los puntos de intercepción se evalúa sumando las potencias de intermodulación:
        $$\frac{1}{iip_{3,\text{acum (mW)}}} = \sum_{i=1}^N \frac{g_{\text{acum, prev}, i}}{iip_{3, i (\text{mW})}}$$
        $$\frac{1}{iip_{2,\text{acum (mW)}}} = \sum_{i=1}^N \frac{g_{\text{acum, prev}, i}^2}{iip_{2, i (\text{mW})}}$$
        $$OIP_{3,\text{acum}} = IIP_{3,\text{acum}} + G_{\text{total}}, \quad OIP_{2,\text{acum}} = IIP_{2,\text{acum}} + G_{\text{total}}$$

        #### 3. Propagación de Saturación y Limitación de Potencia
        Para señales de gran amplitud, la potencia efectiva a la salida de cada etapa $i$ queda acotada por su techo físico ($P_{\text{techo}, i} = \min(OP_{1\text{dB}, i}, OP_{\text{max}, i})$):
        $$P_{\text{real}, i} = \min\left(P_{\text{real}, i-1} + G_i,\; P_{\text{techo}, i}\right)$$
        De esta forma, una etapa saturada o limitada fija el nivel máximo de entrada para las etapas subsiguientes.

        #### 4. Sensibilidad del Receptor
        * **MDS (Minimum Detectable Signal) en Canal RF Superheterodino:**
          $$MDS_{\text{dBm}} = (k T_0)_{\text{dBm/MHz}} + 10 \log_{10}(B_{\text{RF (MHz)}}) + NF_{\text{acum (dB)}} + SNR_{\text{min (dB)}}$$

        * **TSS (Tangential Signal Sensitivity) a la salida de Detector / DLVA (Fórmula Tsui / Lucas):**
          $$TSS_{\text{dBm}} = (k T_0)_{\text{dBm/MHz}} + NF_{\text{acum (dB)}} + 10 \log_{10} \left( 2.5 \cdot B_v + 4 \sqrt{2 B_{\text{RF}} B_v - B_v^2} \right)$$
          *(con $B_{\text{RF}}$ y $B_v$ en MHz).*

        #### 5. Rangos Dinámicos
        * **SFDR (Spurious-Free Dynamic Range):**
          $$SFDR_{\text{dB}} = \frac{2}{3} \left( IIP_{3,\text{acum (dBm)}} - P_{\text{noise, in (dBm)}} \right)$$
        * **IDR (Intermodulation Free / 1dB Dynamic Range):**
          $$IDR_{\text{dB}} = IP_{1\text{dB, acum (dBm)}} - MDS_{\text{dBm}}$$
        """)


if __name__ == "__main__":
    main()