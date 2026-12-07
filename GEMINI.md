# Saarthi Engineering Governance

- Follow the 0-to-1 artifact lifecycle: Gather Requirements -> Write Technical Spec -> Plan Milestones -> Implement via Red-Green-Refactor TDD.
- Never read, grep, or print secrets, `.env*` files, keys, or unmasked PII (`patient_id`, `mrn`, `ssn`, `dob`, `email`, `token`).
- Keep diffs minimal and scoped strictly to the approved `spec.md` Target Files.
- Run `/red-team` (`adversarial-breaker`) before finalizing security-sensitive or stateful features.

---

## Repository-Specific Instructions

# Repository Instructions

Add repo-specific conventions here.
