"""Deterministic, private oracle package construction."""

from dataclasses import dataclass
import argparse
import fnmatch
import functools
import hashlib
import hmac
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import stat
import subprocess
import sys

from .oracle import (
    LANGUAGE_ADAPTERS, MUTATION_OPERATORS, ORACLE_KINDS, OracleError, _mutated_source, _row,
    canonical_https_origin, run_seed, semantic_noop_suffix, validate_seed,
)
from .split import (
    LANGUAGES, REFERENCE_CATEGORIES, SimilarityError, assign_split, load_similarity_policy,
    validate_split_isolation,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


MINIMUM_PER_CLASS = 100
MINIMUM_REPOSITORIES = 10
MAXIMUM_CLASS_RATIO = 2.0
MAXIMUM_REPOSITORY_SHARE = 0.20
MINIMUM_KIND_INCONSISTENT = 20
MINIMUM_KIND_CONSISTENT = 40
MINIMUM_SOURCE_GROUPS = 20
MINIMUM_SOURCE_GROUPS_PER_SPLIT = 10


class PackageError(ValueError):
    """An oracle package is incomplete, unsafe, or non-reproducible."""


@dataclass(frozen=True)
class PackageLimits:
    minimum_per_class: int = MINIMUM_PER_CLASS
    minimum_repositories: int = MINIMUM_REPOSITORIES
    maximum_class_ratio: float = MAXIMUM_CLASS_RATIO
    maximum_repository_share: float = MAXIMUM_REPOSITORY_SHARE
    minimum_kind_inconsistent: int = MINIMUM_KIND_INCONSISTENT
    minimum_kind_consistent: int = MINIMUM_KIND_CONSISTENT

    def __post_init__(self):
        if (type(self.minimum_per_class) is not int or self.minimum_per_class < 1 or
                type(self.minimum_repositories) is not int or self.minimum_repositories < 1 or
                type(self.maximum_class_ratio) not in (int, float) or
                not math.isfinite(self.maximum_class_ratio) or self.maximum_class_ratio < 1 or
                type(self.maximum_repository_share) not in (int, float) or
                not math.isfinite(self.maximum_repository_share) or
                not 0 < self.maximum_repository_share <= 1 or
                type(self.minimum_kind_inconsistent) is not int or
                self.minimum_kind_inconsistent < 1 or
                type(self.minimum_kind_consistent) is not int or
                self.minimum_kind_consistent < 1):
            raise PackageError("package limits are invalid")


DEFAULT_LIMITS = PackageLimits()


@dataclass(frozen=True)
class SourceGroupLimits:
    minimum_per_language: int = MINIMUM_SOURCE_GROUPS
    minimum_per_split: int = MINIMUM_SOURCE_GROUPS_PER_SPLIT

    def __post_init__(self):
        if (type(self.minimum_per_language) is not int or self.minimum_per_language < 1 or
                type(self.minimum_per_split) is not int or self.minimum_per_split < 1 or
                self.minimum_per_language < 2 * self.minimum_per_split):
            raise PackageError("source group limits are invalid")


DEFAULT_SOURCE_GROUP_LIMITS = SourceGroupLimits()
SOURCE_PACK_ID = "evergreen-executable-oracle-v1"
SOURCE_ROOT = Path(__file__).with_name("sources")
PROVENANCE_SCHEMA_PATH = SOURCE_ROOT / "provenance-schema-v1.json"
RECIPE_SCHEMA_PATH = SOURCE_ROOT / "recipe-schema-v1.json"
PRIVATE_CUSTODY_SCHEMA_PATH = SOURCE_ROOT / "private-custody-schema-v1.json"
TOOLCHAIN_POLICY_PATH = SOURCE_ROOT / "toolchain-policy-v1.json"
TOOLCHAIN_POLICY_SHA256 = "39791dda85debf294b8da1a5f0a46fb62d54b37529f3c6e3a330c575aacf6a4b"
PROVENANCE_REQUIREMENTS = {
    "languages": list(LANGUAGES),
    "minimum_projects_per_language": MINIMUM_SOURCE_GROUPS,
    "minimum_seed_claims_per_language": 250,
    "minimum_projects_per_language_kind": MINIMUM_SOURCE_GROUPS,
    "minimum_seed_claims_per_language_kind": 40,
    "oracle_kinds": list(ORACLE_KINDS),
}
PUBLIC_PROVENANCE_FORBIDDEN_KEYS = {
    "code", "documentation", "label", "verdict", "mutation", "observable", "split",
    "split_key", "private_path", "holdout_path", "development_path",
}
PUBLIC_SOURCE_LICENSES = {
    "0BSD", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MIT", "Python-2.0",
}
MAX_REFERENCE_INVENTORY_BYTES = 16 * 1024 * 1024
MAX_REFERENCE_CONTENT_BYTES = 1024 * 1024
MAX_PUBLIC_SOURCE_BLOB_BYTES = 1024 * 1024
MAX_PACKAGE_ROWS = 100_000
MAX_SOURCE_SEEDS = 100_000
REFERENCE_POLICY_PATH = Path(__file__).with_name("reference-inventory-policy-v1.json")
REFERENCE_POLICY_SHA256 = "b90ea980109b1429920dcfd5fa7aedda5290cc7c9bb030423f2afd7a8c25a6cf"
_REFERENCE_POLICY = {
    "schema_version": 1,
    "categories": {
        "prompt": ["eval/prompt.md", "skills/evergreen/SKILL.md", "commands/*.md"],
        "example": ["examples/**"],
        "test": ["tests/*.py", "tests/*.sh"],
        "fixture": ["eval/fixture/**"],
        "prior-corpus": [
            # fnmatch "*" crosses "/", so this single pattern covers subdirectories too.
            "eval/bench/*.votes.json",
            "eval/bench/human-audit/**", "eval/bench/public/**",
        ],
    },
    "exclude_names": ["__pycache__", ".DS_Store"],
}


def _malformed_input(message):
    """Turn a type or shape error that escapes an entry point into a clean package error."""
    def decorate(function):
        @functools.wraps(function)
        def checked(*arguments, **options):
            try:
                return function(*arguments, **options)
            except PackageError:
                raise
            except (AttributeError, KeyError, RecursionError, TypeError, ValueError) as error:
                raise PackageError(message) from error
        return checked
    return decorate


def _canonical(value):
    try:
        return json.dumps(
            value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"),
        ).encode()
    except (TypeError, ValueError, RecursionError):
        raise PackageError("oracle package data is not canonical JSON") from None


def _load_json(path, label):
    try:
        raw = _read_path_nofollow(path, 64 * 1024 * 1024, label)
        return _loads_strict(raw)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        raise PackageError(f"{label} is unavailable or invalid") from None


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value


def _loads_strict(raw):
    try:
        return json.loads(
            raw, parse_constant=lambda item: (_ for _ in ()).throw(ValueError(item)),
            object_pairs_hook=_unique_object,
        )
    except RecursionError as error:
        raise ValueError("JSON nesting is too deep") from error


def _sha256_file(path, label):
    return hashlib.sha256(_read_path_nofollow(path, 16 * 1024 * 1024, label)).hexdigest()


def _forbid_public_answers(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in PUBLIC_PROVENANCE_FORBIDDEN_KEYS:
                raise PackageError("public provenance contains private oracle material")
            _forbid_public_answers(child)
    elif isinstance(value, list):
        for child in value:
            _forbid_public_answers(child)


def _public_source_path(value):
    return (type(value) is str and re.fullmatch(
        r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*"
        r"(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)*", value,
    ) is not None)


def _public_recipe(manifest_path, language, extraction):
    if not isinstance(extraction, dict) or set(extraction) != {
            "recipe_path", "recipe_sha256"}:
        raise PackageError("oracle source provenance extraction recipe is invalid")
    relative = extraction["recipe_path"]
    if type(relative) is not str:
        raise PackageError("oracle source provenance extraction recipe is invalid")
    pure = PurePosixPath(relative)
    if (not re.fullmatch(r"[a-z]+/[A-Za-z0-9_.-]+\.json", relative) or
            pure.is_absolute() or pure.as_posix() != relative or len(pure.parts) != 2 or
            pure.parts[0] != language or pure.suffix != ".json" or
            any(part in ("", ".", "..") or part.startswith(".") for part in pure.parts)):
        raise PackageError("oracle source provenance extraction recipe path is invalid")
    recipe_path = Path(manifest_path).absolute().parent / relative
    raw = _read_path_nofollow(recipe_path, 1024 * 1024, "public extraction recipe")
    if (type(extraction["recipe_sha256"]) is not str or
            hashlib.sha256(raw).hexdigest() != extraction["recipe_sha256"]):
        raise PackageError("oracle source provenance extraction recipe hash is invalid")
    try:
        recipe = _loads_strict(raw)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise PackageError("public extraction recipe is invalid") from None
    expected_recipe = {
        "schema_version": 1,
        "kind": "evergreen-public-extraction-recipe",
        "language": language,
        "steps": [{"argv": ["git", "show", "--no-ext-diff", "COMMIT:PATH"]}],
    }
    if _canonical(recipe) != _canonical(expected_recipe):
        raise PackageError("public extraction recipe is invalid")


def _frozen_toolchain_policy():
    raw = _read_path_nofollow(
        TOOLCHAIN_POLICY_PATH, 1024 * 1024, "frozen toolchain policy",
    )
    try:
        policy = _loads_strict(raw)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise PackageError("frozen toolchain policy is invalid") from None
    if (hashlib.sha256(raw).hexdigest() != TOOLCHAIN_POLICY_SHA256 or
            not isinstance(policy, dict) or set(policy) != {
                "schema_version", "kind", "workflow_path", "workflow_environment",
                "typescript_install", "toolchains",
            } or policy["schema_version"] != 1 or
            policy["kind"] != "evergreen-oracle-toolchain-policy" or
            policy["workflow_path"] != ".github/workflows/test.yml" or
            not isinstance(policy["toolchains"], list)):
        raise PackageError("frozen toolchain policy is invalid or drifted")
    return policy


def _validate_toolchain_workflow(policy):
    workflow = _read_path_nofollow(
        REPOSITORY_ROOT / policy["workflow_path"], 1024 * 1024,
        "frozen toolchain workflow",
    ).decode()
    marker = "  trusted-oracle-regeneration:\n"
    if marker not in workflow:
        raise PackageError("frozen toolchain policy does not match trusted workflow")
    trusted = workflow.split(marker, 1)[1]
    for values in policy["workflow_environment"].values():
        if (not isinstance(values, list) or len(values) not in (2, 4) or
                any(type(value) is not str or not value for value in values)):
            raise PackageError("frozen toolchain policy is invalid")
        for name, version in zip(values[::2], values[1::2]):
            if not re.search(rf"(?m)^  {re.escape(name)}: [\"']{re.escape(version)}[\"']$", workflow):
                raise PackageError("frozen toolchain policy does not match trusted workflow")
    for toolchain in policy["toolchains"]:
        action = re.escape(toolchain["setup_action"])
        commit = toolchain["setup_commit"]
        pins = re.findall(rf"uses:\s*{action}@([^\s#]+)", trusted)
        if pins != [commit]:
            raise PackageError("frozen toolchain policy does not match trusted workflow")
    if trusted.count(policy["typescript_install"]) != 1:
        raise PackageError("frozen toolchain policy does not match trusted workflow")


def _validate_public_sources(manifest_path, sources, toolchains):
    source_keys = {
        "source_id", "language", "project", "lineage_id", "origin", "commit", "tree",
        "license", "extraction", "harness", "toolchain_id", "sandbox_image",
        "source_blobs", "extracted_tree_sha256", "seed_claims", "oracle_kind_counts",
        "source_identity_sha256",
    }
    toolchain_by_language = {item["language"]: item for item in toolchains}
    seen_ids = set()
    seen_source_identities = set()
    seen_source_content = set()
    seen_extracted_content = set()
    seen_blob_content = set()
    seen_blob_identities = set()
    origin_lineages = {}
    project_lineages = {}
    project_identities = {}
    for source in sources:
        if not isinstance(source, dict) or set(source) != source_keys:
            raise PackageError("oracle source provenance source fields are invalid")
        language = source["language"]
        if (language not in LANGUAGES or type(source["source_id"]) is not str or
                not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", source["source_id"]) or
                source["source_id"] in seen_ids or type(source["project"]) is not str or
                not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source["project"]) or
                type(source["lineage_id"]) is not str or
                not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", source["lineage_id"]) or
                not canonical_https_origin(source["origin"]) or
                type(source["commit"]) is not str or
                not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", source["commit"]) or
                type(source["tree"]) is not str or
                not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", source["tree"])):
            raise PackageError("oracle source provenance source identity is invalid")
        seen_ids.add(source["source_id"])

        license_record = source["license"]
        if (not isinstance(license_record, dict) or set(license_record) != {
                "spdx", "path", "sha256"} or
                type(license_record["spdx"]) is not str or
                license_record["spdx"] not in PUBLIC_SOURCE_LICENSES or
                not _public_source_path(license_record["path"]) or
                type(license_record["sha256"]) is not str or
                not re.fullmatch(r"[0-9a-f]{64}", license_record["sha256"])):
            raise PackageError("oracle source provenance license identity is invalid")
        _public_recipe(manifest_path, language, source["extraction"])

        harness = source["harness"]
        if not isinstance(harness, dict) or set(harness) != {
                "adapter_id", "adapter_sha256"}:
            raise PackageError("oracle source provenance harness is invalid")
        if (harness["adapter_id"] != f"{language}-oracle-v1" or
                type(harness["adapter_sha256"]) is not str or
                not re.fullmatch(r"[0-9a-f]{64}", harness["adapter_sha256"])):
            raise PackageError("oracle source provenance harness identity is invalid")

        blobs = source["source_blobs"]
        blob_keys = {"repository_path", "input_path", "blob_oid", "sha256", "oracle_kind"}
        if (not isinstance(blobs, list) or not blobs or len(blobs) > MAX_SOURCE_SEEDS or
                any(not isinstance(item, dict) or type(item.get("input_path")) is not str
                    for item in blobs)):
            raise PackageError("oracle source provenance blob inventory is invalid")
        if blobs != sorted(blobs, key=lambda item: item["input_path"]):
            raise PackageError("oracle source provenance blob inventory is not canonical")
        local_paths = set()
        local_repository_paths = set()
        derived_counts = {kind: 0 for kind in ORACLE_KINDS}
        for blob in blobs:
            if (not isinstance(blob, dict) or set(blob) != blob_keys or
                    not _public_source_path(blob["repository_path"]) or
                    not _public_source_path(blob["input_path"]) or
                    type(blob["blob_oid"]) is not str or
                    not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", blob["blob_oid"]) or
                    type(blob["sha256"]) is not str or
                    not re.fullmatch(r"[0-9a-f]{64}", blob["sha256"]) or
                    blob["oracle_kind"] not in ORACLE_KINDS or
                    blob["input_path"] in local_paths or
                    blob["repository_path"] in local_repository_paths):
                raise PackageError("oracle source provenance blob inventory is invalid")
            blob_identity = (
                source["origin"], source["commit"], blob["repository_path"], blob["blob_oid"],
            )
            if blob_identity in seen_blob_identities or blob["sha256"] in seen_blob_content:
                raise PackageError("oracle source provenance source/blob alias is invalid")
            seen_blob_identities.add(blob_identity)
            seen_blob_content.add(blob["sha256"])
            local_paths.add(blob["input_path"])
            local_repository_paths.add(blob["repository_path"])
            derived_counts[blob["oracle_kind"]] += 1

        toolchain = toolchain_by_language[language]
        counts = source["oracle_kind_counts"]
        if (source["toolchain_id"] != toolchain["toolchain_id"] or
                not isinstance(counts, dict) or set(counts) != set(ORACLE_KINDS) or
                any(type(value) is not int or value < 0 for value in counts.values()) or
                type(source["seed_claims"]) is not int or source["seed_claims"] < 1 or
                sum(counts.values()) != source["seed_claims"] or
                counts != derived_counts or source["seed_claims"] != len(blobs) or
                type(source["sandbox_image"]) is not str or
                not re.fullmatch(r"[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}",
                                 source["sandbox_image"]) or
                type(source["extracted_tree_sha256"]) is not str or
                not re.fullmatch(r"[0-9a-f]{64}", source["extracted_tree_sha256"])):
            raise PackageError("oracle source provenance toolchain or seed counts are invalid")
        if source["extracted_tree_sha256"] != hashlib.sha256(_canonical(blobs)).hexdigest():
            raise PackageError("oracle source provenance extracted tree hash is invalid")
        unsigned = {key: value for key, value in source.items()
                    if key != "source_identity_sha256"}
        if source["source_identity_sha256"] != hashlib.sha256(_canonical(unsigned)).hexdigest():
            raise PackageError("oracle source provenance source identity hash is invalid")
        if source["source_identity_sha256"] in seen_source_identities:
            raise PackageError("oracle source provenance source/content alias is invalid")
        content_identity = (
            source["commit"], source["tree"], source["extracted_tree_sha256"],
            _canonical(source["extraction"]),
            _canonical(source["harness"]), source["sandbox_image"],
        )
        if content_identity in seen_source_content:
            raise PackageError("oracle source provenance source/content alias is invalid")
        if source["extracted_tree_sha256"] in seen_extracted_content:
            raise PackageError("oracle source provenance extracted content is duplicated")
        seen_source_identities.add(source["source_identity_sha256"])
        seen_source_content.add(content_identity)
        seen_extracted_content.add(source["extracted_tree_sha256"])
        project_key = (language, source["project"])
        project_identity = (
            source["lineage_id"], source["origin"], source["commit"], source["tree"],
            _canonical(source["license"]), source["toolchain_id"], source["sandbox_image"],
            _canonical(source["harness"]),
        )
        previous_project_identity = project_identities.setdefault(
            project_key, project_identity,
        )
        if previous_project_identity != project_identity:
            raise PackageError("oracle source provenance project identity is inconsistent")
        for identities, identity in (
            (origin_lineages, source["origin"]), (project_lineages, source["project"]),
        ):
            previous = identities.setdefault(identity, source["lineage_id"])
            if previous != source["lineage_id"]:
                raise PackageError("oracle source provenance identity has inconsistent lineage")


def _source_aggregates(sources):
    aggregates = []
    for language in LANGUAGES:
        selected = [source for source in sources if source["language"] == language]
        aggregates.append({
            "language": language,
            "projects": len({source["lineage_id"] for source in selected}),
            "seed_claims": sum(source["seed_claims"] for source in selected),
            "oracle_kind_counts": {
                kind: sum(source["oracle_kind_counts"][kind] for source in selected)
                for kind in ORACLE_KINDS
            },
            "oracle_kind_projects": {
                kind: len({source["lineage_id"] for source in selected
                           if source["oracle_kind_counts"][kind]})
                for kind in ORACLE_KINDS
            },
        })
    return aggregates


@_malformed_input("oracle source provenance is malformed")
def validate_provenance(path, *, require_ready=True):
    """Validate the public source contract without opening any private corpus artifact."""
    document = _load_json(path, "oracle source provenance")
    if not isinstance(document, dict) or set(document) != {
            "schema_version", "kind", "source_pack_id", "policy", "requirements",
            "toolchains", "sources", "aggregates", "custody_commitments"}:
        raise PackageError("oracle source provenance fields are invalid")
    _forbid_public_answers(document)
    if (type(document["schema_version"]) is not int or document["schema_version"] != 1 or
            document["kind"] != "evergreen-oracle-source-pack-provenance" or
            document["source_pack_id"] != SOURCE_PACK_ID or
            _canonical(document["requirements"]) != _canonical(PROVENANCE_REQUIREMENTS)):
        raise PackageError("oracle source provenance contract is invalid")
    expected_policy = {
        "provenance_schema_sha256": _sha256_file(
            PROVENANCE_SCHEMA_PATH, "provenance schema",
        ),
        "recipe_schema_sha256": _sha256_file(RECIPE_SCHEMA_PATH, "recipe schema"),
        "private_custody_schema_sha256": _sha256_file(
            PRIVATE_CUSTODY_SCHEMA_PATH, "private custody schema",
        ),
        "oracle_schema_sha256": _sha256_file(
            Path(__file__).with_name("schema-v1.json"), "oracle schema",
        ),
        "similarity_policy_sha256": _sha256_file(
            Path(__file__).with_name("similarity-policy-v1.json"), "similarity policy",
        ),
        "toolchain_policy_sha256": TOOLCHAIN_POLICY_SHA256,
    }
    if document["policy"] != expected_policy:
        raise PackageError("oracle source provenance policy hash is invalid")

    toolchains = document["toolchains"]
    toolchain_policy = _frozen_toolchain_policy()
    _validate_toolchain_workflow(toolchain_policy)
    if toolchains != toolchain_policy["toolchains"]:
        raise PackageError("oracle source provenance violates frozen toolchain policy")
    toolchain_keys = {
        "language", "toolchain_id", "runtime", "version", "compiler", "setup_action",
        "setup_commit", "adapter_id", "identity_sha256",
    }
    if not isinstance(toolchains, list) or len(toolchains) != len(LANGUAGES):
        raise PackageError("oracle source provenance toolchains are incomplete")
    seen_toolchains = set()
    seen_toolchain_ids = set()
    for toolchain in toolchains:
        if not isinstance(toolchain, dict) or set(toolchain) != toolchain_keys:
            raise PackageError("oracle source provenance toolchain is invalid")
        language = toolchain["language"]
        unsigned = {key: value for key, value in toolchain.items() if key != "identity_sha256"}
        if (language not in LANGUAGES or language in seen_toolchains or
                any(type(toolchain[key]) is not str or not toolchain[key]
                    for key in ("toolchain_id", "runtime", "version", "compiler")) or
                toolchain["toolchain_id"] in seen_toolchain_ids or
                type(toolchain["setup_action"]) is not str or
                not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",
                                 toolchain["setup_action"]) or
                toolchain["adapter_id"] != f"{language}-oracle-v1" or
                not re.fullmatch(r"[0-9a-f]{40}", toolchain["setup_commit"]) or
                toolchain["identity_sha256"] != hashlib.sha256(_canonical(unsigned)).hexdigest()):
            raise PackageError("oracle source provenance toolchain identity is invalid")
        seen_toolchains.add(language)
        seen_toolchain_ids.add(toolchain["toolchain_id"])
    if seen_toolchains != set(LANGUAGES):
        raise PackageError("oracle source provenance toolchains are incomplete")

    sources = document["sources"]
    if not isinstance(sources, list):
        raise PackageError("oracle source provenance sources are invalid")
    _validate_public_sources(path, sources, toolchains)
    aggregates = document["aggregates"]
    if not isinstance(aggregates, list) or len(aggregates) != len(LANGUAGES):
        raise PackageError("oracle source provenance aggregates are incomplete")
    aggregate_by_language = {}
    count_keys = set(ORACLE_KINDS)
    for aggregate in aggregates:
        if not isinstance(aggregate, dict) or set(aggregate) != {
                "language", "projects", "seed_claims", "oracle_kind_counts",
                "oracle_kind_projects"} or not all(
                    isinstance(aggregate[key], dict)
                    for key in ("oracle_kind_counts", "oracle_kind_projects")):
            raise PackageError("oracle source provenance aggregate is invalid")
        language = aggregate["language"]
        values = [aggregate["projects"], aggregate["seed_claims"],
                  *aggregate["oracle_kind_counts"].values(),
                  *aggregate["oracle_kind_projects"].values()]
        if (language not in LANGUAGES or language in aggregate_by_language or
                set(aggregate["oracle_kind_counts"]) != count_keys or
                set(aggregate["oracle_kind_projects"]) != count_keys or
                any(type(value) is not int or value < 0 for value in values)):
            raise PackageError("oracle source provenance aggregate is invalid")
        aggregate_by_language[language] = aggregate
    if set(aggregate_by_language) != set(LANGUAGES):
        raise PackageError("oracle source provenance aggregates are incomplete")
    if aggregates != _source_aggregates(sources):
        raise PackageError("oracle source provenance aggregate does not match sources")

    reasons = []
    for language in LANGUAGES:
        if aggregate_by_language[language]["projects"] < MINIMUM_SOURCE_GROUPS:
            reasons.append(f"{language}:projects-below-20")
    for language in LANGUAGES:
        if aggregate_by_language[language]["seed_claims"] < 250:
            reasons.append(f"{language}:seed-claims-below-250")
    for language in LANGUAGES:
        aggregate = aggregate_by_language[language]
        for kind in ORACLE_KINDS:
            if (aggregate["oracle_kind_counts"][kind] < 40 or
                    aggregate["oracle_kind_projects"][kind] < MINIMUM_SOURCE_GROUPS):
                reasons.append(f"{language}:{kind}:post-split-capacity-below-minimum")
    custody = document["custody_commitments"]
    if (not isinstance(custody, dict) or set(custody) != {
            "manifest_sha256", "seed_manifest_sha256", "split_key_sha256",
            "development_package_sha256", "holdout_package_sha256"} or
            any(value is not None and (
                type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value)
            ) for value in custody.values())):
        raise PackageError("oracle source provenance custody commitments are invalid")
    if any(value is None for value in custody.values()):
        reasons.append("external-custody-commitments-missing")
    report = {
        "kind": "evergreen-oracle-source-pack-validation",
        "languages": list(LANGUAGES),
        "ready": not reasons,
        "reasons": reasons,
        "schema_version": 1,
        "source_pack_id": SOURCE_PACK_ID,
    }
    if require_ready and reasons:
        raise PackageError("source pack is incomplete: " + ", ".join(reasons))
    return report


def _git_object(repository, *arguments, maximum=MAX_PUBLIC_SOURCE_BLOB_BYTES):
    command = [
        "git", "--no-replace-objects", "-c", "core.pager=cat", "-c", "color.ui=false",
        *arguments,
    ]
    environment = os.environ.copy()
    environment.update({
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
    })
    try:
        completed = subprocess.run(
            command, cwd=repository, env=environment, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise PackageError("public source Git object verification failed") from None
    if completed.returncode or len(completed.stdout) > maximum:
        raise PackageError("public source Git object verification failed")
    return completed.stdout


@_malformed_input("public source checkout input is malformed")
def verify_public_source_checkout(manifest_path, source_id, repository):
    """Recompute one public source witness from an exact local Git object database."""
    validate_provenance(manifest_path, require_ready=False)
    document = _load_json(manifest_path, "oracle source provenance")
    selected = [source for source in document["sources"] if source["source_id"] == source_id]
    if len(selected) != 1:
        raise PackageError("public source identity is unavailable or ambiguous")
    source = selected[0]
    repository = Path(repository).resolve(strict=True)
    if not repository.is_dir():
        raise PackageError("public source Git object database is unavailable")
    origin = _git_object(repository, "remote", "get-url", "origin", maximum=4096).decode().strip()
    if origin != source["origin"]:
        raise PackageError("public source Git origin does not match provenance")
    object_type = _git_object(
        repository, "cat-file", "-t", source["commit"], maximum=64,
    ).decode().strip()
    if object_type != "commit":
        raise PackageError("public source commit object does not match provenance")
    tree = _git_object(
        repository, "rev-parse", "--verify", f"{source['commit']}^{{tree}}", maximum=128,
    ).decode().strip()
    if tree != source["tree"]:
        raise PackageError("public source tree does not match provenance")
    license_raw = _git_object(
        repository, "show", "--no-ext-diff",
        f"{source['commit']}:{source['license']['path']}", maximum=MAX_PUBLIC_SOURCE_BLOB_BYTES,
    )
    if hashlib.sha256(license_raw).hexdigest() != source["license"]["sha256"]:
        raise PackageError("public source license bytes do not match provenance")
    for blob in source["source_blobs"]:
        listing = _git_object(
            repository, "ls-tree", "-z", source["commit"], "--", blob["repository_path"],
            maximum=4096,
        )
        records = [record for record in listing.split(b"\0") if record]
        if len(records) != 1 or b"\t" not in records[0]:
            raise PackageError("public source blob path does not match provenance")
        metadata, path = records[0].split(b"\t", 1)
        fields = metadata.split()
        if (path.decode() != blob["repository_path"] or len(fields) != 3 or
                fields[0] not in (b"100644", b"100755") or fields[1] != b"blob" or
                fields[2].decode() != blob["blob_oid"]):
            raise PackageError("public source blob identity does not match provenance")
        size_raw = _git_object(
            repository, "cat-file", "-s", blob["blob_oid"], maximum=64,
        )
        try:
            size = int(size_raw)
        except ValueError:
            raise PackageError("public source blob size is invalid") from None
        if size < 1 or size > MAX_PUBLIC_SOURCE_BLOB_BYTES:
            raise PackageError("public source blob size is invalid")
        blob_raw = _git_object(
            repository, "cat-file", "blob", blob["blob_oid"], maximum=size,
        )
        if len(blob_raw) != size or hashlib.sha256(blob_raw).hexdigest() != blob["sha256"]:
            raise PackageError("public source blob bytes do not match provenance")
    receipt = {
        "schema_version": 1,
        "kind": "evergreen-public-source-checkout-verification",
        "source_id": source["source_id"],
        "source_identity_sha256": source["source_identity_sha256"],
        "origin": source["origin"],
        "commit": source["commit"],
        "tree": source["tree"],
        "extracted_tree_sha256": source["extracted_tree_sha256"],
    }
    receipt["verification_sha256"] = hashlib.sha256(_canonical(receipt)).hexdigest()
    return receipt


def _custody_rows(raw, label):
    try:
        rows = [_loads_strict(line) for line in raw.splitlines() if line]
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise PackageError(f"private custody {label} is invalid") from None
    if not rows or len(rows) > MAX_PACKAGE_ROWS:
        raise PackageError(f"private custody {label} row inventory is invalid")
    return rows


def _custody_split_aggregates(rows):
    aggregates = []
    for split_name in ("dev", "holdout"):
        languages = []
        for language in LANGUAGES:
            selected = [row for row in rows
                        if row["split"] == split_name and row["language"] == language]
            kinds = {}
            for kind in ORACLE_KINDS:
                cell = [row for row in selected if row["oracle_kind"] == kind]
                kinds[kind] = {
                    "projects": len({row["lineage_id"] for row in cell}),
                    "seed_claims": sum(row["variant"] == "mutation" for row in cell),
                    "consistent_rows": sum(row["label"] == "consistent" for row in cell),
                    "inconsistent_rows": sum(row["label"] == "inconsistent" for row in cell),
                }
            languages.append({
                "language": language,
                "projects": len({row["lineage_id"] for row in selected}),
                "seed_claims": sum(row["variant"] == "mutation" for row in selected),
                "consistent_rows": sum(row["label"] == "consistent" for row in selected),
                "inconsistent_rows": sum(row["label"] == "inconsistent" for row in selected),
                "oracle_kinds": kinds,
            })
        aggregates.append({"split_name": split_name, "languages": languages})
    return aggregates


def _validate_custody_artifact_semantics(provenance, artifact_paths, artifact_raw):
    split_key = artifact_raw["split-key"]
    if len(split_key) != 32:
        raise PackageError("private custody split key must contain exactly 32 bytes")
    _policy, policy_hash = load_similarity_policy()
    try:
        entries = _manifest(artifact_paths["seed-manifest"], policy_hash)
        for _identity, _lineage, seed in entries:
            validate_seed(seed)
    except (PackageError, OracleError, TypeError, ValueError) as error:
        raise PackageError("private custody seed manifest semantics are invalid") from error
    _validate_source_group_splits(entries, split_key)

    source_counts = {
        source["source_id"]: {kind: 0 for kind in ORACLE_KINDS}
        for source in provenance["sources"]
    }
    expected_rows = {}
    witnessed_blobs = set()
    for seed_hash, lineage, seed in entries:
        candidates = []
        for candidate in provenance["sources"]:
            if (seed["language"] != candidate["language"] or
                    seed["project"] != candidate["project"] or
                    lineage != candidate["lineage_id"] or
                    seed["source"]["origin"] != candidate["origin"] or
                    seed["source"]["commit"] != candidate["commit"] or
                    seed["source"]["license"] != candidate["license"]["spdx"] or
                    seed["sandbox"]["image"] != candidate["sandbox_image"]):
                continue
            matching_blobs = [
                blob for blob in candidate["source_blobs"]
                if (seed["source"]["path"] == blob["input_path"] and
                    seed["source"]["sha256"] == blob["sha256"] and
                    seed["oracle"]["kind"] == blob["oracle_kind"])
            ]
            if len(matching_blobs) == 1:
                candidates.append((candidate, matching_blobs[0]))
        if len(candidates) != 1:
            raise PackageError("private custody seed manifest does not match public inventory")
        source, blob = candidates[0]
        witness = (source["source_id"], blob["input_path"])
        if witness in witnessed_blobs:
            raise PackageError("private custody seed manifest does not match public inventory")
        witnessed_blobs.add(witness)
        expected_argv = [
            LANGUAGE_ADAPTERS[source["language"]], f"/input/{blob['input_path']}",
            "/control/oracle-v1.json",
        ]
        if seed["harness"]["argv"] != expected_argv:
            raise PackageError("private custody seed manifest does not match public inventory")
        source_counts[source["source_id"]][seed["oracle"]["kind"]] += 1
        source_bytes = seed["source"]["code"].encode()
        variants = (
            ("source", source_bytes, "consistent", None),
            ("mutation", _mutated_source(seed), "inconsistent", seed["mutation"]["operator"]),
            ("semantic-noop", source_bytes + semantic_noop_suffix(seed["language"]),
             "consistent", seed["semantic_noop"]["id"]),
        )
        split_name = assign_split(split_key, lineage)
        for variant, code, label, mutation_id in variants:
            row = _row(seed, variant, code, label, mutation_id)
            row.update({
                "id": _public_id(split_key, seed_hash, variant),
                "lineage_id": lineage,
                "split": split_name,
            })
            if row["id"] in expected_rows:
                raise PackageError("private custody seed manifest produces duplicate rows")
            expected_rows[row["id"]] = row
    for source in provenance["sources"]:
        counts = source_counts[source["source_id"]]
        if counts != source["oracle_kind_counts"] or sum(counts.values()) != source["seed_claims"]:
            raise PackageError("private custody seed manifest does not match public inventory")

    rows = []
    for split_name, role in (("dev", "development-package"),
                             ("holdout", "holdout-package")):
        expected_package_rows = [
            row for row in expected_rows.values() if row["split"] == split_name
        ]
        if artifact_raw[role] != _package_bytes(expected_package_rows):
            raise PackageError("private custody canonical package rows do not match seed manifest")
        package_rows = _custody_rows(artifact_raw[role], role)
        validate_package_rows(package_rows)
        if any(row.get("split") != split_name for row in package_rows):
            raise PackageError("private custody package split inventory is invalid")
        rows.extend(package_rows)
    if len(rows) != len(expected_rows):
        raise PackageError("private custody package row inventory does not match seed manifest")
    seen_rows = set()
    for actual in rows:
        identity = actual.get("id")
        expected = expected_rows.get(identity)
        if identity in seen_rows or expected is None or actual != expected:
            raise PackageError("private custody package row semantics do not match seed manifest")
        seen_rows.add(identity)
    if seen_rows != set(expected_rows):
        raise PackageError("private custody package row inventory does not match seed manifest")
    expected_aggregates = _custody_split_aggregates(rows)
    if provenance["aggregates"] != _source_aggregates(provenance["sources"]):
        raise PackageError("private custody public inventory is invalid")
    return expected_aggregates


def _inside_repository(path):
    """Ask the filesystem, not the spelling: on a case-insensitive volume /x/REPO is /x/repo."""
    for item in (path, *path.parents):
        try:
            if item == REPOSITORY_ROOT or os.path.samefile(item, REPOSITORY_ROOT):
                return True
        except OSError:
            continue
    return False


@_malformed_input("private custody input is malformed")
def validate_private_custody(path, provenance_path):
    """Validate a private receipt and bounded artifact semantics without disclosing rows."""
    if _inside_repository(Path(path).resolve()):
        raise PackageError("private custody receipt must remain outside the detector repository")
    raw = _read_path_nofollow(path, 16 * 1024 * 1024, "private custody receipt", owner_only=True)
    try:
        custody = _loads_strict(raw)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise PackageError("private custody receipt is invalid") from None
    private_keys = {
        "code", "documentation", "label", "verdict", "mutation", "observable", "split_key",
        "seed_manifest", "development_package", "holdout_package",
    }

    def reject_private_material(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in private_keys:
                    raise PackageError("private custody receipt embeds private material")
                reject_private_material(child)
        elif isinstance(value, list):
            for child in value:
                reject_private_material(child)

    reject_private_material(custody)
    provenance = _load_json(provenance_path, "oracle source provenance")
    validate_provenance(provenance_path)
    if (not isinstance(custody, dict) or set(custody) != {
            "schema_version", "kind", "source_pack_id", "public_inventory_sha256",
            "artifacts", "toolchain_receipts", "split_aggregates"} or
            type(custody["schema_version"]) is not int or custody["schema_version"] != 1 or
            custody["kind"] != "evergreen-oracle-private-custody-receipt" or
            custody["source_pack_id"] != provenance["source_pack_id"]):
        raise PackageError("private custody receipt fields are invalid")
    if provenance["custody_commitments"]["manifest_sha256"] != hashlib.sha256(raw).hexdigest():
        raise PackageError("private custody manifest commitment does not match")
    inventory = {key: value for key, value in provenance.items()
                 if key != "custody_commitments"}
    if custody["public_inventory_sha256"] != hashlib.sha256(_canonical(inventory)).hexdigest():
        raise PackageError("private custody public inventory commitment does not match")

    expected_artifacts = {
        "seed-manifest": provenance["custody_commitments"]["seed_manifest_sha256"],
        "split-key": provenance["custody_commitments"]["split_key_sha256"],
        "development-package": provenance["custody_commitments"]["development_package_sha256"],
        "holdout-package": provenance["custody_commitments"]["holdout_package_sha256"],
    }
    artifacts = custody["artifacts"]
    if not isinstance(artifacts, list) or len(artifacts) != len(expected_artifacts):
        raise PackageError("private custody artifact commitment is invalid")
    artifact_map = {}
    artifact_paths = {}
    artifact_raw = {}
    distinct_paths = set()
    distinct_files = set()
    for artifact in artifacts:
        if (not isinstance(artifact, dict) or set(artifact) != {
                "role", "relative_path", "sha256", "bytes"} or
                type(artifact["role"]) is not str or
                artifact["role"] not in expected_artifacts or artifact["role"] in artifact_map or
                artifact["sha256"] != expected_artifacts[artifact["role"]] or
                type(artifact["bytes"]) is not int or artifact["bytes"] < 1):
            raise PackageError("private custody artifact commitment is invalid")
        relative = artifact["relative_path"]
        if type(relative) is not str:
            raise PackageError("private custody artifact path is invalid")
        pure = PurePosixPath(relative)
        if (pure.is_absolute() or pure.as_posix() != relative or
                any(part in ("", ".", "..") or part.startswith(".") for part in pure.parts)):
            raise PackageError("private custody artifact path is invalid")
        asset = Path(path).absolute().parent / relative
        absolute_asset = Path(os.path.abspath(asset))
        try:
            file_identity = (os.stat(absolute_asset, follow_symlinks=False).st_dev,
                             os.stat(absolute_asset, follow_symlinks=False).st_ino)
        except (OSError, ValueError):
            raise PackageError("private custody artifact path is invalid") from None
        if absolute_asset in distinct_paths or file_identity in distinct_files:
            raise PackageError("private custody requires distinct artifact paths")
        asset_raw = _read_path_nofollow(
            asset, 64 * 1024 * 1024, "private custody artifact", owner_only=True,
        )
        if (len(asset_raw) != artifact["bytes"] or
                hashlib.sha256(asset_raw).hexdigest() != artifact["sha256"]):
            raise PackageError("private custody artifact bytes do not match receipt")
        artifact_map[artifact["role"]] = artifact
        artifact_paths[artifact["role"]] = absolute_asset
        artifact_raw[artifact["role"]] = asset_raw
        distinct_paths.add(absolute_asset)
        distinct_files.add(file_identity)
    if set(artifact_map) != set(expected_artifacts):
        raise PackageError("private custody artifact commitment is invalid")

    toolchains = {item["language"]: item for item in provenance["toolchains"]}
    source_images = {
        language: {item["sandbox_image"] for item in provenance["sources"]
                   if item["language"] == language}
        for language in LANGUAGES
    }
    source_adapters = {
        language: {item["harness"]["adapter_sha256"] for item in provenance["sources"]
                   if item["language"] == language}
        for language in LANGUAGES
    }
    receipts = custody["toolchain_receipts"]
    if not isinstance(receipts, list) or len(receipts) != len(LANGUAGES):
        raise PackageError("private custody toolchain receipts are invalid")
    seen_languages = set()
    receipt_keys = {
        "language", "toolchain_id", "identity_sha256", "executable_sha256",
        "adapter_sha256", "sandbox_image",
    }
    for receipt in receipts:
        if not isinstance(receipt, dict) or set(receipt) != receipt_keys:
            raise PackageError("private custody toolchain receipt is invalid")
        language = receipt["language"]
        expected = toolchains.get(language) if type(language) is str else None
        if (expected is None or language in seen_languages or
                receipt["toolchain_id"] != expected["toolchain_id"] or
                receipt["identity_sha256"] != expected["identity_sha256"] or
                any(type(receipt[key]) is not str or
                    not re.fullmatch(r"[0-9a-f]{64}", receipt[key])
                    for key in ("executable_sha256", "adapter_sha256")) or
                type(receipt["sandbox_image"]) is not str or
                source_adapters[language] != {receipt["adapter_sha256"]} or
                source_images[language] != {receipt["sandbox_image"]}):
            raise PackageError("private custody toolchain receipt is invalid")
        seen_languages.add(language)
    if seen_languages != set(LANGUAGES):
        raise PackageError("private custody toolchain receipts are invalid")

    split_aggregates = custody["split_aggregates"]
    recomputed_aggregates = _validate_custody_artifact_semantics(
        provenance, artifact_paths, artifact_raw,
    )
    if _canonical(split_aggregates) != _canonical(recomputed_aggregates):
        raise PackageError("private custody split capacity does not match artifact semantics")
    if not isinstance(split_aggregates, list) or len(split_aggregates) != 2:
        raise PackageError("private custody split capacity is invalid")
    split_map = {}
    for split in split_aggregates:
        if (not isinstance(split, dict) or set(split) != {"split_name", "languages"} or
                split["split_name"] not in ("dev", "holdout") or
                split["split_name"] in split_map or not isinstance(split["languages"], list)):
            raise PackageError("private custody split capacity is invalid")
        language_map = {}
        for cell in split["languages"]:
            if (not isinstance(cell, dict) or set(cell) != {
                    "language", "projects", "seed_claims", "consistent_rows",
                    "inconsistent_rows", "oracle_kinds"} or
                    cell["language"] not in LANGUAGES or cell["language"] in language_map or
                    not isinstance(cell["oracle_kinds"], dict) or
                    set(cell["oracle_kinds"]) != set(ORACLE_KINDS)):
                raise PackageError("private custody split capacity is invalid")
            for kind_cell in cell["oracle_kinds"].values():
                if (not isinstance(kind_cell, dict) or set(kind_cell) != {
                        "projects", "seed_claims", "consistent_rows", "inconsistent_rows"} or
                        type(kind_cell["projects"]) is not int or kind_cell["projects"] < 10 or
                        type(kind_cell["seed_claims"]) is not int or
                        kind_cell["seed_claims"] < 20 or
                        type(kind_cell["consistent_rows"]) is not int or
                        kind_cell["consistent_rows"] < 40 or
                        type(kind_cell["inconsistent_rows"]) is not int or
                        kind_cell["inconsistent_rows"] < 20):
                    raise PackageError("private custody split capacity is invalid")
            kind_values = list(cell["oracle_kinds"].values())
            if (type(cell["projects"]) is not int or cell["projects"] < 10 or
                    cell["seed_claims"] != sum(item["seed_claims"] for item in kind_values) or
                    cell["consistent_rows"] != sum(
                        item["consistent_rows"] for item in kind_values) or
                    cell["inconsistent_rows"] != sum(
                        item["inconsistent_rows"] for item in kind_values) or
                    cell["consistent_rows"] != 2 * cell["seed_claims"] or
                    cell["inconsistent_rows"] != cell["seed_claims"]):
                raise PackageError("private custody split capacity is invalid")
            language_map[cell["language"]] = cell
        if set(language_map) != set(LANGUAGES):
            raise PackageError("private custody split capacity is invalid")
        split_map[split["split_name"]] = language_map
    if set(split_map) != {"dev", "holdout"}:
        raise PackageError("private custody split capacity is invalid")
    public_aggregates = {item["language"]: item for item in provenance["aggregates"]}
    for language in LANGUAGES:
        if sum(split_map[name][language]["seed_claims"] for name in split_map) != \
                public_aggregates[language]["seed_claims"]:
            raise PackageError("private custody split capacity does not match public aggregate")
        for kind in ORACLE_KINDS:
            if sum(split_map[name][language]["oracle_kinds"][kind]["seed_claims"]
                   for name in split_map) != public_aggregates[language]["oracle_kind_counts"][kind]:
                raise PackageError("private custody split capacity does not match public aggregate")
    return {
        "kind": "evergreen-oracle-private-custody-validation",
        "languages": list(LANGUAGES),
        "schema_version": 1,
        "source_pack_id": SOURCE_PACK_ID,
        "valid": True,
    }


def _manifest(path, policy_hash):
    if _inside_repository(Path(path).resolve()):
        raise PackageError("oracle source manifest must be outside the detector repository")
    document = _load_json(path, "oracle source manifest")
    if (not isinstance(document, dict) or set(document) != {
            "schema_version", "similarity_policy_sha256", "seeds"} or
            type(document["schema_version"]) is not int or document["schema_version"] != 1 or
            document["similarity_policy_sha256"] != policy_hash or
            not isinstance(document["seeds"], list) or not document["seeds"] or
            len(document["seeds"]) > MAX_SOURCE_SEEDS):
        raise PackageError("oracle source manifest fields or policy hash are invalid")
    entries = []
    identities = set()
    projects = {}
    for entry in document["seeds"]:
        if not isinstance(entry, dict) or set(entry) != {"lineage_id", "seed"}:
            raise PackageError("oracle source manifest seed entry is invalid")
        lineage = entry["lineage_id"]
        seed = entry["seed"]
        if type(lineage) is not str or not lineage.strip() or not isinstance(seed, dict):
            raise PackageError("oracle source manifest lineage is missing")
        identity = seed.get("seed_sha256")
        project = seed.get("project")
        if (type(identity) is not str or len(identity) != 64 or identity in identities or
                type(project) is not str or not project):
            raise PackageError("oracle source manifest seed identity is invalid or duplicated")
        identities.add(identity)
        previous = projects.setdefault(project, lineage)
        if previous != lineage:
            raise PackageError("project declares inconsistent lineage identities")
        entries.append((identity, lineage, seed))
    return sorted(entries, key=lambda item: item[0])


def _git_bytes(*arguments, maximum=64 * 1024 * 1024):
    try:
        completed = subprocess.run(
            ["git", "-C", str(REPOSITORY_ROOT), *arguments], capture_output=True,
            timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise PackageError("trusted Git inventory command failed") from None
    if completed.returncode or len(completed.stdout) > maximum:
        raise PackageError("trusted Git inventory command failed")
    return completed.stdout


def _load_reference_inventory(
    subject_commit, subject_tree, *, require_clean=True, caller_inventory=None,
):
    """Derive the exclusion corpus from regular blobs at one exact subject tree."""
    if caller_inventory is not None:
        raise PackageError("caller-supplied reference inventories are forbidden")
    hex_identity = re.compile(r"[0-9a-f]{40,64}")
    if (type(subject_commit) is not str or not hex_identity.fullmatch(subject_commit) or
            type(subject_tree) is not str or not hex_identity.fullmatch(subject_tree)):
        raise PackageError("reference subject identity is invalid")
    resolved_commit = _git_bytes("rev-parse", "--verify", f"{subject_commit}^{{commit}}", maximum=256)
    resolved_tree = _git_bytes("rev-parse", "--verify", f"{subject_commit}^{{tree}}", maximum=256)
    if (resolved_commit.decode().strip() != subject_commit or
            resolved_tree.decode().strip() != subject_tree):
        raise PackageError("reference subject commit and tree do not match")
    if require_clean and _git_bytes("status", "--porcelain=v1", "-z", "--untracked-files=all"):
        raise PackageError("reference subject checkout is dirty")
    try:
        policy_raw = _read_path_nofollow(
            REFERENCE_POLICY_PATH, MAX_REFERENCE_INVENTORY_BYTES, "reference inventory policy",
        )
        policy = _loads_strict(policy_raw)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        raise PackageError("reference inventory policy is unavailable") from None
    if (hashlib.sha256(policy_raw).hexdigest() != REFERENCE_POLICY_SHA256 or
            policy != _REFERENCE_POLICY):
        raise PackageError("reference inventory policy drifted")
    tree_entries = {}
    raw_tree = _git_bytes("ls-tree", "-rz", "--full-tree", subject_commit)
    try:
        for record in raw_tree.split(b"\0"):
            if not record:
                continue
            metadata, raw_path = record.split(b"\t", 1)
            mode, kind, object_id = metadata.decode("ascii").split(" ")
            relative = raw_path.decode("utf-8")
            if (mode not in ("100644", "100755") or kind != "blob" or relative in tree_entries):
                continue
            tree_entries[relative] = object_id
    except (UnicodeError, ValueError):
        raise PackageError("reference subject tree is invalid") from None
    references = []
    commitment_entries = []
    seen_paths = set()
    excluded = set(policy["exclude_names"])
    for category, patterns in policy["categories"].items():
        category_paths = set()
        for pattern in patterns:
            matched = {path for path in tree_entries if fnmatch.fnmatchcase(path, pattern)}
            if not matched:
                raise PackageError(
                    f"reference inventory required pattern {pattern} is empty"
                )
            category_paths.update(matched)
        category_paths = {
            path for path in category_paths if not any(part in excluded for part in path.split("/"))
        }
        if not category_paths:
            raise PackageError(f"reference inventory category {category} is empty")
        for relative in sorted(category_paths):
            if relative in seen_paths:
                raise PackageError("reference inventory paths overlap categories")
            seen_paths.add(relative)
            content = _git_bytes(
                "cat-file", "blob", tree_entries[relative], maximum=MAX_REFERENCE_CONTENT_BYTES,
            )
            try:
                text = content.decode("utf-8")
            except UnicodeError:
                raise PackageError("reference content is not UTF-8") from None
            digest = hashlib.sha256(content).hexdigest()
            field = (
                "code" if category in ("test", "fixture") and relative.endswith(".py")
                else "documentation"
            )
            references.append({
                "category": category, "source": relative, "field": field,
                "language": "python", "text": text,
            })
            commitment_entries.append({
                "category": category, "path": relative, "sha256": digest,
            })
    if {item["category"] for item in references} != set(REFERENCE_CATEGORIES):
        raise PackageError("reference inventory does not cover every category")
    commitment = hashlib.sha256(_canonical({
        "policy_sha256": REFERENCE_POLICY_SHA256,
        "subject_commit": subject_commit, "subject_tree": subject_tree,
        "files": sorted(commitment_entries, key=lambda item: (item["category"], item["path"])),
    })).hexdigest()
    return references, commitment


def _path_sha256(path):
    return hashlib.sha256(os.fsencode(str(Path(path).absolute()))).hexdigest()


def validate_package_rows(
    rows, *, languages=LANGUAGES, limits=DEFAULT_LIMITS, oracle_kinds=ORACLE_KINDS,
):
    """Enforce post-split language, class, repository, balance, and share gates."""
    if not isinstance(rows, list) or not rows:
        raise PackageError("package is below the language minimum")
    if len(rows) > MAX_PACKAGE_ROWS:
        raise PackageError("package row limit exceeded")
    seen = set()
    operator_by_kind = {
        contract["kind"]: identity for identity, contract in MUTATION_OPERATORS.items()
    }
    for row in rows:
        if not isinstance(row, dict) or type(row.get("id")) is not str or not row["id"]:
            raise PackageError("package row is invalid")
        if row.get("label") not in ("consistent", "inconsistent"):
            raise PackageError("package row label is invalid")
        if row.get("language") not in languages:
            raise PackageError("package contains an unknown language")
        if row.get("oracle_kind") not in oracle_kinds:
            raise PackageError("package row oracle kind is invalid")
        variant = row.get("variant")
        mutation_id = row.get("mutation_id")
        if ((variant == "mutation" and (
                row["label"] != "inconsistent" or
                mutation_id != operator_by_kind.get(row["oracle_kind"]))) or
                (variant == "source" and (
                    row["label"] != "consistent" or mutation_id is not None)) or
                (variant == "semantic-noop" and (
                    row["label"] != "consistent" or mutation_id != "comment-v1")) or
                variant not in ("source", "mutation", "semantic-noop")):
            raise PackageError("package row operator contract is invalid")
        if type(row.get("lineage_id")) is not str or not row["lineage_id"].strip():
            raise PackageError("package repository group identity is invalid")
        if row["id"] in seen:
            raise PackageError("package contains a duplicate id")
        seen.add(row["id"])
    for language in languages:
        selected = [row for row in rows if row.get("language") == language]
        if not selected:
            raise PackageError("package is below the language minimum")
        counts = {
            label: sum(row.get("label") == label for row in selected)
            for label in ("consistent", "inconsistent")
        }
        if min(counts.values()) < limits.minimum_per_class:
            raise PackageError("package is below a class minimum")
        if max(counts.values()) / min(counts.values()) > limits.maximum_class_ratio:
            raise PackageError("package class imbalance exceeds the maximum")
        for oracle_kind in oracle_kinds:
            cell = [row for row in selected if row["oracle_kind"] == oracle_kind]
            inconsistent = sum(row["label"] == "inconsistent" for row in cell)
            consistent = sum(row["label"] == "consistent" for row in cell)
            if (inconsistent < limits.minimum_kind_inconsistent or
                    consistent < limits.minimum_kind_consistent):
                raise PackageError("package is below a language by oracle kind cell minimum")
            cell_groups = {}
            for row in cell:
                lineage = row["lineage_id"]
                cell_groups[lineage] = cell_groups.get(lineage, 0) + 1
            if len(cell_groups) < limits.minimum_repositories:
                raise PackageError("package kind cell repository minimum is not met")
            if max(cell_groups.values()) / len(cell) > limits.maximum_repository_share:
                raise PackageError("package kind cell repository share exceeds the maximum")
        repository_groups = {}
        for row in selected:
            project = row.get("project")
            if type(project) is not str or not project:
                raise PackageError("package project identity is invalid")
            lineage = row["lineage_id"]
            repository_groups[lineage] = repository_groups.get(lineage, 0) + 1
        if len(repository_groups) < limits.minimum_repositories:
            raise PackageError("package is below the repository minimum")
        if max(repository_groups.values()) / len(selected) > limits.maximum_repository_share:
            raise PackageError("package repository share exceeds the maximum")
    return True


def _validate_source_group_splits(
    entries, split_key, *, languages=LANGUAGES, limits=DEFAULT_SOURCE_GROUP_LIMITS,
):
    """Reject an unusable keyed split using source-manifest metadata alone."""
    for language in languages:
        lineages = {
            lineage for _identity, lineage, seed in entries if seed.get("language") == language
        }
        if len(lineages) < limits.minimum_per_language:
            raise PackageError(
                f"source manifest needs {limits.minimum_per_language} repository groups per language"
            )
        split_counts = {
            split: sum(assign_split(split_key, lineage) == split for lineage in lineages)
            for split in ("dev", "holdout")
        }
        if min(split_counts.values()) < limits.minimum_per_split:
            raise PackageError(
                f"source manifest needs {limits.minimum_per_split} repository groups in each split"
            )
    return True


def _public_id(key, seed_hash, variant):
    payload = b"evergreen-oracle-public-id-v1\0" + seed_hash.encode() + b"\0" + variant.encode()
    return "oracle-" + hmac.new(key, payload, hashlib.sha256).hexdigest()


def _package_bytes(rows):
    return b"".join(_canonical(row) + b"\n" for row in sorted(rows, key=lambda row: row["id"]))


def _open_parent_no_symlinks(path, label):
    absolute = Path(os.path.abspath(path))
    if not absolute.is_absolute() or absolute.name in ("", ".", ".."):
        raise PackageError(f"{label} path is invalid")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open("/", flags)
    try:
        for component in absolute.parent.parts[1:]:
            child = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
    except OSError:
        os.close(descriptor)
        raise PackageError(f"{label} parent contains a symlink or is unavailable") from None
    return descriptor, absolute.name, absolute


def _read_path_nofollow(path, maximum, label, *, owner_only=False):
    parent, name, _absolute = _open_parent_no_symlinks(path, label)
    descriptor = None
    try:
        descriptor = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=parent)
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise PackageError(f"{label} is not a regular file")
        if owner_only and (stat.S_IMODE(before.st_mode) & 0o077 or
                           hasattr(os, "getuid") and before.st_uid != os.getuid()):
            raise PackageError(f"{label} is not owner-only")
        chunks = []
        total = 0
        while True:
            chunk = os.read(descriptor, min(64 * 1024, maximum + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > maximum:
                raise PackageError(f"{label} exceeds the byte limit")
        after = os.fstat(descriptor)
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            raise PackageError(f"{label} changed during validation")
        return b"".join(chunks)
    except OSError:
        raise PackageError(f"{label} is unavailable") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(parent)


def _create_private_root(parent_descriptor, name):
    created = False
    try:
        os.mkdir(name, mode=0o700, dir_fd=parent_descriptor)
        created = True
        descriptor = os.open(
            name, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) |
            getattr(os, "O_NOFOLLOW", 0), dir_fd=parent_descriptor,
        )
    except OSError:
        if created:
            try:
                os.rmdir(name, dir_fd=parent_descriptor)
            except OSError:
                pass
        raise PackageError("private destination must be exclusively created") from None
    return descriptor


def _write_private_file(directory_descriptor, raw):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open("oracle.jsonl", flags, 0o600, dir_fd=directory_descriptor)
        with os.fdopen(descriptor, "wb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        os.fsync(directory_descriptor)
    except OSError:
        raise PackageError("private package exclusive creation failed") from None


def _cleanup_private_root(parent_descriptor, name, directory_descriptor):
    try:
        try:
            os.unlink("oracle.jsonl", dir_fd=directory_descriptor)
        except FileNotFoundError:
            pass
        live = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        created = os.fstat(directory_descriptor)
        if (live.st_dev, live.st_ino) == (created.st_dev, created.st_ino):
            os.rmdir(name, dir_fd=parent_descriptor)
    except OSError:
        pass


def _verify_private_roots(created):
    for parent, name, directory in created:
        live = os.stat(name, dir_fd=parent, follow_symlinks=False)
        opened = os.fstat(directory)
        if ((live.st_dev, live.st_ino) != (opened.st_dev, opened.st_ino) or
                not stat.S_ISDIR(live.st_mode)):
            raise PackageError("private destination changed during publication")
        package = os.stat("oracle.jsonl", dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(package.st_mode) or stat.S_IMODE(package.st_mode) != 0o600:
            raise PackageError("private package changed during publication")


def _atomic_public(parent_descriptor, name, raw):
    temporary = f".{name}.{secrets.token_hex(12)}"
    descriptor = None
    expected = None
    try:
        try:
            current = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
            if not stat.S_ISREG(current.st_mode):
                raise PackageError("public split manifest destination is not a regular file")
            expected = (current.st_dev, current.st_ino)
        except FileNotFoundError:
            pass
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o644, dir_fd=parent_descriptor,
        )
        with os.fdopen(descriptor, "wb") as output:
            descriptor = None
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        try:
            current = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
            live = (current.st_dev, current.st_ino)
        except FileNotFoundError:
            live = None
        if live != expected:
            raise PackageError("public split manifest destination changed before publication")
        os.replace(temporary, name, src_dir_fd=parent_descriptor, dst_dir_fd=parent_descriptor)
        os.fsync(parent_descriptor)
        published = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        return published.st_dev, published.st_ino
    except PackageError:
        raise
    except OSError:
        raise PackageError("public split manifest atomic write failed") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)
        try:
            os.unlink(temporary, dir_fd=parent_descriptor)
        except FileNotFoundError:
            pass


def _remove_public_if_identity(parent_descriptor, name, identity):
    if identity is None:
        return
    try:
        live = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        if (live.st_dev, live.st_ino) == identity:
            os.unlink(name, dir_fd=parent_descriptor)
            os.fsync(parent_descriptor)
    except OSError:
        pass


def _build_packages(
    manifest_path, development_root, holdout_root, public_manifest, split_key, approved_images, *,
    references=None, derive_seed=run_seed, limits=DEFAULT_LIMITS, languages=LANGUAGES,
    source_group_limits=DEFAULT_SOURCE_GROUP_LIMITS, oracle_kinds=ORACLE_KINDS,
    reference_corpus_sha256="f" * 64,
    subject_commit="0" * 40, subject_tree="1" * 40,
):
    """Derive, isolate, validate, and exclusively write private split packages."""
    supplied_roots = [Path(item) for item in (development_root, holdout_root)]
    if not all(root.is_absolute() for root in supplied_roots):
        raise PackageError("private destination must be absolute and outside the repository")
    roots = [Path(os.path.abspath(item)) for item in supplied_roots]
    if roots[0] == roots[1] or roots[0] in roots[1].parents or roots[1] in roots[0].parents:
        raise PackageError("development and holdout require separate private roots")
    for root in roots:
        if _inside_repository(root):
            raise PackageError("private destination must be absolute and outside the repository")
    opened_parents = []
    try:
        for root in roots:
            parent, name, absolute = _open_parent_no_symlinks(root, "private destination")
            try:
                os.stat(name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                os.close(parent)
                raise PackageError("private destination must be exclusively created")
            opened_parents.append((parent, name, absolute))
        public_parent, public_name, resolved_public = _open_parent_no_symlinks(
            public_manifest, "public split manifest",
        )
    except Exception:
        for parent, _name, _absolute in opened_parents:
            os.close(parent)
        raise
    if any(resolved_public == root or root in resolved_public.parents for root in roots):
        for parent, _name, _absolute in opened_parents:
            os.close(parent)
        os.close(public_parent)
        raise PackageError("public split manifest must be outside private destinations")
    for parent, _name, _absolute in opened_parents:
        os.close(parent)
    os.close(public_parent)
    opened_parents = []
    if not isinstance(references, list) or not references:
        raise PackageError("a complete reference corpus is required")
    if ({item.get("category") for item in references if isinstance(item, dict)} !=
            set(REFERENCE_CATEGORIES)):
        raise PackageError("a complete reference corpus is required")
    _policy, policy_hash = load_similarity_policy()
    entries = _manifest(manifest_path, policy_hash)
    if type(split_key) is not bytes or len(split_key) < 16:
        raise PackageError("split key must contain at least 16 bytes")
    _validate_source_group_splits(
        entries, split_key, languages=languages, limits=source_group_limits,
    )
    rows = []
    for seed_hash, lineage, seed in entries:
        split = assign_split(split_key, lineage)
        try:
            derived = derive_seed(seed, approved_images=approved_images)
        except (TypeError, ValueError) as error:
            raise PackageError("oracle seed derivation failed") from error
        if not isinstance(derived, (tuple, list)) or not derived:
            raise PackageError("oracle seed produced no derived rows")
        for row in derived:
            if not isinstance(row, dict) or row.get("seed_sha256") != seed_hash:
                raise PackageError("derived row is not bound to its seed")
            variant = row.get("variant")
            if type(variant) is not str or not variant:
                raise PackageError("derived row variant is invalid")
            rows.append({
                **row,
                "source_id": row.get("id"),
                "id": _public_id(split_key, seed_hash, variant),
                "lineage_id": lineage,
                "split": split,
                "similarity_policy_sha256": policy_hash,
                "reference_corpus_sha256": reference_corpus_sha256,
                "subject_commit": subject_commit,
                "subject_tree": subject_tree,
            })
            if len(rows) > MAX_PACKAGE_ROWS:
                raise PackageError("derived oracle row limit exceeded")
    try:
        validate_split_isolation(rows, list(references or []))
    except SimilarityError as error:
        raise PackageError(str(error)) from error
    packages = {}
    for split in ("dev", "holdout"):
        selected = [row for row in rows if row["split"] == split]
        validate_package_rows(
            selected, languages=languages, limits=limits, oracle_kinds=oracle_kinds,
        )
        raw = _package_bytes(selected)
        packages[split] = {
            "raw": raw,
            "package_sha256": hashlib.sha256(raw).hexdigest(),
            "policy_sha256": policy_hash,
            "rows": len(selected),
        }

    try:
        for root in roots:
            parent, name, absolute = _open_parent_no_symlinks(root, "private destination")
            try:
                os.stat(name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                os.close(parent)
                raise PackageError("private destination must be exclusively created")
            opened_parents.append((parent, name, absolute))
        public_parent, public_name, _public_absolute = _open_parent_no_symlinks(
            public_manifest, "public split manifest",
        )
    except Exception:
        for parent, _name, _absolute in opened_parents:
            os.close(parent)
        raise
    created = []
    try:
        for split, (parent, name, _absolute) in zip(("dev", "holdout"), opened_parents):
            directory = _create_private_root(parent, name)
            created.append((parent, name, directory))
            _write_private_file(directory, packages[split]["raw"])
    except Exception:
        for parent, name, directory in created:
            _cleanup_private_root(parent, name, directory)
            os.close(directory)
        for parent, _name, _absolute in opened_parents:
            os.close(parent)
        os.close(public_parent)
        raise

    declarations = [{
        "sha256": packages[split]["package_sha256"],
        "path_sha256": _path_sha256(opened_parents[index][2] / "oracle.jsonl"), "split": split,
        "rows": packages[split]["rows"],
    } for index, split in enumerate(("dev", "holdout"))]
    public_rows = [{
        "id": row["id"], "dataset_sha256": packages[row["split"]]["package_sha256"],
        "split": row["split"],
    } for row in sorted(rows, key=lambda item: item["id"])]
    document = {
        "schema_version": 2,
        "similarity_policy_sha256": policy_hash,
        "reference_corpus_sha256": reference_corpus_sha256,
        "subject_commit": subject_commit,
        "subject_tree": subject_tree,
        "datasets": declarations,
        "rows": public_rows,
    }
    published_identity = None
    try:
        _verify_private_roots(created)
        published_identity = _atomic_public(
            public_parent, public_name, _canonical(document) + b"\n",
        )
        _verify_private_roots(created)
    except Exception:
        for parent, name, directory in created:
            _cleanup_private_root(parent, name, directory)
        _remove_public_if_identity(public_parent, public_name, published_identity)
        raise
    finally:
        for _parent, _name, directory in created:
            os.close(directory)
        for parent, _name, _absolute in opened_parents:
            os.close(parent)
        os.close(public_parent)
    return packages["dev"], packages["holdout"], public_manifest


def build_packages(
    manifest_path, development_root, holdout_root, public_manifest, split_key, approved_images,
    subject_commit, subject_tree,
):
    """Build production packages with the frozen oracle and five-language gates."""
    references, reference_corpus_sha256 = _load_reference_inventory(subject_commit, subject_tree)
    return _build_packages(
        manifest_path, development_root, holdout_root, public_manifest, split_key, approved_images,
        references=references, derive_seed=run_seed, limits=DEFAULT_LIMITS, languages=LANGUAGES,
        source_group_limits=DEFAULT_SOURCE_GROUP_LIMITS, oracle_kinds=ORACLE_KINDS,
        reference_corpus_sha256=reference_corpus_sha256,
        subject_commit=subject_commit, subject_tree=subject_tree,
    )


def _read_private_rows(path, maximum=64 * 1024 * 1024):
    try:
        raw = _read_path_nofollow(
            path, maximum, "private oracle package", owner_only=True,
        )
        rows = [_loads_strict(line) for line in raw.splitlines() if line]
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        raise PackageError("private package is unavailable or invalid") from None
    return raw, rows


@_malformed_input("oracle development input is malformed")
def load_development_rows(public_manifest, development_package):
    """Load only a caller-supplied development package; no holdout path is accepted."""
    from eval.bench.split_manifest import _manifest_v2

    before = _read_path_nofollow(
        public_manifest, 64 * 1024 * 1024, "public split manifest",
    )
    try:
        document = _loads_strict(before)
    except (UnicodeError, json.JSONDecodeError, ValueError):
        raise PackageError("public split manifest is invalid") from None
    if (not isinstance(document, dict) or
            type(document.get("schema_version")) is not int or document["schema_version"] != 2 or
            set(document) != {"schema_version", "similarity_policy_sha256",
                              "reference_corpus_sha256", "subject_commit", "subject_tree",
                              "datasets", "rows"}):
        raise PackageError("public split manifest is invalid")
    try:
        assignments = _manifest_v2(document)[0]
    except (TypeError, ValueError) as error:
        raise PackageError("public split manifest is invalid") from error
    _policy, policy_hash = load_similarity_policy()
    if document["similarity_policy_sha256"] != policy_hash:
        raise PackageError("public split manifest policy drifted")
    reference_corpus_sha256 = document["reference_corpus_sha256"]
    if (type(reference_corpus_sha256) is not str or len(reference_corpus_sha256) != 64):
        raise PackageError("public split manifest reference corpus is invalid")
    subject_commit = document["subject_commit"]
    subject_tree = document["subject_tree"]
    if (type(subject_commit) is not str or type(subject_tree) is not str or
            not re.fullmatch(r"[0-9a-f]{40,64}", subject_commit) or
            not re.fullmatch(r"[0-9a-f]{40,64}", subject_tree)):
        raise PackageError("public split manifest subject identity is invalid")
    declarations = [item for item in document["datasets"]
                    if isinstance(item, dict) and item.get("split") == "dev"]
    if len(declarations) != 1:
        raise PackageError("public split manifest development declaration is invalid")
    if declarations[0].get("path_sha256") != _path_sha256(development_package):
        raise PackageError("development package path identity does not match the public manifest")
    raw, rows = _read_private_rows(development_package)
    if hashlib.sha256(raw).hexdigest() != declarations[0].get("sha256"):
        raise PackageError("development package hash does not match the public manifest")
    expected_ids = {row_id for row_id, split in assignments.items() if split == "dev"}
    if (any(not isinstance(row, dict) or type(row.get("id")) is not str for row in rows) or
            len(assignments) != len(document["rows"]) or
            {row.get("id") for row in rows} != expected_ids or
            any(row.get("split") != "dev" or
                row.get("similarity_policy_sha256") != policy_hash or
                row.get("reference_corpus_sha256") != reference_corpus_sha256 or
                row.get("subject_commit") != subject_commit or row.get("subject_tree") != subject_tree
                for row in rows)):
        raise PackageError("development package contains non-development rows")
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build or select locked oracle packages")
    commands = parser.add_subparsers(dest="command", required=True)
    development = commands.add_parser(
        "development", help="open one hash-bound development package"
    )
    development.add_argument("--manifest", required=True)
    development.add_argument("--package", required=True)
    provenance = commands.add_parser(
        "validate-provenance", help="validate the public source-pack provenance contract"
    )
    provenance.add_argument("--manifest", required=True)
    provenance.add_argument(
        "--contract-only", action="store_true",
        help="validate structure and report missing external custody without claiming readiness",
    )
    custody = commands.add_parser(
        "validate-custody", help="validate an external owner-only custody receipt"
    )
    custody.add_argument("--manifest", required=True)
    custody.add_argument("--provenance", required=True)
    source_checkout = commands.add_parser(
        "verify-source-checkout", help="recompute a public source witness from local Git objects"
    )
    source_checkout.add_argument("--manifest", required=True)
    source_checkout.add_argument("--source-id", required=True)
    source_checkout.add_argument("--repository", required=True)
    arguments = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if arguments.command == "development":
        try:
            package = _package_bytes(
                load_development_rows(Path(arguments.manifest), Path(arguments.package))
            )
        except PackageError as error:
            parser.exit(2, f"oracle development package invalid: {error}\n")
        sys.stdout.buffer.write(package)
        return 0
    if arguments.command == "validate-provenance":
        try:
            report = validate_provenance(
                Path(arguments.manifest), require_ready=not arguments.contract_only,
            )
        except PackageError as error:
            parser.exit(2, f"oracle provenance invalid: {error}\n")
        sys.stdout.buffer.write(_canonical(report) + b"\n")
        return 0
    if arguments.command == "validate-custody":
        try:
            report = validate_private_custody(
                Path(arguments.manifest), Path(arguments.provenance),
            )
        except PackageError as error:
            parser.exit(2, f"oracle custody invalid: {error}\n")
        sys.stdout.buffer.write(_canonical(report) + b"\n")
        return 0
    if arguments.command == "verify-source-checkout":
        try:
            report = verify_public_source_checkout(
                Path(arguments.manifest), arguments.source_id, Path(arguments.repository),
            )
        except (OSError, UnicodeError, PackageError) as error:
            parser.exit(2, f"oracle source checkout invalid: {error}\n")
        sys.stdout.buffer.write(_canonical(report) + b"\n")
        return 0
    raise PackageError("unknown oracle package command")


if __name__ == "__main__":
    raise SystemExit(main())
