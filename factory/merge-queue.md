# Merge queue design

Single writer serializes candidate merges. Trusted controller reads current head/base, constructs candidate merge, verifies actual parents and runs protected CI on the combined commit. Base or head changes invalidate evidence. Require independent approval and recheck immediately before merge; use platform-enforced queue or atomic ref update. Current merge_gate is a pure metadata check, not an actual queue, authenticated evidence or merge authorization. No merge operation enabled. Security scan requires separate supported execution context.
