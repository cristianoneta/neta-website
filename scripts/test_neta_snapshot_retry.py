"""A transient pool inconsistency retries without publishing a partial snapshot."""
from pathlib import Path
from unittest.mock import Mock, patch

import requests
import lp_attribution as lp

import update_neta_data as indexer


def test_pool_snapshot_retry():
    with patch.object(indexer, "build", side_effect=[indexer.PoolSnapshotMismatch("height mismatch"), {"validation": {"passed": True}}]) as build, patch.object(indexer.time, "sleep") as sleep:
        assert indexer.build_with_pool_retry(Path("/tmp/unused")) == {"validation": {"passed": True}}
        assert build.call_count == 2
        sleep.assert_called_once_with(15)


def test_osmosis_supply_mismatch_retries_a_fresh_snapshot():
    with patch.object(indexer, "build", side_effect=[indexer.OsmosisSupplyMismatch("bank mismatch"), {"validation": {"passed": True}}]) as build, patch.object(indexer.time, "sleep"):
        assert indexer.build_with_pool_retry(Path("/tmp/unused"))["validation"]["passed"]
        assert build.call_count == 2


def test_pinned_bank_supply_check():
    with patch.object(indexer, "req_json", return_value=({"amount": {"denom": indexer.DENOM, "amount": "100"}}, "lcd")) as req:
        indexer.verify_osmosis_supply({"osmo1example": 100}, 42)
        try:
            indexer.verify_osmosis_supply({"osmo1example": 101}, 42)
        except indexer.OsmosisSupplyMismatch:
            pass
        else:
            raise AssertionError("bank supply mismatch must fail closed")
        assert req.call_args.kwargs["height"] == 42


def test_lp_wallet_count_merges_only_matching_20_byte_keys():
    shared=bytes(range(20))
    long=bytes(range(32))
    positions={
        indexer.b32enc("juno",shared):1,
        indexer.b32enc("osmo",shared):2,
        indexer.b32enc("juno",long):3,
        indexer.b32enc("osmo",long):4,
    }
    assert indexer.economic_lp_wallet_count(positions)==3


def test_pool_snapshot_persistent_failure():
    with patch.object(indexer, "build", side_effect=indexer.PoolSnapshotMismatch("persistent mismatch")) as build, patch.object(indexer.time, "sleep") as sleep:
        try:
            indexer.build_with_pool_retry(Path("/tmp/unused"))
        except indexer.PoolSnapshotMismatch:
            pass
        else:
            raise AssertionError("An inconsistent snapshot must never be published")
        assert build.call_count == 3
        assert sleep.call_count == 2


def test_lockup_gateway_fallback_pins_height():
    reply = Mock()
    reply.json.return_value = {"result": {"response": {"height": "42", "value": "YWJj"}}}
    with patch.object(indexer.S, "get", side_effect=[requests.HTTPError("502"), reply]) as get, \
         patch.object(lp.time, "sleep") as pause, patch.object(indexer, "kvpairs", return_value=[(b"k", b"v")]) as pairs:
        assert lp.subspace_store("lockup", bytes([2]), 42, indexer.OSMO[0]) == [(b"k", b"v")]
        assert [c.args[0] for c in get.call_args_list] == [base + "/abci_query" for base in indexer.OSMO[:2]]
        assert all(c.kwargs["params"]["height"] == "42" for c in get.call_args_list)
        pause.assert_called_once_with(1)
        pairs.assert_called_once_with(b"abc")


def test_lockup_invalid_or_unavailable_never_returns_empty():
    reply = Mock()
    reply.json.return_value = {"result": {"response": {"height": "43", "value": "YWJj"}}}
    for result, error in [(reply, indexer.PoolSnapshotMismatch), (requests.Timeout(), requests.Timeout)]:
        with patch.object(indexer.S, "get", side_effect=[result]*4) as get, patch.object(lp.time, "sleep") as pause:
            try:
                lp.subspace_store("lockup", bytes([2]), 42, indexer.OSMO[0])
            except error:
                pass
            else:
                raise AssertionError("A missing or mismatched lockup must stop publication")
            assert get.call_count == 4 and pause.call_count == 3


if __name__ == "__main__":
    test_lockup_gateway_fallback_pins_height()
    test_lockup_invalid_or_unavailable_never_returns_empty()
    test_pool_snapshot_retry()
    test_osmosis_supply_mismatch_retries_a_fresh_snapshot()
    test_pinned_bank_supply_check()
    test_lp_wallet_count_merges_only_matching_20_byte_keys()
    test_pool_snapshot_persistent_failure()
