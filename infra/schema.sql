CREATE TABLE records(id uuid PRIMARY KEY, tenant_id uuid NOT NULL, saga_id uuid NOT NULL, state text NOT NULL, version int NOT NULL CHECK(version>0), data jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX records_tenant_saga ON records(tenant_id,saga_id);
CREATE TABLE operations(id uuid NOT NULL, tenant_id uuid NOT NULL, fingerprint text NOT NULL, response jsonb NOT NULL, PRIMARY KEY(tenant_id,id));
CREATE TABLE outbox(id uuid PRIMARY KEY, tenant_id uuid NOT NULL, saga_id uuid NOT NULL, body jsonb NOT NULL, sent_at timestamptz, created_at timestamptz DEFAULT now());
CREATE TABLE inbox(id uuid NOT NULL, tenant_id uuid NOT NULL, PRIMARY KEY(tenant_id,id));
CREATE TABLE stock(tenant_id uuid NOT NULL, sku text NOT NULL, available int NOT NULL CHECK(available>=0), PRIMARY KEY(tenant_id,sku));
