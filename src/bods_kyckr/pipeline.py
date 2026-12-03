"""Pipeline orchestrator for transforming Kyckr UBO data to BODS.

Ties together ingestion, transformation, and output into a coherent
workflow. Supports both JSON file input and (optionally) direct API access.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Iterator

from bods_kyckr.boprofile.reader import is_bo_profile, read_bo_profiles
from bods_kyckr.boprofile.transform import transform_profile
from bods_kyckr.config import PublisherConfig
from bods_kyckr.ingestion.json_reader import read_case_hierarchies, read_case_hierarchy
from bods_kyckr.ingestion.models import KyckrCaseHierarchy
from bods_kyckr.output.writer import BODSWriter
from bods_kyckr.transform.entities import get_company_record_id, transform_company
from bods_kyckr.transform.identifiers import person_record_id
from bods_kyckr.transform.persons import transform_individual
from bods_kyckr.transform.relationships import (
    infer_person_relationships,
    transform_association,
)
from bods_kyckr.utils.dates import normalize_date, normalize_datetime

logger = logging.getLogger(__name__)


class BODSPipeline:
    """Orchestrates the transformation of Kyckr UBO data to BODS format.

    Manages entity deduplication, statement generation, and output writing.

    Usage:
        config = PublisherConfig(output_path="output.json")
        pipeline = BODSPipeline(config)
        pipeline.process_json_file("kyckr_response.json")
        pipeline.finalize()
    """

    def __init__(self, config: PublisherConfig):
        self.config = config
        self.writer = BODSWriter(config.output_path, config.output_format)
        self._emitted_record_ids: set[str] = set()
        self._emitted_statement_ids: set[str] = set()

    @property
    def statement_count(self) -> int:
        """Number of statements written so far."""
        return self.writer._count

    def process_json_file(self, filepath: Path | str) -> int:
        """Process a JSON file containing one or more case hierarchy responses.

        Supports:
        - Single hierarchy response (dict with "data" key)
        - Array of hierarchy responses
        - JSONL with one response per line

        Returns the number of statements generated.
        """
        filepath = Path(filepath)
        logger.info("Processing JSON file: %s", filepath)

        total = 0
        for hierarchy in read_case_hierarchies(filepath):
            statements = self._process_hierarchy(hierarchy)
            self.writer.write_statements(statements)
            total += len(statements)
            logger.info(
                "Processed case %s: %d statements (%d total)",
                hierarchy.case_id,
                len(statements),
                total,
            )

        return total

    def process_file(self, filepath: Path | str, source: str = "auto") -> int:
        """Process a file from either Kyckr input.

        ``source`` is ``uboverify`` (a UBO Verify V2 case hierarchy),
        ``boprofile`` (a UBO Register Profile, ``BOProfile_v2``) or ``auto``,
        which reads the first record's ``_payloadType``.
        """
        if source == "auto":
            source = "boprofile" if _looks_like_bo_profile(Path(filepath)) else "uboverify"
        if source == "boprofile":
            return self.process_bo_profile_file(filepath)
        if source == "uboverify":
            return self.process_json_file(filepath)
        raise ValueError(f"Unknown source: {source!r}")

    def process_bo_profile_file(self, filepath: Path | str) -> int:
        """Process a file of one or more Kyckr BO profiles (``BOProfile_v2``)."""
        filepath = Path(filepath)
        logger.info("Processing BO profile file: %s", filepath)
        total = 0
        for profile in read_bo_profiles(filepath):
            total += len(self.process_bo_profile(profile))
        return total

    def process_bo_profile(self, profile: dict) -> list[dict]:
        """Transform one BO profile and write its statements.

        A statement already written in this run (the same record, the same
        register date) is not written twice. Returns the statements written.
        """
        statements = [
            stmt for stmt in transform_profile(profile, self.config)
            if stmt["statementId"] not in self._emitted_statement_ids
        ]
        self._emitted_statement_ids.update(s["statementId"] for s in statements)
        self.writer.write_statements(statements)
        subject = (profile.get("subject") or {}).get("name")
        logger.info("Processed BO profile for %s: %d statements", subject, len(statements))
        return statements

    def process_hierarchy(self, hierarchy: KyckrCaseHierarchy) -> list[dict]:
        """Process a single case hierarchy and write statements.

        Returns the list of generated statements.
        """
        statements = self._process_hierarchy(hierarchy)
        self.writer.write_statements(statements)
        return statements

    def finalize(self) -> None:
        """Finalize the output (flush buffers, close files)."""
        self.writer.finalize()
        logger.info(
            "Pipeline complete: %d total statements, %d unique entities tracked",
            self.writer._count,
            len(self._emitted_record_ids),
        )

    def _process_hierarchy(self, hierarchy: KyckrCaseHierarchy) -> list[dict]:
        """Transform a case hierarchy into BODS statements.

        Processing order:
        1. Entity statements for all companies
        2. Person statements for all individuals
        3. Relationship statements from explicit associations
        4. Relationship statements from inferred person relationships
        """
        statements: list[dict] = []

        # Three distinct clocks, per the BODS dates guidance:
        #   statementDate   — when the source claimed this was true. For a
        #                     consolidating service the guidance points at "the
        #                     date on which several sources of information were
        #                     resolved to make a coherent claim": when Kyckr
        #                     assembled the case, not when we happened to run.
        #   retrievedAt     — when the data was obtained from the source.
        #   publicationDate — when we published it (config, defaults to today).
        #
        # Deriving statementDate from the case timestamp also makes statement
        # IDs stable: re-running over an unchanged input file now reproduces the
        # same IDs instead of minting fresh ones every calendar day.
        retrieved_at = normalize_datetime(hierarchy.timestamp) or hierarchy.timestamp
        statement_date = (
            normalize_date(hierarchy.timestamp) or self.config.publication_date
        )

        # Build entity_id -> record_id mapping for relationship resolution
        entity_id_to_record_id: dict[str, str] = {}

        # 1. Entity statements
        for company in hierarchy.companies:
            rec_id = get_company_record_id(company)
            entity_id_to_record_id[company.entity_id] = rec_id

            if rec_id not in self._emitted_record_ids:
                stmt = transform_company(
                    company, self.config, retrieved_at, statement_date
                )
                statements.append(stmt)
                self._emitted_record_ids.add(rec_id)

        # 2. Person statements
        for individual in hierarchy.individuals:
            rec_id = person_record_id(individual.entity_id)
            entity_id_to_record_id[individual.entity_id] = rec_id

            if rec_id not in self._emitted_record_ids:
                stmt = transform_individual(
                    individual, self.config, retrieved_at, statement_date
                )
                statements.append(stmt)
                self._emitted_record_ids.add(rec_id)

        # 3. Explicit association relationships
        for association in hierarchy.associations:
            stmt = transform_association(
                association,
                entity_id_to_record_id,
                self.config,
                retrieved_at,
                statement_date,
            )
            if stmt:
                statements.append(stmt)

        # 4. Inferred person relationships
        inferred = infer_person_relationships(
            hierarchy,
            entity_id_to_record_id,
            self.config,
            retrieved_at,
            statement_date,
        )
        statements.extend(inferred)

        return statements


def _looks_like_bo_profile(filepath: Path) -> bool:
    """Whether the first record in a file is a BO profile."""
    with open(filepath, encoding="utf-8") as f:
        if filepath.suffix == ".jsonl":
            for line in f:
                if line.strip():
                    first = json.loads(line)
                    break
            else:
                return False
        else:
            first = json.load(f)
    if isinstance(first, list):
        first = first[0] if first else None
    return is_bo_profile(first) or (
        isinstance(first, dict) and is_bo_profile(first.get("data"))
    )
