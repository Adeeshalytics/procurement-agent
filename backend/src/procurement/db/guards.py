"""Database-level guards for the approval workflow.

These make the safety rules hold even if application code is wrong:
- a new draft is always pending_approval at version 1;
- a draft only becomes approved or rejected when a matching approval row exists
  for its current version;
- editing a draft's content bumps its version and returns it to pending_approval;
- an approval can only be recorded against the current version of a pending draft.
"""

DRAFT_GUARD_FUNCTION = r"""
CREATE OR REPLACE FUNCTION draft_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    has_approval boolean;
    ignored text[] := ARRAY['status', 'version', 'updated_at'];
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'pending_approval' OR NEW.version <> 1 THEN
            RAISE EXCEPTION 'new % rows must be pending_approval at version 1', TG_TABLE_NAME
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.version <> OLD.version THEN
        RAISE EXCEPTION 'draft version is managed by the database'
            USING ERRCODE = 'check_violation';
    END IF;

    IF (to_jsonb(NEW) - ignored) IS DISTINCT FROM (to_jsonb(OLD) - ignored) THEN
        IF NEW.status IS DISTINCT FROM OLD.status THEN
            RAISE EXCEPTION 'change a draft''s content and its status in separate updates'
                USING ERRCODE = 'check_violation';
        END IF;
        NEW.version := OLD.version + 1;
        NEW.status := 'pending_approval';
        NEW.updated_at := now();
        RETURN NEW;
    END IF;

    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF NEW.status = 'pending_approval' THEN
            RAISE EXCEPTION 'a decided draft returns to pending only when it is edited'
                USING ERRCODE = 'check_violation';
        END IF;
        IF TG_TABLE_NAME = 'bid_drafts' THEN
            SELECT EXISTS (
                SELECT 1 FROM approvals a
                WHERE a.bid_draft_id = NEW.draft_id
                  AND a.draft_version = NEW.version
                  AND a.decision = NEW.status
            ) INTO has_approval;
        ELSE
            SELECT EXISTS (
                SELECT 1 FROM approvals a
                WHERE a.rfq_draft_id = NEW.rfq_id
                  AND a.draft_version = NEW.version
                  AND a.decision = NEW.status
            ) INTO has_approval;
        END IF;
        IF NOT has_approval THEN
            RAISE EXCEPTION 'status % needs an approval record for version %', NEW.status, NEW.version
                USING ERRCODE = 'check_violation';
        END IF;
        NEW.updated_at := now();
    END IF;
    RETURN NEW;
END;
$$;
"""

APPROVAL_GUARD_FUNCTION = r"""
CREATE OR REPLACE FUNCTION approval_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    current_ok boolean;
BEGIN
    IF NEW.bid_draft_id IS NOT NULL THEN
        SELECT EXISTS (
            SELECT 1 FROM bid_drafts d
            WHERE d.draft_id = NEW.bid_draft_id
              AND d.version = NEW.draft_version
              AND d.status = 'pending_approval'
        ) INTO current_ok;
    ELSE
        SELECT EXISTS (
            SELECT 1 FROM rfq_drafts d
            WHERE d.rfq_id = NEW.rfq_draft_id
              AND d.version = NEW.draft_version
              AND d.status = 'pending_approval'
        ) INTO current_ok;
    END IF;
    IF NOT current_ok THEN
        RAISE EXCEPTION 'approvals must name the current version of a pending draft'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
"""

CREATE_TRIGGERS = [
    DRAFT_GUARD_FUNCTION,
    APPROVAL_GUARD_FUNCTION,
    "CREATE TRIGGER bid_drafts_guard BEFORE INSERT OR UPDATE ON bid_drafts "
    "FOR EACH ROW EXECUTE FUNCTION draft_guard();",
    "CREATE TRIGGER rfq_drafts_guard BEFORE INSERT OR UPDATE ON rfq_drafts "
    "FOR EACH ROW EXECUTE FUNCTION draft_guard();",
    "CREATE TRIGGER approvals_guard BEFORE INSERT ON approvals "
    "FOR EACH ROW EXECUTE FUNCTION approval_guard();",
]

DROP_TRIGGERS = [
    "DROP TRIGGER IF EXISTS approvals_guard ON approvals;",
    "DROP TRIGGER IF EXISTS rfq_drafts_guard ON rfq_drafts;",
    "DROP TRIGGER IF EXISTS bid_drafts_guard ON bid_drafts;",
    "DROP FUNCTION IF EXISTS approval_guard();",
    "DROP FUNCTION IF EXISTS draft_guard();",
]
