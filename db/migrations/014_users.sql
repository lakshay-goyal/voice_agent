-- =====================================================================
--  014 - User accounts (dashboard login with email + password -> JWT)
--
--  Until now only machines logged in (tenant API keys). People now get
--  their own account inside ONE tenant, with a role:
--    owner  - everything, and the only role that may create other owners
--    admin  - everything except creating owners
--    viewer - read only (GET); every write endpoint answers 403
--
--  Passwords are never stored. We store a scrypt hash in the format
--    scrypt$<n>$<r>$<p>$<salt base64>$<hash base64>
--  (see services/api_service/auth/passwords.py).
-- =====================================================================

CREATE TABLE users (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL REFERENCES tenants(id),
    email          TEXT NOT NULL,
    password_hash  TEXT NOT NULL,
    role           TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'viewer')),
    active         BOOLEAN NOT NULL DEFAULT TRUE,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at  TIMESTAMPTZ
);

-- One account per email INSIDE a tenant (the same person may use two tenants).
-- lower(email) so "Owner@Acme.example" and "owner@acme.example" are the same user.
CREATE UNIQUE INDEX users_tenant_email_unique ON users (tenant_id, lower(email));
CREATE INDEX users_tenant_id_idx ON users (tenant_id);


-- ---------------------------------------------------------------------
--  Seed users - DEVELOPMENT ONLY!
--  All three have the dev password 'change-me-now'. The hashes were made with
--    hashlib.scrypt(b"change-me-now", salt=os.urandom(16), n=16384, r=8, p=1, dklen=32)
--  Change or deactivate these accounts in any real deployment.
-- ---------------------------------------------------------------------
INSERT INTO users (tenant_id, email, password_hash, role) VALUES
    ('00000000-0000-0000-0000-000000000001', 'owner@acme.example',
     'scrypt$16384$8$1$iiPDREr37GdqjQjd10e8Xw==$cauCbwx0sUGR3qCGIZXw3Q4I/xdxW1dlnPFBHsjRcsk=', 'owner'),
    ('00000000-0000-0000-0000-000000000002', 'owner@globex.example',
     'scrypt$16384$8$1$lZpPa4WtQZzMoGKkafMfPA==$Y/UkBL9vhvqLoXkWZVuysfvWz+4fV4gOKBjQYwxq+jc=', 'owner'),
    ('00000000-0000-0000-0000-000000000001', 'viewer@acme.example',
     'scrypt$16384$8$1$3Cr+L7ZF+YkRB5qLyamQIA==$LkF6rSRBdvIFBAQjPt9geU0R0ZyK7egjgmPcrTX/ELc=', 'viewer');
