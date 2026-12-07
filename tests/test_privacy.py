import logging

from saarthi.privacy import PIIMaskingFilter, mask_dict, mask_text


def test_mask_text_redacts_common_pii_and_tokens() -> None:
    raw = (
        "Patient jane.doe@clinic.org (SSN 123-45-6789, phone 555-867-5309) "
        "authenticated with sk-1234567890abcdefghijklmnop"
    )
    masked = mask_text(raw)
    assert "jane.doe@clinic.org" not in masked
    assert "123-45-6789" not in masked
    assert "555-867-5309" not in masked
    assert "sk-1234567890abcdefghijklmnop" not in masked
    assert "[REDACTED]" in masked


def test_mask_dict_redacts_nested_sensitive_keys() -> None:
    payload = {
        "spec_slug": "prior-auth",
        "patient_id": "PT-9981",
        "nested": {"mrn": "MRN-4421", "notes": "Contact john@example.com"},
        "items": [{"token": "test-secret-xyz"}, {"status": "ok"}],
    }
    masked = mask_dict(payload, sensitive_fields={"patient_id", "mrn", "token"})
    assert masked["spec_slug"] == "prior-auth"
    assert masked["patient_id"] == "[REDACTED]"
    assert masked["nested"]["mrn"] == "[REDACTED]"
    assert "john@example.com" not in masked["nested"]["notes"]
    assert masked["items"][0]["token"] == "[REDACTED]"
    assert masked["items"][1]["status"] == "ok"


def test_logging_filter_sanitizes_record_and_args(caplog: object) -> None:
    logger = logging.getLogger("harness.test.privacy")
    logger.setLevel(logging.INFO)
    records: list[str] = []

    class CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(self.format(record))

    cap = CaptureHandler()
    cap.addFilter(PIIMaskingFilter(sensitive_fields={"mrn", "secret"}))
    logger.addHandler(cap)

    logger.info("Loaded record %s with email=%s", {"mrn": "88412", "ok": True}, "a@b.com")
    assert len(records) == 1
    assert "88412" not in records[0]
    assert "a@b.com" not in records[0]
    assert "[REDACTED]" in records[0]
