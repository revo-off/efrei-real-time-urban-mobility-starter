"""Construction des graphiques Plotly à partir des réponses de l'API (fonctions pures)."""
from __future__ import annotations

from typing import Any

import plotly.graph_objects as go

from theme import COLORS, PARIS, STATUS_COLORS, STATUS_LABELS, battery_category, parse_dt

HEIGHT = 330
LINE_COLOR = "#3E63DD"


def _base(fig: go.Figure, title: str, empty: bool = False) -> go.Figure:
    fig.update_layout(
        title=dict(text=title, font=dict(size=15)),
        height=HEIGHT, margin=dict(l=10, r=10, t=50, b=10), showlegend=False,
    )
    if empty:
        fig.add_annotation(text="Aucune donnée pour ces filtres", showarrow=False,
                           xref="paper", yref="paper", x=0.5, y=0.5, font=dict(size=14, color="#8B8D98"))
        fig.update_xaxes(visible=False)
        fig.update_yaxes(visible=False)
    return fig


def battery_distribution(data: dict) -> go.Figure:
    bins = data.get("bins", [])
    if not any(b["count"] for b in bins):
        return _base(go.Figure(), "Répartition des niveaux de batterie", empty=True)
    labels = [f"{b['from_pct']:.0f}–{b['to_pct']:.0f} %" for b in bins]
    # Couleur de chaque classe d'après son milieu : 0-20 rouge, 20-40 orange, 40+ vert.
    colors = [COLORS[battery_category((b["from_pct"] + b["to_pct"]) / 2)] for b in bins]
    fig = go.Figure(go.Bar(x=labels, y=[b["count"] for b in bins], marker_color=colors,
                           hovertemplate="%{x}<br>%{y} véhicules<extra></extra>"))
    fig.update_yaxes(title="Véhicules")
    fig.update_xaxes(title="Batterie")
    return _base(fig, "Répartition des niveaux de batterie")


def range_distribution(data: dict) -> go.Figure:
    bins = data.get("bins", [])
    if not any(b["count"] for b in bins):
        return _base(go.Figure(), "Distribution des autonomies", empty=True)
    labels = [f"{b['from_km']:.0f}–{b['to_km']:.0f} km" for b in bins]
    fig = go.Figure(go.Bar(x=labels, y=[b["count"] for b in bins], marker_color=LINE_COLOR,
                           hovertemplate="%{x}<br>%{y} véhicules<extra></extra>"))
    fig.update_yaxes(title="Véhicules")
    fig.update_xaxes(title="Autonomie estimée")
    return _base(fig, "Distribution des autonomies")


def status_breakdown(data: list[dict]) -> go.Figure:
    rows = [r for r in data if r["count"] > 0]
    if not rows:
        return _base(go.Figure(), "Répartition des statuts", empty=True)
    fig = go.Figure(go.Pie(
        labels=[STATUS_LABELS[r["status"]] for r in rows], values=[r["count"] for r in rows],
        marker=dict(colors=[STATUS_COLORS[r["status"]] for r in rows]), hole=0.5, sort=False,
        hovertemplate="%{label}<br>%{value} véhicules (%{percent})<extra></extra>",
    ))
    fig = _base(fig, "Répartition des statuts")
    fig.update_layout(showlegend=True)
    return fig


def vehicle_types(data: list[dict]) -> go.Figure:
    if not data:
        return _base(go.Figure(), "Véhicules par type", empty=True)
    fig = go.Figure(go.Bar(
        x=[r["vehicle_type_id"] or "inconnu" for r in data], y=[r["count"] for r in data],
        marker_color=LINE_COLOR, hovertemplate="%{x}<br>%{y} véhicules<extra></extra>",
    ))
    fig.update_yaxes(title="Véhicules")
    return _base(fig, "Véhicules par type")


def _timeseries(points: list[dict[str, Any]], field: str, title: str, ytitle: str,
                color: str = LINE_COLOR, yrange: tuple[float, float] | None = None) -> go.Figure:
    # Heure de Paris, comme le reste de l'écran (Plotly affiche l'heure murale de la valeur reçue).
    valid = [(parse_dt(p["snapshot_ts"]).astimezone(PARIS), p[field])
             for p in points if p.get(field) is not None]
    if not valid:
        return _base(go.Figure(), title, empty=True)
    fig = go.Figure(go.Scatter(
        x=[t for t, _ in valid], y=[v for _, v in valid], mode="lines+markers" if len(valid) < 60 else "lines",
        line=dict(color=color, width=2), hovertemplate="%{x|%d/%m %H:%M}<br>%{y}<extra></extra>",
    ))
    fig.update_yaxes(title=ytitle, range=yrange)
    return _base(fig, title)


def battery_evolution(points: list[dict]) -> go.Figure:
    fig = _timeseries(points, "avg_battery_pct", "Évolution de la batterie moyenne", "Batterie moyenne (%)",
                      yrange=(0, 100))
    if fig.data:  # pas de seuil sur un graphique vide
        fig.add_hline(y=20, line_dash="dot", line_color=COLORS["critical"], annotation_text="seuil critique")
    return fig


def critical_evolution(points: list[dict]) -> go.Figure:
    return _timeseries(points, "vehicles_critical", "Évolution des véhicules critiques (< 20 %)",
                       "Véhicules critiques", color=COLORS["critical"])


def availability_evolution(points: list[dict]) -> go.Figure:
    return _timeseries(points, "vehicles_available", "Évolution des véhicules disponibles",
                       "Véhicules disponibles", color=COLORS["ok"])


def vehicle_history(points: list[dict]) -> go.Figure:
    fig = _timeseries(points, "battery_pct", "Historique de la batterie", "Batterie (%)", yrange=(0, 100))
    fig.update_layout(height=240, title=dict(font=dict(size=13)))
    return fig
