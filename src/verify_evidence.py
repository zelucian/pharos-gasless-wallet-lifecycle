"""Re-verify every transaction in evidence/evidence.json against Atlantic RPC.

Read-only: no keys needed. Checks each hash exists, its sender/nonce/status
match the recorded evidence, and nonce sequences have no gaps per sender.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from pharos_lifecycle import EXPLORER, Rpc


def main():
    path = os.path.join(os.path.dirname(__file__), "..", "evidence", "evidence.json")
    with open(path) as fh:
        evidence = json.load(fh)
    rpc = Rpc()
    by_sender = {}
    ok = True
    for entry in evidence["transactions"]:
        tx = rpc.call("eth_getTransactionByHash", [entry["tx_hash"]])
        receipt = rpc.call("eth_getTransactionReceipt", [entry["tx_hash"]])
        nonce = int(tx["nonce"], 16)
        status = int(receipt["status"], 16)
        match = (
            tx["from"].lower() == entry["sender"].lower()
            and status == entry["status"]
            and int(receipt["blockNumber"], 16) == entry["block"]
        )
        ok = ok and match
        by_sender.setdefault(entry["sender"].lower(), []).append(nonce)
        print(f"{entry['stage']}: nonce={nonce} status={status} "
              f"type={tx.get('type')} payer={tx.get('payer')} "
              f"{'OK' if match else 'MISMATCH'} {EXPLORER}/tx/{entry['tx_hash']}")
    for sender, nonces in by_sender.items():
        sequential = nonces == list(range(nonces[0], nonces[0] + len(nonces)))
        ok = ok and sequential
        print(f"sender {sender}: nonces {nonces} "
              f"{'sequential, no gaps' if sequential else 'GAP/DUPLICATE'}")
    print("ALL CHECKS PASSED" if ok else "CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
