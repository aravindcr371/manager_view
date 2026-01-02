
import streamlit as st
import pandas as pd
import altair as alt
from datetime import date, timedelta
from supabase import create_client

# =========================
# Page & Supabase Config
# =========================
st.set_page_config(layout="wide")

SUPABASE_URL = "https://vupalstqgfzwxwlvengp.supabase.co"   # TODO: replace if needed
SUPABASE_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InZ1cGFsc3RxZ2Z6d3h3bHZlbmdwIiwicm9sZSI6ImFub24iLCJpYXQiOjE3NjcwMTI0MjIsImV4cCI6MjA4MjU4ODQyMn0.tQsnAFYleVlRldH_nYW3QGhMvEQaYVH0yXNpkJqtkBY"  # TODO: replace if needed
supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

# =========================
# Team → Table Mapping
# =========================
TEAM_TABLES = {
    "Merchandising": "merch",
    "Creative": "creative",
    "Ecom": "ecom",
    "Ecom Promo": "ecom_promo",
    "Email Marketing": "email_marketing",
}

# =========================
# Metrics & Styling
# =========================
# Canonical metrics and column synonyms (singular/plural)
METRIC_SYNONYMS = {
    "tickets": ["tickets", "ticket"],
    "banners": ["banners", "banner"],
    "skus": ["skus", "sku"],
    "pages": ["pages", "page"],
    "codes": ["codes", "code"],
}

# Colors per metric
METRIC_COLORS = {
    "tickets": "steelblue",
    "banners": "#9C27B0",  # purple
    "skus": "#FF8C00",     # orange
    "pages": "#2E7D32",    # green
    "codes": "#607D8B",    # blue-grey
}

# =========================
# Calendaring
# =========================
PUBLIC_HOLIDAYS = {
    date(2024, 12, 25),
    date(2025, 1, 1),
}
WORKDAY_HOURS = 8

# =========================
# Helper Functions
# =========================
def end_of_month(y: int, m: int) -> date:
    if m == 12:
        return date(y, 12, 31)
    return (date(y, m + 1, 1) - timedelta(days=1))

def working_days_between(start: date, end: date):
    days = pd.date_range(start, end, freq="D")
    return [d.normalize() for d in days if d.weekday() < 5 and d.date() not in PUBLIC_HOLIDAYS]

def fetch_team_df(team_display_name: str) -> pd.DataFrame:
    """Fetch data for the selected team and normalize core columns.
       NOTE: We DO NOT create missing metric columns with zeros to avoid 'all-zero' charts."""
    table = TEAM_TABLES.get(team_display_name)
    if not table:
        return pd.DataFrame()

    try:
        response = supabase.table(table).select("*").execute()
        df = pd.DataFrame(response.data)
    except Exception as e:
        st.error(f"Error fetching data from '{table}': {e}")
        return pd.DataFrame()

    if df.empty:
        return df

    # Ensure/normalize core columns
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
    else:
        df["date"] = pd.NaT

    # Ensure 'week' exists
    if "week" not in df.columns or df["week"].isna().any():
        try:
            df["week"] = df["date"].dt.isocalendar().week
        except Exception:
            df["week"] = 0

    # Normalize member/component/duration/comments
    for col, default in [
        ("member", "Unspecified"),
        ("component", "Unspecified"),
        ("duration", 0),   # minutes
        ("comments", ""),  # use empty string (avoid fillna(None))
    ]:
        if col not in df.columns:
            df[col] = default
        df[col] = df[col].fillna(default)

    # Standardize blanks
    df["member"] = df["member"].replace("", "Unspecified")
    df["component"] = df["component"].replace("", "Unspecified")

    # For metrics: ONLY map columns that actually exist; DO NOT create zero-only columns
    for canonical, synonyms in METRIC_SYNONYMS.items():
        for syn in synonyms:
            if syn in df.columns:
                # Keep NaN for missing values; convert valid numbers
                df[canonical] = pd.to_numeric(df[syn], errors="coerce")
                break
        # If no synonym found, leave df[canonical] absent

    # Ensure numeric for duration
    df["duration"] = pd.to_numeric(df["duration"], errors="coerce").fillna(0)

    df["team"] = team_display_name
    return df

def build_month_multi_options(df_dates: pd.Series):
    """
    Returns:
        options: list of month labels for multiselect including 'Current Month' and 'Previous Month'
        label_to_period: dict mapping label -> pd.Period('YYYY-MM')
        default_selection: sensible default list for the multiselect
    """
    today = date.today()
    current_period = pd.Period(f"{today.year}-{today.month:02d}")
    prev_month = today.month - 1 if today.month > 1 else 12
    prev_year = today.year if today.month > 1 else today.year - 1
    previous_period = pd.Period(f"{prev_year}-{prev_month:02d}")

    # Months present in data
    year_month = pd.to_datetime(df_dates, errors="coerce").dt.to_period("M")
    data_months = sorted([m for m in year_month.dropna().unique()])

    label_to_period = {}
    options = ["Current Month", "Previous Month"]
    label_to_period["Current Month"] = current_period
    label_to_period["Previous Month"] = previous_period

    for m in data_months:
        if (m != current_period) and (m != previous_period):
            label = m.strftime("%B %Y")
            options.append(label)
            label_to_period[label] = m

    default_selection = ["Current Month"]
    return options, label_to_period, default_selection

def filter_df_by_month_labels(df: pd.DataFrame, selected_labels, label_to_period):
    """Filter the dataframe by months selected in the multiselect."""
    if not selected_labels:
        return df.iloc[0:0]  # empty selection -> empty df
    df = df.copy()
    df["period"] = df["date"].dt.to_period("M")
    selected_periods = [label_to_period[lbl] for lbl in selected_labels if lbl in label_to_period]
    return df[df["period"].isin(selected_periods)].copy()

def get_workdays_for_selected_months(selected_labels, label_to_period):
    """Union of working days across selected months."""
    workdays = []
    for lbl in selected_labels:
        p = label_to_period.get(lbl)
        if not p:
            continue
        start = date(p.year, p.month, 1)
        end = end_of_month(p.year, p.month)
        workdays.extend(working_days_between(start, end))
    return sorted(list(set(workdays)))

def bar_with_labels(df, x_field, y_field, color,
                    x_type="O", y_type="Q", x_title="", y_title="", height=300):
    base = alt.Chart(df).mark_bar(color=color).encode(
        x=alt.X(f"{x_field}:{x_type}", title=x_title),
        y=alt.Y(f"{y_field}:{y_type}", title=y_title)
    ).properties(height=height)
    text = alt.Chart(df).mark_text(align="center", baseline="bottom", dy=-5, color="black").encode(
        x=f"{x_field}:{x_type}",
        y=f"{y_field}:{y_type}",
        text=f"{y_field}:{y_type}"
    )
    return base + text

def detect_present_metrics(filtered: pd.DataFrame):
    """
    Include a metric if:
      - The canonical metric column exists in filtered.columns, AND
      - The series has at least one non-null value in the filtered slice.
    This avoids showing charts for metrics that are truly absent (None/missing),
    but still allows charts where the metric exists even if values are zero.
    """
    present = []
    for metric in METRIC_SYNONYMS.keys():
        if metric in filtered.columns:
            series = pd.to_numeric(filtered[metric], errors="coerce")
            if series.notna().any():
                present.append(metric)
    return present

# =========================
# UI: Tabs
# =========================
tab_visuals, tab_util = st.tabs([
    "📊 Visuals",
    "📈 Utilization & Occupancy"
])

# =========================
# TAB: Visuals
# =========================
with tab_visuals:
    st.title("Consolidated Manager View — Visuals")

    # --- Multi-select Teams
    selected_teams = st.multiselect(
        "Teams", list(TEAM_TABLES.keys()), default=["Merchandising"], key="visuals_teams"
    )

    # Fetch & combine data for selected teams
    dfs = []
    for team in selected_teams:
        df_team = fetch_team_df(team)
        if not df_team.empty:
            dfs.append(df_team)

    if dfs:
        df = pd.concat(dfs, ignore_index=True)
    else:
        df = pd.DataFrame()

    if df.empty:
        st.info("No data available for the selected team(s).")
    else:
        # Member dropdown across selected teams
        members = sorted([m for m in df["member"].dropna().unique()])
        member_choice = st.selectbox("Member", ["All Members"] + members, index=0, key="visuals_member")

        # Months multi-select
        options, label_to_period, default_selection = build_month_multi_options(df["date"])
        selected_labels = st.multiselect("Months", options, default=default_selection, key="visuals_months")

        # --- Filter by months
        filtered = filter_df_by_month_labels(df, selected_labels, label_to_period)

        # Member filter
        if member_choice != "All Members":
            filtered = filtered[filtered["member"] == member_choice]

        if filtered.empty:
            st.info("No visuals for the selected filters.")
        else:
            # Detect metrics that truly exist (column present) and have at least one non-null value
            present_metrics = detect_present_metrics(filtered)

            if not present_metrics:
                st.info("No measurable metrics found for the selected team(s) and period.")
            else:
                # --- Week-wise charts for each present metric
                st.subheader("By Week")
                col_count = 2
                cols = st.columns(col_count)
                for idx, metric in enumerate(present_metrics):
                    wk = (
                        filtered.assign(**{metric: pd.to_numeric(filtered[metric], errors="coerce")})
                        .groupby("week", dropna=False)[[metric]]
                        .sum()
                        .reset_index()
                        .sort_values("week")
                    )
                    with cols[idx % col_count]:
                        pretty = metric.capitalize()
                        chart = bar_with_labels(
                            wk, "week", metric, METRIC_COLORS.get(metric, "steelblue"),
                            x_type="O", y_type="Q", x_title="Week", y_title=pretty
                        )
                        st.altair_chart(chart, use_container_width=True)

                # --- By Component: total of present metrics (only those with real columns/data)
                st.subheader("By Component (Total of present metrics)")
                comp_grouped = (
                    filtered.assign(**{m: pd.to_numeric(filtered[m], errors="coerce") for m in present_metrics})
                    .groupby("component", dropna=False)[present_metrics]
                    .sum()
                    .reset_index()
                )
                comp_grouped["component"] = comp_grouped["component"].fillna("Unspecified")
                comp_grouped.loc[comp_grouped["component"].eq(""), "component"] = "Unspecified"

                comp_grouped["total"] = comp_grouped[present_metrics].sum(axis=1)
                comp_grouped = comp_grouped.sort_values("total", ascending=False)

                bar = alt.Chart(comp_grouped).mark_bar(color="#4C78A8").encode(
                    x=alt.X("component:N", title="Component",
                            sort=alt.SortField(field="total", order="descending")),
                    y=alt.Y("total:Q", title="Total")
                ).properties(height=400)

                text = alt.Chart(comp_grouped).mark_text(align="center", baseline="bottom", dy=-5, color="black").encode(
                    x=alt.X("component:N", sort=alt.SortField(field="total", order="descending")),
                    y=alt.Y("total:Q"),
                    text=alt.Text("total:Q")
                )

                tooltip_fields = [alt.Tooltip("component:N", title="Component")]
                for metric in present_metrics:
                    pretty = metric.capitalize()
                    tooltip_fields.append(alt.Tooltip(f"{metric}:Q", title=pretty))
                tooltip_fields.append(alt.Tooltip("total:Q", title="Total"))

                chart = (bar + text).encode(tooltip=tooltip_fields)
                st.altair_chart(chart, use_container_width=True)

# =========================
# TAB: Utilization & Occupancy
# =========================
with tab_util:
    st.title("Consolidated Manager View — Utilization & Occupancy")

    # --- Multi-select Teams
    selected_teams_u = st.multiselect(
        "Teams", list(TEAM_TABLES.keys()), default=["Merchandising"], key="util_teams"
    )

    # Fetch & combine data for selected teams
    dfs_u = []
    for team in selected_teams_u:
        df_team_u = fetch_team_df(team)
        if not df_team_u.empty:
            dfs_u.append(df_team_u)

    if dfs_u:
        df_u = pd.concat(dfs_u, ignore_index=True)
    else:
        df_u = pd.DataFrame()

    if df_u.empty:
        st.info("No data available for the selected team(s).")
    else:
        members_u = sorted([m for m in df_u["member"].dropna().unique()])
        member_choice_u = st.selectbox("Member", ["All Members"] + members_u, index=0, key="util_member")

        options_u, label_to_period_u, default_selection_u = build_month_multi_options(df_u["date"])
        selected_labels_u = st.multiselect("Months", options_u, default=default_selection_u, key="util_months")

        # --- Baseline working days & filtered data
        weekdays_u = []
        for lbl in selected_labels_u:
            p = label_to_period_u.get(lbl)
            if not p:
                continue
            start = date(p.year, p.month, 1)
            end = end_of_month(p.year, p.month)
            weekdays_u.extend(working_days_between(start, end))
        weekdays_u = sorted(list(set(weekdays_u)))

        if not weekdays_u:
            st.info("No working days found for the selected months.")
        else:
            df_u["date_norm"] = df_u["date"].dt.normalize()
            period_df = df_u[df_u["date_norm"].isin(weekdays_u)].copy()

            # Member filter
            if member_choice_u != "All Members":
                period_df = period_df[period_df["member"] == member_choice_u]

            if period_df.empty:
                st.info("No data for the selected filters.")
            else:
                # Derived hour views
                period_df["hours"] = pd.to_numeric(period_df["duration"], errors="coerce").fillna(0) / 60.0
                period_df["utilization_hours"] = period_df.apply(
                    lambda r: 0 if r["component"] in ["Break", "Leave"] else r["hours"], axis=1
                )
                period_df["occupancy_hours"] = period_df.apply(
                    lambda r: 0 if r["component"] in ["Break", "Leave", "Meeting"] else r["hours"], axis=1
                )
                period_df["leave_hours"] = period_df.apply(
                    lambda r: r["hours"] if r["component"] == "Leave" else 0, axis=1
                )

                baseline_hours_period = len(weekdays_u) * WORKDAY_HOURS

                # -------- Member-level aggregation (include team) --------
                member_team_agg = period_df.groupby(["team", "member"]).agg(
                    utilized_hours=("utilization_hours", "sum"),
                    occupied_hours=("occupancy_hours", "sum"),
                    leave_hours=("leave_hours", "sum")
                ).reset_index()

                # Baseline (same for all members in the filtered period), subtract leave
                member_team_agg["total_hours"] = baseline_hours_period - member_team_agg["leave_hours"]

                # Percentages
                member_team_agg["utilization_%"] = (
                    (member_team_agg["utilized_hours"] / member_team_agg["total_hours"]).where(member_team_agg["total_hours"] > 0, 0) * 100
                ).round(1)
                member_team_agg["occupancy_%"] = (
                    (member_team_agg["occupied_hours"] / member_team_agg["total_hours"]).where(member_team_agg["total_hours"] > 0, 0) * 100
                ).round(1)

                # Rounding & labeling
                for c in ["utilized_hours", "occupied_hours", "leave_hours", "total_hours"]:
                    member_team_agg[c] = member_team_agg[c].round(1)

                merged_member_stats = member_team_agg.rename(columns={
                    "team": "Team",
                    "member": "Name",
                    "total_hours": "Total Hours",
                    "leave_hours": "Leave Hours",
                    "utilized_hours": "Utilized Hours",
                    "occupied_hours": "Occupied Hours",
                    "utilization_%": "Utilization %",
                    "occupancy_%": "Occupancy %"
                })

                # Filter to selected member if needed
                if member_choice_u != "All Members":
                    merged_member_stats = merged_member_stats[merged_member_stats["Name"] == member_choice_u]

                st.subheader("Member Utilization & Occupancy (by Team)")
                st.dataframe(
                    merged_member_stats[["Team", "Name", "Total Hours", "Leave Hours", "Utilized Hours", "Occupied Hours", "Utilization %", "Occupancy %"]],
                    use_container_width=True
                )

                # -------- Team-wise totals --------
                team_totals = merged_member_stats.groupby("Team").agg(
                    Total_Hours=("Total Hours", "sum"),
                    Leave_Hours=("Leave Hours", "sum"),
                    Utilized_Hours=("Utilized Hours", "sum"),
                    Occupied_Hours=("Occupied Hours", "sum"),
                ).reset_index()

                team_totals["Utilization %"] = (team_totals["Utilized_Hours"] / team_totals["Total_Hours"]).where(team_totals["Total_Hours"] > 0, 0) * 100
                team_totals["Occupancy %"] = (team_totals["Occupied_Hours"] / team_totals["Total_Hours"]).where(team_totals["Total_Hours"] > 0, 0) * 100

                # Round nicely
                for c in ["Total_Hours", "Leave_Hours", "Utilized_Hours", "Occupied_Hours", "Utilization %", "Occupancy %"]:
                    team_totals[c] = team_totals[c].round(1)

                st.subheader("Team Utilization & Occupancy — Individual Teams")
                st.dataframe(
                    team_totals[["Team", "Total_Hours", "Leave_Hours", "Utilized_Hours", "Occupied_Hours", "Utilization %", "Occupancy %"]],
                    use_container_width=True
                )

                # -------- Overall totals across selected teams --------
                overall_total_hours = float(team_totals["Total_Hours"].sum())
                overall_leave_hours = float(team_totals["Leave_Hours"].sum())
                overall_utilized_hours = float(team_totals["Utilized_Hours"].sum())
                overall_occupied_hours = float(team_totals["Occupied_Hours"].sum())

                overall_util_pct = (overall_utilized_hours / overall_total_hours * 100) if overall_total_hours > 0 else 0.0
                overall_occ_pct = (overall_occupied_hours / overall_total_hours * 100) if overall_total_hours > 0 else 0.0

                overall_df = pd.DataFrame({
                    "Teams": [", ".join(selected_teams_u) if selected_teams_u else "None"],
                    "Total Hours": [round(overall_total_hours, 1)],
                    "Leave Hours": [round(overall_leave_hours, 1)],
                    "Utilized Hours": [round(overall_utilized_hours, 1)],
                    "Occupied Hours": [round(overall_occupied_hours, 1)],
                    "Utilization %": [round(overall_util_pct, 1)],
                    "Occupancy %": [round(overall_occ_pct, 1)]
                })

                st.subheader("Team Utilization & Occupancy — Overall Total (Selected Teams)")
                st.dataframe(overall_df, use_container_width=True)

                # -------- Utilization by Component × Member --------
                st.subheader("Utilization by Component × Member")
                util_df = period_df[~period_df["component"].isin(["Break", "Leave"])].copy()

                comp_member_minutes = util_df.groupby(["component", "member"])["duration"].sum().reset_index()
                comp_member_minutes["hours"] = comp_member_minutes["duration"] / 60.0

                comp_member_minutes["component"] = comp_member_minutes["component"].fillna("Unspecified")
                comp_member_minutes.loc[comp_member_minutes["component"].eq(""), "component"] = "Unspecified"

                member_totals_minutes = period_df.groupby("member")["duration"].sum()
                member_totals_hours = (member_totals_minutes / 60.0).to_dict()

                comp_member_minutes["pct_of_member"] = comp_member_minutes.apply(
                    lambda r: ((r["hours"] / member_totals_hours.get(r["member"], 0)) * 100)
                    if member_totals_hours.get(r["member"], 0) > 0 else 0.0,
                    axis=1
                )

                comp_member_minutes["cell"] = comp_member_minutes.apply(
                    lambda r: f"{r['hours']:.1f}h ({r['pct_of_member']:.1f}%)",
                    axis=1
                )

                pivot = comp_member_minutes.pivot(index="component", columns="member", values="cell").fillna("0.0h (0.0%)")

                comp_order = (
                    comp_member_minutes.groupby("component")["hours"]
                    .sum()
                    .sort_values(ascending=False)
                    .index
                )
                pivot = pivot.loc[comp_order]

                # If a single member is selected, show only that column
                if member_choice_u != "All Members":
                    cols_to_show = [member_choice_u] if member_choice_u in pivot.columns else []
                else:
                    cols_to_show = list(pivot.columns)

                if not cols_to_show:
                    st.info("No utilization entries for the selected filters.")
                else:
                    st.dataframe(pivot[cols_to_show], use_container_width=True)
