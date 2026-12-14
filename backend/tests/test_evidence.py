import asyncio
import io
import os
import re
from uuid import uuid4

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook
from PIL import Image
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Table, TableStyle
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.evidence.extract import extract, profile_tables
from app.evidence.worker import process_one
from app.main import create_app
from test_foundation import ORIGIN, settings


def test_office_and_image_citation_locations():
    png = io.BytesIO()
    Image.new("RGB", (3, 5)).save(png, format="PNG")
    assert extract(".png", png.getvalue())[0].claim["height"] == 5

    doc = Document()
    doc.add_paragraph("Claims operations")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "7 turns"
    png.seek(0)
    doc.add_picture(png)
    word = io.BytesIO()
    doc.save(word)
    items = extract(".docx", word.getvalue())
    assert [(item.locator, item.claim["kind"]) for item in items] == [
        ({"block": 1}, "text"), ({"block": 2, "row": 1}, "table_row"),
        ({"block": 3, "image": 1}, "image"),
    ]

    workbook = Workbook()
    workbook.active.title = "Traffic"
    workbook.active.append(["volume", 7])
    stream = io.BytesIO()
    workbook.save(stream)
    item = extract(".xlsx", stream.getvalue())[0]
    assert item.locator == {"sheet": "Traffic", "row": 1}
    assert item.claim["value"] == ["volume", 7]


def test_reading_order_and_numeric_profiles():
    pdf = io.BytesIO()
    canvas = Canvas(pdf)
    canvas.drawString(60, 740, "Support volumes")
    table = Table([["Metric", "Count"], ["Tickets", "20"]], colWidths=[120, 80], rowHeights=[22, 22])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, (0, 0, 0))]))
    table.wrapOn(canvas, 200, 60)
    table.drawOn(canvas, 60, 658)
    canvas.drawString(60, 625, "Escalation procedures")
    canvas.save()
    refs = extract(".pdf", pdf.getvalue())
    assert [ref.claim["value"] for ref in refs] == [
        "Support volumes", ["Metric", "Count"], ["Tickets", "20"], "Escalation procedures",
    ]
    doc = Document()
    doc.add_heading("Support volumes", level=1)
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "20 monthly tickets"
    word = io.BytesIO()
    doc.save(word)
    heading, row = extract(".docx", word.getvalue())
    assert heading.claim["kind"] == "heading"
    assert row.locator["section_block"] == heading.locator["block"]
    profile, = profile_tables(extract(".csv", b"month,tickets\nJune,7\nJuly,13\nAugust,missing\n"))
    assert profile["headers"] == ["month", "tickets"]
    assert profile["row_count"] == 3
    assert profile["numeric_columns"] == [
        {"column": 2, "numeric_count": 2, "sum": 20, "average": 10, "p95": 13, "min": 7, "max": 13},
    ]


def test_sparse_stacked_tables_preserve_headers_and_numeric_bounds():
    data = b"Operations report\n\nAPI path,Daily requests\n/orders,\"1,200\"\n\nMonth,Invoices\nJune,210\nJuly,340\n"
    first, second = profile_tables(extract(".csv", data))
    assert (first["header_row"], second["header_row"], second["last_row"]) == (3, 6, 8)
    assert first["numeric_columns"][0]["sum"] == 1200
    assert second["numeric_columns"][0]["max"] == 340


def test_powerpoint_reads_slide_order():
    import zipfile
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as deck:
        deck.writestr("ppt/presentation.xml", """<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
          xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldIdLst><p:sldId r:id="r2"/>
          <p:sldId r:id="r1"/></p:sldIdLst></p:presentation>""")
        deck.writestr("ppt/_rels/presentation.xml.rels", """<Relationships>
          <Relationship Id="r1" Target="slides/slide1.xml"/><Relationship Id="r2" Target="slides/slide2.xml"/></Relationships>""")
        for number, content in [(1, "12,000 invoices per month"), (2, "Architecture review")]:
            deck.writestr(f"ppt/slides/slide{number}.xml", f"""<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
              xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:sp><p:txBody><a:p><a:r>
              <a:t>{content}</a:t></a:r></a:p></p:txBody></p:sp></p:sld>""")
    refs = extract(".pptx", stream.getvalue())
    assert [(item.locator["slide"], item.quote) for item in refs] == [(1, "Architecture review"), (2, "12,000 invoices per month")]


def test_upload_worker_retry_sse_reconnect_and_isolation(tmp_path):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL must point to a disposable, migrated PostgreSQL database")
    config = settings(url).model_copy(update={"storage_root": tmp_path})
    app = create_app(config)
    headers = {"Origin": ORIGIN}

    def sign_in(client):
        name = "t" + uuid4().hex
        identity = {"username": name, "password": "integration-test-password"}
        assert client.post("/api/v1/auth/register", json={**identity, "email": name + "@example.test"}).status_code == 201
        assert client.post("/api/v1/auth/login", json=identity).status_code == 200

    with TestClient(app, headers=headers) as owner, TestClient(create_app(config), headers=headers) as other:
        sign_in(owner)
        sign_in(other)
        response = owner.post("/graphql", json={
            "query": 'mutation { createWorkspace(input:{desiredSolution:"Assess evidence"}) { id latestVersionId } }',
        })
        created = response.json()["data"]["createWorkspace"]
        workspace, baseline = created["id"], created["latestVersionId"]
        path = f"/api/v1/workspaces/{workspace}/artifacts"
        assert owner.post(path, json={"public_url": "https://example.test/evidence.pdf"}).status_code == 415
        file = {"file": ("tickets.csv", b"month,count\nJune,7\n", "text/csv")}
        assert other.post(path, files=file).status_code == 404
        upload = owner.post(path, files=file)
        assert upload.status_code == 202
        artifact = upload.json()["artifact_id"]
        event_path = f"/api/v1/jobs/{upload.json()['job_id']}/events"
        assert other.get(event_path).status_code == 404

        class IntermittentStorage:
            def __init__(self):
                self.calls = 0

            async def read(self, *args):
                self.calls += 1
                if self.calls == 1:
                    raise OSError("temporary storage failure")
                return await app.state.storage.read(*args)

        async def process():
            engine = create_async_engine(url)
            store = IntermittentStorage()
            try:
                assert await process_one(engine, store)
                assert await process_one(engine, store)
            finally:
                await engine.dispose()

        asyncio.run(process())
        all_events = owner.get(event_path)
        assert re.findall(r"^id: (\d+)$", all_events.text, re.M) == ["1", "2", "3", "4", "5"]
        assert '"status": "retrying"' in all_events.text
        resumed = owner.get(event_path, headers={"Last-Event-ID": "3"})
        assert re.findall(r"^id: (\d+)$", resumed.text, re.M) == ["4", "5"]
        assert "event: completed" in resumed.text
        refs = owner.get(f"{path}/{artifact}/references").json()
        assert [entry["locator"]["row"] for entry in refs] == [1, 2]
        assert refs[1]["extracted_claim"]["value"] == ["June", "7"]
        assert owner.get(f"{path}/{artifact}/content").content == file["file"][1]
        assert other.get(f"{path}/{artifact}/content").status_code == 404

        second = owner.post(path, files={"file": ("recovered.txt", b"Expected active users: 60", "text/plain")}).json()

        async def recover_expired_worker():
            engine = create_async_engine(url)

            class DelayedStorage:
                async def read(self, *args):
                    async with engine.begin() as db:
                        await db.execute(
                            text("UPDATE job_runs SET lease_until = now() - interval '1 second' WHERE id = :id"),
                            {"id": second["job_id"]},
                        )
                    assert await process_one(engine, app.state.storage)
                    return await app.state.storage.read(*args)

            try:
                assert await process_one(engine, DelayedStorage())
            finally:
                await engine.dispose()

        asyncio.run(recover_expired_worker())
        recovered_events = owner.get(f"/api/v1/jobs/{second['job_id']}/events").text
        assert recovered_events.count("event: completed") == 1
        assert len(owner.get(f"{path}/{second['artifact_id']}/references").json()) == 1
        proposed = owner.get(f"/api/v1/workspaces/{workspace}/versions/{baseline}/workload-proposal").json()
        active_users = next(field for field in proposed["fields"] if field["path"] == "expected.active_users")
        assert active_users["options"][0]["sources"][0]["artifact_id"] == second["artifact_id"]
        assert active_users["options"][0]["status"] == "inferred"

        reference = refs[1]["id"]
        confirm = {
            "query": """mutation($w:UUID!, $v:UUID!, $ref:UUID!, $rev:Int!, $value:String, $why:String) {
                confirmEvidenceClaim(workspaceId:$w, versionId:$v, referenceId:$ref,
                    expectedRevision:$rev, overrideValue:$value, rationale:$why) { dagState }
            }""",
            "variables": {"w": workspace, "v": baseline, "ref": reference, "rev": 0},
        }
        assert other.post("/graphql", json=confirm).json()["errors"][0]["extensions"]["code"] == "NOT_FOUND"
        reviewed = owner.post("/graphql", json=confirm).json()["data"]["confirmEvidenceClaim"]["dagState"]
        assert reviewed["step2"]["reviews"][reference]["status"] == "evidence_backed"
        assert owner.post("/graphql", json=confirm).json()["errors"][0]["extensions"]["code"] == "CONFLICT"
        fork = owner.post("/graphql", json={
            "query": """mutation($w:UUID!, $v:UUID!) {
                forkAssessmentVersion(workspaceId:$w, versionId:$v) { id versionLabel parentVersionId dagState }
            }""",
            "variables": {"w": workspace, "v": baseline},
        }).json()["data"]["forkAssessmentVersion"]
        assert fork["versionLabel"] == "v1.1" and fork["parentVersionId"] == baseline
        assert fork["dagState"]["step2"]["reviews"][reference]["value"] == ["June", "7"]
        confirm["variables"].update(v=fork["id"], rev=1, value="June, 8", why="Reconciled with the source owner")
        reviewed = owner.post("/graphql", json=confirm).json()["data"]["confirmEvidenceClaim"]["dagState"]
        assert reviewed["step2"]["reviews"][reference]["status"] == "user_overridden"
        original = owner.post("/graphql", json={
            "query": "query($id:UUID!){ assessmentVersion(id:$id){ dagState } }",
            "variables": {"id": baseline},
        }).json()["data"]["assessmentVersion"]["dagState"]
        assert original["step2"]["reviews"][reference]["value"] == ["June", "7"]
