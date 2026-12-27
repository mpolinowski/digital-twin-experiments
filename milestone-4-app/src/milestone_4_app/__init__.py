"""milestone-4-app — One Twin, Many Consumers (Stage 3).

The operational layer on top of the honest listener: ISA-95 hierarchy as
data, guarded machine state machines, an alarms + KPI service beside the
log, and a versioned read-only API with RBAC as policy-as-data.

The ported core (registry, store, adapter, lifecycle, health, process)
arrives from milestone-3-app unchanged except package/probe names — the
ported suite is the contract against drift. The operational layer is
genuinely new.

Stance: read-only digital shadow. The API has no write path to reach.
"""
