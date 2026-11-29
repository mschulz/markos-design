-- M7-M: the chat claim reports the runs it ended. claim_chat fails runs with stale authority
-- or three used attempts before the worker sees them. The wrapper counts the runs that this
-- transaction failed, by reason, so the worker can log fixed reason codes. No content leaves.

CREATE INDEX chat_runs_failed_at ON markos_control.chat_runs(finished_at) WHERE state='failed';

ALTER FUNCTION markos_runtime.claim_chat(uuid,integer) RENAME TO claim_chat_m7m;
REVOKE ALL ON FUNCTION markos_runtime.claim_chat_m7m(uuid,integer) FROM markos_runtime_client;
CREATE FUNCTION markos_runtime.claim_chat(p_executor uuid,p_seconds integer) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,markos_runtime AS $$DECLARE started timestamptz:=clock_timestamp();answer jsonb;ended jsonb;BEGIN
 answer:=markos_runtime.claim_chat_m7m(p_executor,p_seconds);
 -- xmin matches only rows this transaction changed, so concurrent work is never counted.
 SELECT jsonb_object_agg(reason,n) INTO ended FROM (SELECT reason,count(*) AS n FROM markos_control.chat_runs
 WHERE state='failed' AND finished_at>=started AND xmin=pg_current_xact_id()::xid GROUP BY reason) x;
 IF ended IS NULL THEN RETURN answer;END IF;
 RETURN coalesce(answer,'{}'::jsonb)||jsonb_build_object('ended',ended);
END $$;
REVOKE ALL ON FUNCTION markos_runtime.claim_chat(uuid,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION markos_runtime.claim_chat(uuid,integer) TO markos_runtime_client;
