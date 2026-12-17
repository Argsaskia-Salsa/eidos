"""Tests for Phase 6.2: PRERS item bank (prers_service.items).

Covers subtasks 6.2.1-6.2.7: bank generation across 11 canonical dimensions,
IRT parameter bounds (a∈[0.5,2.0], b∈[-2,2], c∈[0,0.3]), JSONL persistence
with version header, accessors, and validation.
"""

import json
from pathlib import Path

import pytest
from eidos_shared.types import PRERS_DIMENSIONS, PRERDimension, TestItemType

from prers_service.items import (
    A_MAX,
    A_MIN,
    B_MAX,
    B_MIN,
    C_MAX,
    C_MIN,
    ItemBankValidationError,
    PRERSItem,
    create_prers_item_bank,
    default_item_bank_path,
    get_dimension_item_counts,
    get_item_bank,
    get_item_by_id,
    get_items_by_dimension,
    load_item_bank,
    save_item_bank,
    validate_item_bank,
)

REPO_ITEMS_JSONL = Path(__file__).resolve().parents[2] / "config" / "items.jsonl"


@pytest.fixture
def bank():
    return create_prers_item_bank()


class TestItemBankGeneration:
    """6.2.3 — 30+ items across all 11 dimensions."""

    def test_bank_has_30_plus_items(self, bank):
        assert len(bank) >= 30

    def test_all_11_dimensions_covered(self, bank):
        dims = {item.dimension.value for item in bank}
        assert dims == set(PRERS_DIMENSIONS)

    def test_min_two_items_per_dimension(self, bank):
        counts = get_dimension_item_counts_for(bank)
        for dim in PRERS_DIMENSIONS:
            assert counts[dim] >= 2, f"{dim} has only {counts[dim]} items"

    def test_unique_item_ids(self, bank):
        ids = [item.id for item in bank]
        assert len(ids) == len(set(ids))

    def test_item_fields_populated(self, bank):
        for item in bank:
            assert item.id and item.prompt
            assert isinstance(item.dimension, PRERDimension)
            assert isinstance(item.item_type, TestItemType)
            assert item.expected_response_type in {"numeric", "boolean", "categorical", "ordinal"}
            assert item.scoring_key, f"{item.id} has empty scoring_key"


class TestIRTParameterBounds:
    """6.2.3 — calibrated IRT parameters within declared bounds."""

    @pytest.mark.parametrize(
        ("attr", "lo", "hi"),
        [("a", A_MIN, A_MAX), ("b", B_MIN, B_MAX), ("c", C_MIN, C_MAX)],
    )
    def test_param_in_bounds(self, bank, attr, lo, hi):
        for item in bank:
            value = getattr(item, attr)
            assert lo <= value <= hi, f"{item.id}.{attr}={value} outside [{lo}, {hi}]"

    def test_bounds_constants_match_spec(self):
        assert (A_MIN, A_MAX) == (0.5, 2.0)
        assert (B_MIN, B_MAX) == (-2.0, 2.0)
        assert (C_MIN, C_MAX) == (0.0, 0.3)


class TestItemAccessors:
    """6.2.4 — global bank accessors."""

    def test_get_item_bank_is_cached(self):
        first = get_item_bank()
        second = get_item_bank()
        assert first is second
        assert len(first) >= 30

    def test_get_item_by_id_found(self):
        item = get_item_by_id("PRER1_01")
        assert item is not None
        assert item.dimension == PRERDimension.OBJECTNESS

    def test_get_item_by_id_missing_returns_none(self):
        assert get_item_by_id("PRER-99_missing") is None

    def test_get_items_by_dimension(self):
        items = get_items_by_dimension(PRERDimension.REFLEXIVITY)
        assert len(items) >= 2
        assert all(item.dimension == PRERDimension.REFLEXIVITY for item in items)

    def test_dimension_counts_sum_to_bank_size(self):
        counts = get_dimension_item_counts()
        assert sum(counts.values()) == len(get_item_bank())
        assert set(counts) == {PRERDimension(d) for d in PRERS_DIMENSIONS}


class TestJSONLPersistence:
    """6.2.5 — save/load roundtrip with version header."""

    def test_roundtrip_preserves_all_fields(self, bank, tmp_path):
        path = tmp_path / "items.jsonl"
        save_item_bank(bank, path)
        loaded = load_item_bank(path)
        assert len(loaded) == len(bank)
        for original, restored in zip(bank, loaded, strict=True):
            assert restored == original

    def test_version_header_is_first_line(self, bank, tmp_path):
        path = tmp_path / "items.jsonl"
        save_item_bank(bank, path)
        first = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        assert first["_version"] == 1
        assert first["n_items"] == len(bank)

    def test_load_rejects_incompatible_version(self, tmp_path):
        path = tmp_path / "items.jsonl"
        path.write_text(json.dumps({"_version": 999}) + "\n", encoding="utf-8")
        with pytest.raises(ItemBankValidationError, match="version"):
            load_item_bank(path)

    def test_load_rejects_missing_header(self, tmp_path):
        path = tmp_path / "items.jsonl"
        path.write_text("{}\n", encoding="utf-8")
        with pytest.raises(ItemBankValidationError):
            load_item_bank(path)

    def test_load_rejects_corrupt_item_line(self, bank, tmp_path):
        path = tmp_path / "items.jsonl"
        save_item_bank(bank, path)
        with path.open("a", encoding="utf-8") as f:
            f.write("{not json}\n")
        with pytest.raises(ItemBankValidationError):
            load_item_bank(path)


class TestItemValidation:
    """6.2.6 — bank validation rules."""

    def test_valid_bank_passes(self, bank):
        validate_item_bank(bank)  # must not raise

    def test_rejects_out_of_bounds_discrimination(self, bank):
        bank[0].a = A_MAX + 0.5
        with pytest.raises(ItemBankValidationError, match="discrimination"):
            validate_item_bank(bank)

    def test_rejects_out_of_bounds_difficulty(self, bank):
        bank[0].b = B_MAX + 0.1
        with pytest.raises(ItemBankValidationError, match="difficulty"):
            validate_item_bank(bank)

    def test_rejects_out_of_bounds_guessing(self, bank):
        bank[0].c = C_MAX + 0.05
        with pytest.raises(ItemBankValidationError, match="guessing"):
            validate_item_bank(bank)

    def test_rejects_empty_scoring_key(self, bank):
        bank[0].scoring_key = {}
        with pytest.raises(ItemBankValidationError, match="scoring_key"):
            validate_item_bank(bank)

    def test_rejects_duplicate_ids(self, bank):
        bank[1].id = bank[0].id
        with pytest.raises(ItemBankValidationError, match="duplicate"):
            validate_item_bank(bank)

    def test_rejects_thin_dimension_coverage(self, bank):
        dim = PRERDimension.REFLEXIVITY
        trimmed = [item for item in bank if item.dimension != dim][:2]
        trimmed.extend([item for item in bank if item.dimension == dim][:1])
        with pytest.raises(ItemBankValidationError, match="coverage"):
            validate_item_bank(trimmed)

    def test_rejects_unknown_dimension_value(self, bank):
        bank[0].dimension = "PRER-99"  # type: ignore[assignment]
        with pytest.raises(ItemBankValidationError, match="dimension"):
            validate_item_bank(bank)


class TestItemSerialization:
    """PRERSItem to_dict/from_dict fidelity."""

    def test_dict_roundtrip(self, bank):
        for item in bank[:5]:
            assert PRERSItem.from_dict(item.to_dict()) == item


class TestCommittedItemBank:
    """6.1.3 — the committed config/items.jsonl is a valid full bank."""

    def test_committed_bank_exists_and_validates(self):
        assert REPO_ITEMS_JSONL.is_file(), f"missing {REPO_ITEMS_JSONL}"
        items = load_item_bank(REPO_ITEMS_JSONL)
        validate_item_bank(items)
        assert len(items) >= 30

    def test_default_path_points_at_committed_bank(self):
        assert default_item_bank_path() == REPO_ITEMS_JSONL


def get_dimension_item_counts_for(bank):
    """Local helper: counts keyed by dimension value string."""
    counts = {}
    for item in bank:
        counts[item.dimension.value] = counts.get(item.dimension.value, 0) + 1
    return counts
