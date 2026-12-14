from uuid import uuid4

import pytest

from app.evidence.knowledge import recommendation
from app.evidence.okf_compiler import Source, compile_graph


def workbook_rows(*values):
    artifact = uuid4()
    return [Source(id=uuid4(), artifact_id=artifact, file_name="Ticket history.xlsx",
                   locator={"sheet": "Service volumes", "row": row}, quote=str(value), value=value)
            for row, value in enumerate(values, 3)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("header", "values", "addresses"), [
    ([None, "Volume dimension", "Monthly range"], [1, "Total ticket volume", "30,000–35,000"], ["C4"]),
    (["Measure", "Monthly High", None, "Monthly Low"], ["Total monthly tickets", 35000, None, 30000], ["D4", "B4"]),
])
async def test_explicit_monthly_band_preserves_cells_and_leaves_headcount_open(header, values, addresses):
    rows = workbook_rows(header, values, ["Incident volume", 100, 9999], ["ticket volume", 1, 2000])
    graph = await compile_graph(1, rows)
    band, = [node for node in graph.nodes if node.attributes.get("path") == "expected.monthly_ticket_volume"]
    assert band.source_ref_ids == [rows[1].id]
    assert band.attributes["cells"] == addresses
    _, result = recommendation(graph, {}, False)
    ranges = result["ranges"]
    assert (ranges["expected.monthly_ticket_volume"]["range_low"], ranges["expected.monthly_ticket_volume"]["range_high"]) == (30000, 35000)
    assert ranges["expected.tickets_per_working_second"]["range_high"] == pytest.approx(35000 / 633600)
    assert ranges["expected.tickets_per_working_second"]["source_cells"] == {str(rows[1].id): addresses}
    for field in ("expected.active_users", "expected.turns_per_user"):
        assert field in result["missing_metrics"]
        assert ranges[field]["basis"] == "unconfirmed"


@pytest.mark.asyncio
async def test_unknown_period_or_reversed_bounds_are_not_inferred():
    graph = await compile_graph(1, workbook_rows(
        ["Metric", "Annual range"], ["Total ticket volume", "30,000–35,000"],
        ["Metric", "Monthly range"], ["Total ticket volume", "35,000–30,000"],
    ))
    assert all(node.attributes.get("path") != "expected.monthly_ticket_volume" for node in graph.nodes)
