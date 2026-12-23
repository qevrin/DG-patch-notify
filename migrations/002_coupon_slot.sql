-- Run once after checking PRAGMA table_info(coupon_jobs).
-- Existing historical rows intentionally keep NULL slot; never replay them.
ALTER TABLE coupon_jobs ADD COLUMN scheduled_at INTEGER;
CREATE INDEX IF NOT EXISTS coupon_slot_pending ON coupon_jobs (scheduled_at,state,expires_at);
