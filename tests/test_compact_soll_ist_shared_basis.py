"""Independent, hand-calculated contracts for the Compact heads/MAK views."""

import importlib.util
import io
from pathlib import Path

import pandas as pd
import pytest

from components.sidebar import _apply_filters_uncached
from dataloader.loader import apply_exclusions


def _page():
    path = next((Path(__file__).resolve().parents[1] / "pages").glob("*_Kompakt.py"))
    spec = importlib.util.spec_from_file_location("compact_shared_basis_contract", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(oe, position, person, target, actual, soll, ist, *, band=None,
         excluded=False, hours=1.0):
    return {
        "Organisationseinheit": oe, "Kürzel OrgEinheit": "1000" if oe == "A" else "2000",
        "Planstellennr": position, "Planstelle": f"Position {position}",
        "Personalnummer": person, "Is_Vacant": person is None,
        "Is_Excluded": excluded, "Sollarbeitszeit": hours,
        "Soll_FTE": soll, "MAK_Reporting": ist,
        "TrfGr": actual, "Bewertung Tarifgruppe": target,
        "Text Gehaltsband": band if band is not None else target,
        "Soll_Cost_Year": 0.0, "Total_Cost_Year": 0.0,
    }


@pytest.fixture
def snapshot():
    # Literal expectations below are calculated from these positions, without
    # using either production aggregation to generate the expected results.
    return pd.DataFrame([
        _row("A", "1", "P1", "E9A", "E9A", 1.0, 0.6),  # matching, part time
        _row("A", "2", None, "E9A", None, 1.0, 0.0),   # vacancy
        _row("A", "3", "P3", "E10", "E10", 0.5, 0.5, band="bis E11"),
        _row("A", "4", "P4", "E10", "E9A", 1.0, 0.8, band="bis E11"),
        _row("A", "5", "P5", "E10", None, 1.0, 0.7, band="bis E11"),
        _row("A", "6", "P6", "E9A", "E9A", 0.01, 0.0, hours=0.01),
        _row("A", "7", None, "E9A", None, 1.0, 0.0, excluded=True),
        _row("A", "1", "P1", "E9A", "E9A", 1.0, 0.6),  # duplicate position
        _row("A", "8", "P8", None, "E9A", 1.0, 1.0),  # no target grade
        _row("B", "9", "P9", "E9A", "E9A", 1.0, 1.0),
    ])


def _selected(snapshot, oe):
    return _apply_filters_uncached(snapshot, {"selected_org_units": [oe]})


@pytest.mark.parametrize("metric,expected_ist,expected_soll", [
    ("MAK", 4.6, 6.51), ("Köpfe", 7, 7),
])
def test_oe_export_contains_every_unit_and_reconciles_totals(
        snapshot, metric, expected_ist, expected_soll):
    page = _page()
    result = page._build_oe_soll_ist_comparison(snapshot, "Organisationseinheit", metric)
    workbook = pd.ExcelFile(io.BytesIO(page._build_oe_soll_ist_export_bytes(
        result, "Organisationseinheit", metric)))
    assert workbook.sheet_names[:2] == ["00_Zusammenfassung", "01_OE"]
    detail = pd.read_excel(workbook, "01_OE")
    summary = pd.read_excel(workbook, "00_Zusammenfassung").set_index("Information")["Wert"]
    assert detail["Organisationseinheit"].tolist() == ["A", "B", "Gesamt (alle Einheiten)"]
    assert detail.iloc[:-1]["IST"].sum() == pytest.approx(expected_ist)
    assert detail.iloc[:-1]["SOLL"].sum() == pytest.approx(expected_soll)
    assert detail.iloc[-1]["IST"] == pytest.approx(expected_ist)
    assert detail.iloc[-1]["SOLL"] == pytest.approx(expected_soll)
    assert summary["IST gesamt"] == pytest.approx(expected_ist)
    assert summary["SOLL gesamt"] == pytest.approx(expected_soll)


def test_oe_export_ignores_chart_search_and_top_twelve_limit():
    page = _page()
    result = pd.DataFrame({
        "OE-Cluster": [f"Cluster {i:02d}" for i in range(25)],
        "IST": [float(i) for i in range(25)],
        "SOLL": [float(i + 1) for i in range(25)],
        "Delta": [-1.0] * 25,
    })
    chart = page._select_oe_soll_ist_chart_rows(result, "OE-Cluster", limit=12)
    assert len(chart) == 12
    workbook = pd.ExcelFile(io.BytesIO(page._build_oe_soll_ist_export_bytes(
        result, "OE-Cluster", "MAK")))
    detail = pd.read_excel(workbook, "01_OE_Cluster")
    assert len(detail) == 26
    assert detail.iloc[-1]["IST"] == 300
    assert detail.iloc[-1]["SOLL"] == 325


@pytest.mark.parametrize("metric", ["MAK", "Köpfe"])
def test_oe_export_has_chart_ready_oe_and_cluster_lists(snapshot, metric):
    page = _page()
    snapshot = snapshot.assign(**{"OE-Cluster": snapshot["Organisationseinheit"].map(
        {"A": "Cluster Nord", "B": "Cluster Süd"})})
    oe = page._build_oe_soll_ist_comparison(snapshot, "Organisationseinheit", metric)
    cluster = page._build_oe_soll_ist_comparison(snapshot, "OE-Cluster", metric)
    workbook = pd.ExcelFile(io.BytesIO(page._build_oe_soll_ist_export_bytes(
        oe, "Organisationseinheit", metric, cluster)))
    assert workbook.sheet_names == ["00_Zusammenfassung", "01_OE",
                                    "02_OE_Ist_Soll", "03_Cluster_Ist_Soll"]
    oe_chart = pd.read_excel(workbook, "02_OE_Ist_Soll")
    cluster_chart = pd.read_excel(workbook, "03_Cluster_Ist_Soll")
    assert oe_chart.columns.tolist() == cluster_chart.columns.tolist() == ["Beschriftung", "Ist", "Soll"]
    assert oe_chart["Beschriftung"].tolist() == ["A", "B"]
    assert cluster_chart["Beschriftung"].tolist() == ["Cluster Nord", "Cluster Süd"]
    for chart in (oe_chart, cluster_chart):
        assert chart["Ist"].sum() == pytest.approx(oe["IST"].sum())
        assert chart["Soll"].sum() == pytest.approx(oe["SOLL"].sum())


def test_heads_and_mak_use_the_same_filtered_rows_with_manual_oracle(snapshot):
    page = _page()
    selected = _selected(snapshot, "A")
    assert selected.Organisationseinheit.unique().tolist() == ["A"]
    comp = page.build_compact_compensation_planlevel_df(selected)
    heads = page._build_soll_ist_koepfe_from_snapshot(selected)
    matrix = page._build_soll_ist_band_pivot(
        heads["work_df"], heads["ist_eg_cols"], "Unbesetzt", "Nicht gefunden")
    head_fit = page._build_soll_ist_band_fit_summary(
        matrix, heads["ist_eg_cols"], "Unbesetzt", "Nicht gefunden")
    mak_fit = page._build_compensation_band_fit_summary(
        comp, ist_col="IST_MAK", soll_col="SOLL_MAK_View")

    assert heads["summary"]["regular_total"] == 6
    assert heads["n_no_soll_eg"] == 1
    assert int(comp.SOLL_Planstellen_View.sum()) == 6
    assert int(comp.IST_Kopf.sum()) == 6  # includes technical and no-target-graded P8
    assert matrix.loc["E9A", ["E9A", "Unbesetzt", "Gesamt"]].tolist() == [1, 1, 2]
    assert matrix.loc["E10-E11", ["E10", "E9A", "Nicht gefunden", "Gesamt"]].tolist() == [1, 1, 1, 3]
    assert head_fit.set_index("Soll-EG-Spanne").loc["E9A", "Passend"] == 1
    assert head_fit.set_index("Soll-EG-Spanne").loc["E10-E11", "Abweichend"] == 1
    assert int(head_fit.Planstellen.sum()) == 5  # one regular position lacks target grade

    mak = mak_fit.set_index("Soll-EG-Spanne")
    assert mak.loc["E9A", "SOLL"] == pytest.approx(2.01)
    assert mak.loc["E9A", "Passend"] == pytest.approx(0.6)
    assert mak.loc["E9A", "Vakanz"] == pytest.approx(1.0)
    assert mak.loc["E9A", "Kapazitätslücke"] == pytest.approx(0.41)
    assert mak.loc["E10-E11", "SOLL"] == pytest.approx(2.5)
    assert mak.loc["E10-E11", "Passend"] == pytest.approx(0.5)
    assert mak.loc["E10-E11", "Abweichend"] == pytest.approx(0.8)
    assert mak.loc["E10-E11", "Nicht gefunden"] == pytest.approx(0.7)
    assert mak.loc["E10-E11", "Kapazitätslücke"] == pytest.approx(0.5)
    assert float(comp.SOLL_MAK_View.sum()) == pytest.approx(5.51)
    assert float(comp.IST_MAK.sum()) == pytest.approx(3.6)
    assert float(mak_fit.SOLL.sum()) == pytest.approx(4.51)  # P8 is outside both grade charts


def test_filter_switch_changes_both_views_and_preserves_reconciliation(snapshot):
    page = _page()
    for oe, expected_heads, expected_mak in (("A", 6, 5.51), ("B", 1, 1.0)):
        selected = _selected(snapshot, oe)
        comp = page.build_compact_compensation_planlevel_df(selected)
        heads = page._build_soll_ist_koepfe_from_snapshot(selected)
        assert heads["summary"]["regular_total"] == expected_heads
        assert int(comp.SOLL_Planstellen_View.sum()) == expected_heads
        assert float(comp.SOLL_MAK_View.sum()) == pytest.approx(expected_mak)
        assert heads["summary"]["regular_total"] == (
            len(heads["work_df"]) + heads["n_no_soll_eg"])
        assert int(heads["pivot"].Gesamt.sum()) == len(heads["work_df"])


def test_real_exclusion_step_is_shared_by_heads_and_mak(snapshot):
    page = _page()
    source = snapshot.loc[snapshot.Planstellennr.isin(["1", "2", "9"])].copy()
    source = source.drop_duplicates("Planstellennr")
    source["MitarbGruppenbez."] = ["Vorstand", "Angestellte", "Angestellte"]
    source["BsGrd"] = [60.0, 0.0, 100.0]
    excluded = apply_exclusions(source, {"vorstand": True}, record_counts=False)
    selected = _selected(excluded, "A")
    comp = page.build_compact_compensation_planlevel_df(selected)
    heads = page._build_soll_ist_koepfe_from_snapshot(selected)
    assert bool(selected.loc[selected.Planstellennr.eq("1"), "Is_Excluded"].iloc[0])
    assert int(comp.SOLL_Planstellen_View.sum()) == heads["summary"]["regular_total"] == 1
    assert float(comp.SOLL_MAK_View.sum()) == pytest.approx(1.0)
    assert float(comp.IST_MAK.sum()) == pytest.approx(0.0)
    assert heads["pivot"].loc["E9A", "Unbesetzt"] == 1


def test_plot_segments_equal_independently_calculated_tables(snapshot):
    page = _page()
    selected = _selected(snapshot, "A")
    comp = page.build_compact_compensation_planlevel_df(selected)
    heads = page._build_soll_ist_koepfe_from_snapshot(selected)
    matrix = page._build_soll_ist_band_pivot(
        heads["work_df"], heads["ist_eg_cols"], "Unbesetzt", "Nicht gefunden")
    head_fit = page._build_soll_ist_band_fit_summary(
        matrix, heads["ist_eg_cols"], "Unbesetzt", "Nicht gefunden")
    mak_fit = page._build_compensation_band_fit_summary(
        comp, ist_col="IST_MAK", soll_col="SOLL_MAK_View")
    head_chart = page._build_soll_ist_fit_figure(head_fit)
    mak_chart = page._build_compensation_fit_figure(mak_fit, value_label="MAK")

    for chart, expected_soll, expected_segments in (
        (head_chart, [2, 3], [2, 1, 1, 1]),
        (mak_chart, [2.01, 2.5], [1.1, 0.8, 1.0, 0.7, 0.91]),
    ):
        soll = next(trace for trace in chart.data if trace.offsetgroup == "soll")
        assert list(soll.x) == pytest.approx(expected_soll)
        segments = [trace for trace in chart.data if trace.offsetgroup == "ist"]
        assert [sum(map(float, trace.x)) for trace in segments] == pytest.approx(expected_segments)


@pytest.mark.parametrize("cluster_map, expected", [
    ({"A": "Nord", "B": "Sued"}, {"Nord": (6, 6, 5.51, 3.6), "Sued": (1, 1, 1.0, 1.0)}),
    ({"A": "Gesamt", "B": "Gesamt"}, {"Gesamt": (7, 7, 6.51, 4.6)}),
    ({"A": "Sued", "B": "Nord"}, {"Nord": (1, 1, 1.0, 1.0), "Sued": (6, 6, 5.51, 3.6)}),
])
def test_oe_cluster_mapping_uses_exact_member_positions(snapshot, cluster_map, expected):
    """Cluster mapping may change grouping, never the underlying OE totals."""
    page = _page()
    source = snapshot.copy()
    source["OE-Cluster"] = source["Organisationseinheit"].map(cluster_map)
    for cluster, (planned_heads, actual_heads, planned_mak, actual_mak) in expected.items():
        selected = _apply_filters_uncached(source, {"selected_oe_clusters": [cluster]})
        assert set(selected["Organisationseinheit"]) == {
            oe for oe, name in cluster_map.items() if name == cluster
        }
        comp = page.build_compact_compensation_planlevel_df(selected)
        heads = page._build_soll_ist_koepfe_from_snapshot(selected)
        assert heads["summary"]["regular_total"] == planned_heads
        assert int(comp.SOLL_Planstellen_View.sum()) == planned_heads
        assert int(comp.IST_Kopf.sum()) == actual_heads
        assert float(comp.SOLL_MAK_View.sum()) == pytest.approx(planned_mak)
        assert float(comp.IST_MAK.sum()) == pytest.approx(actual_mak)


def test_oe_and_cluster_filter_intersection_has_hand_calculated_values(snapshot):
    page = _page()
    source = snapshot.copy()
    source["OE-Cluster"] = source["Organisationseinheit"].map({"A": "Gemeinsam", "B": "Gemeinsam"})
    selected = _apply_filters_uncached(source, {
        "selected_oe_clusters": ["Gemeinsam"], "selected_org_units": ["B"]
    })
    comp = page.build_compact_compensation_planlevel_df(selected)
    heads = page._build_soll_ist_koepfe_from_snapshot(selected)
    assert selected.Planstellennr.tolist() == ["9"]
    assert heads["pivot"].loc["E9A", "E9A"] == 1
    assert heads["summary"]["regular_total"] == 1
    assert float(comp.SOLL_MAK_View.sum()) == float(comp.IST_MAK.sum()) == 1.0


def test_all_oe_totals_equal_consolidated_heads_and_mak(snapshot):
    page = _page()
    source = snapshot.copy()
    source["OE-Cluster"] = source["Organisationseinheit"].map({"A": "Nord", "B": "Sued"})
    totals = []
    for oe in ("A", "B"):
        selected = _apply_filters_uncached(source, {"selected_org_units": [oe]})
        comp = page.build_compact_compensation_planlevel_df(selected)
        heads = page._build_soll_ist_koepfe_from_snapshot(selected)
        totals.append((heads["summary"]["regular_total"], int(comp.IST_Kopf.sum()),
                       float(comp.SOLL_MAK_View.sum()), float(comp.IST_MAK.sum())))
    consolidated = page.build_compact_compensation_planlevel_df(source)
    consolidated_heads = page._build_soll_ist_koepfe_from_snapshot(source)
    assert tuple(sum(row[i] for row in totals) for i in range(4)) == pytest.approx(
        (7, 7, 6.51, 4.6))
    assert consolidated_heads["summary"]["regular_total"] == 7
    assert int(consolidated.IST_Kopf.sum()) == 7
    assert float(consolidated.SOLL_MAK_View.sum()) == pytest.approx(6.51)
    assert float(consolidated.IST_MAK.sum()) == pytest.approx(4.6)


@pytest.mark.parametrize("metric, expected", [
    ("MAK", {"A": (3.6, 5.51, -1.91), "B": (1.0, 1.0, 0.0)}),
    ("Köpfe", {"A": (6, 6, 0), "B": (1, 1, 0)}),
])
def test_oe_soll_ist_chart_table_has_independent_expected_values(snapshot, metric, expected):
    page = _page()
    result = page._build_oe_soll_ist_comparison(snapshot, "Organisationseinheit", metric)
    for oe, values in expected.items():
        assert tuple(result.set_index("Organisationseinheit").loc[oe, ["IST", "SOLL", "Delta"]]) == pytest.approx(values)
    chart = page.create_comparison_chart(result, "Organisationseinheit")
    assert sum(chart.data[0].x) == pytest.approx(sum(values[0] for values in expected.values()))
    assert sum(chart.data[1].x) == pytest.approx(sum(values[1] for values in expected.values()))


@pytest.mark.parametrize("metric, expected", [
    ("MAK", (4.6, 6.51, -1.91)),
    ("Köpfe", (7, 7, 0)),
])
def test_cluster_chart_reaggregates_same_positions_after_mapping_change(snapshot, metric, expected):
    page = _page()
    source = snapshot.copy()
    source["OE-Cluster"] = source["Organisationseinheit"].map({"A": "Nord", "B": "Sued"})
    split = page._build_oe_soll_ist_comparison(source, "OE-Cluster", metric)
    assert set(split["OE-Cluster"]) == {"Nord", "Sued"}
    source["OE-Cluster"] = "Gesamt"
    merged = page._build_oe_soll_ist_comparison(source, "OE-Cluster", metric)
    assert len(merged) == 1
    assert tuple(merged.loc[0, ["IST", "SOLL", "Delta"]]) == pytest.approx(expected)
    assert tuple(split[["IST", "SOLL", "Delta"]].sum()) == pytest.approx(expected)


def test_active_mak_page_renderer_calls_oe_chart(snapshot, monkeypatch):
    """The page aliases a later renderer; guard the actually active path."""
    page = _page()
    calls = []
    monkeypatch.setattr(page, "_render_oe_soll_ist_comparison",
                        lambda df, metric, **kwargs: calls.append((len(df), metric)))
    monkeypatch.setattr(page, "render_kpi_cards_styled", lambda *_: None)
    monkeypatch.setattr(page, "THEMENFELDER_SOLL", {})
    monkeypatch.setattr(page, "_analyze_ist_vs_soll_mak_data_clean", lambda *_: {})
    monkeypatch.setattr(page, "render_management_summary", lambda *_: None)
    monkeypatch.setattr(page.st, "markdown", lambda *args, **kwargs: None)
    page.render_ist_vs_soll_mak_tab(snapshot)
    assert calls == [(len(snapshot), "MAK")]


def test_filtered_sparse_index_preserves_mak_breakdown_and_oe_totals(snapshot, monkeypatch):
    """A filtered snapshot keeps source indices; MAK values must follow rows."""
    page = _page()
    selected = snapshot.loc[[0, 2, 8, 9]].copy()
    selected["OE-Cluster"] = selected["Organisationseinheit"].map({"A": "Nord", "B": "Sued"})
    captured = []
    monkeypatch.setattr(page, "_render_oe_soll_ist_comparison", lambda *args, **kwargs: None)
    monkeypatch.setattr(page, "render_kpi_cards_styled", lambda *_: None)
    monkeypatch.setattr(page, "THEMENFELDER_SOLL", {"Organisation": [("OE", "Organisationseinheit")]})
    monkeypatch.setattr(page, "render_single_comparison",
                        lambda df, *args, **kwargs: captured.append(
                            df[["Organisationseinheit", kwargs["ist_col"], kwargs["soll_col"]]].copy()))
    monkeypatch.setattr(page, "_analyze_ist_vs_soll_mak_data_clean", lambda *_: {})
    monkeypatch.setattr(page, "render_management_summary", lambda *_: None)
    monkeypatch.setattr(page.st, "markdown", lambda *args, **kwargs: None)
    page.render_ist_vs_soll_mak_tab(selected)
    assert len(captured) == 1
    rows = captured[0]
    assert rows.index.tolist() == [0, 2, 8, 9]
    assert rows.IST_MAK_View.tolist() == pytest.approx([0.6, 0.5, 1.0, 1.0])
    assert rows.SOLL_MAK_View.tolist() == pytest.approx([1.0, 0.5, 1.0, 1.0])
    per_oe = rows.groupby("Organisationseinheit")[["IST_MAK_View", "SOLL_MAK_View"]].sum()
    assert per_oe.loc["A"].tolist() == pytest.approx([2.1, 2.5])
    assert per_oe.loc["B"].tolist() == pytest.approx([1.0, 1.0])
    chart = page._build_oe_soll_ist_comparison(selected, "Organisationseinheit", "MAK")
    assert chart[["IST", "SOLL"]].sum().tolist() == pytest.approx([3.1, 3.5])
    clusters = page._build_oe_soll_ist_comparison(selected, "OE-Cluster", "MAK")
    assert clusters[["IST", "SOLL"]].sum().tolist() == pytest.approx([3.1, 3.5])


@pytest.mark.parametrize("metric, expected_ist, expected_soll", [
    ("MAK", 4.6, 6.51), ("Köpfe", 7, 7),
])
def test_chart_limit_search_and_sort_never_change_full_oe_totals(
        snapshot, metric, expected_ist, expected_soll):
    page = _page()
    result = page._build_oe_soll_ist_comparison(snapshot, "Organisationseinheit", metric)
    top_one = page._select_oe_soll_ist_chart_rows(result, "Organisationseinheit", limit=1)
    assert top_one["Organisationseinheit"].tolist() == ["A"]
    searched = page._select_oe_soll_ist_chart_rows(
        result, "Organisationseinheit", search="b", limit=20)
    assert searched["Organisationseinheit"].tolist() == ["B"]
    largest_gap = page._select_oe_soll_ist_chart_rows(
        result, "Organisationseinheit", sort_by="Größte Unterdeckung", limit=1)
    assert largest_gap["Organisationseinheit"].tolist() == ["A"]
    all_rows = page._select_oe_soll_ist_chart_rows(result, "Organisationseinheit", limit=None)
    assert len(all_rows) == 2
    assert all_rows.IST.sum() == pytest.approx(expected_ist)
    assert all_rows.SOLL.sum() == pytest.approx(expected_soll)


def test_heads_oe_chart_uses_integer_labels(snapshot):
    page = _page()
    result = page._build_oe_soll_ist_comparison(snapshot, "Organisationseinheit", "Köpfe")
    chart = page.create_comparison_chart(result, "Organisationseinheit", decimals=0)
    assert all("," not in label for trace in chart.data for label in trace.text)


@pytest.mark.parametrize("oe, expected", [
    ("A", (5, 1, 6, 4, 5, 1, 6)),
    ("B", (1, 0, 1, 1, 1, 0, 1)),
])
def test_heads_scope_bridge_reconciles_grade_matrix_to_oe_chart(snapshot, oe, expected):
    page = _page()
    selected = _selected(snapshot, oe)
    heads = page._build_soll_ist_koepfe_from_snapshot(selected)
    bridge = page._build_koepfe_scope_bridge(
        selected, heads["work_df"], len(heads["work_df"]),
        heads["n_no_soll_eg"], heads["summary"])
    assert tuple(bridge.values()) == expected
    assert bridge["graded_positions"] + bridge["no_target_grade"] == bridge["all_positions"]
    assert bridge["regular_filled"] + bridge["outside_regular"] == bridge["all_filled"]
    oe_chart = page._build_oe_soll_ist_comparison(selected, "Organisationseinheit", "Köpfe")
    assert int(oe_chart.SOLL.sum()) == bridge["all_positions"]
    assert int(oe_chart.IST.sum()) == bridge["all_filled"]
