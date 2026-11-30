"""FOODNEXA Enterprise Dashboard — read-only, data-driven Streamlit view.

Compatible with app.py:
render_dashboard(history_data, research_data, quality_report, pipeline_status)
No database writes, no CSV/JSON mutations, and no fabricated KPI values.
"""
from __future__ import annotations

import html
import json
import math
from typing import Any

import pandas as pd
import streamlit as st

try:
    import plotly.express as px
    import plotly.graph_objects as go
    PLOTLY_AVAILABLE = True
except Exception:  # optional fallback
    PLOTLY_AVAILABLE = False

GREEN = "#168044"
DARK = "#105638"
INK = "#16372a"
MUTED = "#718078"
LINE = "#e4ece6"


def _frame(value: Any) -> pd.DataFrame:
    if value is None:
        return pd.DataFrame()
    if isinstance(value, pd.DataFrame):
        return value.copy()
    try:
        return pd.DataFrame(value)
    except Exception:
        return pd.DataFrame()


def _col(df: pd.DataFrame, names: list[str]):
    if df.empty:
        return None
    lookup = {str(c).strip().casefold(): c for c in df.columns}
    return next((lookup[n.casefold()] for n in names if n.casefold() in lookup), None)


def _empty(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip().casefold() in {"", "nan", "none", "null", "n/a", "na"}
    try:
        x = pd.isna(v)
        return bool(x) if getattr(x, "ndim", 0) == 0 else False
    except Exception:
        return False


def _safe(v: Any, default: str = "—") -> str:
    if _empty(v):
        return default
    if isinstance(v, (dict, list, tuple)):
        return json.dumps(v, ensure_ascii=False, default=str)
    return str(v).strip()


def _risk(v: Any) -> str:
    s = _safe(v, "").casefold()
    if s in {"faible", "low"}: return "Faible"
    if s in {"modéré", "modere", "moderate", "medium"}: return "Modéré"
    if s in {"élevé", "eleve", "high"}: return "Élevé"
    return "Non renseigné" if not s else "Autre"


def _score(report: Any):
    if not isinstance(report, dict):
        return None
    for key in ("quality_score", "overall_score", "score", "quality_percentage"):
        try:
            v = float(report.get(key))
            if math.isfinite(v): return max(0.0, min(100.0, v))
        except (TypeError, ValueError):
            pass
    return None


def _duplicates(df: pd.DataFrame) -> int:
    seen, count = set(), 0
    for row in df.itertuples(index=False, name=None):
        vals = []
        for v in row:
            if isinstance(v, (dict, list, tuple)):
                vals.append(json.dumps(v, ensure_ascii=False, sort_keys=True, default=str))
            else:
                vals.append(None if _empty(v) else str(v))
        key = tuple(vals)
        if key in seen: count += 1
        else: seen.add(key)
    return count


def _css():
    st.markdown("""
    <style>
    :root{--fx-green:#168044;--fx-dark:#105638;--fx-ink:#16372a;--fx-muted:#718078;--fx-line:#e4ece6;--fx-bg:#f5f8f6}
    [data-testid="stAppViewContainer"],[data-testid="stMain"]{background:var(--fx-bg)!important}
    .block-container{max-width:1600px!important;padding:1.15rem 1.5rem 2rem!important}
    h1{font-size:1.75rem!important;font-weight:850!important;letter-spacing:-.04em;color:#153b2b!important;margin-bottom:0!important}
    h2{font-size:1.08rem!important;color:#174b32!important}
    h3{font-size:.95rem!important;color:#174b32!important}
    .fx-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:4px}
    .fx-sub{font-size:.82rem;color:#6c7c72;margin:.15rem 0 1rem}
    .fx-pill{display:inline-block;border-radius:30px;padding:6px 11px;background:#e6f5eb;color:#14733c;font-size:.72rem;font-weight:800;border:1px solid #cce8d4}
    .fx-kpi{height:112px;background:white;border:1px solid var(--fx-line);border-radius:13px;padding:14px 15px;box-shadow:0 3px 12px #163b2410;position:relative;overflow:hidden}
    .fx-kpi:after{content:'';position:absolute;bottom:0;left:0;width:100%;height:4px;background:var(--tone,#168044);opacity:.65}
    .fx-kpi-label{font-size:.70rem;font-weight:750;color:#6b7c72;line-height:1.3}
    .fx-kpi-value{font-size:1.75rem;line-height:1.2;font-weight:850;color:#153e2b;margin-top:7px;white-space:nowrap}
    .fx-kpi-note{font-size:.67rem;color:#849087;margin-top:5px}
    .fx-panel{background:white;border:1px solid var(--fx-line);border-radius:14px;box-shadow:0 3px 13px #163b240b;overflow:hidden;margin-bottom:13px}
    .fx-panel-head{background:linear-gradient(90deg,#105638,#177b49);color:white;padding:10px 14px;font-size:.88rem;font-weight:800;display:flex;align-items:center;gap:8px}
    .fx-panel-body{padding:12px 14px 13px}
    .fx-muted{font-size:.72rem;color:#75837a;line-height:1.45}
    .fx-activity{display:flex;gap:10px;padding:9px 0;border-bottom:1px solid #edf1ee;align-items:flex-start}
    .fx-activity:last-child{border-bottom:0}
    .fx-dot{width:26px;height:26px;flex:0 0 26px;border-radius:50%;display:flex;align-items:center;justify-content:center;background:#e6f5eb;color:#168044;font-weight:900;font-size:.8rem}
    .fx-activity-title{font-size:.78rem;font-weight:800;color:#1c3d2d}
    .fx-activity-meta{font-size:.68rem;color:#78867e;margin-top:2px}
    .fx-status-row{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:9px 0;border-bottom:1px solid #edf1ee;font-size:.76rem;color:#284535}
    .fx-status-row:last-child{border-bottom:0}
    .fx-status-ok{border-radius:30px;padding:4px 9px;background:#e7f5eb;color:#16743d;font-size:.68rem;font-weight:800;white-space:nowrap}
    .fx-status-na{border-radius:30px;padding:4px 9px;background:#f0f2f0;color:#68756d;font-size:.68rem;font-weight:750;white-space:nowrap}
    .fx-commit{font-size:.76rem;color:#284535;line-height:1.9}
    div[data-testid="stDataFrame"]{border:1px solid #e4ece6;border-radius:10px;overflow:hidden}
    div[data-testid="stDataFrame"] *{font-size:.76rem}
    [data-testid="stMetric"]{background:white;border:1px solid var(--fx-line);border-radius:10px;padding:8px 11px}
    hr{border-color:#e4ece6!important}
    @media(max-width:900px){.block-container{padding:.8rem .8rem 1.5rem!important}.fx-kpi{height:100px}.fx-kpi-value{font-size:1.45rem}}
    </style>
    """, unsafe_allow_html=True)


def _kpi(label: str, value: str, note: str, tone: str):
    st.markdown(f'<div class="fx-kpi" style="--tone:{tone}"><div class="fx-kpi-label">{html.escape(label)}</div><div class="fx-kpi-value">{html.escape(value)}</div><div class="fx-kpi-note">{html.escape(note)}</div></div>', unsafe_allow_html=True)


def _panel(title: str, icon: str = ""):
    st.markdown(f'<div class="fx-panel"><div class="fx-panel-head">{icon} {html.escape(title)}</div><div class="fx-panel-body">', unsafe_allow_html=True)


def _end_panel():
    st.markdown('</div></div>', unsafe_allow_html=True)


def _plot_config():
    return {"displayModeBar": False, "responsive": True}


def _risk_donut(labels: pd.Series):
    counts = labels.value_counts().reindex(["Faible", "Modéré", "Élevé", "Autre", "Non renseigné"]).dropna()
    counts = counts[counts > 0]
    if counts.empty:
        st.info("Les niveaux de risque apparaîtront après les évaluations complètes.")
        return
    if PLOTLY_AVAILABLE:
        colors = {"Faible":"#24a451", "Modéré":"#f5a623", "Élevé":"#e53935", "Autre":"#8c9b91", "Non renseigné":"#c8d2cb"}
        fig = go.Figure(go.Pie(labels=counts.index, values=counts.values, hole=.68, sort=False,
            marker={"colors":[colors[x] for x in counts.index],"line":{"color":"white","width":3}},
            textinfo="percent", textfont={"size":11,"color":"#203a2c"},
            hovertemplate="%{label}: %{value} (%{percent})<extra></extra>"))
        fig.update_layout(height=245, margin=dict(l=2,r=2,t=5,b=5), showlegend=True,
            legend=dict(orientation="h",y=-.08,x=.5,xanchor="center",font=dict(size=10)),
            paper_bgcolor="rgba(0,0,0,0)",plot_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(fig,use_container_width=True,config=_plot_config())
    else:
        st.bar_chart(counts)


def _risk_trend(history: pd.DataFrame):
    date_col = _col(history,["analysis_date","created_at","date"])
    score_col = _col(history,["risk_score"])
    if date_col is None or score_col is None:
        st.info("L’évolution sera disponible lorsque les dates et scores de risque seront renseignés.")
        return
    data = pd.DataFrame({"Date":pd.to_datetime(history[date_col],errors="coerce",utc=True),"Score":pd.to_numeric(history[score_col],errors="coerce")}).dropna()
    if data.empty:
        st.info("Aucun score complet disponible pour la période.")
        return
    data["Jour"] = data["Date"].dt.strftime("%d/%m")
    daily = data.groupby("Jour",sort=False)["Score"].mean().reset_index().tail(14)
    if PLOTLY_AVAILABLE:
        fig=go.Figure()
        fig.add_trace(go.Scatter(x=daily["Jour"],y=daily["Score"],mode="lines+markers",line=dict(color=GREEN,width=3),marker=dict(size=7,color=GREEN),fill="tozeroy",fillcolor="rgba(35,160,80,.12)",hovertemplate="%{x}<br>Score moyen: %{y:.1f}<extra></extra>"))
        fig.add_hline(y=70,line_dash="dash",line_color="#df5555",annotation_text="Seuil 70",annotation_position="top left")
        fig.update_layout(height=245,margin=dict(l=8,r=8,t=12,b=8),yaxis=dict(range=[0,100],title="",gridcolor="#edf1ed"),xaxis=dict(title="",showgrid=False),paper_bgcolor="rgba(0,0,0,0)",plot_bgcolor="rgba(0,0,0,0)",font=dict(color=INK,size=10))
        st.plotly_chart(fig,use_container_width=True,config=_plot_config())
    else:
        st.line_chart(daily.set_index("Jour"))


def _quality_bars(report: Any):
    dims = report.get("dimensions",{}) if isinstance(report,dict) else {}
    vals=[]
    if isinstance(dims,dict):
        for name,item in dims.items():
            if isinstance(item,dict):
                val=item.get("score",item.get("percent",item.get("percentage")))
            else: val=item
            try:
                num=float(val)
                if math.isfinite(num): vals.append((str(name).replace("_"," ").title(),max(0,min(100,num))))
            except (TypeError,ValueError): pass
    if not vals:
        st.info("Les indicateurs détaillés de qualité seront affichés dès qu’ils seront fournis par le rapport.")
        return
    qdf=pd.DataFrame(vals,columns=["Dimension","Score"])
    if PLOTLY_AVAILABLE:
        fig=px.bar(qdf,x="Dimension",y="Score",text=qdf["Score"].map(lambda x:f"{x:.0f}%"),color="Dimension",color_discrete_sequence=["#18a66a","#2998e8","#f5a623","#8b63d9","#df6868"])
        fig.update_traces(textposition="outside",cliponaxis=False,showlegend=False)
        fig.update_layout(height=225,margin=dict(l=5,r=5,t=18,b=8),yaxis=dict(range=[0,110],title="",gridcolor="#edf1ed"),xaxis=dict(title="",tickfont=dict(size=9)),showlegend=False,paper_bgcolor="rgba(0,0,0,0)",plot_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(fig,use_container_width=True,config=_plot_config())
    else: st.bar_chart(qdf.set_index("Dimension"))



def _quality_details(report: Any):
    """Present the quality report as readable dashboard sections, never raw JSON."""
    if not isinstance(report, dict):
        st.info("Rapport qualité non disponible.")
        return

    quality_score = _score(report)
    readiness = report.get("research_readiness")
    try:
        readiness = float(readiness)
        if not math.isfinite(readiness):
            readiness = None
    except (TypeError, ValueError):
        readiness = None

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.metric("Score qualité", f"{quality_score:.1f}%" if quality_score is not None else "N/D")
    with k2:
        st.metric("Research Readiness", f"{readiness:.1f}%" if readiness is not None else "N/D")
    with k3:
        st.metric("Observations", _safe(report.get("rows"), "N/D"))
    with k4:
        st.metric("Anomalies documentées", _safe(report.get("issue_count"), "N/D"))

    readiness_label = report.get("readiness_label")
    if not _empty(readiness_label):
        st.caption(f"État de préparation : {readiness_label}")

    interpretation = report.get("interpretation")
    if not _empty(interpretation):
        st.info(str(interpretation))
    message = report.get("message")
    if not _empty(message):
        st.caption(str(message))

    components = report.get("score_components", {})
    if isinstance(components, dict) and components:
        st.markdown("**Composantes du score qualité**")
        comp_rows = []
        for name, value in components.items():
            try:
                number = float(value)
                if math.isfinite(number):
                    comp_rows.append({"Dimension": str(name), "Résultat": f"{number:.1f}%"})
            except (TypeError, ValueError):
                continue
        if comp_rows:
            st.dataframe(pd.DataFrame(comp_rows), use_container_width=True, hide_index=True)

    coverage = report.get("coverage", {})
    if isinstance(coverage, dict) and coverage:
        st.markdown("**Couverture des données**")
        coverage_rows = []
        for group, detail in coverage.items():
            if group == "Analyses par domaine" and isinstance(detail, dict):
                for domain, values in detail.items():
                    if isinstance(values, dict):
                        coverage_rows.append({
                            "Groupe": "Analyses par domaine",
                            "Domaine": str(domain),
                            "Champs renseignés": f"{_safe(values.get('available'), '0')} / {_safe(values.get('possible'), '0')}",
                            "Couverture": f"{float(values.get('percent', 0)):.1f}%" if _is_number(values.get("percent")) else "N/D",
                        })
            elif isinstance(detail, dict):
                coverage_rows.append({
                    "Groupe": str(group),
                    "Domaine": "—",
                    "Champs renseignés": f"{_safe(detail.get('available'), '0')} / {_safe(detail.get('possible'), '0')}",
                    "Couverture": f"{float(detail.get('percent', 0)):.1f}%" if _is_number(detail.get("percent")) else "N/D",
                })
        if coverage_rows:
            st.dataframe(pd.DataFrame(coverage_rows), use_container_width=True, hide_index=True)

    issue_counts = report.get("issue_counts_by_type", {})
    if isinstance(issue_counts, dict) and issue_counts:
        st.markdown("**Répartition des anomalies**")
        count_rows = [{"Type": str(kind), "Nombre": int(value)} for kind, value in issue_counts.items()
                      if _is_number(value)]
        if count_rows:
            st.dataframe(pd.DataFrame(count_rows), use_container_width=True, hide_index=True)

    issues = report.get("issues", [])
    if isinstance(issues, list) and issues:
        st.markdown("**Détail des anomalies détectées**")
        issue_df = pd.DataFrame(issues)
        if not issue_df.empty:
            st.dataframe(issue_df, use_container_width=True, hide_index=True)
    else:
        st.caption("Aucune anomalie détaillée n’est fournie par le rapport.")

    st.caption(
        f"Colonnes disponibles dans le dataset : {_safe(report.get('columns'), 'N/D')} · "
        f"Doublons exacts signalés par le rapport : {_safe(report.get('duplicates'), 'N/D')}"
    )


def _is_number(value: Any) -> bool:
    try:
        number = float(value)
        return math.isfinite(number)
    except (TypeError, ValueError):
        return False


def _activity(history: pd.DataFrame,research: pd.DataFrame):
    rows=[]
    for _,r in history.iterrows():
        rows.append((r.get("analysis_date",r.get("created_at")),"Évaluation de risque",r.get("batch_id",r.get("sample_id")),r.get("product_name"),_risk(r.get("risk_level"))))
    for _,r in research.iterrows():
        rows.append((r.get("analysis_date",r.get("created_at")),"Observation scientifique",r.get("batch_id",r.get("observation_id")),r.get("product_name"),"Enregistrée"))
    rows=[x for x in rows if not _empty(x[0]) or not _empty(x[2])]
    if not rows:
        st.info("Aucune activité enregistrée pour le moment.")
        return
    rows.sort(key=lambda x:pd.to_datetime(x[0],errors="coerce",utc=True) if not _empty(x[0]) else pd.Timestamp.min.tz_localize("UTC"),reverse=True)
    for date,kind,batch,product,result in rows[:5]:
        dt=pd.to_datetime(date,errors="coerce",utc=True)
        date_txt=dt.strftime("%d/%m/%Y · %H:%M") if not pd.isna(dt) else _safe(date)
        st.markdown(f'<div class="fx-activity"><div class="fx-dot">✓</div><div><div class="fx-activity-title">{html.escape(kind)} · {html.escape(_safe(batch))}</div><div class="fx-activity-meta">{html.escape(_safe(product))} · {html.escape(result)} · {html.escape(date_txt)}</div></div></div>',unsafe_allow_html=True)


def _system_status(status: Any):
    if not isinstance(status,dict) or not status:
        st.markdown('<div class="fx-status-row"><span>État des composants</span><span class="fx-status-na">Non confirmé</span></div>',unsafe_allow_html=True)
        return
    for name,value in status.items():
        if value is True: badge='<span class="fx-status-ok">● Disponible</span>'
        elif value is False: badge='<span class="fx-status-na">● Indisponible</span>'
        else: badge='<span class="fx-status-na">● Non confirmé</span>'
        st.markdown(f'<div class="fx-status-row"><span>{html.escape(str(name))}</span>{badge}</div>',unsafe_allow_html=True)


def render_dashboard(history_data=None,research_data=None,quality_report=None,pipeline_status=None):
    """Render the FOODNEXA Enterprise Dashboard; all displayed values come from inputs."""
    _css()
    history_all=_frame(history_data)
    research=_frame(research_data)
    risk_col=_col(history_all,["risk_level"])
    score_col=_col(history_all,["risk_score"])
    if risk_col: history_all["_risk_label"]=history_all[risk_col].map(_risk)
    else: history_all["_risk_label"]="Non renseigné"
    labels=history_all["_risk_label"]
    high=int((labels=="Élevé").sum()); low=int((labels=="Faible").sum()); moderate=int((labels=="Modéré").sum())
    scores=pd.to_numeric(history_all[score_col],errors="coerce").dropna() if score_col else pd.Series(dtype=float)
    avg=f"{scores.mean():.1f}/100" if len(scores) else "N/D"
    qscore=_score(quality_report)
    qtext=f"{qscore:.1f}%" if qscore is not None else "N/D"
    lot_col=_col(history_all,["batch_id","sample_id"])
    lots=history_all[lot_col].dropna().astype(str).nunique() if lot_col else len(history_all)
    duplicate_count=_duplicates(research)

    st.markdown('<div class="fx-head"><div><div class="fx-sub" style="margin:0 0 3px;font-weight:800;letter-spacing:.12em;color:#36845a">FOOD SAFETY · RISK INTELLIGENCE</div><h1>FOODNEXA Dashboard</h1><div class="fx-sub">Plateforme intelligente d’analyse et d’évaluation des risques alimentaires</div></div><div class="fx-pill">● Prototype expérimental</div></div>',unsafe_allow_html=True)

    # Read-only search and filter controls
    f1,f2=st.columns([1,2],gap="small")
    with f1:
        opts=["Tous les niveaux"]+[x for x in ["Faible","Modéré","Élevé","Non renseigné","Autre"] if x in set(labels)]
        selected=st.selectbox("Niveau de risque",opts,key="fnx_ent_risk_filter")
    with f2:
        search=st.text_input("Rechercher un lot ou un produit",placeholder="Ex. LOT-001, lait pasteurisé…",key="fnx_ent_search").strip().casefold()
    history=history_all.copy()
    if selected!="Tous les niveaux": history=history[history["_risk_label"]==selected]
    if search:
        mask=history.astype(str).agg(" ".join,axis=1).str.casefold().str.contains(search,regex=False,na=False)
        history=history[mask]

    k=st.columns(5,gap="small")
    with k[0]: _kpi("Lots analysés",str(lots),"Identifiants distincts",GREEN)
    with k[1]: _kpi("Risque moyen",avg,"Moyenne des scores renseignés","#2787c7")
    with k[2]: _kpi("Complétude des données",qtext,"Score global du rapport qualité","#e89a25")
    with k[3]: _kpi("Observations scientifiques",str(len(research)),"Research Dataset","#8a58c7")
    with k[4]: _kpi("Doublons exacts",str(duplicate_count),"Dans les observations chargées",GREEN)

    st.markdown('<div style="height:9px"></div>',unsafe_allow_html=True)
    c1,c2,c3=st.columns([1.48,1.0,1.08],gap="small")
    with c1:
        _panel("Évolution du risque","↗")
        _risk_trend(history_all)
        _end_panel()
    with c2:
        _panel("Répartition des risques","◔")
        _risk_donut(labels)
        st.markdown(f'<div class="fx-muted">Faible : <b>{low}</b> · Modéré : <b>{moderate}</b> · Élevé : <b>{high}</b></div>',unsafe_allow_html=True)
        _end_panel()
    with c3:
        _panel("Activité récente","☷")
        _activity(history_all,research)
        _end_panel()

    d1,d2,d3=st.columns([1.15,1.12,1.0],gap="small")
    with d1:
        _panel("Qualité des données","▥")
        _quality_bars(quality_report)
        _end_panel()
    with d2:
        _panel("Statut du système","▤")
        _system_status(pipeline_status)
        _end_panel()
    with d3:
        _panel("Engagements FOODNEXA","✦")
        st.markdown('<div class="fx-commit">✓ Sécurité alimentaire<br>✓ Innovation scientifique<br>✓ Qualité et traçabilité des données<br>✓ Agroalimentaire durable<br><br><b style="color:#168044">Pour une alimentation sûre et durable au Maroc.</b></div>',unsafe_allow_html=True)
        _end_panel()

    _panel("Historique des évaluations","▤")
    if history.empty:
        st.info("Aucun résultat ne correspond aux filtres sélectionnés.")
    else:
        date_col=_col(history,["analysis_date","created_at"])
        batch_col=_col(history,["batch_id","sample_id"])
        product_col=_col(history,["product_name"])
        show=pd.DataFrame({
            "Date":history[date_col].map(_safe) if date_col else "—",
            "Identifiant du lot":history[batch_col].map(_safe) if batch_col else "—",
            "Produit":history[product_col].map(_safe) if product_col else "—",
            "Niveau de risque":history["_risk_label"],
            "Score":pd.to_numeric(history[score_col],errors="coerce") if score_col else "—",
        })
        st.dataframe(show.head(12),use_container_width=True,hide_index=True,height=250)
        st.caption(f"{len(history)} résultat(s) · affichage en lecture seule · les données sources ne sont pas modifiées")
    _end_panel()

    with st.expander("Détails du contrôle qualité et anomalies",expanded=False):
        _quality_details(quality_report)

    st.markdown('<div class="fx-muted" style="padding:10px 2px 0">FOODNEXA est un prototype expérimental fondé sur des règles explicables. Les indicateurs sont descriptifs et ne remplacent ni les analyses de laboratoire, ni l’expertise scientifique, ni les exigences réglementaires. Le tableau de bord est en lecture seule.</div>',unsafe_allow_html=True)
