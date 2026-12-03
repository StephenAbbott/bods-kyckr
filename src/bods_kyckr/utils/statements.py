"""Builders for BODS statement envelope fields.

These functions construct the shared metadata fields that appear on
every BODS statement: publicationDetails, source, and annotations.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bods_kyckr.config import PublisherConfig


def build_publication_details(config: PublisherConfig) -> dict:
    """Build the publicationDetails object for a BODS statement."""
    details: dict = {
        "publicationDate": config.publication_date,
        "bodsVersion": "0.4",
        "publisher": {
            "name": config.publisher_name,
        },
    }
    if config.publisher_uri:
        details["publisher"]["url"] = config.publisher_uri
    if config.license_url:
        details["license"] = config.license_url
    return details


def build_source(
    config: PublisherConfig,
    retrieved_at: str | None = None,
    description: str | None = None,
    source_types: list[str] | None = None,
) -> dict:
    """Build the source object for a BODS statement.

    Kyckr is a third-party aggregator of official register data. UBO Verify
    output is Kyckr's own derived tree, so it is ``thirdParty`` alone; a BO
    profile is a register's declaration relayed by Kyckr, so its caller passes
    ``["officialRegister", "thirdParty"]``.
    """
    source: dict = {
        "type": list(source_types or ["thirdParty"]),
        "description": description or (
            "Kyckr UBO Verify - ownership data sourced from "
            "official company registers via Kyckr"
        ),
        "assertedBy": [
            {
                "name": "Kyckr",
                "uri": "https://www.kyckr.com",
            }
        ],
    }
    ts = retrieved_at or config.retrieved_at
    if ts:
        source["retrievedAt"] = ts
    return source


def build_transformation_annotation(
    pointer: str,
    description: str,
    creation_date: str | None = None,
    transformed_content: str | None = None,
) -> dict:
    """Build a BODS ``annotations`` entry recording a transformation.

    Kyckr hands us both halves of every normalised value — the register's own
    wording and Kyckr's normalised form. Emitting only the normalised half
    throws away the ability to see where the normalisation intervened, so each
    lossy or non-obvious transformation gets an annotation pointing at the
    field it produced.

    ``pointer`` is an RFC6901 JSON Pointer into the statement, e.g.
    ``/recordDetails/interests/0/type``. ``description`` should state what the
    source actually said, in the source's own words.
    """
    annotation: dict = {
        "statementPointerTarget": pointer,
        "motivation": "transformation",
        "description": description,
    }
    if creation_date:
        annotation["creationDate"] = creation_date
    if transformed_content:
        annotation["transformedContent"] = transformed_content
    return annotation


def build_comment_annotation(pointer: str, description: str) -> dict:
    """Build a BODS ``annotations`` entry with motivation ``commenting``.

    Used for what a source says that BODS has no field for: a register
    statement such as "no declaration filed", a party's disclosure status,
    or the capacity an interest is held in.
    """
    return {
        "statementPointerTarget": pointer,
        "motivation": "commenting",
        "description": description,
    }


def annotate(statement: dict, annotation: dict | None) -> dict:
    """Append an annotation to a statement, creating the array if needed."""
    if not annotation:
        return statement
    statement.setdefault("annotations", []).append(annotation)
    return statement


def clean_statement(statement: dict) -> dict:
    """Remove None values and empty collections from a BODS statement.

    BODS schema requires that optional fields are either present with valid
    values or absent entirely.
    """
    cleaned = {}
    for key, value in statement.items():
        if value is None:
            continue
        if isinstance(value, dict):
            nested = clean_statement(value)
            if nested:
                cleaned[key] = nested
        elif isinstance(value, list):
            cleaned_list = []
            for item in value:
                if isinstance(item, dict):
                    nested_item = clean_statement(item)
                    if nested_item:
                        cleaned_list.append(nested_item)
                elif item is not None:
                    cleaned_list.append(item)
            if cleaned_list:
                cleaned[key] = cleaned_list
        else:
            cleaned[key] = value
    return cleaned
