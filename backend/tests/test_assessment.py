import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.assessment.engine import calculate, qualify
from app.assessment.models import AssessmentInput, BenchmarkImport, PriceImport
from app.assessment.proposals import proposal_version
from app.main import create_app
from test_foundation import ORIGIN, settings


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_workload_proposals_preserve_sources_conflicts_and_units():
    artifact = uuid4()
    references = [
        {"id": uuid4(), "artifact_id": artifact, "file_name": "traffic.csv", "locator": {"row": index},
         "extracted_claim": {"value": value}}
        for index, value in enumerate((
            ["Peak active users", "210 users"], ["Peak active users", "240"],
            ["Monthly tickets", "8,000"], ["Expected mean service time", "4 s"],
            ["Expected observation window", "2 hours"], ["Active concurrent users", "99"],
        ), 1)
    ]
    reviews = {str(references[3]["id"]): {"status": "user_overridden", "value": "500 ms"}}
    proposal = proposal_version(
        "Build a RAG assistant.\nExpected active users: 120\nExpected semantic cache hit rate: 25%",
        references, reviews,
    )
    fields = {item["path"]: item for item in proposal["fields"]}
    assert proposal["capabilities"] == ["Retrieval / RAG"]
    assert fields["expected.active_users"]["options"][0]["value"] == 120
    assert fields["expected.cache_hit_rate"]["options"][0]["value"] == .25
    assert fields["expected.service_seconds"]["options"][0]["value"] == .5
    assert fields["expected.service_seconds"]["options"][0]["sources"][0]["locator"] == {"row": 4}
    assert fields["expected.interval_seconds"]["options"][0]["value"] == 7200
    assert sorted(option["value"] for option in fields["peak.active_users"]["options"]) == [210, 240]
    assert len(fields) == 5


def inputs(mode="managed_api"):
    return AssessmentInput.model_validate({
        "task": "Search claims records", "mode": mode, "sku": "model-api-a" if mode == "managed_api" else "GPU A",
        "provider": "test", "region": "local", "model_id": "test-8b", "runtime": "engine-1", "precision": "BF16",
        "model_context": 8192, "availability_confirmed": True, "data_policy_confirmed": True,
        "estimated_calls_per_replica_second": 2, "ttft_slo_ms": 500, "tpot_slo_ms": 70,
        "input_usd_per_million": 2, "output_usd_per_million": 4, "gpu_usd_per_hour": 2,
        "parameters_b": 8, "gpu_memory_gib": 24, "kv_bytes_per_token": 65536,
        "cpu_seconds_per_call": .6, "ram_gib_per_replica": 10,
        "one_time_usd": 25, "ramp_months": 3, "month_one_adoption": .5,
        "components": [{"name": "Search", "monthly_usd": 50}],
        "cases": [
            {"name": name, "active_users": people, "interval_seconds": 60, "turns_per_user": 1,
             "calls_per_turn": 1, "service_seconds": 5, "user_tokens": 1000, "generation_tokens": 500}
            for name, people in zip(("low", "expected", "peak"), (60, 120, 240))
        ],
    })


def measured(config, result, *, bad_failure=False, bad_sku=False):
    return BenchmarkImport.model_validate({
        "model_id": config.model_id, "runtime": config.runtime, "precision": config.precision,
        "sku": "wrong-sku" if bad_sku else config.sku, "provider": config.provider, "region": config.region,
        "source": "Recorded fixture run", "tested_replicas": result["sizing"]["planned_replicas"],
        "gpus_per_replica": result["sizing"]["gpus_per_replica"],
        "measurements": [
            {"scenario": scenario, "observed_calls_per_second": 4,
             "sustained_calls_per_second": 3 if bad_failure and scenario == "failover" else 4,
             "p95_ttft_ms": 350, "p95_tpot_ms": 30, "max_in_flight": 20, "max_context_tokens": 1500,
             "tested_input_tokens": 1000, "tested_output_tokens": 500,
             "failed_replicas": int(scenario == "failover"), "error_rate": 0.001, "sample_requests": 200}
            for scenario in ("steady", "burst", "cold_start", "failover")
        ],
    })


def price_for(config, expiry):
    return PriceImport(provider=config.provider, region=config.region, sku=config.sku,
                       source="Recorded vendor quote", expires_at=expiry,
                       input_usd_per_million=3, output_usd_per_million=5, gpu_usd_per_hour=2.5)


def test_windows_calls_context_and_cost_ranges():
    config = inputs()
    result = calculate(config)
    low, expected, peak = result["cases"]
    assert expected["calls_per_second"] == 2
    assert expected["mean_in_flight"] == 10
    assert expected["context_tokens"] == 1500
    assert peak["tokens_per_minute"] == 360_000
    assert result["sizing"] == {"active_replicas": 2, "planned_replicas": 3,
                               "gpus_per_replica": 0, "total_gpus": 0, "billed_gpus": 0}
    assert expected["monthly_usd"] == pytest.approx(4658)
    assert result["monthly_cost_range_usd"] == [low["monthly_usd"], peak["monthly_usd"]]
    assert expected["cumulative_usd"][0] == pytest.approx(2379)
    assert expected["cumulative_usd"][2] > expected["cumulative_usd"][1]
    gpu = calculate(inputs("self_hosted"))
    assert gpu["sizing"]["gpus_per_replica"] == 1
    assert gpu["cases"][-1]["infrastructure"]["planned_host_vcpu"] == 4
    assert gpu["cases"][1]["monthly_usd"] == 4430
    reserved = price_for(inputs("self_hosted"), NOW + timedelta(days=1)).model_copy(
        update={"one_year_reservation_usd_per_vm": 2400, "gpus_per_billing_unit": 2},
    )
    assert calculate(inputs("self_hosted"), reserved)["cases"][1]["monthly_usd"] == 650
    with pytest.raises(ValueError, match="context"):
        calculate(config.model_copy(update={"model_context": 1200}))


def test_observed_units_and_architecture_drive_capacity():
    config = inputs("self_hosted")
    config = config.model_copy(update={"attention_layers": 28, "kv_heads": 4, "head_dimension": 128,
                                       "sequence_slots_per_replica": 2,
                                       "cases": [case.model_copy(update={"observed_work_units": (2 ** i) * 400})
                                                 for i, case in enumerate(config.cases)]})
    result = calculate(config)
    expected = result["cases"][1]
    assert expected["turns_per_second"] == 800 / config.cases[1].interval_seconds
    active = expected["infrastructure"]["active_replicas"]
    assert active * 2 >= expected["burst_in_flight"]
    from math import ceil
    kv = ceil(expected["burst_in_flight"] / active) * expected["context_tokens"] * 2 * 28 * 4 * 128 * 2
    assert expected["infrastructure"]["kv_cache_gib"] == pytest.approx(kv / 1024**3, abs=.001)


@pytest.mark.asyncio
async def test_azure_retail_reservation_retains_full_commitment(monkeypatch):
    import httpx
    from app.assessment.pricing import AzurePriceRequest, fetch_azure_price

    meter = str(uuid4())
    client = httpx.AsyncClient

    def retail(request):
        assert "priceType eq 'Reservation'" in request.url.params["$filter"]
        entry = {"meterId": meter, "armSkuName": "Standard_NC40ads_H100_v5", "armRegionName": "eastus",
                 "currencyCode": "USD", "type": "Reservation", "unitOfMeasure": "1 Hour",
                 "tierMinimumUnits": 0, "retailPrice": 8760}
        return httpx.Response(200, json={"Items": [{**entry, "reservationTerm": "1 Year"},
                                                 {**entry, "reservationTerm": "3 Years"}], "NextPageLink": None})

    monkeypatch.setattr("app.assessment.pricing.httpx.AsyncClient",
                        lambda **options: client(transport=httpx.MockTransport(retail), **options))
    price = await fetch_azure_price(AzurePriceRequest(sku="Standard_NC40ads_H100_v5", region="eastus",
                                 meter_id=meter, gpus_per_vm=2, pricing_term="one_year_reservation"))
    assert price.one_year_reservation_usd_per_vm == 8760
    assert price.gpu_usd_per_hour == .5


def test_independent_production_gate_failures():
    config = inputs()
    result = calculate(config)
    model = measured(config, result)
    fresh = price_for(config, NOW + timedelta(days=1))
    assert qualify(config, result, model, fresh, True, NOW)["ready"]
    expired = qualify(config, result, model, price_for(config, NOW), True, NOW)
    assert expired["gates"]["current_price"] is False
    wrong = qualify(config, result, measured(config, result, bad_sku=True), fresh, True, NOW)
    assert wrong["gates"]["compatible_benchmark"] is False
    shortfall = qualify(config, result, measured(config, result, bad_failure=True), fresh, True, NOW)
    assert shortfall["gates"]["compatible_benchmark"] is True
    assert shortfall["gates"]["failure_capacity"] is False
    assert qualify(config, result, model, fresh, False, NOW)["gates"]["operational_owner"] is False


def test_saved_assessment_preliminary_export_and_immutable_approval():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL must point to a disposable, migrated PostgreSQL database")
    with TestClient(create_app(settings(url)), headers={"Origin": ORIGIN}) as client:
        name = "t" + uuid4().hex
        credentials = {"username": name, "password": "integration-test-password"}
        account = client.post("/api/v1/auth/register", json={**credentials, "email": name + "@example.test"}).json()
        assert client.post("/api/v1/auth/login", json=credentials).status_code == 200
        workspace = client.post("/graphql", json={
            "query": 'mutation {createWorkspace(input:{desiredSolution:"Claims\\nExpected active users: 120"}) {id latestVersionId}}',
        }).json()["data"]["createWorkspace"]
        root = f"/api/v1/workspaces/{workspace['id']}"
        version = f"{root}/versions/{workspace['latestVersionId']}"
        config = inputs()
        proposal = client.get(f"{version}/workload-proposal")
        assert proposal.status_code == 200, proposal.text
        option = proposal.json()["fields"][0]["options"][0]
        assert option["value"] == 120
        payload = {"inputs": config.model_dump(), "expected_revision": 0, "selected_proposals": [option["id"]]}
        assert client.post(f"{version}/assessment", json={**payload, "selected_proposals": ["fabricated"]}).status_code == 409
        saved = client.post(f"{version}/assessment", json=payload)
        assert saved.status_code == 200, saved.text
        lineage = client.get(f"{version}/cost-lineage").json()
        assert lineage["cases"][1]["evidence"][0]["sources"][0]["file_name"] == "Solution brief"
        assert lineage["cost"]["price_basis"] == "Scenario planning rates"
        result = saved.json()["plan"]["result"]
        assert saved.json()["plan"]["workload_evidence"]["expected.active_users"]["status"] == "accepted"
        comparison = client.get(f"{version}/deployment-comparison")
        assert comparison.status_code == 200, comparison.text
        options = {item["id"]: item for item in comparison.json()["options"]}
        assert options["regional"]["gpus"] == 0 and options["sovereign"]["gpus"] > 0
        assert [leg["fraction"] for leg in options["hybrid"]["legs"]] == pytest.approx([.8, .2])
        assert client.post(f"{version}/assessment", json=payload).status_code == 409
        preliminary = client.get(f"{version}/export").text
        assert "Preliminary" in preliminary and "Solution brief" in preliminary
        assert client.get(f"{version}/export?format=docx").content.startswith(b"PK")
        assert client.get(f"{version}/export?format=pdf").content.startswith(b"%PDF-")
        now = datetime.now(timezone.utc)
        assert client.post(f"{root}/price-snapshots", json=price_for(config, now - timedelta(days=1)).model_dump(mode="json")).status_code == 422
        price = client.post(f"{root}/price-snapshots", json=price_for(config, now + timedelta(days=1)).model_dump(mode="json"))
        assert price.status_code == 201, price.text
        approval_payload = {
            "assessment_revision": 1, "price_snapshot_id": price.json()["id"],
            "operational_owner_user_id": account["id"], "operational_owner_team": "Enterprise AI Ops",
        }
        for bad_sku, bad_failure, expected_failed in ((True, False, "compatible_benchmark"), (False, True, "failure_capacity")):
            bench = client.post(f"{root}/benchmarks", json=measured(config, result, bad_sku=bad_sku,
                                bad_failure=bad_failure).model_dump(mode="json"))
            assert bench.status_code == 201, bench.text
            blocked = client.post(f"{version}/approval", json={**approval_payload, "benchmark_id": bench.json()["id"]})
            assert blocked.status_code == 422, blocked.text
            assert not blocked.json()["detail"]["gates"][expected_failed]
        valid = client.post(f"{root}/benchmarks", json=measured(config, result).model_dump(mode="json"))
        assert valid.status_code == 201, valid.text
        final_payload = {**approval_payload, "benchmark_id": valid.json()["id"]}
        missing_owner = client.post(f"{version}/approval", json={**final_payload, "operational_owner_user_id": str(uuid4())})
        assert missing_owner.status_code == 422
        assert not missing_owner.json()["detail"]["gates"]["operational_owner"]
        expired = client.post(f"{root}/price-snapshots", json=price_for(config, now + timedelta(days=1)).model_dump(mode="json"))
        assert expired.status_code == 201

        async def expire_price():
            engine = create_async_engine(url)
            try:
                async with engine.begin() as db:
                    await db.execute(text("""
                        UPDATE price_snapshots SET fetched_at = now() - interval '2 minutes',
                            expires_at = now() - interval '1 minute' WHERE id = :id
                    """), {"id": expired.json()["id"]})
            finally:
                await engine.dispose()

        asyncio.run(expire_price())
        blocked_price = client.post(f"{version}/approval", json={**final_payload, "price_snapshot_id": expired.json()["id"]})
        assert blocked_price.status_code == 422
        assert not blocked_price.json()["detail"]["gates"]["current_price"]
        approval = client.post(f"{version}/approval", json=final_payload)
        assert approval.status_code == 201, approval.text
        lineage = client.get(f"{version}/cost-lineage").json()
        assert lineage["cost"]["price"]["id"] == price.json()["id"]
        assert client.post(f"{version}/approval", json=final_payload).status_code == 409
        assert client.post(f"{version}/assessment", json={**payload, "expected_revision": 1}).status_code == 409
        assert "Enterprise AI Ops" in client.get(f"{version}/export").text

        async def confirm_append_only():
            engine = create_async_engine(url)
            try:
                with pytest.raises(DBAPIError, match="append-only"):
                    async with engine.begin() as db:
                        await db.execute(text("UPDATE approval_events SET notes = 'changed' WHERE id = :id"),
                                         {"id": approval.json()["id"]})
                with pytest.raises(DBAPIError, match="append-only"):
                    async with engine.begin() as db:
                        await db.execute(text("DELETE FROM approval_events WHERE id = :id"),
                                         {"id": approval.json()["id"]})
            finally:
                await engine.dispose()

        asyncio.run(confirm_append_only())
        workspace_id = root.rsplit("/", 1)[-1]
        deleted = client.post("/graphql", json={
            "query": "mutation($id: UUID!) { deleteWorkspace(workspaceId:$id) }",
            "variables": {"id": workspace_id},
        }).json()
        assert deleted == {"data": {"deleteWorkspace": True}}, deleted
        assert client.get(f"{version}/export").status_code == 404
