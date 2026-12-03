"""Tests for the Kyckr UBO Register Profile (BOProfile_v2) input.

Fixtures in tests/fixtures/boprofile/:

- example_fr.json is Kyckr's own documented example profile, verbatim.
- edge_cases_dk.json, no_owners_fi.json and arrangement_subject.json are
  invented profiles in the documented schema, exercising the mappings that are
  not one-to-one. Every name, number and address in them is made up.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from bods_kyckr.boprofile import is_bo_profile, read_bo_profiles, transform_profile
from bods_kyckr.boprofile.client import BOProfileClient, OrderFailed, OrderTimeout
from bods_kyckr.boprofile.transform import _share
from bods_kyckr.cli import main
from bods_kyckr.config import PublisherConfig
from bods_kyckr.pipeline import BODSPipeline

FIXTURES = Path(__file__).parent / "fixtures" / "boprofile"
FIXTURE_NAMES = ["example_fr", "edge_cases_dk", "no_owners_fi", "arrangement_subject"]


def load(name: str) -> dict:
    with open(FIXTURES / f"{name}.json", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def config() -> PublisherConfig:
    return PublisherConfig(publisher_name="Test Publisher", publication_date="2026-12-03")


def by_record(statements: list[dict]) -> dict[str, dict]:
    return {s["recordId"]: s for s in statements}


def notes(statement: dict) -> list[str]:
    return [a["description"] for a in statement.get("annotations", [])]


# --------------------------------------------------------------------------
# The documented example
# --------------------------------------------------------------------------


class TestDocumentedExample:
    def test_three_statements_in_reference_order(self, config):
        statements = transform_profile(load("example_fr"), config)
        assert [s["recordType"] for s in statements] == ["entity", "person", "relationship"]

    def test_subject_shares_the_ubo_verify_record_id(self, config):
        subject = transform_profile(load("example_fr"), config)[0]
        assert subject["recordId"] == "kyckr-fr-123456789"
        assert subject["recordDetails"]["entityType"] == {
            "type": "registeredEntity",
            "details": "5710 (SAS, société par actions simplifiée)",
        }
        assert subject["recordDetails"]["foundingDate"] == "2015-03-12"
        assert subject["recordDetails"]["addresses"][0]["type"] == "registered"

    def test_two_clocks(self, config):
        for stmt in transform_profile(load("example_fr"), config):
            assert stmt["statementDate"] == "2025-06-03"  # the register's
            assert stmt["source"]["retrievedAt"] == "2025-06-04T09:15:00Z"  # Kyckr's
            assert stmt["publicationDetails"]["publicationDate"] == "2026-12-03"
            assert stmt["source"]["type"] == ["officialRegister", "thirdParty"]

    def test_status_without_register_wording_is_said_so(self, config):
        subject = transform_profile(load("example_fr"), config)[0]
        assert any("states no status of its own" in n for n in notes(subject))

    def test_month_only_birth_date_kept_as_given(self, config):
        person = transform_profile(load("example_fr"), config)[1]
        assert person["recordDetails"]["birthDate"] == "1980-05"

    def test_residence_country(self, config):
        person = transform_profile(load("example_fr"), config)[1]
        assert person["recordDetails"]["addresses"] == [
            {"type": "residence", "country": {"code": "FR", "name": "France"}}
        ]

    def test_partial_disclosure_and_derived_id_are_annotated(self, config):
        person = transform_profile(load("example_fr"), config)[1]
        text = " ".join(notes(person))
        assert "some of this party's details are withheld" in text
        assert "two different people who share all three" in text

    def test_interests(self, config):
        rel = transform_profile(load("example_fr"), config)[2]
        assert rel["recordDetails"]["interestedParty"] == "kyckr-bo-party-FR:a1b2c3d4e5f6a7b8"
        first, second = rel["recordDetails"]["interests"]
        assert first == {
            "type": "shareholding",
            "directOrIndirect": "direct",
            "beneficialOwnershipOrControl": True,
            "share": {"exact": 60.0},
            "startDate": "2025-06-03",
            "details": "Détention de capital direct; as filed: 60.0%",
        }
        assert second["type"] == "votingRights"

    def test_totals_are_not_mapped(self, config):
        dumped = json.dumps(transform_profile(load("example_fr"), config))
        assert "totalOwnership" not in dumped


# --------------------------------------------------------------------------
# Mappings that are not one-to-one
# --------------------------------------------------------------------------


class TestEdgeCases:
    @pytest.fixture
    def statements(self, config):
        return transform_profile(load("edge_cases_dk"), config)

    def test_both_becomes_indirect_with_a_note(self, statements):
        rel = by_record(statements)["kyckr-dk-12345678-rel-kyckr-bo-party-DK:4000000001"]
        assert rel["recordDetails"]["interests"][0]["directOrIndirect"] == "indirect"
        assert any("both directly and indirectly" in n for n in notes(rel))

    def test_band_bounds_move_onto_the_exclusive_key(self, statements):
        rel = by_record(statements)["kyckr-dk-12345678-rel-kyckr-bo-party-DK:4000000001"]
        assert rel["recordDetails"]["interests"][0]["share"] == {
            "exclusiveMinimum": 25.0,
            "maximum": 50.0,
        }

    def test_multi_role_category_is_not_narrowed_to_settlor(self, statements):
        rel = by_record(statements)["kyckr-dk-12345678-rel-kyckr-bo-party-DK:4000000001"]
        interest = rel["recordDetails"]["interests"][1]
        assert interest["type"] == "otherInfluenceOrControl"
        assert interest["details"] == "Treugeber (Settlor), Trustee oder Protektor"
        transformation = [a for a in rel["annotations"] if a["motivation"] == "transformation"]
        assert transformation[0]["statementPointerTarget"] == "/recordDetails/interests/1/type"

    def test_suppressed_person_is_anonymous(self, statements):
        person = by_record(statements)["kyckr-dk-12345678-party-DK:12345678:3"]
        details = person["recordDetails"]
        assert details["personType"] == "anonymousPerson"
        assert "names" not in details
        assert details["unspecifiedPersonDetails"]["reason"] == "unknown"
        assert "Beskyttet person" in details["unspecifiedPersonDetails"]["description"]

    def test_filing_position_ids_are_scoped_to_the_subject(self, statements):
        assert "kyckr-dk-12345678-party-DK:12345678:3" in by_record(statements)

    def test_company_party_joins_its_ubo_verify_record(self, statements):
        entity = by_record(statements)["kyckr-dk-87654321"]
        schemes = [i.get("scheme") for i in entity["recordDetails"]["identifiers"]]
        assert schemes == ["DK-CVR", "XI-LEI"]

    def test_nominee_capacity_is_kept_and_entity_bo_flag_is_not_set(self, statements):
        rel = by_record(statements)["kyckr-dk-12345678-rel-kyckr-dk-87654321"]
        interest = rel["recordDetails"]["interests"][0]
        # BODS places nominee interests on a nomination arrangement; the
        # register's code does not say which right is held as nominee.
        assert interest["type"] == "unknownInterest"
        assert interest["details"].startswith("Nominee")
        assert "beneficialOwnershipOrControl" not in interest
        assert "held as nominee" in interest["details"]
        assert "share class: A" in interest["details"]
        text = " ".join(notes(rel))
        assert "held as nominee" in text
        assert "natural persons only" in text

    def test_ended_relationship_is_closed(self, statements):
        rel = by_record(statements)["kyckr-dk-12345678-rel-kyckr-dk-87654321"]
        assert rel["recordStatus"] == "closed"
        assert rel["recordDetails"]["interests"][0]["endDate"] == "2025-12-31"

    def test_party_of_unknown_type_is_an_unspecified_interested_party(self, statements):
        rel = by_record(statements)["kyckr-dk-12345678-rel-unspecified-DK:12345678:9"]
        party = rel["recordDetails"]["interestedParty"]
        assert party["reason"] == "unknown"
        assert "Eksempel Fond" in party["description"]
        assert rel["recordDetails"]["interests"] == [
            {"type": "unknownInterest", "details": "Ukendt"}
        ]

    def test_register_flags_are_annotations(self, statements):
        records = by_record(statements)
        subject = " ".join(notes(records["kyckr-dk-12345678"]))
        assert "BeneficialOwnerDiscrepancy" in subject and "filed 2026-10-02" in subject
        assert "does not list" in subject  # a linked party the profile lacks
        person = " ".join(notes(records["kyckr-bo-party-DK:4000000001"]))
        assert "PersonSanctioned" in person

    def test_information_unknown_names_the_register(self, statements):
        rel = by_record(statements)[
            "kyckr-dk-12345678-rel-unspecified-informationUnknownToPublisher"
        ]
        party = rel["recordDetails"]["interestedParty"]
        assert party["reason"] == "informationUnknownToPublisher"
        assert party["description"].startswith("Det Centrale Virksomhedsregister")

    def test_restriction_and_partial_founding_date(self, statements):
        records = by_record(statements)
        assert any("Konkurskarantæne" in n for n in notes(records["kyckr-bo-party-DK:4000000001"]))
        subject = records["kyckr-dk-12345678"]
        assert "foundingDate" not in subject["recordDetails"]
        assert any("\"2010\"" in n for n in notes(subject))

    def test_every_interest_type_is_a_bods_code(self, statements):
        from bods_kyckr.boprofile.transform import INTEREST_TYPES

        for stmt in statements:
            for interest in stmt["recordDetails"].get("interests", []):
                assert interest["type"] in INTEREST_TYPES

    def test_statement_ids_are_unique_and_stable(self, config):
        first = transform_profile(load("edge_cases_dk"), config)
        second = transform_profile(load("edge_cases_dk"), config)
        ids = [s["statementId"] for s in first]
        assert len(ids) == len(set(ids))
        assert ids == [s["statementId"] for s in second]


class TestNoOwners:
    def test_reason_and_not_filed(self, config):
        statements = transform_profile(load("no_owners_fi"), config)
        subject, rel = statements
        assert rel["recordDetails"]["interestedParty"] == {
            "reason": "noBeneficialOwners",
            "description": "The company has no beneficial owners (persons)",
        }
        assert any("NotFiled" in n for n in notes(subject))
        # No dataAsOfDate: the extract date stands in for statementDate.
        assert subject["statementDate"] == "2026-11-30"


class TestArrangementSubject:
    @pytest.fixture
    def statements(self, config):
        return transform_profile(load("arrangement_subject"), config)

    def test_subject_is_an_arrangement_without_a_number(self, statements):
        subject = statements[0]
        assert subject["recordDetails"]["entityType"] == {"type": "arrangement", "subtype": "trust"}
        assert any(a["motivation"] == "transformation" for a in subject["annotations"])
        assert subject["recordId"].startswith("kyckr-bo-subject-")

    def test_birth_year_and_death(self, statements):
        person = statements[1]
        assert person["recordDetails"]["birthDate"] == "1962"
        assert any("has died" in n for n in notes(person))

    def test_ceased_party_ends_its_interests(self, statements):
        rel = statements[3]
        assert rel["recordDetails"]["interests"][0]["endDate"] == "2026-03-01"
        assert rel["recordStatus"] == "closed"

    def test_trust_details_and_trustee_capacity(self, statements):
        settlor = statements[3]["recordDetails"]["interests"][0]
        assert settlor["type"] == "settlor"
        assert "trust: Fiducie Exemple" in settlor["details"]
        trustee = statements[4]["recordDetails"]["interests"][0]
        assert trustee["type"] == "trustee"
        assert "held as trustee of a trust" in trustee["details"]


class TestShare:
    @pytest.mark.parametrize(
        "kyckr, bods",
        [
            ({"exact": 60.0}, {"exact": 60.0}),
            ({"minimum": 25, "exclusiveMinimum": True}, {"exclusiveMinimum": 25}),
            ({"minimum": 25, "maximum": 50}, {"minimum": 25, "maximum": 50}),
            ({"maximum": 75, "exclusiveMaximum": True}, {"exclusiveMaximum": 75}),
            ({"original": "a majority"}, None),
            ({"minimum": 140}, None),
        ],
    )
    def test_share(self, kyckr, bods):
        assert _share(kyckr) == bods


# --------------------------------------------------------------------------
# BODS 0.4 schema
# --------------------------------------------------------------------------

try:
    from libcovebods.data_reader import DataReader
    from libcovebods.jsonschemavalidate import JSONSchemaValidator
    from libcovebods.schema import SchemaBODS

    HAS_LIBCOVEBODS = True
except ImportError:  # pragma: no cover
    HAS_LIBCOVEBODS = False


@pytest.mark.skipif(not HAS_LIBCOVEBODS, reason="lib-cove-bods not installed")
@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_output_is_valid_bods_0_4(name, config, tmp_path):
    out = tmp_path / "out.json"
    out.write_text(json.dumps(transform_profile(load(name), config)))
    reader = DataReader(str(out))
    errors = JSONSchemaValidator(SchemaBODS(reader)).validate(reader)
    assert errors == [], errors


@pytest.mark.skipif(not HAS_LIBCOVEBODS, reason="lib-cove-bods not installed")
def test_libcovebods_additional_checks_pass(config, tmp_path):
    """libcovebods' semantic checks (beyond the schema) find nothing."""
    from libcovebods.config import LibCoveBODSConfig
    from libcovebods.run_tasks import process_additional_checks

    statements = []
    for name in FIXTURE_NAMES:
        statements += transform_profile(load(name), config)
    out = tmp_path / "all.json"
    out.write_text(json.dumps(statements))
    reader = DataReader(str(out))
    checks = process_additional_checks(reader, LibCoveBODSConfig(), SchemaBODS(reader))
    assert checks["additional_checks"] == [], checks["additional_checks"]


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_references_resolve_in_order(name, config):
    seen: set[str] = set()
    for stmt in transform_profile(load(name), config):
        details = stmt["recordDetails"]
        if stmt["recordType"] == "relationship":
            assert details["subject"] in seen
            if isinstance(details["interestedParty"], str):
                assert details["interestedParty"] in seen
        seen.add(stmt["recordId"])


# --------------------------------------------------------------------------
# Reader, pipeline and CLI
# --------------------------------------------------------------------------


def test_reader_accepts_wrapped_array_and_jsonl(tmp_path):
    profile = load("example_fr")
    (tmp_path / "a.json").write_text(json.dumps([profile, {"data": profile}]))
    assert len(list(read_bo_profiles(tmp_path / "a.json"))) == 2
    (tmp_path / "b.jsonl").write_text(json.dumps(profile) + "\n\n" + json.dumps(profile) + "\n")
    assert len(list(read_bo_profiles(tmp_path / "b.jsonl"))) == 2
    assert is_bo_profile(profile)


def test_reader_refuses_a_case_hierarchy(tmp_path, sample_api_response):
    (tmp_path / "c.json").write_text(json.dumps(sample_api_response))
    with pytest.raises(ValueError, match="BOProfile_v2"):
        list(read_bo_profiles(tmp_path / "c.json"))


def test_pipeline_detects_each_input(tmp_path, sample_api_response):
    (tmp_path / "bo.json").write_text(json.dumps(load("example_fr")))
    (tmp_path / "case.json").write_text(json.dumps(sample_api_response))
    config = PublisherConfig(output_path=str(tmp_path / "out.json"), publication_date="2026-12-03")
    pipeline = BODSPipeline(config)
    assert pipeline.process_file(tmp_path / "bo.json") == 3
    assert pipeline.process_file(tmp_path / "case.json") > 0
    # The same profile twice writes nothing new.
    assert pipeline.process_file(tmp_path / "bo.json") == 0
    pipeline.finalize()
    statements = json.loads((tmp_path / "out.json").read_text())
    assert len({s["statementId"] for s in statements}) == len(statements)


def test_cli_transform_bo_profile(tmp_path):
    out = tmp_path / "out.json"
    result = CliRunner().invoke(
        main,
        ["transform", str(FIXTURES / "edge_cases_dk.json"), "-o", str(out),
         "--publication-date", "2026-12-03"],
    )
    assert result.exit_code == 0, result.output
    assert len(json.loads(out.read_text())) == 9


def test_cli_fetch_needs_a_token(monkeypatch):
    monkeypatch.delenv("KYCKR_API_TOKEN", raising=False)
    result = CliRunner().invoke(main, ["fetch-bo-profile", "FR|MTIzNDU2Nzg5"])
    assert result.exit_code != 0
    assert "KYCKR_API_TOKEN" in result.output


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------


class _Response:
    def __init__(self, status: int, body=None):
        self.status_code = status
        self._body = body
        self.content = b"" if body is None else json.dumps(body).encode()

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class _Session:
    def __init__(self, responses):
        self.headers: dict = {}
        self.calls: list[tuple] = []
        self._responses = list(responses)

    def _next(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self._responses.pop(0)

    def post(self, url, **kwargs):
        return self._next("POST", url, **kwargs)

    def get(self, url, **kwargs):
        return self._next("GET", url, **kwargs)


def test_client_orders_polls_and_downloads():
    profile = load("example_fr")
    session = _Session([
        _Response(202, {"data": {"status": "Pending", "orderId": 12345}}),
        _Response(200, {"data": {"status": "Pending"}}),
        _Response(200, {"data": {"status": "Success"}}),
        _Response(200, profile),
    ])
    client = BOProfileClient("token", session=session)
    sleeps: list[float] = []
    order_id = client.order_profile("FR|MTIzNDU2Nzg5", customer_reference="BO-1")
    assert order_id == 12345
    assert client.wait_for_profile(order_id, sleep=sleeps.append) == profile
    assert session.calls[0][1] == "https://api.kyckr.com/v2/companies/FR%7CMTIzNDU2Nzg5/uboregister"
    assert session.calls[0][2]["json"] == {"customerReference": "BO-1"}
    assert session.calls[-1][2]["params"] == {"format": "json"}
    assert sleeps == [30.0]  # never under Kyckr's 30-second floor
    assert session.headers["Authorization"] == "Bearer token"


def test_client_failed_and_timeout():
    session = _Session([_Response(200, {"data": {"status": "Failed", "failureReason": "Register unavailable"}})])
    with pytest.raises(OrderFailed, match="Register unavailable"):
        BOProfileClient("t", session=session).wait_for_profile(1, sleep=lambda s: None)

    session = _Session([_Response(200, {"data": {"status": "Pending"}})] * 5)
    with pytest.raises(OrderTimeout):
        BOProfileClient("t", session=session).wait_for_profile(1, max_wait_s=60, sleep=lambda s: None)


def test_download_while_pending_is_none():
    session = _Session([_Response(204)])
    assert BOProfileClient("t", session=session).download_profile(1) is None
