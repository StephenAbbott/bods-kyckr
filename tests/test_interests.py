"""Tests for interest type mapping."""

from bods_kyckr.ingestion.models import KyckrAssociation, KyckrShareholdingSummary
from bods_kyckr.transform.interests import (
    build_share,
    build_share_from_summary,
    map_association_interest,
    map_inferred_person_interest,
    map_relationship_type,
)


class TestMapRelationshipType:
    def test_shareholder(self):
        assert map_relationship_type("Shareholder") == "shareholding"

    def test_director(self):
        # NOT appointmentOfBoard, which in BODS means the right to appoint and
        # remove board members rather than the fact of being on the board.
        assert map_relationship_type("Director") == "boardMember"

    def test_director_is_not_appointment_of_board(self):
        assert map_relationship_type("Director") != "appointmentOfBoard"

    def test_board_member(self):
        assert map_relationship_type("Board Member") == "boardMember"

    def test_chairman(self):
        assert map_relationship_type("Chairman") == "boardChair"

    def test_secretary(self):
        assert map_relationship_type("Secretary") == "seniorManagingOfficial"

    def test_beneficiary(self):
        assert map_relationship_type("Beneficiary") == "beneficiaryOfLegalArrangement"

    def test_trustee(self):
        assert map_relationship_type("Trustee") == "trustee"

    def test_unknown(self):
        assert map_relationship_type("SomeOtherType") == "otherInfluenceOrControl"

    def test_empty(self):
        assert map_relationship_type("") == "unknownInterest"

    def test_whitespace_only(self):
        assert map_relationship_type("   ") == "unknownInterest"

    def test_case_insensitive(self):
        assert map_relationship_type("SHAREHOLDER") == "shareholding"
        assert map_relationship_type("shareholder") == "shareholding"

    def test_substring_match(self):
        assert map_relationship_type("Major Shareholder") == "shareholding"

    def test_nominee_director_keeps_nominee_capacity(self):
        # Regression: insertion-order substring matching resolved this to
        # "director" and silently dropped the nominee capacity — the most
        # compliance-relevant fact in the label.
        assert map_relationship_type("Nominee Director") == "nominee"

    def test_nominee_shareholder_keeps_nominee_capacity(self):
        assert map_relationship_type("Nominee Shareholder") == "nominee"

    def test_longest_key_wins_regardless_of_dict_order(self):
        # A compound label must resolve to its most specific mapping.
        assert map_relationship_type("Corporate Nominee Shareholder") == "nominee"


class TestBuildShare:
    def test_exact_percentage(self):
        assert build_share(100.0) == {"exact": 100.0}

    def test_fractional_percentage(self):
        assert build_share(34.29) == {"exact": 34.29}

    def test_none(self):
        assert build_share(None) is None

    def test_zero(self):
        assert build_share(0.0) == {"exact": 0.0}

    def test_inclusive_range(self):
        assert build_share(minimum=25.0, maximum=50.0) == {
            "minimum": 25.0,
            "maximum": 50.0,
        }

    def test_exclusive_lower_bound(self):
        # PSC-style bands mean "more than 25% but not more than 50%".
        assert build_share(minimum=25.0, maximum=50.0, exclusive_minimum=True) == {
            "exclusiveMinimum": 25.0,
            "maximum": 50.0,
        }

    def test_open_ended_upper_band(self):
        assert build_share(minimum=75.0) == {"minimum": 75.0}

    def test_range_takes_precedence_over_exact(self):
        assert build_share(50.0, minimum=25.0, maximum=50.0) == {
            "minimum": 25.0,
            "maximum": 50.0,
        }


class TestBuildShareFromSummary:
    def test_exact(self):
        summary = KyckrShareholdingSummary(percentage=100.0)
        assert build_share_from_summary(summary) == {"exact": 100.0}

    def test_range(self):
        summary = KyckrShareholdingSummary(
            percentage=None,
            percentage_is_range=True,
            percentage_lower_limit=25.0,
            percentage_upper_limit=50.0,
        )
        assert build_share_from_summary(summary) == {
            "minimum": 25.0,
            "maximum": 50.0,
        }

    def test_none_summary(self):
        assert build_share_from_summary(None) is None


class TestShareholdingSummaryParsing:
    def test_absent_beneficially_held_is_none_not_false(self):
        summary = KyckrShareholdingSummary.from_api_dict({"percentage": 50.0})
        assert summary.is_beneficially_held is None

    def test_explicit_false_is_preserved(self):
        summary = KyckrShareholdingSummary.from_api_dict(
            {"percentage": 50.0, "isBeneficiallyHeld": False}
        )
        assert summary.is_beneficially_held is False

    def test_explicit_true_is_preserved(self):
        summary = KyckrShareholdingSummary.from_api_dict(
            {"percentage": 50.0, "isBeneficiallyHeld": True}
        )
        assert summary.is_beneficially_held is True

    def test_range_limits_imply_range(self):
        summary = KyckrShareholdingSummary.from_api_dict(
            {"percentageLowerLimit": 25, "percentageUpperLimit": 50}
        )
        assert summary.percentage_is_range is True
        assert summary.percentage_lower_limit == 25.0
        assert summary.percentage_upper_limit == 50.0


class TestMapAssociationInterest:
    def test_shareholding_with_summary(self, sample_association):
        result = map_association_interest(sample_association)
        assert result["type"] == "shareholding"
        assert result["directOrIndirect"] == "direct"
        assert result["beneficialOwnershipOrControl"] is True
        assert result["share"] == {"exact": 100.0}

    def test_association_without_summary_omits_boc(self):
        # No shareholding summary means Kyckr said nothing about beneficial
        # holding. BODS reads an omitted flag as "not stated"; emitting False
        # would assert the holder holds for someone else's benefit.
        assoc = KyckrAssociation(
            parent_entity_id="A",
            parent_entity_name="Parent",
            child_entity_id="B",
            child_entity_name="Child",
            relationship_type="Director",
        )
        result = map_association_interest(assoc)
        assert result["type"] == "boardMember"
        assert "beneficialOwnershipOrControl" not in result

    def test_shareholding_without_summary_omits_boc(self):
        # Regression: this previously inferred True from the interest type,
        # asserting beneficial ownership no register had declared.
        assoc = KyckrAssociation(
            parent_entity_id="A",
            parent_entity_name="Parent",
            child_entity_id="B",
            child_entity_name="Child",
            relationship_type="Shareholder",
        )
        result = map_association_interest(assoc)
        assert result["type"] == "shareholding"
        assert "beneficialOwnershipOrControl" not in result

    def test_summary_present_but_flag_absent_omits_boc(self):
        assoc = KyckrAssociation(
            parent_entity_id="A",
            parent_entity_name="Parent",
            child_entity_id="B",
            child_entity_name="Child",
            relationship_type="Shareholder",
            shareholding_summary=KyckrShareholdingSummary(percentage=50.0),
        )
        result = map_association_interest(assoc)
        assert "beneficialOwnershipOrControl" not in result
        assert result["share"] == {"exact": 50.0}

    def test_explicit_false_is_emitted(self):
        assoc = KyckrAssociation(
            parent_entity_id="A",
            parent_entity_name="Parent",
            child_entity_id="B",
            child_entity_name="Child",
            relationship_type="Shareholder",
            shareholding_summary=KyckrShareholdingSummary(
                percentage=50.0, is_beneficially_held=False
            ),
        )
        result = map_association_interest(assoc)
        assert result["beneficialOwnershipOrControl"] is False


class TestMapInferredPersonInterest:
    def test_ubo_with_percentage(self):
        result = map_inferred_person_interest(
            34.29, is_ubo=True, direct_or_indirect="direct"
        )
        assert result["type"] == "shareholding"
        assert result["directOrIndirect"] == "direct"
        assert result["beneficialOwnershipOrControl"] is True
        assert result["share"] == {"exact": 34.29}

    def test_defaults_to_unknown_direction(self):
        # "unknown" is a real directOrIndirect codelist value and is the honest
        # answer when the caller has not established the structure.
        result = map_inferred_person_interest(34.29, is_ubo=True)
        assert result["directOrIndirect"] == "unknown"

    def test_non_ubo_omits_boc(self):
        # Absence from Kyckr's ultimateBeneficialOwners array is not an
        # assertion that the person is NOT a beneficial owner — that array only
        # populates where the register filed structured UBO data.
        result = map_inferred_person_interest(10.0, is_ubo=False)
        assert "beneficialOwnershipOrControl" not in result

    def test_no_percentage(self):
        result = map_inferred_person_interest(None, is_ubo=True)
        assert "share" not in result

    def test_indirect(self):
        result = map_inferred_person_interest(
            10.0, is_ubo=False, direct_or_indirect="indirect"
        )
        assert result["directOrIndirect"] == "indirect"
