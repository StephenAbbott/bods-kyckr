"""BODS schema compliance tests.

Uses lib-cove-bods to validate output against the official BODS v0.4 JSON schema.
Tests are skipped if lib-cove-bods is not installed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bods_kyckr.config import PublisherConfig
from bods_kyckr.pipeline import BODSPipeline

# NOTE: this block previously imported ``LibCoveBODS`` from libcovebods.config.
# No such name exists — the class is ``LibCoveBODSConfig`` — so the ImportError
# fired on every run and the entire compliance suite silently skipped. The
# README's claim that "tests include BODS schema compliance validation" was
# never actually exercised. Keep the import list narrow so it fails loudly if
# the upstream API moves again.
try:
    from libcovebods.config import LibCoveBODSConfig  # noqa: F401
    from libcovebods.jsonschemavalidate import JSONSchemaValidator
    from libcovebods.schema import SchemaBODS
    from libcovebods.data_reader import DataReader

    HAS_LIBCOVEBODS = True
except ImportError:  # pragma: no cover - only hit without the dev extra
    HAS_LIBCOVEBODS = False

skip_without_libcovebods = pytest.mark.skipif(
    not HAS_LIBCOVEBODS,
    reason="lib-cove-bods not installed",
)


@skip_without_libcovebods
class TestBODSSchemaCompliance:
    """Validate generated BODS statements against the official schema."""

    def _validate_file(self, json_file: Path) -> list:
        """Validate a JSON file against the BODS schema."""
        data_reader = DataReader(str(json_file))
        schema = SchemaBODS(data_reader)
        validator = JSONSchemaValidator(schema)
        return validator.validate(data_reader)

    def test_full_pipeline_compliance(
        self, sample_api_response, tmp_path
    ):
        """Full pipeline output should pass BODS schema validation."""
        input_file = tmp_path / "input.json"
        output_file = tmp_path / "output.json"

        with open(input_file, "w") as f:
            json.dump(sample_api_response, f)

        config = PublisherConfig(
            publisher_name="Test Publisher",
            output_path=str(output_file),
            output_format="json",
            publication_date="2025-01-29",
        )

        pipeline = BODSPipeline(config)
        pipeline.process_json_file(input_file)
        pipeline.finalize()

        errors = self._validate_file(output_file)
        assert len(errors) == 0, f"BODS validation errors: {errors}"

    def test_entity_statement_compliance(
        self, sample_company, tmp_path
    ):
        """A single entity statement should pass validation."""
        from bods_kyckr.transform.entities import transform_company

        config = PublisherConfig(
            publisher_name="Test Publisher",
            publication_date="2025-01-29",
            output_path=str(tmp_path / "output.json"),
        )

        stmt = transform_company(sample_company, config)
        output_file = tmp_path / "output.json"
        with open(output_file, "w") as f:
            json.dump([stmt], f)

        errors = self._validate_file(output_file)
        assert len(errors) == 0, f"BODS validation errors: {errors}"

    def test_person_statement_compliance(
        self, sample_individual, tmp_path
    ):
        """A single person statement should pass validation."""
        from bods_kyckr.transform.persons import transform_individual

        config = PublisherConfig(
            publisher_name="Test Publisher",
            publication_date="2025-01-29",
            output_path=str(tmp_path / "output.json"),
        )

        stmt = transform_individual(sample_individual, config)
        output_file = tmp_path / "output.json"
        with open(output_file, "w") as f:
            json.dump([stmt], f)

        errors = self._validate_file(output_file)
        assert len(errors) == 0, f"BODS validation errors: {errors}"


def test_compliance_suite_is_actually_running():
    """Guard: this module must never silently skip when the dev extra is present.

    A wrong import name (``LibCoveBODS`` instead of ``LibCoveBODSConfig``) made
    every test in this file skip, so the schema validation the README advertises
    never ran — and a real violation (person ``names[].type`` of "individual",
    which is not in the BODS v0.4 nameType codelist) sat undetected. If
    libcovebods is importable at all, the suite must be live.
    """
    pytest.importorskip("libcovebods")
    assert HAS_LIBCOVEBODS, (
        "libcovebods is installed but the compliance imports failed — the "
        "upstream API has moved and these tests are silently skipping."
    )


@skip_without_libcovebods
class TestAnnotationCompliance:
    """Annotations must validate against the schema, not just look plausible."""

    def _validate(self, statements, tmp_path) -> list:
        output_file = tmp_path / "annotated.json"
        with open(output_file, "w") as f:
            json.dump(statements, f)
        data_reader = DataReader(str(output_file))
        return JSONSchemaValidator(SchemaBODS(data_reader)).validate(data_reader)

    def test_annotated_relationship_validates(self, sample_api_response, tmp_path):
        input_file = tmp_path / "input.json"
        output_file = tmp_path / "output.json"
        with open(input_file, "w") as f:
            json.dump(sample_api_response, f)

        config = PublisherConfig(
            publisher_name="Test Publisher",
            output_path=str(output_file),
            output_format="json",
            publication_date="2025-01-29",
        )
        pipeline = BODSPipeline(config)
        pipeline.process_json_file(input_file)
        pipeline.finalize()

        with open(output_file) as f:
            statements = json.load(f)

        annotated = [s for s in statements if s.get("annotations")]
        assert annotated, "expected at least one annotated statement"

        for annotation in annotated[0]["annotations"]:
            assert annotation["motivation"] == "transformation"
            assert annotation["statementPointerTarget"].startswith("/")

        assert self._validate(statements, tmp_path) == []

    def test_statement_date_is_not_publication_date(
        self, sample_api_response, tmp_path
    ):
        """The two clocks must stay apart.

        statementDate comes from the Kyckr case timestamp (when the source
        resolved the claim); publicationDate is when we published. Collapsing
        both to "today" was the original behaviour.
        """
        input_file = tmp_path / "input.json"
        output_file = tmp_path / "output.json"
        with open(input_file, "w") as f:
            json.dump(sample_api_response, f)

        config = PublisherConfig(
            publisher_name="Test Publisher",
            output_path=str(output_file),
            output_format="json",
            publication_date="2025-01-29",
        )
        pipeline = BODSPipeline(config)
        pipeline.process_json_file(input_file)
        pipeline.finalize()

        with open(output_file) as f:
            statements = json.load(f)

        # The fixture's case timestamp is 2025-01-27; publication is 2025-01-29.
        assert {s["statementDate"] for s in statements} == {"2025-01-27"}
        assert all(
            s["publicationDetails"]["publicationDate"] == "2025-01-29"
            for s in statements
        )
        assert all(
            s["source"]["retrievedAt"] == "2025-01-27T10:22:58Z" for s in statements
        )

    def test_statement_ids_are_stable_across_runs(
        self, sample_api_response, tmp_path
    ):
        """Re-running over unchanged input must reproduce the same statement IDs.

        They previously incorporated the publication date, so an identical input
        minted a fresh set of IDs every calendar day.
        """
        def run(tag):
            input_file = tmp_path / f"input_{tag}.json"
            output_file = tmp_path / f"output_{tag}.json"
            with open(input_file, "w") as f:
                json.dump(sample_api_response, f)
            config = PublisherConfig(
                publisher_name="Test Publisher",
                output_path=str(output_file),
                output_format="json",
                publication_date=f"2025-0{tag}-15",
            )
            pipeline = BODSPipeline(config)
            pipeline.process_json_file(input_file)
            pipeline.finalize()
            with open(output_file) as f:
                return {s["statementId"] for s in json.load(f)}

        assert run(1) == run(2)
