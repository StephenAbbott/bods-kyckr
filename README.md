# bods-kyckr

Transform [Kyckr](https://www.kyckr.com/) UBO Verify V2 data into [Beneficial Ownership Data Standard (BODS)](https://standard.openownership.org/) v0.4 format.

Part of the [BODS Interoperability Toolkit](https://github.com/StephenAbbott/bods-interoperability-toolkit).

## Overview

This pipeline ingests Kyckr UBO Verify V2 JSON responses and produces BODS v0.4 compliant statements, including:

- **Entity statements** for companies and legal entities
- **Person statements** for individuals (UBOs)
- **Ownership-or-control statements** linking persons to entities, with interest details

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

### Batch process a directory of JSON files

```bash
bods-kyckr batch /path/to/json/files/ -o output.jsonl
```

### Options

| Flag | Description |
|------|-------------|
| `-o`, `--output` | Output file path (default: `output.json` / `output.jsonl`) |
| `--format` | Output format: `json` or `jsonl` |
| `-p`, `--publisher` | Publisher name for BODS metadata |
| `--publication-date` | Publication date in `YYYY-MM-DD` format (defaults to today) |
| `-v`, `--verbose` | Enable verbose logging |

## Modelling decisions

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
├── ingestion/       # JSON reading and data models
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
