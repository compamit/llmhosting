from math import ceil

from app.assessment.models import PlatformService


def size_platform(services: list[PlatformService], peak_rates: dict[str, float]) -> tuple[dict, list[dict]]:
    details = []
    for service in services:
        calls = sum(peak_rates[name] for name in set(service.workloads))
        required_vcpu = calls * service.cpu_seconds_per_call
        replicas = service.replicas
        if required_vcpu:
            replicas = max(replicas, ceil(required_vcpu / (service.vcpu_per_replica * service.target_cpu_utilization)))
        vector_tib = (service.vector_count * service.vector_dimensions * service.vector_element_bytes *
                      service.index_storage_factor / 1024**4)
        details.append({
            "name": service.name, "replicas": replicas, "peak_calls_per_second": round(calls, 6),
            "vcpu": replicas * service.vcpu_per_replica, "ram_gib": replicas * service.ram_gib_per_replica,
            "block_tib": replicas * (service.block_tib_per_replica + vector_tib),
            "object_tib": service.object_tib, "monthly_usd": service.monthly_usd_per_replica * replicas
            if service.monthly_usd_per_replica is not None else service.monthly_usd,
        })
    totals = {key: round(sum(row[key] for row in details), 4) for key in ("vcpu", "ram_gib", "block_tib", "object_tib")}
    totals["monthly_usd"] = (sum(row["monthly_usd"] for row in details)
                             if details and all(row["monthly_usd"] is not None for row in details) else None)
    return totals, details
