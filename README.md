# bods-kyckr

Transform [Kyckr](https://www.kyckr.com/) beneficial ownership data into
[Beneficial Ownership Data Standard (BODS)](https://standard.openownership.org/) v0.4 format.

Part of the [BODS Interoperability Toolkit](https://github.com/StephenAbbott/bods-interoperability-toolkit).

## Overview

The pipeline reads two Kyckr products, which answer different questions:

| Input | What it is | Kyckr API |
|---|---|---|
| **UBO Verify V2** case hierarchy | Kyckr's own ownership tree for a case, built from company register filings: layers, rolled-up percentages and associations | `GET /ubo/v2/cases/{caseId}/hierarchy` |
| **UBO Register Profile** (`BOProfile_v2`) | What a company declared to the central register of beneficial owners in its country (France, Denmark and Finland at launch), with the register's own wording beside every normalised value | `POST /v2/companies/{kyckrId}/uboregister`, then the order's download |

Both produce BODS v0.4 statements:

- **Entity statements** for companies, legal entities and arrangements
- **Person statements** for individuals
- **Relationship statements** linking an interested party to the subject, with interest details

Where both inputs describe the same company, they give it the same `recordId`
(`kyckr-{jurisdiction}-{registration number}`), so the derived tree and the
register's declaration can be read side by side.

## Installation

```bash
pip install .
```

For development (includes pytest and BODS compliance validation):

```bash
pip install ".[dev]"
```

## Usage

### Transform a single JSON file

```bash
bods-kyckr transform input.json -o output.json
```

The input type is detected from the file (`--source auto`, the default): a BO
profile carries `_payloadType: BOProfile_v2`. Pass `--source uboverify` or
`--source boprofile` to say which.

### Fetch a UBO Register Profile from Kyckr

```bash
export KYCKR_API_TOKEN=...            # needs legitimate-interest access (AMLR)
bods-kyckr fetch-bo-profile "FR|MTIzNDU2Nzg5" -o profile.json
bods-kyckr transform profile.json -o output.json
```

Every order is chargeable. The command places one order, polls it every 30
seconds or more (Kyckr's floor), lengthening the interval while it is pending,
and saves the profile. `--order-id` collects an order already placed;
`--test` uses Kyckr's test environment, which returns one anonymised profile.

### Batch process a directory of JSON files

```bash
bods-kyckr batch /path/to/json/files/ -o output.jsonl
```

### Options

| Flag | Description |
|------|-------------|
| `-o`, `--output` | Output file path (default: `output.json` / `output.jsonl`) |
| `--format` | Output format: `json` or `jsonl` |
| `--source` | `auto` (default), `uboverify` or `boprofile` |
| `-p`, `--publisher` | Publisher name for BODS metadata |
| `--publication-date` | Publication date in `YYYY-MM-DD` format (defaults to today) |
| `-v`, `--verbose` | Enable verbose logging |

## Modelling decisions

### UBO Register Profile

Kyckr's profile vocabularies reuse BODS 0.4's codes with the first letter
capitalised (all 23 `interestType` codes, all 7 `unspecifiedReason` codes), so
most of the mapping is direct. Where it is not:

| Profile | BODS 0.4 |
|---|---|
| `registryInfo.dataAsOfDate` (the register's clock) | `statementDate` (date part) |
| `registryInfo.extractedAt` (Kyckr's clock) | `source.retrievedAt`; `source.type` is `officialRegister` and `thirdParty` |
| `partyType: Individual` / `Entity` / `Arrangement` | person / entity / entity with `entityType.type: arrangement` |
| `partyType: Unknown` | an unspecified interested party (`reason: unknown`) carrying the name, since BODS cannot say person or entity |
| `disclosure.status: Suppressed` | `anonymousPerson` / `anonymousEntity`, with the register's reason in the description |
| `disclosure.status: Partial` | a `commenting` annotation |
| `share` `minimum: 25, exclusiveMinimum: true` | `share.exclusiveMinimum: 25` |
| `directOrIndirect: Both` | `indirect` (as Kyckr's own documentation advises) with an annotation |
| `hasSignificantControl: true` | `beneficialOwnershipOrControl: true` on a natural person; an annotation on an entity, since BODS allows the flag for people only |
| `heldAs` other than `Self` | `details` and an annotation, so a nominee or trustee capacity is never lost |
| An interest category naming several trust roles (the German register's "Treugeber (Settlor), Trustee oder Protektor", normalised to `Settlor`) | `otherInfluenceOrControl`, the register's words in `details`, and a `transformation` annotation, rather than asserting one role |
| `Nominee` / `Nominator` on a company subject | `unknownInterest` with the capacity in `details`: BODS places these interests on a nomination arrangement, and the register does not say which right is held as nominee |
| A register statement that is a BODS `unspecifiedReason` and names no party | a relationship with an unspecified interested party |
| `NotFiled`, `BeneficialOwnersDeclared`, `BeneficialOwnerDiscrepancy`, `PersonSanctioned`, `SubjectSanctioned`, `AuthorityDetailsDiffer` | `commenting` annotations on the subject, or on the party they name |
| `birthDate` given to the month (`1980-05`) | `birthDate: "1980-05"`, which BODS 0.4 allows; never rounded |
| `countryOfResidence` | a `residence` address carrying only a country (BODS 0.4 has no country-of-residence field) |
| `restrictions[]`, `deceased`, `notifiedDate`, subject `status` | annotations |
| `totalOwnership`, `totalVotingRights` | not mapped: they repeat or sum the interests |

A `FilingPosition` party id is scoped to one subject's filing, so its
`recordId` is prefixed with the subject's; a company party with a registration
number gets the same `recordId` UBO Verify would give it.

### UBO Verify

A few choices that are easy to get wrong when mapping a commercial KYB feed
onto BODS:

**Silence is not a "no".** `beneficialOwnershipOrControl` is emitted only when
Kyckr actually states it. Where the API is silent the key is omitted, which BODS
reads as "not stated". Defaulting it to `false` would assert that a holder holds
shares for someone else's benefit — a nominee claim — purely because a field was
absent. The same applies to Kyckr's `ultimateBeneficialOwners` array: appearing
in it is a positive assertion, but not appearing in it is not the opposite, since
the array only populates where a register filed structured UBO data.

**Directors are `boardMember`.** BODS `appointmentOfBoard` means the absolute
right to appoint and remove board members — an interest held *over* a company,
not the fact of sitting on its board. BODS v0.4 added `boardMember` for the
latter, which is more precise than the FATF `seniorManagingOfficial` fallback.

**Partial dates are rounded, never guessed.** BODS date fields require
`YYYY-MM-DD`, so a source that says "March 2022" is rounded to `2022-03-01` per
the [BODS dates guidance](https://standard.openownership.org/en/main/standard/modelling/dates-guidance.html)
(unknown day → first of month, unknown month → first of year). The rounding is
reported by `normalize_date_with_precision` so callers can annotate it, and the
free-text parser never fills a missing component from today's date.

**Three clocks, kept apart.** `statementDate` is the Kyckr case timestamp (when
the source resolved the claim), `source.retrievedAt` is when the data was
obtained, and `publicationDetails.publicationDate` is when this pipeline
published it. Deriving statement IDs from the case timestamp rather than the
publication date also means re-running over unchanged input reproduces the same
IDs instead of minting new ones daily.

**Transformations are recorded.** Where a register's own wording is replaced by
a BODS code — a role label becoming an `interestType`, a relationship inferred
from hierarchy layers rather than stated — the statement carries a BODS
`annotations` entry with `motivation: transformation` naming what the source
actually said.

## Project Structure

```
src/bods_kyckr/
├── boprofile/       # UBO Register Profile: reader, API client, BODS mapping
├── ingestion/       # UBO Verify: JSON reading, data models, API client
├── transform/       # BODS statement generation (entities, persons, relationships, interests, identifiers)
├── output/          # Statement serialisation (JSON/JSONL)
├── utils/           # Country codes, date handling, statement helpers
├── pipeline.py      # Orchestrates ingestion -> transform -> output
└── cli.py           # Click CLI entry point
```

## Testing

```bash
pytest
```

Tests include BODS schema compliance validation via [libcovebods](https://github.com/openownership/lib-cove-bods).

## License

MIT
