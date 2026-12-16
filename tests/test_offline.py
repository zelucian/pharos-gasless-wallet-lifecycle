"""Offline tests: encoding and signing, no network, throwaway key."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import rlp
from eth_keys import keys

from pharos_lifecycle import (
    CHAIN_ID, REFERENCE_APP, WARMUP_SPONSOR, app_run_data,
    encode_payment_context, keccak256, selector, sign_sponsored,
    sponsored_fields,
)

THROWAWAY_KEY = "0x" + "11" * 32  # public test vector, never funded


def test_selectors():
    assert selector(
        "willPay((uint256,address,uint64,uint64,uint256,uint256,"
        "(address,uint256,bytes)[],bytes))") == "0x1e0cf379"
    assert selector("allowanceOf(address)") == "0xbfd2385e"


def test_payment_context_shape():
    sender = keys.PrivateKey(bytes.fromhex(THROWAWAY_KEY[2:])) \
        .public_key.to_checksum_address()
    ctx = encode_payment_context(
        sender, 0, 60_000, 2_000_000_000, 0,
        [(REFERENCE_APP, 0, app_run_data(1))])
    raw = bytes.fromhex(ctx)
    assert len(raw) % 32 == 0
    assert int.from_bytes(raw[0:32], "big") == 0x20          # tuple offset
    assert int.from_bytes(raw[32:64], "big") == CHAIN_ID     # chainId
    assert raw[64 + 12:96].hex() == sender[2:].lower()        # sender


def test_sponsored_signing_roundtrip():
    raw_hex, sender = sign_sponsored(
        THROWAWAY_KEY, 0, REFERENCE_APP, 0, app_run_data(1), WARMUP_SPONSOR)
    raw = bytes.fromhex(raw_hex[2:])
    assert raw[0] == 0x53
    fields = rlp.decode(raw[1:])
    assert len(fields) == 14  # 11 tx fields + yParity, r, s
    assert fields[9].hex() == WARMUP_SPONSOR[2:].lower()      # payer
    # Recover signer from the signature over the signing payload.
    unsigned = sponsored_fields(0, REFERENCE_APP, 0, app_run_data(1), WARMUP_SPONSOR)
    signing_hash = keccak256(bytes([0x53]) + rlp.encode(unsigned))
    v = int.from_bytes(fields[11], "big") if fields[11] else 0
    sig = keys.Signature(vrs=(v, int.from_bytes(fields[12], "big"),
                              int.from_bytes(fields[13], "big")))
    recovered = sig.recover_public_key_from_msg_hash(signing_hash) \
        .to_checksum_address()
    assert recovered == sender


if __name__ == "__main__":
    test_selectors()
    test_payment_context_shape()
    test_sponsored_signing_roundtrip()
    print("all offline tests passed")
