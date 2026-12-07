from pathlib import Path

from saarthi.specs import approve_spec, create_spec_bundle, get_active_spec


def test_spec_lifecycle_creates_draft_and_transitions_to_approved(tmp_path: Path) -> None:
    specs_dir = tmp_path / ".harness" / "specs"
    bundle = create_spec_bundle(specs_dir, slug="prior-auth-api", title="Prior Auth API")

    assert bundle.requirements.exists()
    assert bundle.spec.exists()
    assert bundle.plan.exists()
    assert get_active_spec(specs_dir) is None  # Still draft

    approve_spec(specs_dir, slug="prior-auth-api")
    active = get_active_spec(specs_dir)
    assert active is not None
    assert active.slug == "prior-auth-api"
    assert active.status == "approved"
    assert "src/saarthi/" in active.target_files
