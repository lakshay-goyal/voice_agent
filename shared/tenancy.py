"""
Tenant constants shared by every service.

The platform is MULTI-TENANT: many companies (tenants) use it at the same
time and must never see each other's data. Every table row and every event
carries a `tenant_id`.

Two demo tenants are created by migration 002. Their ids are fixed so that
tests, seed data and the demo can refer to them by name.
"""

# "Acme Retail" - owns every row that existed before multi-tenancy was added.
DEFAULT_TENANT_ID = "00000000-0000-0000-0000-000000000001"

# "Globex Electronics" - a second tenant, used to prove tenant isolation.
SECOND_TENANT_ID = "00000000-0000-0000-0000-000000000002"
