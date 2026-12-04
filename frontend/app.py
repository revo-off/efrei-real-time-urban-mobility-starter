"""Tableau de bord Streamlit : supervision de la flotte Dott à Paris.

Toutes les données viennent de l'API FastAPI (module api_client) ; rien n'est codé en dur.
Lancement : streamlit run frontend/app.py  (variable API_URL pour pointer vers le backend).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

import pandas as pd
import pydeck as pdk
import streamlit as st

import api_client
import charts
import theme
from api_client import ApiError

st.set_page_config(page_title="Supervision flotte Dott – Paris", page_icon="🚲", layout="wide")

CACHE_TTL_SECONDS = 15  # inférieur au plus court intervalle d'actualisation automatique
STALE_INGESTION_SECONDS = 15 * 60  # au-delà : bandeau "données potentiellement périmées"
PARIS_CENTER = (48.8566, 2.3522)  # centre de la vue initiale de la carte
PERIODS = {"1 heure": 1, "6 heures": 6, "24 heures": 24, "7 jours": 168}
REFRESH_OPTIONS = {"30 secondes": 30, "1 minute": 60, "5 minutes": 300}
DEFAULTS = {
    "battery_range": (0.0, 100.0), "min_range": 0, "availability": "Tous",
    "vehicle_type": "Tous", "hide_stale": False, "period": "24 heures",
}


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def fetch(name: str, *args: Any) -> Any:
    """Appel mis en cache à court terme d'une fonction d'api_client."""
    return getattr(api_client, name)(*args)


# ---------------------------------------------------------------- état et callbacks
def reset_filters() -> None:
    for key, value in DEFAULTS.items():
        st.session_state[key] = value


def preset_critical() -> None:
    st.session_state["battery_range"] = (0.0, 19.9)  # batterie arrondie à 0,1 : < 20 % <=> <= 19,9


def show_api_error(error: ApiError) -> None:
    st.error(f"**{error.message}** (`{error.code}`)")
    st.caption("Vérifiez que le backend est démarré (`docker compose ps`) puis actualisez.")


def safe(section: Callable[..., None], *args: Any) -> None:
    """Une section en erreur n'empêche pas l'affichage des autres."""
    try:
        section(*args)
    except ApiError as error:
        if error.code == "no_data":
            st.info("Aucune donnée collectée pour le moment.")
        else:
            show_api_error(error)


def fmt(value: float | None, unit: str = "", digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}{unit}"


# ---------------------------------------------------------------- barre latérale
def sidebar() -> tuple[dict, int, int | None]:
    """Dessine les contrôles et retourne (filtres API, période en heures, rafraîchissement en s)."""
    for key, value in DEFAULTS.items():
        st.session_state.setdefault(key, value)

    with st.sidebar:
        st.header("Actualisation")
        st.button("🔄 Actualiser maintenant", on_click=st.cache_data.clear, width="stretch")
        auto = st.toggle("Actualisation automatique", value=True, key="auto_refresh")
        interval = st.selectbox("Intervalle", list(REFRESH_OPTIONS), index=1, disabled=not auto,
                                key="refresh_interval")

        st.header("Filtres")
        c1, c2 = st.columns(2)
        c1.button("🔴 Critiques", on_click=preset_critical, width="stretch",
                  help="Affiche uniquement les véhicules dont la batterie est inférieure à 20 %.")
        c2.button("↺ Réinitialiser", on_click=reset_filters, width="stretch")

        low, high = st.slider("Batterie (%)", 0.0, 100.0, step=0.1, key="battery_range")
        min_range = st.slider("Autonomie minimale (km)", 0, 150, key="min_range")
        availability = st.radio("Disponibilité", ["Tous", "Disponibles", "Non disponibles"],
                                key="availability", horizontal=True)
        try:
            types = [t["vehicle_type_id"] for t in fetch("get_vehicle_types") if t["vehicle_type_id"]]
        except ApiError:
            types = []
        if st.session_state["vehicle_type"] not in ["Tous", *types]:
            st.session_state["vehicle_type"] = "Tous"
        vehicle_type = st.selectbox("Type de véhicule", ["Tous", *types], key="vehicle_type")
        hide_stale = st.checkbox("Masquer les remontées périmées", key="hide_stale",
                                 help="Exclut les véhicules sans remontée récente (> 60 min).")

        st.header("Période")
        period = st.selectbox("Évolutions (historique)", list(PERIODS), key="period",
                              help="S'applique aux courbes d'évolution et à l'historique d'un véhicule.")
        st.caption("Les courbes d'évolution portent sur l'ensemble du parc : l'historique est "
                   "stocké sous forme agrégée et n'est pas filtrable.")

    filters = {
        "available": {"Tous": None, "Disponibles": True, "Non disponibles": False}[availability],
        "stale": False if hide_stale else None,
        "vehicle_type": None if vehicle_type == "Tous" else vehicle_type,
        # 0 et 100 = pas de borne : on garde ainsi les véhicules dont la batterie est inconnue.
        "min_battery": low if low > 0 else None,
        "max_battery": high if high < 100 else None,
        "min_range_km": min_range if min_range > 0 else None,
    }
    return filters, PERIODS[period], (REFRESH_OPTIONS[interval] if auto else None)


# ---------------------------------------------------------------- en-tête et KPI
def header(kpis: dict) -> None:
    snapshot = kpis["snapshot"]
    age = theme.age_seconds(snapshot["collected_at"])
    left, right = st.columns([3, 1])
    left.markdown(
        f"**Dernière ingestion :** {theme.format_paris(snapshot['collected_at'])} "
        f"({theme.humanize_age(age)}) · collecte `{snapshot['status']}`"
    )
    right.caption(f"Écran actualisé à {datetime.now(theme.PARIS).strftime('%H:%M:%S')}")
    if age is not None and age > STALE_INGESTION_SECONDS:
        st.warning("La dernière collecte est ancienne : les données affichées sont potentiellement "
                   "périmées. Vérifiez le service de collecte.")
    if snapshot["status"] == "partial":
        st.info("Collecte partielle : la météo était indisponible lors de la dernière ingestion.")


def kpi_cards(k: dict) -> None:
    total = k["vehicles_total"]
    row1, row2 = st.columns(4), st.columns(4)
    row1[0].metric("Véhicules", f"{total:,}".replace(",", " "))
    row1[1].metric("Disponibles", f"{k['vehicles_available']:,}".replace(",", " "),
                   help="Estimation : ni désactivé ni réservé. Pas une garantie commerciale.")
    row1[2].metric("Taux de disponibilité", fmt(k["availability_rate_pct"], " %"))
    row1[3].metric("Batterie moyenne", fmt(k["avg_battery_pct"], " %"))
    share = f"{100 * k['low_battery_count'] / total:.1f} % du parc" if total else None
    row2[0].metric("🔴 Critiques (< 20 %)", k["low_battery_count"], delta=share, delta_color="off", delta_arrow="off")
    row2[1].metric("Désactivés", k["vehicles_disabled"])
    row2[2].metric("Réservés", k["vehicles_reserved"])
    row2[3].metric("Autonomie moyenne", fmt(k["avg_range_km"], " km"))


# ---------------------------------------------------------------- fiche véhicule
def render_card(bike_id: str | None, hours: int, scope: str) -> None:
    """`scope` (onglet) rend les clés de widgets uniques : tous les onglets sont rendus à chaque exécution."""
    if not bike_id:
        st.info("Cliquez sur un véhicule (carte) ou sélectionnez une ligne (tableau) pour afficher sa fiche.")
        return
    try:
        v = fetch("get_vehicle", bike_id)
    except ApiError as error:
        if error.status == 404:
            st.warning(f"Aucun véhicule avec l'identifiant « {bike_id} ».")
        else:
            show_api_error(error)
        return

    category = theme.battery_category(v["battery_pct"])
    status = theme.vehicle_status(v)
    st.markdown(f"##### Fiche véhicule\n`{v['bike_id']}`")
    st.markdown(
        f"<span style='background:{theme.COLORS[category]};color:white;padding:2px 10px;"
        f"border-radius:12px;font-size:0.85em'>{theme.LABELS[category]}</span>",
        unsafe_allow_html=True,
    )
    m1, m2 = st.columns(2)
    m1.metric("Batterie", fmt(v["battery_pct"], " %", 0))
    m2.metric("Autonomie", fmt(v["range_km"], " km"))
    st.markdown(
        f"- **Statut :** {theme.STATUS_LABELS[status]}\n"
        f"- **Type :** {v['vehicle_type_id'] or '—'}\n"
        f"- **Dernière remontée :** {theme.format_paris(v['last_reported'])} "
        f"({theme.humanize_age(theme.age_seconds(v['last_reported']))})\n"
        f"- **Position :** {v['lat']:.5f}, {v['lon']:.5f}"
    )
    if v["is_stale"]:
        st.warning("Remontée ancienne : position et batterie potentiellement obsolètes.")
    try:
        points = fetch("get_vehicle_history", bike_id, hours)["points"]
        st.plotly_chart(charts.vehicle_history(points), width="stretch", key=f"history-{scope}-{bike_id}")
    except ApiError:
        st.caption("Historique indisponible pour le moment.")


def select_vehicle(candidate: str | None, memory_key: str) -> None:
    """Un clic n'écrase la sélection que s'il est nouveau (la sélection du widget persiste)."""
    if candidate and candidate != st.session_state.get(memory_key):
        st.session_state[memory_key] = candidate
        st.session_state["selected_bike"] = candidate


# ---------------------------------------------------------------- onglets
def picked_bike(event: Any) -> str | None:
    try:
        objects = event.selection.objects.get("vehicles") or []
        return objects[0].get("bike_id") if objects else None
    except (AttributeError, KeyError, IndexError, TypeError):
        return None


def map_tab(filters: dict, hours: int) -> None:
    geo = fetch("get_geojson", filters)
    rows = [{**f["properties"], "lon": f["geometry"]["coordinates"][0],
             "lat": f["geometry"]["coordinates"][1]} for f in geo["features"]]
    if not rows:
        st.info("Aucun véhicule ne correspond aux filtres.")
        return

    counts = {category: 0 for category in theme.COLORS}
    for r in rows:
        counts[theme.battery_category(r["battery_pct"])] += 1
    st.markdown(
        " &nbsp;&nbsp; ".join(
            f"<span style='color:{theme.COLORS[c]}'>●</span> {theme.LABELS[c]} : **{counts[c]}**"
            for c in ("critical", "low", "ok", "unknown") if counts[c] or c != "unknown"
        ) + f" &nbsp;&nbsp;·&nbsp;&nbsp; {len(rows)} véhicules affichés",
        unsafe_allow_html=True,
    )
    df = pd.DataFrame({
        "bike_id": [r["bike_id"] for r in rows], "lon": [r["lon"] for r in rows],
        "lat": [r["lat"] for r in rows],
        "color": [theme.battery_rgb(r["battery_pct"]) for r in rows],
        "battery_label": [fmt(r["battery_pct"], " %", 0) for r in rows],
        "range_label": [fmt(r["range_km"], " km") for r in rows],
        "status_label": [theme.STATUS_LABELS[theme.vehicle_status(r)] for r in rows],
    })
    layer = pdk.Layer(
        "ScatterplotLayer", data=df, id="vehicles", get_position="[lon, lat]",
        get_fill_color="color", get_radius=25, radius_min_pixels=3, radius_max_pixels=14,
        pickable=True, auto_highlight=True,
    )
    deck = pdk.Deck(
        layers=[layer], map_style="light",
        initial_view_state=pdk.ViewState(latitude=PARIS_CENTER[0], longitude=PARIS_CENTER[1], zoom=11.3),
        tooltip={"html": "<b>{bike_id}</b><br/>Batterie : {battery_label}<br/>"
                         "Autonomie : {range_label}<br/>{status_label}"},
    )
    map_col, card_col = st.columns([5, 2])
    with map_col:
        event = st.pydeck_chart(deck, on_select="rerun", selection_mode="single-object",
                                key="vehicle_map", height=580)
        select_vehicle(picked_bike(event), "last_map_pick")
    with card_col:
        st.text_input(
            "Rechercher un identifiant", key="bike_search", placeholder="Coller un identifiant",
            on_change=lambda: st.session_state.update(
                selected_bike=st.session_state["bike_search"].strip() or None),
        )
        render_card(st.session_state.get("selected_bike"), hours, "map")


def plot(fig: Any, key: str) -> None:
    st.plotly_chart(fig, width="stretch", key=key)


def charts_tab(filters: dict, hours: int) -> None:
    left, right = st.columns(2)
    with left:
        plot(charts.battery_distribution(fetch("get_battery_distribution", filters, 10)), "battery-dist")
    with right:
        plot(charts.range_distribution(fetch("get_range_distribution", filters, 10)), "range-dist")
    left, right = st.columns(2)
    with left:
        plot(charts.status_breakdown(fetch("get_status_breakdown", filters)), "status")
    with right:
        plot(charts.vehicle_types(fetch("get_vehicle_types", filters)), "types")

    st.subheader("Évolution dans le temps")
    try:
        points = fetch("get_kpi_timeseries", hours)["points"]
    except ApiError as error:
        st.warning(f"Historique indisponible : {error.message}")
        return
    if not points:
        st.info("Pas encore d'historique sur cette période.")
        return
    left, right = st.columns(2)
    with left:
        plot(charts.battery_evolution(points), "battery-evo")
    with right:
        plot(charts.critical_evolution(points), "critical-evo")
    plot(charts.availability_evolution(points), "available-evo")


def table_tab(filters: dict, hours: int) -> None:
    only_critical = st.toggle("Afficher uniquement les véhicules critiques (< 20 %)", key="only_critical")
    query = dict(filters)
    if only_critical:
        query["max_battery"] = min(query.get("max_battery") or 19.9, 19.9)
    data = fetch("list_vehicles", query, 1000)
    items = data["items"]
    if not items:
        st.info("Aucun véhicule ne correspond aux filtres.")
        return
    shown = f" (affichage des {len(items)} plus faibles batteries)" if data["total"] > len(items) else ""
    st.caption(f"{data['total']} véhicules{shown}, triés par batterie croissante.")

    df = pd.DataFrame({
        "Identifiant": [v["bike_id"] for v in items],
        "Niveau": [theme.LABELS[theme.battery_category(v["battery_pct"])] for v in items],
        "Batterie (%)": [v["battery_pct"] for v in items],
        "Autonomie (km)": [v["range_km"] for v in items],
        "Statut": [theme.STATUS_LABELS[theme.vehicle_status(v)] for v in items],
        "Type": [v["vehicle_type_id"] for v in items],
        "Dernière remontée": [theme.format_paris(v["last_reported"]) for v in items],
        "Latitude": [v["lat"] for v in items], "Longitude": [v["lon"] for v in items],
    })
    event = st.dataframe(
        df, hide_index=True, on_select="rerun", selection_mode="single-row", key="vehicle_table",
        column_config={
            "Batterie (%)": st.column_config.ProgressColumn(
                "Batterie (%)", min_value=0, max_value=100, format="%.0f %%"),
            "Autonomie (km)": st.column_config.NumberColumn("Autonomie (km)", format="%.1f"),
            "Latitude": st.column_config.NumberColumn("Latitude", format="%.5f"),
            "Longitude": st.column_config.NumberColumn("Longitude", format="%.5f"),
        },
    )
    try:
        rows = event.selection.rows
        select_vehicle(df["Identifiant"].iloc[rows[0]] if rows else None, "last_table_pick")
    except (AttributeError, IndexError):
        pass
    st.download_button("⬇ Exporter en CSV", df.to_csv(index=False).encode("utf-8"),
                       "vehicules.csv", "text/csv")
    render_card(st.session_state.get("selected_bike"), hours, "table")


# ---------------------------------------------------------------- page
def dashboard(filters: dict, hours: int) -> None:
    try:
        kpis = fetch("get_kpis", filters, theme.CRITICAL_PCT)
    except ApiError as error:
        if error.code == "no_data":
            st.info("Aucune collecte disponible pour le moment. Le pipeline n'a pas encore ingéré de données.")
        else:
            show_api_error(error)
        return

    header(kpis)
    kpi_cards(kpis)
    tab_map, tab_charts, tab_table = st.tabs(["🗺️ Carte", "📊 Graphiques", "📋 Liste des véhicules"])
    with tab_map:
        safe(map_tab, filters, hours)
    with tab_charts:
        safe(charts_tab, filters, hours)
    with tab_table:
        safe(table_tab, filters, hours)
    st.caption("« Disponible » = ni désactivé ni réservé : estimation à partir des indicateurs du flux "
               "Dott GBFS, pas une garantie de disponibilité commerciale. Météo : Open-Meteo.")


st.title("🚲 Supervision de la flotte Dott – Paris")
filters_, hours_, refresh_ = sidebar()
# run_every ne se règle qu'à la définition du fragment : on le recrée à chaque exécution du script.
st.fragment(run_every=f"{refresh_}s" if refresh_ else None)(dashboard)(filters_, hours_)
