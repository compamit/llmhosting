import json
from datetime import datetime, timedelta, timezone
from typing import Literal

import httpx
from pydantic import Field

from app.assessment.models import Contract, PriceImport


AZURE_RETAIL_URL = "https://prices.azure.com/api/retail/prices"


class AzurePriceRequest(Contract):
    sku: str = Field(pattern=r"^Standard_[a-zA-Z0-9_-]+$", max_length=100)
    region: str = Field(pattern=r"^[a-z0-9]+$", max_length=64)
    meter_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    gpus_per_vm: int = Field(ge=1, le=16)
    pricing_term: Literal["on_demand", "one_year_reservation"] = "on_demand"


async def fetch_azure_price(payload: AzurePriceRequest) -> PriceImport:
    reserved = payload.pricing_term == "one_year_reservation"
    price_type = "Reservation" if reserved else "Consumption"
    query = (
        f"serviceName eq 'Virtual Machines' and armSkuName eq '{payload.sku}' "
        f"and armRegionName eq '{payload.region}' and meterId eq '{payload.meter_id}' "
        f"and priceType eq '{price_type}'"
    )
    params = {"$filter": query, "currencyCode": "'USD'", "api-version": "2023-01-01-preview"}
    async with httpx.AsyncClient(follow_redirects=False, timeout=10) as client:
        async with client.stream("GET", AZURE_RETAIL_URL, params=params) as response:
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 1_000_000:
                    raise ValueError("Azure response exceeds the catalog size limit")
            body = json.loads(data)
    items = [
        item for item in body["Items"]
        if item.get("armSkuName") == payload.sku and item.get("armRegionName") == payload.region
        and str(item.get("meterId")).lower() == payload.meter_id.lower() and item.get("type") == price_type
        and (not reserved or str(item.get("reservationTerm", "")).casefold() == "1 year")
        and item.get("currencyCode") == "USD" and item.get("unitOfMeasure") == "1 Hour"
        and item.get("tierMinimumUnits") == 0 and not any(
            excluded in str(item.get(name, "")).lower() for excluded in ("spot", "low priority")
            for name in ("meterName", "skuName")
        )
    ]
    if len(items) != 1 or body.get("NextPageLink"):
        raise ValueError("No unique USD meter matched the SKU, region and pricing term")
    item = items[0]
    hourly = item["retailPrice"]
    if not isinstance(hourly, (int, float)) or isinstance(hourly, bool) or hourly <= 0:
        raise ValueError("Azure returned an invalid hourly rate")
    return PriceImport(
        provider="Azure", region=payload.region, sku=payload.sku,
        source=f"{response.request.url} (USD {hourly}/{'VM-year commitment' if reserved else 'VM-hour'}, {payload.gpus_per_vm} GPUs per VM)",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        gpu_usd_per_hour=hourly / payload.gpus_per_vm / (8760 if reserved else 1),
        gpus_per_billing_unit=payload.gpus_per_vm,
        one_year_reservation_usd_per_vm=hourly if reserved else None,
    )
