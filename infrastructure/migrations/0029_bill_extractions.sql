-- M4-C: later extractions beside a bill's stored report. The stored report never changes.
-- Each kind is its own versioned reader; the gateway rechecks it against the original on
-- every bill read, as it does the report. One row per bill and kind; a new reader version is
-- a new kind. Deleting a bill deletes its extractions.
CREATE TABLE markos_control.bill_extractions(
 owner_id uuid NOT NULL,
 domain text NOT NULL,
 bill_id uuid NOT NULL,
 kind text NOT NULL CHECK(kind='exports-v1'),
 facts jsonb NOT NULL CHECK((jsonb_typeof(facts)='array' AND jsonb_array_length(facts) BETWEEN 1 AND 8) IS TRUE),
 created_by uuid NOT NULL REFERENCES markos_control.principals,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(owner_id,domain,bill_id,kind),
 FOREIGN KEY(owner_id,domain,bill_id) REFERENCES markos_control.bill_records ON DELETE CASCADE
);
ALTER TABLE markos_control.bill_extractions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON markos_control.bill_extractions FROM PUBLIC,markos_control_gateway,markos_runtime_client;

-- The bill wire shape gains its extractions, by kind.
CREATE OR REPLACE FUNCTION markos_control.bill_json(b markos_control.bill_records) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,markos_control AS $$
 SELECT jsonb_build_object('schema_version',1,'bill_id',b.bill_id,'name',b.name,'source_sha256',b.source_sha256,
  'report',b.report,'corrections',coalesce((SELECT jsonb_agg(jsonb_build_object('schema_version',1,
  'correction_id',c.correction_id,'key',c.fact_key,'value',c.value,'reason',c.reason,'created_at',c.created_at)
  ORDER BY c.correction_id) FROM markos_control.bill_corrections c
  WHERE c.owner_id=b.owner_id AND c.domain=b.domain AND c.bill_id=b.bill_id),'[]'::jsonb),
  'extractions',coalesce((SELECT jsonb_agg(jsonb_build_object('schema_version',1,'kind',e.kind,'facts',e.facts)
  ORDER BY e.kind) FROM markos_control.bill_extractions e
  WHERE e.owner_id=b.owner_id AND e.domain=b.domain AND e.bill_id=b.bill_id),'[]'::jsonb))
$$;
REVOKE ALL ON FUNCTION markos_control.bill_json(markos_control.bill_records) FROM PUBLIC;

-- The gateway reads the original and runs the reader before calling this. A second call for
-- the same kind keeps the first row.
CREATE FUNCTION markos_control.add_bill_extraction(p_session uuid,p_hash text,p_owner uuid,p_domain text,
 p_bill uuid,p_kind text,p_facts jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,markos_control AS $$
DECLARE actor uuid;b markos_control.bill_records;
BEGIN
 actor:=markos_control.authorize(p_session,p_hash,p_owner,p_domain,'chat');
 SELECT * INTO b FROM markos_control.bill_records WHERE owner_id=p_owner AND domain=p_domain AND bill_id=p_bill FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'bill not found' USING ERRCODE='P0002';END IF;
 INSERT INTO markos_control.bill_extractions(owner_id,domain,bill_id,kind,facts,created_by)
 VALUES(p_owner,p_domain,p_bill,p_kind,p_facts,actor) ON CONFLICT DO NOTHING;
 IF FOUND THEN
  INSERT INTO markos_control.audit(actor_id,owner_id,domain,operation,object_id,revision)
  VALUES(actor,p_owner,p_domain,'bill-extraction',p_bill,1);
 END IF;
 RETURN markos_control.bill_json(b);
END $$;
REVOKE ALL ON FUNCTION markos_control.add_bill_extraction(uuid,text,uuid,text,uuid,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION markos_control.add_bill_extraction(uuid,text,uuid,text,uuid,text,jsonb) TO markos_control_gateway;
