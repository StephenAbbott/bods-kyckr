"""Interest type mapping for BODS relationship statements.

Maps Kyckr relationship types and shareholding data to BODS interest types
from the v0.4 ``interestType`` codelist.

See: https://standard.openownership.org/en/0.4.0/standard/reference.html
"""

from __future__ import annotations

import logging

from bods_kyckr.ingestion.models import KyckrAssociation, KyckrShareholdingSummary

logger = logging.getLogger(__name__)

# Mapping of Kyckr relationship types to BODS v0.4 interest types.
#
# Two notes on the director mapping, which has moved twice:
#
#   * ``appointmentOfBoard`` (the previous value) is wrong. In BODS it means the
#     *absolute right to appoint and remove* board members — an ownership-style
#     control interest held over a company — not the fact of sitting on the
#     board. A director is the object of that right, not the holder of it.
#   * BODS v0.4 added ``boardMember``, defined as "one of a group of people
#     constituted as the strategic decision-making body of an organization".
#     That is exactly a company director, and is more precise than
#     ``seniorManagingOfficial`` ("exercises control over the management of the
#     entity"), which is the FATF senior-managing-official concept used as a
#     fallback when no beneficial owner can be identified.
#
# NOTE FOR OPENCHECK: opencheck's CLAUDE.md records the rule "directors →
# seniorManagingOfficial, not appointmentOfBoard". That rule predates the v0.4
# ``boardMember`` code and is worth revisiting there. If the two repos must
# agree today, change _DIRECTOR_INTEREST below to "seniorManagingOfficial".
_DIRECTOR_INTEREST = "boardMember"

RELATIONSHIP_TYPE_MAP: dict[str, str] = {
    "nominee shareholder": "nominee",
    "nominee director": "nominee",
    "nominee": "nominee",
    "nominator": "nominator",
    "shareholder": "shareholding",
    "board chair": "boardChair",
    "chairman": "boardChair",
    "chairperson": "boardChair",
    "board member": _DIRECTOR_INTEREST,
    "director": _DIRECTOR_INTEREST,
    "secretary": "seniorManagingOfficial",
    "manager": "seniorManagingOfficial",
    "officer": "seniorManagingOfficial",
    "beneficiary": "beneficiaryOfLegalArrangement",
    "trustee": "trustee",
    "settlor": "settlor",
    "protector": "protector",
    "partner": "otherInfluenceOrControl",
    "member": "otherInfluenceOrControl",
    "authorized signatory": "otherInfluenceOrControl",
}

# Substring matching is checked longest-key-first so a compound label resolves
# to its most specific mapping. Relying on dict insertion order made "nominee
# director" match "director" and silently drop the nominee capacity — the most
# compliance-relevant fact in the label.
_SUBSTRING_KEYS: tuple[str, ...] = tuple(
    sorted(RELATIONSHIP_TYPE_MAP, key=len, reverse=True)
)


def map_relationship_type(relationship_type: str) -> str:
    """Map a Kyckr relationship type to a BODS interest type.

    Falls back to ``otherInfluenceOrControl`` for unrecognised non-empty types,
    and ``unknownInterest`` when no type was supplied at all.
    """
    if not relationship_type or not relationship_type.strip():
        return "unknownInterest"

    normalized = relationship_type.strip().lower()

    if normalized in RELATIONSHIP_TYPE_MAP:
        return RELATIONSHIP_TYPE_MAP[normalized]

    for known in _SUBSTRING_KEYS:
        if known in normalized:
            return RELATIONSHIP_TYPE_MAP[known]

    logger.warning(
        "Unknown Kyckr relationship type '%s', defaulting to otherInfluenceOrControl",
        relationship_type,
    )
    return "otherInfluenceOrControl"


def build_share(
    percentage: float | None = None,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    exclusive_minimum: bool = False,
) -> dict | None:
    """Build a BODS ``share`` object.

    Supply either ``percentage`` for an exact holding, or ``minimum`` /
    ``maximum`` for a banded one. Banded holdings must not be flattened to a
    midpoint or to either bound — BODS models the band directly.

    ``exclusive_minimum`` emits ``exclusiveMinimum`` instead of ``minimum``.
    Registers publishing PSC-style bands mean "more than 25% but not more than
    50%", so the lower bound is exclusive and the upper inclusive. Collapsing
    that to an inclusive ``minimum`` quietly changes what the band asserts at
    its boundary.
    """
    if minimum is not None or maximum is not None:
        share: dict = {}
        if minimum is not None:
            share["exclusiveMinimum" if exclusive_minimum else "minimum"] = minimum
        if maximum is not None:
            share["maximum"] = maximum
        return share or None

    if percentage is None:
        return None
    return {"exact": percentage}


def build_share_from_summary(
    summary: KyckrShareholdingSummary | None,
) -> dict | None:
    """Build a BODS ``share`` from a KyckrShareholdingSummary."""
    if summary is None:
        return None
    if summary.percentage_is_range:
        return build_share(
            minimum=summary.percentage_lower_limit,
            maximum=summary.percentage_upper_limit,
        )
    return build_share(summary.percentage)


def map_association_interest(
    association: KyckrAssociation,
    direct_or_indirect: str = "direct",
) -> dict:
    """Map a Kyckr association to a BODS interest object.

    ``beneficialOwnershipOrControl`` is emitted only when Kyckr actually stated
    it. Where the API is silent the key is omitted, which BODS reads as "not
    stated" — the honest position. Inferring it from the interest type would
    assert beneficial ownership that no register ever declared.
    """
    interest_type = map_relationship_type(association.relationship_type)

    interest: dict = {
        "type": interest_type,
        "directOrIndirect": direct_or_indirect,
    }

    summary = association.shareholding_summary
    if summary is not None:
        if summary.is_beneficially_held is not None:
            interest["beneficialOwnershipOrControl"] = summary.is_beneficially_held

        share = build_share_from_summary(summary)
        if share:
            interest["share"] = share

    return interest


def map_inferred_person_interest(
    percentage: float | None,
    is_ubo: bool = False,
    direct_or_indirect: str = "unknown",
) -> dict:
    """Build a BODS interest for an inferred person-to-company relationship.

    Used when person relationships are not explicit in the associations array
    and must be inferred from the hierarchy structure.

    ``is_ubo`` reflects the person appearing in Kyckr's own
    ``ultimateBeneficialOwners`` array, which is a positive assertion and is
    emitted as ``beneficialOwnershipOrControl: true``. Absence from that array
    is not an assertion of the opposite — Kyckr's UBO list only populates where
    the register filed structured UBO data — so the key is omitted rather than
    set to ``false``.
    """
    interest: dict = {
        "type": "shareholding",
        "directOrIndirect": direct_or_indirect,
    }
    if is_ubo:
        interest["beneficialOwnershipOrControl"] = True

    share = build_share(percentage)
    if share:
        interest["share"] = share

    return interest
