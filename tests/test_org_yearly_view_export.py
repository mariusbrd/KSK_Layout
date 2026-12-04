from io import BytesIO
from zipfile import ZipFile

import pandas as pd
import pytest

from test_org_simulation_stock import _app
from test_org_simulation_reconciliation import _bridge_context
from components.org_simulation_yearly import build_yearly_summary_table, build_yearly_view
from utils.org_simulation_events import build_simulation_event_summary
from utils.org_simulation_export import append_yearly_export, build_org_simulation_export_bytes, export_fingerprint
from utils.org_yearly_view_export import build_stock_slide_table, build_yearly_oe_bulk_zip, prepare_yearly_view_export


def test_yearly_event_export_lists_all_starting_positions_without_splitting_effects():
    events = pd.DataFrame({
        "persnr": ["1", "000001", "2", "3"],
        "event_date": pd.to_datetime(["2027-12-31"] * 4),
        "Jahr": [2027] * 4,
        "Organisationseinheit": ["OE1"] * 4,
        "OE-Cluster": ["A"] * 4,
        "Ereignisquelle": ["departure_events", "departure_events", "departure_events", "accession_events"],
        "Ereignisart": ["QUIT", "ATZ_AR_TO_FR", "RETIREMENT", "New_Hire"],
        "Kategorie": ["Personalabgang", "Kapazitätsänderung", "Personalabgang", "Externer Zugang"],
        "Köpfe-Veränderung": [-1, 0, -1, 1],
        "MAK-Veränderung": [-0.8, -0.2, -1.0, 1.0],
        "Abgänge": [1, 0, 1, 0],
        "Zugänge": [0, 0, 0, 1],
    })
    baseline = pd.DataFrame({
        "PersNr": ["000001", "1", "1", "000002", "000003", "000001"],
        "Planstelle": ["Beratung", "Sachbearbeitung", "Beratung", "Leitung", "Altbestand", "Vakant"],
        "Is_Vacant": [False, False, False, False, False, True],
    })
    summary = {
        "run_signature": "run-1", "metadata": {"base_date": "2026-12-31", "target_date": "2027-12-31"}, "events": events,
        "annual_oe": pd.DataFrame(), "annual_cluster": pd.DataFrame(),
        "total_oe": pd.DataFrame(), "total_cluster": pd.DataFrame(),
        "stock_basis": {"baseline_snapshot": baseline},
    }
    tables, context = {}, {"Laufkennung": "run-1"}
    append_yearly_export(tables, context, summary, None)
    basis = tables["Jahres_Ereignisbasis"]
    assert basis["Planstellenbezeichnung"].tolist() == [
        "Beratung, Sachbearbeitung", "Beratung, Sachbearbeitung", "Leitung", ""
    ]
    assert len(basis) == len(events)
    for column in ("Köpfe-Veränderung", "MAK-Veränderung"):
        assert basis[column].sum() == pytest.approx(events[column].sum())
    book = pd.ExcelFile(BytesIO(build_org_simulation_export_bytes(tables, context)))
    inventory = pd.read_excel(book, "Exportinventar").set_index("Bereich")
    sheet = inventory.loc["Jahres_Ereignisbasis", "Tabellenblatt"]
    actual = pd.read_excel(book, sheet)
    assert actual["Planstellenbezeichnung"].iloc[:3].tolist() == basis["Planstellenbezeichnung"].iloc[:3].tolist()
    assert pd.isna(actual["Planstellenbezeichnung"].iloc[3])


@pytest.mark.parametrize("level,metric", [("Organisationseinheit", "Köpfe"), ("OE-Cluster", "MAK")])
def test_selected_stock_workbook_equals_visible_selection(level, metric):
    summary = build_simulation_event_summary(_bridge_context("atz_ruhend"), expected_run_signature="a")
    app = _app(summary)
    app.session_state["global_metric_view"] = metric
    app.radio(key="org_stock_level").set_value(level).run()
    assert not app.exception
    assert any(button.label == "Excel exportieren" for button in app.button)
    view = app.session_state["view"]
    tables, context = prepare_yearly_view_export(summary, view, stock=True)
    assert list(tables)[:2] == ["Bestand_Folienvorlage_MAK", "Bestand_Folienvorlage_Koepfe"]
    before = export_fingerprint(tables, context)
    book = pd.ExcelFile(BytesIO(build_org_simulation_export_bytes(tables, context)))
    assert book.sheet_names[1:3] == ["01_Bestand_Folienvorlage_MAK", "02_Bestand_Folienvorlage_Koepfe"]
    inventory = pd.read_excel(book, "Exportinventar").set_index("Bereich")
    actual = pd.read_excel(book, inventory.loc["Bestand_Auswahl_Grafik", "Tabellenblatt"])
    pd.testing.assert_frame_equal(actual, view["chart"].reset_index(drop=True), check_dtype=False)
    assert {"Lineage_Report", "Transformations_Lineage", "Input_Lineage"}.issubset(book.sheet_names)
    assert export_fingerprint(tables, context) == before
    changed = dict(view, metric="MAK" if metric == "Köpfe" else "Köpfe")
    assert export_fingerprint(*prepare_yearly_view_export(summary, changed, stock=True)) != before


def test_stock_workbook_uses_monte_carlo_mean_and_names_reference_audit():
    summary = build_simulation_event_summary(_bridge_context("atz_ruhend"), expected_run_signature="a")
    app = _app(summary)
    assert not app.exception
    view = app.session_state["view"].copy()
    view["monte_carlo_bands"] = pd.DataFrame({
        "Stichtag": ["2027-12-31"], "Organisation": ["A"],
        "Referenzlauf": [4.0], "mean": [5.0], "lower": [3.0], "upper": [7.0]})
    view["monte_carlo_metadata"] = {"Anzahl Läufe": 2, "Band": "P10–P90",
                                     "Seed-Paare": "((42, 42), (43, 43))"}
    tables, context = prepare_yearly_view_export(summary, view, stock=True)
    assert tables["MC_Jahresbestand_Auswahl"]["Mittelwert"].tolist() == [5.0]
    assert tables["MC_Jahresbestand_Info"].set_index("Merkmal").loc["Band", "Wert"] == "P10–P90"
    assert tables["Bestand_Auswahl_Grafik"][f"Bestand-{view['metric']}"].tolist() == [5.0]
    pd.testing.assert_frame_equal(tables["Ref_Bestand_Auswahl_Grafik"], view["chart"])
    assert "Bestand_Folienvorlage_MAK" not in tables
    assert "Ref_Bestand_Folienvorlage_MAK" in tables
    assert "Ref_Bestand_Überleitung_vollständig" in tables
    book = pd.ExcelFile(BytesIO(build_org_simulation_export_bytes(tables, context)))
    assert list(tables)[:2] == ["Ref_Bestand_Folienvorlage_MAK",
                                "Ref_Bestand_Folienvorlage_Koepfe"]
    assert book.sheet_names[1:3] == ["01_Ref_Bestand_Folienvorlage_MAK"[:31],
                                     "02_Ref_Bestand_Folienvorlage_Koepfe"[:31]]
    assert len(book.sheet_names) == len(set(book.sheet_names))


def test_stock_slide_table_uses_reporting_events_and_separates_departure_reasons():
    summary = build_simulation_event_summary(_bridge_context("atz_ruhend"), expected_run_signature="a")
    app = _app(summary)
    app.radio(key="org_stock_level").set_value("Gesamt").run()
    app.session_state["global_metric_view"] = "MAK"
    app.run()
    assert not app.exception
    view = app.session_state["view"]
    tables, _ = prepare_yearly_view_export(summary, view, stock=True)
    slide = tables["Bestand_Folienvorlage_MAK"].set_index("Kennzahl")
    headcount = tables["Bestand_Folienvorlage_Koepfe"].set_index("Kennzahl")
    years = [col for col in slide if isinstance(col, int)]
    assert years
    assert "Verbleibender heutiger Bestand" in slide.index
    assert "Abgänge durch Fluktuation" in slide.index
    assert "Renteneintritte (inkl. ATZ)" in slide.index
    assert "Rente nach ATZ-Vertragsende" in slide.index

    events = summary["stock_reconciliation"]["reporting_events"]
    for year in years:
        yearly = events.loc[events["Jahr"].eq(year)]
        quit_loss = -yearly.loc[yearly["Ereignisart"].eq("QUIT"), "MAK-Veränderung"].sum()
        retirement_loss = -yearly.loc[
            yearly["Ereignisart"].isin(["RETIREMENT", "ATZ_END", "ATZ_AR_TO_FR"]), "MAK-Veränderung"
        ].sum()
        assert slide.loc["Abgänge durch Fluktuation", year] == pytest.approx(quit_loss)
        assert slide.loc["Renteneintritte (inkl. ATZ)", year] == pytest.approx(retirement_loss)
        assert slide.loc["Renteneintritte (inkl. ATZ)", year] == pytest.approx(
            slide.loc["Rente (direkt)", year]
            + slide.loc["Rente nach ATZ-Vertragsende", year]
            + slide.loc["ATZ-Freistellung", year]
        )
    assert slide.loc["Verbleibender heutiger Bestand", "Start"] == pytest.approx(
        summary["stock_reconciliation"]["annual"].loc[
            lambda frame: frame["Ebene"].eq("Gesamt") & frame["Art"].eq("Ausgangsstichtag"),
            "Bestand-MAK",
        ].iloc[0]
    )
    assert headcount.loc["Verbleibender heutiger Bestand", "Start"] == pytest.approx(
        summary["stock_reconciliation"]["annual"].loc[
            lambda frame: frame["Ebene"].eq("Gesamt") & frame["Art"].eq("Ausgangsstichtag"),
            "Bestand-Köpfe",
        ].iloc[0]
    )
    for year in years:
        yearly = events.loc[events["Jahr"].eq(year)]
        assert headcount.loc["Abgänge durch Fluktuation", year] == pytest.approx(
            -yearly.loc[yearly["Ereignisart"].eq("QUIT"), "Köpfe-Veränderung"].sum()
        )
        assert headcount.loc["Renteneintritte (inkl. ATZ)", year] == pytest.approx(
            headcount.loc["Rente (direkt)", year] + headcount.loc["Rente nach ATZ-Vertragsende", year]
        )
        assert headcount.loc["ATZ-Freistellung", year] == 0

    # The reference run has no positive ATZ release in this selection. Add a
    # reporting event to verify the MAK subtotal includes that capacity loss.
    release = events.iloc[[0]].copy()
    release["Jahr"] = years[0]
    release["Ereignisart"] = "ATZ_AR_TO_FR"
    release["MAK-Veränderung"] = -1.25
    release["Köpfe-Veränderung"] = 0
    changed = dict(summary)
    changed["stock_reconciliation"] = dict(summary["stock_reconciliation"])
    changed["stock_reconciliation"]["reporting_events"] = pd.concat([events, release], ignore_index=True)
    mak_with_release = build_stock_slide_table(changed, view, metric="MAK").set_index("Kennzahl")
    heads_with_release = build_stock_slide_table(changed, view, metric="Köpfe").set_index("Kennzahl")
    assert mak_with_release.loc["Renteneintritte (inkl. ATZ)", years[0]] == pytest.approx(
        slide.loc["Renteneintritte (inkl. ATZ)", years[0]] + 1.25
    )
    assert heads_with_release.loc["Renteneintritte (inkl. ATZ)", years[0]] == headcount.loc[
        "Renteneintritte (inkl. ATZ)", years[0]
    ]

    source = summary["annual_oe"]
    event_view = build_yearly_view(
        summary, dimension="Organisationseinheit", years=[int(source.Jahr.iloc[0])],
        organizations=[source.Organisationseinheit.iloc[0]],
        event_types=[source.Ereignisart.iloc[0]], metric="MAK-Veränderung",
    )
    event_tables, event_context = prepare_yearly_view_export(summary, event_view, stock_view=view)
    assert list(event_tables)[:2] == ["Bestand_Folienvorlage_MAK", "Bestand_Folienvorlage_Koepfe"]
    event_book = pd.ExcelFile(BytesIO(build_org_simulation_export_bytes(event_tables, event_context)))
    assert event_book.sheet_names[1:3] == ["01_Bestand_Folienvorlage_MAK", "02_Bestand_Folienvorlage_Koepfe"]

    mc_stock_view = dict(view, monte_carlo_bands=pd.DataFrame({
        "Stichtag": ["2027-12-31"], "Organisation": ["A"],
        "Referenzlauf": [4.0], "mean": [5.0], "lower": [3.0], "upper": [7.0],
    }), monte_carlo_metadata={"Anzahl Läufe": 2, "Band": "P10–P90"})
    mc_event_view = dict(event_view)
    mc_event_view["summary_table"] = build_yearly_summary_table(event_view)
    mc_event_view["reference_details"] = event_view["details"].copy()
    mc_event_view["reference_summary_table"] = mc_event_view["summary_table"].copy()
    mc_event_view["monte_carlo_bands"] = event_view["chart"].rename(
        columns={event_view["metric"]: "mean"}).assign(
            lower=lambda frame: frame["mean"], upper=lambda frame: frame["mean"],
            Referenzlauf=lambda frame: frame["mean"])
    mc_event_view["monte_carlo_metadata"] = {"Anzahl Läufe": 2, "Band": "P10–P90"}
    mc_tables, mc_context = prepare_yearly_view_export(
        summary, mc_event_view, stock_view=mc_stock_view)
    assert "Seed 0" in mc_context["Folienvorlage"]["Mehrlaufstatus"]
    assert list(mc_tables)[:2] == ["Ref_Bestand_Folienvorlage_MAK",
                                   "Ref_Bestand_Folienvorlage_Koepfe"]
    mc_book = pd.ExcelFile(BytesIO(build_org_simulation_export_bytes(mc_tables, mc_context)))
    assert mc_book.sheet_names[1:3] == ["01_Ref_Bestand_Folienvorlage_MAK"[:31],
                                       "02_Ref_Bestand_Folienvorlage_Koepfe"[:31]]


def test_event_export_preserves_year_org_and_type_selection():
    summary = build_simulation_event_summary(_bridge_context("atz_ruhend"), expected_run_signature="a")
    source = summary["annual_oe"]
    view = build_yearly_view(summary, dimension="Organisationseinheit", years=[int(source.Jahr.iloc[0])],
                             organizations=[source.Organisationseinheit.iloc[0]],
                             event_types=[source.Ereignisart.iloc[0]], metric="MAK-Veränderung")
    tables, context = prepare_yearly_view_export(summary, view)
    pd.testing.assert_frame_equal(tables["Jahresauswahl_Grafik"], view["chart"], check_exact=True)
    assert context["Jahresauswertung"]["Auswahl"]["Ereignisarten"] == view["event_types"]
    with pytest.raises(ValueError):
        prepare_yearly_view_export(summary, dict(view, run_signature="wrong"))


def test_yearly_export_tables_are_built_only_on_download(monkeypatch):
    from utils import org_yearly_view_export as module
    from components import ui_compat

    summary = build_simulation_event_summary(_bridge_context("atz_ruhend"), expected_run_signature="a")
    source = summary["annual_oe"]
    view = build_yearly_view(summary, dimension="Organisationseinheit",
                             years=sorted(source.Jahr.unique()),
                             organizations=sorted(source.Organisationseinheit.unique()),
                             event_types=sorted(source.Ereignisart.unique()), metric="Abgänge")
    calls = []
    original = module.prepare_yearly_view_export

    def counted(*args, **kwargs):
        calls.append("build")
        return original(*args, **kwargs)

    captured = {}
    monkeypatch.setattr(module, "prepare_yearly_view_export", counted)
    monkeypatch.setattr(ui_compat, "lazy_excel_download_button_compat",
                        lambda **kwargs: captured.setdefault(kwargs["label"], kwargs))
    module.render_yearly_view_export(summary, view)
    assert calls == []
    assert captured["Excel exportieren"]["fingerprint"]
    assert "Alle OEs als ZIP" in captured
    assert captured["Excel exportieren"]["data_builder"]()
    assert calls == ["build"]


def test_bulk_zip_contains_distinct_oe_workbooks_with_only_selected_oe_data():
    summary = build_simulation_event_summary(_bridge_context("atz_ruhend"), expected_run_signature="a")
    app = _app(summary)
    app.radio(key="org_stock_level").set_value("Organisationseinheit").run()
    assert not app.exception
    view = app.session_state["view"]
    assert len(view["organizations"]) >= 2
    payload = build_yearly_oe_bulk_zip(summary, view, stock=True)
    with ZipFile(BytesIO(payload)) as archive:
        names = archive.namelist()
        assert names[0] == "00_Gesamt_ausgewaehlte_Einheiten.xlsx"
        assert len(names) == len(view["organizations"]) + 1
        for oe, name in zip(view["organizations"], names[1:]):
            assert oe in name and name.endswith(".xlsx")
            book = pd.ExcelFile(BytesIO(archive.read(name)))
            assert book.sheet_names[1:3] == ["01_Bestand_Folienvorlage_MAK", "02_Bestand_Folienvorlage_Koepfe"]
            inventory = pd.read_excel(book, "Exportinventar").set_index("Bereich")
            actual = pd.read_excel(book, inventory.loc["Bestand_Auswahl_Grafik", "Tabellenblatt"])
            expected = view["chart"].loc[view["chart"].Organisation.eq(oe)].reset_index(drop=True)
            pd.testing.assert_frame_equal(actual, expected, check_dtype=False)
            assert not any("vollständig" in item.lower() for item in inventory.index)


def test_cluster_stock_zip_button_and_each_workbook_scope(monkeypatch):
    from utils import org_yearly_view_export as module
    from components import ui_compat

    summary = build_simulation_event_summary(_bridge_context("atz_ruhend"), expected_run_signature="a")
    app = _app(summary)
    app.radio(key="org_stock_level").set_value("OE-Cluster").run()
    assert not app.exception
    view = app.session_state["view"]
    captured = {}
    monkeypatch.setattr(ui_compat, "lazy_excel_download_button_compat",
                        lambda **kwargs: captured.setdefault(kwargs["label"], kwargs))
    module.render_yearly_view_export(summary, view, stock=True)
    assert "Alle OE-Cluster als ZIP" in captured
    with ZipFile(BytesIO(build_yearly_oe_bulk_zip(summary, view, stock=True))) as archive:
        assert len(archive.namelist()) == len(view["organizations"]) + 1
        for cluster, name in zip(view["organizations"], archive.namelist()[1:]):
            assert name.startswith("OE_Cluster_") and cluster in name
            book = pd.ExcelFile(BytesIO(archive.read(name)))
            inventory = pd.read_excel(book, "Exportinventar").set_index("Bereich")
            actual = pd.read_excel(book, inventory.loc["Bestand_Auswahl_Grafik", "Tabellenblatt"])
            expected = view["chart"].loc[view["chart"].Organisation.eq(cluster)].reset_index(drop=True)
            pd.testing.assert_frame_equal(actual, expected, check_dtype=False)
            overview = pd.read_excel(book, "00_Zusammenfassung")
            assert overview.loc[overview["Kennzahl / Information"].eq("Organisation(en)"),
                                "Einzellauf"].iloc[0] == cluster


def test_bulk_zip_adds_2031_tables_from_same_long_run(monkeypatch):
    from utils import org_yearly_view_export as export
    from utils import monte_carlo_filtered_org as filtered
    from utils import org_yearly_summary_export as overview
    from utils import org_yearly_scenario_export as slides

    seen = []
    monkeypatch.setattr(filtered, "decode_snapshot", lambda blob: pd.DataFrame())
    monkeypatch.setattr(overview, "build_oe_summary", lambda *args, **kwargs:
                        (seen.append(("summary", kwargs.get("horizon_date"),
                                      tuple(args[1]["organizations"]))) or pd.DataFrame()))
    monkeypatch.setattr(slides, "build_scenario_stock_slide", lambda *args, **kwargs:
                        (seen.append(("slide", tuple(args[1]["years"]),
                                      tuple(args[1]["organizations"]))) or pd.DataFrame()))
    monkeypatch.setattr(export, "prepare_yearly_view_export", lambda *args, **kwargs:
                        ({"Zusammenfassung": pd.DataFrame(),
                          "Bestand_Folienvorlage_MAK": pd.DataFrame()}, {}))
    monkeypatch.setattr(export, "build_org_simulation_export_bytes",
                        lambda tables, context: ",".join(tables).encode())
    ensemble = {"count": 2, "org_intermediate_age_version": 1,
                "org_intermediate_age_snapshots": [b"a", b"b"],
                "org_filter_snapshots": [b"c", b"d"],
                "statistics": {"annual_stock_samples": [
                    ("2031-12-31", level, "A", metric, [1.0, 1.0])
                    for level in ("Organisationseinheit", "OE-Cluster")
                    for metric in ("heads", "mak")],
                    "departure_stock_samples": [
                        ("2031-12-31", "OE-Cluster", "A", "mak", [1.0, 2.0])]}}
    summary = {"metadata": {"target_date": pd.Timestamp(2036, 12, 31)},
               "stock_reconciliation": {"annual": pd.DataFrame({"Jahr": [2027, 2031, 2036]})}}
    view = {"level": "OE-Cluster", "organizations": ["A", "B"], "years": [2036]}
    with ZipFile(BytesIO(build_yearly_oe_bulk_zip(
            summary, view, stock=True, monte_carlo_ensemble=ensemble))) as archive:
        assert len(archive.namelist()) == 3
        for name in archive.namelist():
            content = archive.read(name).decode()
            assert "Zusammenfassung_2031" in content
            assert "Bestand_MAK_2031" in content
    assert ("summary", pd.Timestamp(2031, 12, 31), ("A", "B")) in seen
    assert ("slide", (2027, 2031, 2036), ("A", "B")) in seen
    assert ("slide", (2027, 2031, 2036), ("A",)) in seen
    assert ("slide", (2027, 2031, 2036), ("B",)) in seen
    ensemble.pop("org_intermediate_age_snapshots")
    with pytest.raises(ValueError, match="Monte-Carlo-Simulation bitte neu berechnen"):
        build_yearly_oe_bulk_zip(summary, view, stock=True, monte_carlo_ensemble=ensemble)


def test_event_bulk_zip_keeps_each_oe_year_matrix_separate():
    summary = build_simulation_event_summary(_bridge_context("atz_ruhend"), expected_run_signature="a")
    source = summary["annual_oe"]
    orgs = sorted(source.Organisationseinheit.unique())
    view = build_yearly_view(summary, dimension="Organisationseinheit",
                             years=sorted(source.Jahr.unique()), organizations=orgs,
                             event_types=sorted(source.Ereignisart.unique()), metric="Abgänge")
    view["summary_table"] = build_yearly_summary_table(view)
    with ZipFile(BytesIO(build_yearly_oe_bulk_zip(summary, view))) as archive:
        assert len(archive.namelist()) == len(orgs) + 1
        for oe, name in zip(orgs, archive.namelist()[1:]):
            assert oe in name
            book = pd.ExcelFile(BytesIO(archive.read(name)))
            inventory = pd.read_excel(book, "Exportinventar").set_index("Bereich")
            sheet = inventory.loc["Jahresauswahl_Matrix", "Tabellenblatt"]
            actual = pd.read_excel(book, sheet)
            assert actual.Organisationseinheit.tolist() == [oe]
            assert not any("vollständig" in item.lower() for item in inventory.index)


def test_cluster_event_zip_keeps_each_cluster_year_matrix_separate(monkeypatch):
    from utils import org_yearly_view_export as module
    from components import ui_compat

    summary = build_simulation_event_summary(_bridge_context("atz_ruhend"), expected_run_signature="a")
    source = summary["annual_cluster"]
    clusters = sorted(source["OE-Cluster"].unique())
    view = build_yearly_view(summary, dimension="OE-Cluster",
                             years=sorted(source.Jahr.unique()), organizations=clusters,
                             event_types=sorted(source.Ereignisart.unique()), metric="Abgänge")
    view["summary_table"] = build_yearly_summary_table(view)
    captured = {}
    monkeypatch.setattr(ui_compat, "lazy_excel_download_button_compat",
                        lambda **kwargs: captured.setdefault(kwargs["label"], kwargs))
    module.render_yearly_view_export(summary, view)
    assert "Alle OE-Cluster als ZIP" in captured
    with ZipFile(BytesIO(build_yearly_oe_bulk_zip(summary, view))) as archive:
        assert len(archive.namelist()) == len(clusters) + 1
        for cluster, name in zip(clusters, archive.namelist()[1:]):
            assert name.startswith("OE_Cluster_") and cluster in name
            book = pd.ExcelFile(BytesIO(archive.read(name)))
            inventory = pd.read_excel(book, "Exportinventar").set_index("Bereich")
            actual = pd.read_excel(book, inventory.loc["Jahresauswahl_Matrix", "Tabellenblatt"])
            assert actual["OE-Cluster"].tolist() == [cluster]


@pytest.mark.parametrize("dimension,metric", [("Organisationseinheit", "Köpfe"), ("OE-Cluster", "MAK")])
def test_individual_departure_matrices_match_existing_yearly_aggregation(dimension, metric):
    summary = build_simulation_event_summary(_bridge_context("atz_ruhend"), expected_run_signature="a")
    original = summary["events"].copy(deep=True)
    events = original.loc[original.Ereignisquelle.eq("departure_events")]
    event_types = sorted(events.Ereignisart.unique())[:2]
    source = summary["annual_oe" if dimension == "Organisationseinheit" else "annual_cluster"]
    organizations = sorted(source[dimension].unique())
    years = sorted(source.Jahr.unique())
    view = {"run_signature": "a", "level": dimension, "metric": metric,
            "organizations": organizations, "years": years, "event_types": event_types,
            "chart": pd.DataFrame(), "table": pd.DataFrame()}
    tables, context = prepare_yearly_view_export(summary, view, stock=True)
    inventory = tables["Abgangsmatrizen_Verzeichnis"]
    assert inventory.Ereignisart.tolist() == event_types
    book = pd.ExcelFile(BytesIO(build_org_simulation_export_bytes(tables, context)))
    sheets = pd.read_excel(book, "Exportinventar").set_index("Bereich")
    for row in inventory.itertuples(index=False):
        expected = build_yearly_view(summary, dimension=dimension, years=years,
                                    organizations=organizations, event_types=[row.Ereignisart],
                                    metric=f"{metric}-Veränderung")["table"].reset_index()
        pd.testing.assert_frame_equal(tables[row.Bereich], expected, check_exact=True)
        actual = pd.read_excel(book, sheets.loc[row.Bereich, "Tabellenblatt"])
        pd.testing.assert_frame_equal(actual, expected.rename_axis(None, axis=1), check_dtype=False)
    pd.testing.assert_frame_equal(summary["events"], original, check_exact=True)
    tables, _ = prepare_yearly_view_export(summary, dict(view, event_types=[]), stock=True)
    assert not any(name.startswith("Abgang_") for name in tables)
