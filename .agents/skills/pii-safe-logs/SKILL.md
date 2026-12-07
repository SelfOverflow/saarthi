---
name: pii-safe-logs
description: Prevents logging raw PII or secrets across application code and tests.
---

Never pass sensitive fields (address, api_key, authorization, dob, email, first_name, full_name, last_name, mrn, password, patient_id, phone, secret, ssn, token) or raw request/user objects to `logger.*` or `print()`. Always sanitize with `saarthi.privacy.mask_dict` / `mask_text`.
