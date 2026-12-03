"""Map a Kyckr BO profile (``BOProfile_v2``) to BODS 0.4 statements.

A profile is one company's declaration to a central register of beneficial
owners: the subject, the parties holding interests in it, and the statements
the register holds about the declaration. Kyckr keeps the register's own
wording beside every normalised value (``original`` / ``normalized``), and
its vocabularies reuse BODS 0.4's codes with the first letter capitalised, so
most of the mapping is direct. The rules below are where it is not.

**Statements.** One entity statement for the subject, one person or entity
statement per party, one relationship statement per party holding all of its
interests. Each register statement whose normalised value is one of the seven
BODS ``unspecifiedReason`` codes, and which names no party, becomes a
relationship with an unspecified interested party. Kyckr's six other register
statements (``NotFiled``, ``BeneficialOwnersDeclared``,
``BeneficialOwnerDiscrepancy``, ``PersonSanctioned``, ``SubjectSanctioned``,
``AuthorityDetailsDiffer``) have no BODS equivalent and become ``commenting``
annotations on the subject, or on the party they name.

**Interest types.** ``Shareholding`` becomes ``shareholding``. Where the
register's wording names more than one trust role in one category (the German
register's "Treugeber (Settlor), Trustee oder Protektor"), a single role code
would assert one of them; the interest becomes ``otherInfluenceOrControl``
with the register's words in ``details`` and a ``transformation`` annotation.

**Shares.** Kyckr's band bounds are a number plus a boolean
(``minimum: 25, exclusiveMinimum: true``); BODS puts the number on the
exclusive key (``exclusiveMinimum: 25``).

**Direct or indirect.** Kyckr's ``Both`` has no BODS code; Kyckr's own
documentation maps it to ``indirect``, which is done here with an annotation.

**Beneficial ownership.** ``hasSignificantControl: true`` becomes
``beneficialOwnershipOrControl: true`` on a natural person only (BODS
requires it). On an entity or arrangement it is an annotation.

**Capacity.** ``heldAs`` other than ``Self`` (trustee, firm, nominee…) goes
into ``details`` and an annotation, so a nominee holding is never lost.

**Dates.** The register records dates; Kyckr sends them as date-times at
midnight UTC. Only the date part is used, never a time-zone conversion.
``dataAsOfDate`` (the register's clock) is ``statementDate``; ``extractedAt``
(Kyckr's clock) is ``source.retrievedAt``. A birth date the register gives to
the month only is published as ``YYYY-MM``, which BODS 0.4 allows.

**Residence.** BODS 0.4 has no country-of-residence field. A person's
``countryOfResidence`` is published as a ``residence`` address carrying only
a country.

**Not mapped.** ``totalOwnership`` and ``totalVotingRights`` (they repeat or
sum the interests, and a sum is not something the register declared).
"""

from __future__ import annotations

import re
import uuid
from typing import TYPE_CHECKING, Any

from bods_kyckr.transform.identifiers import (
    BODS_KYCKR_NAMESPACE,
    build_company_identifier,
    company_record_id,
    generate_statement_id,
    relationship_record_id,
)
from bods_kyckr.utils.countries import resolve_country, resolve_jurisdiction
from bods_kyckr.utils.statements import (
    annotate,
    build_comment_annotation,
    build_publication_details,
    build_source,
    build_transformation_annotation,
    clean_statement,
)

if TYPE_CHECKING:
    from bods_kyckr.config import PublisherConfig

# BODS 0.4 interestType codelist (closed).
INTEREST_TYPES = frozenset({
    "shareholding", "votingRights", "appointmentOfBoard",
    "otherInfluenceOrControl", "seniorManagingOfficial", "settlor", "trustee",
    "protector", "beneficiaryOfLegalArrangement",
    "rightsToSurplusAssetsOnDissolution", "rightsToProfitOrIncome",
    "rightsGrantedByContract", "conditionalRightsGrantedByContract",
    "controlViaCompanyRulesOrArticles", "controlByLegalFramework",
    "boardMember", "boardChair", "unknownInterest", "unpublishedInterest",
    "enjoymentAndUseOfAssets", "rightToProfitOrIncomeFromAssets", "nominee",
    "nominator",
})

# BODS 0.4 unspecifiedReason codelist (closed).
UNSPECIFIED_REASONS = frozenset({
    "noBeneficialOwners", "subjectUnableToConfirmOrIdentifyBeneficialOwner",
    "interestedPartyHasNotProvidedInformation", "subjectExemptFromDisclosure",
    "interestedPartyExemptFromDisclosure", "unknown",
    "informationUnknownToPublisher",
})

# Kyckr's register statements with no BODS equivalent, worded for annotations.
REGISTER_FLAG_WORDS: dict[str, str] = {
    "NotFiled": "no beneficial ownership declaration has been received, although one is required",
    "BeneficialOwnersDeclared": "the subject has declared its beneficial owners",
    "BeneficialOwnerDiscrepancy": "the subject's beneficial ownership details contain a discrepancy",
    "PersonSanctioned": "a person connected with the subject is on a financial sanctions list",
    "SubjectSanctioned": "the subject is on a financial sanctions list",
    "AuthorityDetailsDiffer": "the subject's beneficial ownership details differ from those held by the authorities",
}

HELD_AS_WORDS: dict[str, str] = {
    "Trust": "held as trustee of a trust",
    "Firm": "held as a member of a firm or partnership that is not a legal person",
    "ControlOverTrust": "held through control of a trust which holds the interest",
    "ControlOverFirm": "held through control of a firm or partnership which holds the interest",
    "Nominee": "held as nominee: the party is the registered owner, holding on behalf of another",
}

# Trust roles, and words registers use for them, to spot a category that
# names several roles at once. Matched on the register's own wording.
_TRUST_ROLE_WORDS: dict[str, tuple[str, ...]] = {
    "settlor": ("settlor", "treugeber", "constituant", "stifter"),
    "trustee": ("trustee", "treuhänder", "treuhaender", "fiduciaire"),
    "protector": ("protector", "protektor", "protecteur"),
    "beneficiary": ("beneficiar", "begünstigt", "beguenstigt", "bénéficiaire"),
}
_TRUST_ROLE_TYPES = frozenset({
    "settlor", "trustee", "protector", "beneficiaryOfLegalArrangement",
})

_DATE_PART = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_YEAR_MONTH = re.compile(r"^\d{4}(-(0[1-9]|1[0-2]))?$")

SOURCE_TYPES = ["officialRegister", "thirdParty"]


# --------------------------------------------------------------------------
# Small readers
# --------------------------------------------------------------------------


def _date_part(value: Any) -> str | None:
    """The date part of a Kyckr date or date-time, else ``None``."""
    if not isinstance(value, str):
        return None
    match = _DATE_PART.match(value.strip())
    return match.group(1) if match else None


def _normalized(value: Any) -> Any:
    return value.get("normalized") if isinstance(value, dict) else None


def _original(value: Any) -> str | None:
    if isinstance(value, dict):
        text = value.get("original")
        return text.strip() if isinstance(text, str) and text.strip() else None
    return None


def _normalized_date(value: Any) -> str | None:
    """A full date from a Kyckr ``NormalizedDate``, else ``None``."""
    return _date_part(_normalized(value))


def _lower_first(code: str) -> str:
    return code[:1].lower() + code[1:] if code else code


def _statement_id(record_id: str, statement_date: str, status: str) -> str:
    # Salted so a BO profile statement never shares an id with a UBO Verify
    # statement about the same record on the same day.
    return generate_statement_id(f"{record_id}:boprofile", statement_date, status)


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9:._-]+", "-", text.strip())


# --------------------------------------------------------------------------
# Record ids
# --------------------------------------------------------------------------


def subject_record_id(subject: dict) -> str:
    """The subject's record id.

    The same id UBO Verify output gives the company
    (``kyckr-{jurisdiction}-{number}``), so the two inputs describe one
    record. A subject with no registration number gets an id derived from
    its name and jurisdiction.
    """
    jur = subject.get("jurisdiction")
    number = subject.get("registrationNumber")
    if number:
        return company_record_id(jur, number)
    digest = uuid.uuid5(
        BODS_KYCKR_NAMESPACE, f"{(jur or '').lower()}:{subject.get('name') or ''}"
    )
    return f"kyckr-bo-subject-{digest}"


def _registration_identifier(party: dict) -> dict | None:
    for ident in party.get("identifiers") or []:
        if (ident.get("type") or "").lower() == "registrationnumber" and ident.get("value"):
            return ident
    return None


def party_record_id(party: dict, subject_id: str) -> str:
    """A party's record id.

    A company party with a registration number and jurisdiction gets the
    company id UBO Verify would give it. Otherwise the id comes from
    ``partyId``. A ``FilingPosition`` id is scoped to one subject's filing
    (Kyckr's documentation), so it is prefixed with the subject's record id;
    the other bases are register-wide and are used as they are.
    """
    reg = _registration_identifier(party)
    if party.get("partyType") == "Entity" and reg and reg.get("jurisdiction"):
        return company_record_id(reg["jurisdiction"], reg["value"])
    party_id = _slug(str(party.get("partyId") or "unknown"))
    if party.get("partyIdBasis") == "FilingPosition":
        return f"{subject_id}-party-{party_id}"
    return f"kyckr-bo-party-{party_id}"


# --------------------------------------------------------------------------
# Shared fields
# --------------------------------------------------------------------------


def _country(code: Any) -> dict | None:
    return resolve_country(code) if isinstance(code, str) and code.strip() else None


_ENTITY_ADDRESS_TYPES = {"registered": "registered", "business": "business"}
_PERSON_ADDRESS_TYPES = {"residential": "residence", "residence": "residence",
                         "home": "residence", "service": "service",
                         "correspondence": "service"}


def _address(addr: dict | None, record_kind: str) -> dict | None:
    """A Kyckr Address as a BODS Address.

    BODS scopes address types by record kind (entity: registered, business,
    alternative; person: residence, service, alternative). A type Kyckr gives
    that does not clearly fit is ``alternative``.
    """
    if not isinstance(addr, dict):
        return None
    table = _ENTITY_ADDRESS_TYPES if record_kind == "entity" else _PERSON_ADDRESS_TYPES
    kyckr_type = (addr.get("type") or "").lower()
    bods_type = next(
        (bods for word, bods in table.items() if word in kyckr_type), "alternative"
    )
    text = addr.get("fullAddress")
    if not text and addr.get("rawAddressLines"):
        text = ", ".join(line for line in addr["rawAddressLines"] if line)
    result: dict = {"type": bods_type}
    if text:
        result["address"] = text
    if addr.get("postcode"):
        result["postCode"] = addr["postcode"]
    country = _country(addr.get("isoCode")) or _country(addr.get("country"))
    if country:
        result["country"] = country
    return result if len(result) > 1 else None


def _identifiers(party: dict) -> list[dict]:
    out = []
    for ident in party.get("identifiers") or []:
        value = ident.get("value")
        if not value:
            continue
        kind = (ident.get("type") or "").strip()
        if kind.lower() == "registrationnumber" and ident.get("jurisdiction"):
            built = build_company_identifier(ident["jurisdiction"], value)
            if built:
                out.append(built)
                continue
        if kind.upper() == "LEI":
            out.append({"id": value, "scheme": "XI-LEI", "schemeName": "Global Legal Entity Identifier Index"})
            continue
        label = " ".join(x for x in (ident.get("scheme"), kind, ident.get("jurisdiction")) if x)
        out.append({"id": value, "schemeName": label or "Identifier published by the register"})
    return out


def _person_date(value: Any, year: Any = None) -> str | None:
    """A birth or death date in the precision the register gives.

    BODS 0.4 takes ``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD`` for these two
    fields, so a month-only date is published as it is, never rounded.
    """
    full = _normalized_date(value)
    if full:
        return full
    original = _original(value)
    if original and _YEAR_MONTH.match(original):
        return original
    if isinstance(year, int) and 1000 <= year <= 9999:
        return f"{year:04d}"
    return None


# --------------------------------------------------------------------------
# Statements
# --------------------------------------------------------------------------


class _Builder:
    """Collects statements for one profile, then cleans them."""

    def __init__(self, profile: dict, config: PublisherConfig):
        self.profile = profile
        self.config = config
        info = profile.get("registryInfo") or {}
        self.registry_name = info.get("registryName") or "the register"
        self.retrieved_at = info.get("extractedAt") or config.retrieved_at
        self.statement_date = (
            _date_part(info.get("dataAsOfDate"))
            or _date_part(info.get("extractedAt"))
            or config.publication_date
        )
        self.source = build_source(
            config,
            retrieved_at=self.retrieved_at,
            description=(
                f"{self.registry_name}, as relayed by Kyckr's UBO Register "
                "Profile (BOProfile_v2)"
            ),
            source_types=SOURCE_TYPES,
        )
        self.subject = profile.get("subject") or {}
        self.subject_id = subject_record_id(self.subject)
        self.parties: list[dict] = []
        self.relationships: list[dict] = []
        self.party_statements: dict[str, dict] = {}  # partyId -> statement

    # -- envelope -----------------------------------------------------------

    def _envelope(self, record_id: str, record_type: str, details: dict,
                  status: str = "new") -> dict:
        return {
            "statementId": _statement_id(record_id, self.statement_date, status),
            "declarationSubject": self.subject_id,
            "statementDate": self.statement_date,
            "recordId": record_id,
            "recordType": record_type,
            "recordStatus": status,
            "recordDetails": details,
            "publicationDetails": build_publication_details(self.config),
            "source": dict(self.source),
        }

    # -- subject --------------------------------------------------------------

    def subject_statement(self) -> dict:
        s = self.subject
        arrangement = s.get("subjectType") == "Arrangement"
        trust_subtype = False
        if arrangement:
            entity_type = {"type": "arrangement"}
            if _has_trust_roles(self.profile):
                # Settlor, trustee, protector and beneficiary interests are held
                # in a trust or trust-like arrangement (BODS 0.4).
                entity_type["subtype"] = "trust"
                trust_subtype = True
        else:
            entity_type = {
                "type": "registeredEntity" if s.get("registrationNumber") else "legalEntity"
            }
        legal_form = _original(s.get("legalForm")) or _normalized(s.get("legalForm"))
        if legal_form:
            entity_type["details"] = legal_form
        details = {
            "isComponent": False,
            "entityType": entity_type,
            "name": s.get("name"),
            "jurisdiction": resolve_jurisdiction(s.get("jurisdiction")),
            "identifiers": [
                i for i in [build_company_identifier(s.get("jurisdiction"), s.get("registrationNumber"))] if i
            ],
            "foundingDate": _normalized_date(s.get("incorporationDate")),
            "dissolutionDate": _normalized_date(s.get("dissolutionDate")),
            "addresses": [a for a in (_address(x, "entity") for x in s.get("addresses") or []) if a],
        }
        stmt = self._envelope(self.subject_id, "entity", details)
        if trust_subtype:
            annotate(stmt, build_transformation_annotation(
                "/recordDetails/entityType/subtype",
                "The register gives this arrangement no subtype. Its parties hold "
                "trust roles (settlor, trustee, protector or beneficiary), so it is "
                "published as a trust or trust-like arrangement.",
            ))

        status_text = _original(s.get("status"))
        status_norm = _normalized(s.get("status"))
        if status_text or status_norm:
            words = f"Register status: {status_text}" if status_text else "Register status"
            if status_norm:
                words += f" (Kyckr's normalisation: {status_norm})" if status_text else f": {status_norm} (Kyckr's normalisation; the register states no status of its own)"
            annotate(stmt, build_comment_annotation("/recordDetails", words + ". BODS has no field for an entity's register status."))
        for field, key in (("incorporationDate", "foundingDate"), ("dissolutionDate", "dissolutionDate")):
            value = s.get(field)
            if _original(value) and not _normalized_date(value):
                annotate(stmt, build_comment_annotation(
                    "/recordDetails",
                    f"The register gives the {field.replace('Date', ' date')} as "
                    f"\"{_original(value)}\", which is not a full date, so {key} is left out.",
                ))
        return stmt

    # -- parties --------------------------------------------------------------

    def party_statement(self, party: dict) -> dict | None:
        kind = party.get("partyType")
        if kind == "Unknown":
            return None  # an unspecified interested party on the relationship
        rec_id = party_record_id(party, self.subject_id)
        disclosure = party.get("disclosure") or {}
        suppressed = disclosure.get("status") == "Suppressed"
        annotations: list[dict] = []

        if kind == "Individual":
            details: dict = {"isComponent": False}
            if suppressed or not party.get("name"):
                details["personType"] = "anonymousPerson"
                details["unspecifiedPersonDetails"] = {
                    "reason": "unknown",
                    "description": self._withheld_words(disclosure),
                }
            else:
                details["personType"] = "knownPerson"
                details["names"] = [{"type": "legal", "fullName": party["name"]}]
            details["identifiers"] = _identifiers(party)
            details["nationalities"] = [
                c for c in (_country(n) for n in party.get("nationalities") or []) if c
            ]
            details["birthDate"] = _person_date(party.get("birthDate"), party.get("birthYear"))
            details["deathDate"] = _person_date(party.get("deathDate"))
            addresses = []
            addr = _address(party.get("address"), "person")
            if addr:
                addresses.append(addr)
            residence = _country(party.get("countryOfResidence"))
            if residence and not any(
                a.get("type") == "residence" and (a.get("country") or {}).get("code") == residence["code"]
                for a in addresses
            ):
                addresses.append({"type": "residence", "country": residence})
                annotations.append(build_comment_annotation(
                    f"/recordDetails/addresses/{len(addresses) - 1}",
                    "The register gives this person's country of residence only. "
                    "BODS 0.4 has no country-of-residence field, so it is published "
                    "as a residence address carrying a country and no street address.",
                ))
            details["addresses"] = addresses
            if party.get("deceased") and not details.get("deathDate"):
                annotations.append(build_comment_annotation(
                    "/recordDetails", "The register records that this person has died."
                ))
            record_type = "person"
        else:
            details = {"isComponent": False}
            if kind == "Arrangement":
                details["entityType"] = {"type": "arrangement"}
            elif suppressed or not party.get("name"):
                details["entityType"] = {"type": "anonymousEntity"}
                details["unspecifiedEntityDetails"] = {
                    "reason": "unknown",
                    "description": self._withheld_words(disclosure),
                }
            else:
                reg = _registration_identifier(party)
                details["entityType"] = {"type": "registeredEntity" if reg else "legalEntity"}
            if party.get("name") and not suppressed:
                details["name"] = party["name"]
            reg = _registration_identifier(party)
            if reg and reg.get("jurisdiction"):
                details["jurisdiction"] = resolve_jurisdiction(reg["jurisdiction"])
            details["identifiers"] = _identifiers(party)
            addr = _address(party.get("address"), "entity")
            details["addresses"] = [addr] if addr else []
            record_type = "entity"

        stmt = self._envelope(rec_id, record_type, details)
        for annotation in annotations:
            annotate(stmt, annotation)
        if disclosure.get("status") == "Partial":
            annotate(stmt, build_comment_annotation(
                "/recordDetails",
                "The register indicates that some of this party's details are withheld"
                + (f": \"{disclosure['reason']}\"" if disclosure.get("reason") else "") + ".",
            ))
        if party.get("partyIdBasis") == "DerivedDigest":
            annotate(stmt, build_comment_annotation(
                "/recordId",
                "The register assigns this party no identifier. Kyckr derived its "
                "party id from the party's name, year of birth and country of "
                "residence, so two different people who share all three would share it.",
            ))
        for restriction in party.get("restrictions") or []:
            annotate(stmt, build_comment_annotation("/recordDetails", self._restriction_words(restriction)))
        self.party_statements[str(party.get("partyId"))] = stmt
        return stmt

    def _withheld_words(self, disclosure: dict) -> str:
        words = f"{self.registry_name} withholds this party's details"
        if disclosure.get("reason"):
            words += f": \"{disclosure['reason']}\""
        return words + "."

    @staticmethod
    def _restriction_words(restriction: dict) -> str:
        kind = _original(restriction.get("type")) or _normalized(restriction.get("type")) or "a restriction"
        words = f"The register records a restriction against this person: {kind}"
        normalised = _normalized(restriction.get("type"))
        if normalised and normalised != kind:
            words += f" (Kyckr's normalisation: {normalised})"
        if restriction.get("note"):
            words += f"; note: \"{restriction['note']}\""
        start, end = _date_part(restriction.get("startDate")), _date_part(restriction.get("endDate"))
        if start:
            words += f"; from {start}"
        if end:
            words += f"; until {end}"
        return words + "."

    # -- relationships --------------------------------------------------------

    def relationship_statement(self, party: dict) -> dict:
        party_stmt = self.party_statements.get(str(party.get("partyId")))
        individual = party.get("partyType") == "Individual"
        annotations: list[dict] = []
        interests = []
        ceased = _normalized_date(party.get("ceasedDate"))

        for index, raw in enumerate(party.get("interests") or []):
            interest, notes = self._interest(raw, individual, index)
            if ceased and not interest.get("endDate"):
                interest["endDate"] = ceased
                notes.append(build_transformation_annotation(
                    f"/recordDetails/interests/{index}/endDate",
                    "The register records when this party's interest in the subject "
                    "ceased, not when each interest ended; that date is used for this interest.",
                ))
            interests.append(interest)
            annotations.extend(notes)

        if party_stmt is not None:
            interested_party: Any = party_stmt["recordId"]
            rel_id = relationship_record_id(self.subject_id, interested_party)
        else:
            name = party.get("name")
            interested_party = {
                "reason": "unknown",
                "description": (
                    f"{self.registry_name} lists an interest held by a party whose type "
                    "it does not state" + (f", named \"{name}\"" if name else "") + "."
                ),
            }
            rel_id = f"{self.subject_id}-rel-unspecified-{_slug(str(party.get('partyId') or 'unknown'))}"

        ended = bool(interests) and all(i.get("endDate") for i in interests)
        status = "closed" if ended and all(
            i["endDate"] <= self.statement_date for i in interests
        ) else "new"
        stmt = self._envelope(rel_id, "relationship", {
            "isComponent": False,
            "subject": self.subject_id,
            "interestedParty": interested_party,
            "interests": interests,
        }, status)
        notified = _normalized_date(party.get("notifiedDate"))
        if notified:
            annotations.append(build_comment_annotation(
                "/recordDetails",
                f"The register was first notified of this party's interest on {notified}.",
            ))
        for annotation in annotations:
            annotate(stmt, annotation)
        return stmt

    def _interest(self, raw: dict, individual: bool, index: int) -> tuple[dict, list[dict]]:
        pointer = f"/recordDetails/interests/{index}"
        notes: list[dict] = []
        type_value = raw.get("type") or {}
        original = _original(type_value)
        normalised = _normalized(type_value)
        code = _lower_first(normalised) if isinstance(normalised, str) else None

        if code not in INTEREST_TYPES:
            if normalised:
                notes.append(build_transformation_annotation(
                    f"{pointer}/type",
                    f"Kyckr normalised this interest as \"{normalised}\", which is not a "
                    "BODS 0.4 interest type, so it is published as unknownInterest.",
                ))
            code = "unknownInterest"
        elif code in _TRUST_ROLE_TYPES and original and _names_several_roles(original):
            notes.append(build_transformation_annotation(
                f"{pointer}/type",
                f"The register's category \"{original}\" names more than one trust role, "
                f"and Kyckr normalised it to \"{normalised}\". A single role code would "
                "assert one of them, so the interest is published as otherInfluenceOrControl "
                "with the register's words in details.",
            ))
            code = "otherInfluenceOrControl"
        elif code in ("nominee", "nominator") and self.subject.get("subjectType") != "Arrangement":
            # BODS 0.4 models a nominee or nominator interest as an interest in
            # a nomination arrangement, not in the company the nominee holds
            # shares in. Kyckr's code does not say which right is held as
            # nominee, so the type is left uncoded rather than guessed.
            notes.append(build_transformation_annotation(
                f"{pointer}/type",
                f"Kyckr normalised this interest as \"{normalised}\". BODS 0.4 places "
                "nominee and nominator interests on a nomination arrangement, not on the "
                "company itself, and the register does not say which right is held as "
                "nominee, so it is published as unknownInterest with the capacity in details.",
            ))
            code = "unknownInterest"

        interest: dict = {"type": code}

        direct = raw.get("directOrIndirect") or {}
        direct_norm = _normalized(direct)
        if direct_norm in ("Direct", "Indirect", "Unknown"):
            interest["directOrIndirect"] = direct_norm.lower()
        elif direct_norm == "Both":
            interest["directOrIndirect"] = "indirect"
            notes.append(build_comment_annotation(
                f"{pointer}/directOrIndirect",
                "The register records this interest as held both directly and indirectly. "
                "BODS has no code for both; intermediaries are known to exist, so it is "
                "published as indirect.",
            ))

        if raw.get("hasSignificantControl") is True:
            if individual:
                interest["beneficialOwnershipOrControl"] = True
            else:
                notes.append(build_comment_annotation(
                    pointer,
                    "The register records that this interest meets its significant-control "
                    "threshold. BODS sets beneficialOwnershipOrControl for natural persons "
                    "only, so it is not set here.",
                ))
        elif raw.get("hasSignificantControl") is False and individual:
            interest["beneficialOwnershipOrControl"] = False

        share = _share(raw.get("share"))
        if share:
            interest["share"] = share

        start, end = _date_part(raw.get("startDate")), _date_part(raw.get("endDate"))
        if start:
            interest["startDate"] = start
        if end:
            interest["endDate"] = end

        held_as = raw.get("heldAs")
        if held_as and held_as != "Self":
            notes.append(build_comment_annotation(
                pointer,
                f"The register records the capacity this interest is held in: "
                f"{HELD_AS_WORDS.get(held_as, held_as)}.",
            ))

        detail_parts = []
        if original:
            detail_parts.append(original)
        if held_as and held_as != "Self":
            detail_parts.append(HELD_AS_WORDS.get(held_as, f"held as {held_as}"))
        if raw.get("shareClass"):
            detail_parts.append(f"share class: {raw['shareClass']}")
        share_text = (raw.get("share") or {}).get("original") if isinstance(raw.get("share"), dict) else None
        if share_text:
            detail_parts.append(f"as filed: {share_text}")
        if raw.get("controlDescription"):
            detail_parts.append(raw["controlDescription"])
        trust = raw.get("trustDetails") or {}
        trust_words = ", ".join(
            f"{label} {trust[key]}" for key, label in
            (("trustName", "trust:"), ("trustType", "trust type:"), ("role", "role:"))
            if trust.get(key)
        )
        if trust_words:
            detail_parts.append(trust_words)
        changed = _date_part(raw.get("lastChangedDate"))
        if changed:
            detail_parts.append(f"last changed in the register {changed}")
        if detail_parts:
            interest["details"] = "; ".join(detail_parts)
        return interest, notes

    # -- register statements -------------------------------------------------

    def register_statements(self, subject_stmt: dict) -> list[dict]:
        out = []
        for raw in self.profile.get("registerStatements") or []:
            type_value = raw.get("type") or {}
            normalised = _normalized(type_value)
            original = _original(type_value)
            reason = _lower_first(normalised) if isinstance(normalised, str) else None
            linked = raw.get("linkedPartyId")
            notified = _normalized_date(raw.get("notifiedDate"))
            ceased = _normalized_date(raw.get("ceasedDate"))
            target = self.party_statements.get(str(linked)) if linked else None

            if reason in UNSPECIFIED_REASONS and not linked and not ceased:
                description = original or normalised
                if reason == "informationUnknownToPublisher":
                    description = f"{self.registry_name} does not hold this information: {description}"
                rel_id = f"{self.subject_id}-rel-unspecified-{reason}"
                stmt = self._envelope(rel_id, "relationship", {
                    "isComponent": False,
                    "subject": self.subject_id,
                    "interestedParty": {"reason": reason, "description": description},
                })
                if notified:
                    annotate(stmt, build_comment_annotation(
                        "/recordDetails/interestedParty",
                        f"Filed with the register on {notified}.",
                    ))
                out.append(stmt)
                continue

            words = REGISTER_FLAG_WORDS.get(normalised) if isinstance(normalised, str) else None
            text = "The register states"
            if original:
                text += f": \"{original}\""
            if normalised:
                text += f" (Kyckr's normalisation: {normalised}" + (f", meaning {words}" if words else "") + ")"
            if notified:
                text += f"; filed {notified}"
            if ceased:
                text += f"; ceased to apply {ceased}"
            if linked and target is None:
                text += f"; it names a party (Kyckr party id {linked}) that the profile does not list"
            annotate(target or subject_stmt, build_comment_annotation("/recordDetails", text + "."))
        return out

    # -- all --------------------------------------------------------------

    def build(self) -> list[dict]:
        subject_stmt = self.subject_statement()
        parties = [p for p in (self.profile.get("interestedParties") or []) if isinstance(p, dict)]
        for party in parties:
            stmt = self.party_statement(party)
            if stmt is not None:
                self.parties.append(stmt)
        for party in parties:
            self.relationships.append(self.relationship_statement(party))
        unspecified = self.register_statements(subject_stmt)
        statements = [subject_stmt, *self.parties, *self.relationships, *unspecified]
        return [clean_statement(s) for s in statements]


def _has_trust_roles(profile: dict) -> bool:
    """Whether any party holds a single trust role in the subject."""
    for party in profile.get("interestedParties") or []:
        for interest in party.get("interests") or []:
            type_value = interest.get("type") or {}
            code = _normalized(type_value)
            if not isinstance(code, str) or _lower_first(code) not in _TRUST_ROLE_TYPES:
                continue
            original = _original(type_value)
            if not (original and _names_several_roles(original)):
                return True
    return False


def _names_several_roles(text: str) -> bool:
    lowered = text.lower()
    found = {role for role, words in _TRUST_ROLE_WORDS.items() if any(w in lowered for w in words)}
    return len(found) > 1


def _share(value: Any) -> dict | None:
    """A Kyckr ShareRange as a BODS share object.

    Kyckr: ``minimum: 25, exclusiveMinimum: true``.
    BODS:  ``exclusiveMinimum: 25``.
    """
    if not isinstance(value, dict):
        return None

    def number(key: str) -> float | None:
        v = value.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        return v if 0 <= v <= 100 else None

    out: dict = {}
    exact = number("exact")
    if exact is not None:
        out["exact"] = exact
        return out
    minimum, maximum = number("minimum"), number("maximum")
    if minimum is not None:
        out["exclusiveMinimum" if value.get("exclusiveMinimum") is True else "minimum"] = minimum
    if maximum is not None:
        out["exclusiveMaximum" if value.get("exclusiveMaximum") is True else "maximum"] = maximum
    return out or None


def transform_profile(profile: dict, config: PublisherConfig) -> list[dict]:
    """Map one ``BOProfile_v2`` to BODS 0.4 statements.

    Order: the subject, then parties, then relationships, so every reference
    points back to a statement already given.
    """
    return _Builder(profile, config).build()
