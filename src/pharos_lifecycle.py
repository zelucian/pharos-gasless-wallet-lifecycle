"""Wallet Lifecycle on Pharos Atlantic Testnet (chainId 688689).

Implements the full lifecycle of a gasless wallet against Pharos native
sponsored transactions (type 0x53):

  1. ACTIVATION   - a fresh wallet does not exist on-chain yet and
                    sponsored sends are refused (errcode 80004
                    INVALID_ACCOUNT_ADDRESS). A plain transfer activates
                    it; its nonce-0 transaction is then sponsored by the
                    warmup (Faucet) sponsor.
  2. SPONSORED    - pre-activated challenge accounts A/B call the reference
                    app sponsored by the ChallengeSponsor (per-account
                    budget, verified read-only via checkPayment first).
  3. UNSPONSORED  - after receiving a small PHRS top-up, the same wallet
                    pays its own gas with a plain EIP-1559 transaction.
  4. FALLBACK     - a sponsored request the sponsor will decline
                    (checkPayment = InsufficientBudget) is sent once to
                    prove the on-chain outcome (included, status 0, sender
                    pays), then retried unsponsored and succeeds. The
                    preflight check is what production code should use to
                    skip straight to the fallback.

Sponsored transaction encoding (type 0x53):
  signing payload = 0x53 || rlp([chainId, nonce, maxPriorityFeePerGas,
      maxFeePerGas, gas, to, value, data, accessList, payer, payerData])
  raw transaction = 0x53 || rlp(fields + [yParity, r, s])

PaymentContext (8 fields) is ABI-encoded for the sponsor's
willPay / checkPayment previews:
  (uint256 chainId, address sender, uint64 nonce, uint64 gas,
   uint256 maxFeePerGas, uint256 maxPriorityFeePerGas,
   (address to, uint256 value, bytes data)[] calls, bytes payerData)

Private keys are read from local files only and are never printed.
Testnet only. No mainnet wallet is ever touched.
"""

import json
import os
import time

import requests
import rlp
from Crypto.Hash import keccak
from eth_account import Account
from eth_utils import to_checksum_address
from eth_keys import keys

CHAIN_ID = 688689
RPC_URL = os.environ.get("PHAROS_RPC", "https://atlantic.dplabs-internal.com")
EXPLORER = "https://atlantic.pharosscan.xyz"

WARMUP_SPONSOR = "0x0873E89858D3B08da1B7Bd63a8846a12FfdB1356"   # FaucetSponsor
CORE_SPONSOR = "0x78e4F60a08118F57b63f063bAC296cC38a4adA66"     # TargetedSponsor
CHALLENGE_SPONSOR = "0xfa219F1493D5ee63cEbC266327E40F0A299D431B"  # Step-2 budgets
REFERENCE_APP = "0x8c8bd92385a2945b1c9dc3e6e33b4b24e09c0983"    # allowedTarget()
APP_RUN_SELECTOR = "a444f5e9"  # run(uint256): >0 succeeds, 0 reverts

TX_TYPE_SPONSORED = 0x53
GAS_LIMIT = 100_000           # sponsored run() measured ~34-59k; cap 300k
MAX_FEE = 2_000_000_000       # 2 gwei (Atlantic base fee observed 1 gwei)
PRIORITY_FEE = 0

DECISIONS = [
    "Approved", "Paused", "WrongChain", "SenderMismatch", "NotSingleCall",
    "WrongTarget", "NonZeroValue", "WrongSelector", "GasLimitTooHigh",
    "InsufficientBudget",
]

_CTX = "(uint256,address,uint64,uint64,uint256,uint256,(address,uint256,bytes)[],bytes)"


def keccak256(data: bytes) -> bytes:
    return keccak.new(digest_bits=256, data=data).digest()


def selector(signature: str) -> str:
    return "0x" + keccak256(signature.encode()).hex()[:8]


class Rpc:
    def __init__(self, url=RPC_URL):
        self.url = url
        self.session = requests.Session()

    def call(self, method, params):
        resp = self.session.post(
            self.url,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            timeout=60,
        )
        body = resp.json()
        if "error" in body:
            raise RuntimeError(f"{method}: {body['error']}")
        return body["result"]

    def balance(self, address):
        return int(self.call("eth_getBalance", [address, "latest"]), 16)

    def nonce(self, address):
        return int(self.call("eth_getTransactionCount", [address, "latest"]), 16)

    def eth_call(self, to, data, sender=None):
        obj = {"to": to, "data": data}
        if sender:
            obj["from"] = sender
        return self.call("eth_call", [obj, "latest"])

    def send_raw(self, raw_hex):
        return self.call("eth_sendRawTransaction", [raw_hex])

    def receipt(self, tx_hash, timeout=180):
        deadline = time.time() + timeout
        while time.time() < deadline:
            rec = self.call("eth_getTransactionReceipt", [tx_hash])
            if rec:
                return rec
            time.sleep(3)
        raise TimeoutError(f"no receipt for {tx_hash}")


# --------------------------------------------------------------------------
# PaymentContext ABI encoding (for willPay / checkPayment previews)
# --------------------------------------------------------------------------

def _word(value: int) -> str:
    return format(value, "064x")


def _addr_word(address: str) -> str:
    return "0" * 24 + address[2:].lower()


def _bytes_tail(data: bytes) -> str:
    pad = (-len(data)) % 32
    return _word(len(data)) + (data.hex() + "00" * pad if data else "")


def encode_payment_context(sender, nonce, gas, max_fee, priority_fee, calls,
                           payer_data=b""):
    """calls: list of (to, value, data_bytes). Returns ABI tail (no selector)."""
    elems = [
        _addr_word(to) + _word(value) + _word(0x60) + _bytes_tail(data)
        for to, value, data in calls
    ]
    offsets, pos = [], 32 * len(elems)
    for elem in elems:
        offsets.append(_word(pos))
        pos += len(elem) // 2
    calls_tail = _word(len(elems)) + "".join(offsets) + "".join(elems)
    payer_tail = _bytes_tail(payer_data)
    head_len = 8 * 32
    head = (
        _word(CHAIN_ID) + _addr_word(sender) + _word(nonce) + _word(gas)
        + _word(max_fee) + _word(priority_fee)
        + _word(head_len) + _word(head_len + len(calls_tail) // 2)
    )
    return _word(0x20) + head + calls_tail + payer_tail


def app_run_data(value: int) -> bytes:
    return bytes.fromhex(APP_RUN_SELECTOR) + value.to_bytes(32, "big")


def will_pay(rpc, sponsor, sender, nonce, data):
    ctx = encode_payment_context(
        sender, nonce, GAS_LIMIT, MAX_FEE, PRIORITY_FEE,
        [(REFERENCE_APP, 0, data)],
    )
    result = rpc.eth_call(sponsor, selector(f"willPay({_CTX})") + ctx, sender)
    return int(result, 16) == 1


def check_payment(rpc, sponsor, sender, nonce, data):
    """Read-only ChallengeSponsor preview: (decision, reserve_wei, remaining_wei)."""
    ctx = encode_payment_context(
        sender, nonce, GAS_LIMIT, MAX_FEE, PRIORITY_FEE,
        [(REFERENCE_APP, 0, data)],
    )
    result = rpc.eth_call(sponsor, selector(f"checkPayment({_CTX})") + ctx, sender)
    words = [int(result[2 + i:2 + i + 64], 16)
             for i in range(0, len(result) - 2, 64)]
    decision = DECISIONS[words[0]] if words[0] < len(DECISIONS) else f"Unknown({words[0]})"
    return decision, words[1], words[2]


def remaining_budget(rpc, sponsor, account):
    result = rpc.eth_call(
        sponsor, selector("remainingBudgetWei(address)") + _addr_word(account))
    return int(result, 16)


# --------------------------------------------------------------------------
# Sponsored transaction (type 0x53) build + sign
# --------------------------------------------------------------------------

def _int_bytes(value: int) -> bytes:
    return b"" if value == 0 else value.to_bytes((value.bit_length() + 7) // 8, "big")


def sponsored_fields(nonce, to, value, data, payer):
    return [
        _int_bytes(CHAIN_ID),
        _int_bytes(nonce),
        _int_bytes(PRIORITY_FEE),
        _int_bytes(MAX_FEE),
        _int_bytes(GAS_LIMIT),
        bytes.fromhex(to[2:]),
        _int_bytes(value),
        data,
        [],  # accessList
        bytes.fromhex(payer[2:]),
        b"",  # payerData
    ]


def sign_sponsored(private_key, nonce, to, value, data, payer):
    fields = sponsored_fields(nonce, to, value, data, payer)
    signing_hash = keccak256(bytes([TX_TYPE_SPONSORED]) + rlp.encode(fields))
    pk = keys.PrivateKey(bytes.fromhex(private_key.removeprefix("0x")))
    sig = pk.sign_msg_hash(signing_hash)
    raw = bytes([TX_TYPE_SPONSORED]) + rlp.encode(
        fields + [_int_bytes(sig.v), _int_bytes(sig.r), _int_bytes(sig.s)])
    return "0x" + raw.hex(), pk.public_key.to_checksum_address()


def send_sponsored(rpc, private_key, nonce, data, payer, to=REFERENCE_APP, value=0):
    raw, sender = sign_sponsored(private_key, nonce, to, value, data, payer)
    tx_hash = rpc.send_raw(raw)
    return sender, tx_hash


def send_plain(rpc, private_key, nonce, to, value, data=b""):
    """Plain EIP-1559 transaction; sender pays its own gas."""
    account = Account.from_key(private_key)
    tx = {
        "chainId": CHAIN_ID,
        "nonce": nonce,
        "to": to_checksum_address(to),
        "value": value,
        "data": data,
        "gas": GAS_LIMIT if data else 21_000,
        "maxFeePerGas": 3_000_000_000,
        "maxPriorityFeePerGas": 1_000_000_000,
    }
    signed = account.sign_transaction(tx)
    tx_hash = rpc.send_raw("0x" + signed.raw_transaction.hex())
    return account.address, tx_hash


# --------------------------------------------------------------------------
# Key loading (files only, never printed)
# --------------------------------------------------------------------------

def load_pack(path=os.path.expanduser("~/.config/pharos-challenge/cohort_43.env")):
    env = {}
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def load_own_key(path=os.path.expanduser("~/.config/testnet-wallet/credentials.json")):
    with open(path) as fh:
        creds = json.load(fh)

    def find(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                if "private" in key.lower() and isinstance(value, str):
                    return value
                found = find(value)
                if found:
                    return found
        return None

    key = find(creds)
    if not key:
        raise RuntimeError("no private key field in testnet wallet credentials")
    return key


def record(evidence, stage, sender, tx_hash, rpc, note):
    receipt = rpc.receipt(tx_hash)
    entry = {
        "stage": stage,
        "sender": sender,
        "tx_hash": tx_hash,
        "explorer": f"{EXPLORER}/tx/{tx_hash}",
        "block": int(receipt["blockNumber"], 16),
        "status": int(receipt["status"], 16),
        "gas_used": int(receipt["gasUsed"], 16),
        "effective_gas_price_wei": int(receipt.get("effectiveGasPrice", "0x0"), 16),
        "payer_field": receipt.get("payer"),
        "note": note,
    }
    evidence["transactions"].append(entry)
    print(f"[{stage}] {tx_hash} status={entry['status']} "
          f"gasUsed={entry['gas_used']} block={entry['block']}")
    return entry


def main():
    rpc = Rpc()
    assert int(rpc.call("eth_chainId", []), 16) == CHAIN_ID
    pack = load_pack()
    own_key = load_own_key()
    own = Account.from_key(own_key).address
    addr = {name: Account.from_key(pack[f"PRIVATE_KEY_{name}"]).address
            for name in "ABC"}
    evidence = {
        "network": "Pharos Atlantic Testnet",
        "chain_id": CHAIN_ID,
        "explorer": EXPLORER,
        "sponsors": {
            "warmup_faucet": WARMUP_SPONSOR,
            "core_targeted": CORE_SPONSOR,
            "challenge": CHALLENGE_SPONSOR,
        },
        "reference_app": REFERENCE_APP,
        "accounts": {"lifecycle_wallet": own, **{f"account_{k}": v for k, v in addr.items()}},
        "preflight": {},
        "transactions": [],
    }
    print("lifecycle wallet:", own, "nonce", rpc.nonce(own),
          "balance", rpc.balance(own))
    for name in "ABC":
        print(f"account {name}:", addr[name], "nonce", rpc.nonce(addr[name]),
              "balance", rpc.balance(addr[name]),
              "challenge_budget_wei",
              remaining_budget(rpc, CHALLENGE_SPONSOR, addr[name]))

    # -- Stage 0: activation. A fresh account does not exist on-chain and
    #    sponsored sends are refused (80004); a plain transfer activates it.
    nonce = rpc.nonce(own)
    assert nonce == 0 and rpc.balance(own) == 0, "lifecycle wallet must be fresh"
    proof = rpc.call("eth_getProof", [own, [], "latest"])
    evidence["preflight"]["account_exists_before_activation"] = proof.get("isExist")
    print("account exists before activation:", proof.get("isExist"))
    sender, tx = send_plain(rpc, pack["PRIVATE_KEY_A"], rpc.nonce(addr["A"]),
                            own, 5_000_000_000_000_000)  # 0.005 PHRS
    record(evidence, "0_activation_transfer_from_account_a", sender, tx, rpc,
           "Plain transfer creates/activates the lifecycle account on-chain.")
    proof = rpc.call("eth_getProof", [own, [], "latest"])
    evidence["preflight"]["account_exists_after_activation"] = proof.get("isExist")
    print("account exists after activation:", proof.get("isExist"))

    # -- Stage 1: nonce-0 sponsored by the warmup sponsor --
    nonce = rpc.nonce(own)
    assert nonce == 0
    approved = will_pay(rpc, WARMUP_SPONSOR, own, nonce, app_run_data(1))
    evidence["preflight"]["activation_will_pay_warmup"] = approved
    print("activation willPay(warmup):", approved)
    assert approved
    sender, tx = send_sponsored(rpc, own_key, nonce, app_run_data(1), WARMUP_SPONSOR)
    record(evidence, "1_nonce0_sponsored_warmup", sender, tx, rpc,
           "Nonce-0 transaction sponsored by the warmup (Faucet) sponsor.")

    # -- Stage 2: sponsored calls under ChallengeSponsor budgets (A + B) --
    for name, stage in (("A", "2a_sponsored_challenge_account_a"),
                        ("B", "2b_sponsored_challenge_account_b_control")):
        key = pack[f"PRIVATE_KEY_{name}"]
        nonce = rpc.nonce(addr[name])
        decision, reserve, remaining = check_payment(
            rpc, CHALLENGE_SPONSOR, addr[name], nonce, app_run_data(1))
        evidence["preflight"][f"check_payment_account_{name.lower()}"] = {
            "decision": decision, "reserve_wei": reserve, "remaining_wei": remaining}
        print(f"account {name} checkPayment:", decision, reserve, remaining)
        assert decision == "Approved"
        sender, tx = send_sponsored(rpc, key, nonce, app_run_data(1), CHALLENGE_SPONSOR)
        record(evidence, stage, sender, tx, rpc,
               f"Account {name} sponsored by ChallengeSponsor within its budget.")
        evidence["preflight"][f"budget_after_account_{name.lower()}"] = \
            remaining_budget(rpc, CHALLENGE_SPONSOR, addr[name])

    # Account C has no budget: preflight must say so (boundary evidence).
    decision, reserve, remaining = check_payment(
        rpc, CHALLENGE_SPONSOR, addr["C"], rpc.nonce(addr["C"]), app_run_data(1))
    evidence["preflight"]["check_payment_account_c"] = {
        "decision": decision, "reserve_wei": reserve, "remaining_wei": remaining}
    print("account C checkPayment:", decision, reserve, remaining)

    # -- Stage 3: unsponsored (sender pays its own gas) --
    nonce = rpc.nonce(own)
    sender, tx = send_plain(rpc, own_key, nonce, REFERENCE_APP, 0, app_run_data(2))
    record(evidence, "3_unsponsored_self_paid", sender, tx, rpc,
           "Same wallet, now funded, pays its own gas (EIP-1559).")

    # -- Stage 4: fallback. Preflight says the ChallengeSponsor will decline
    #    this wallet (no budget). Send once to prove the on-chain outcome,
    #    then retry unsponsored. Production code uses checkPayment to skip
    #    straight to the retry. --
    nonce = rpc.nonce(own)
    decision, reserve, remaining = check_payment(
        rpc, CHALLENGE_SPONSOR, own, nonce, app_run_data(3))
    evidence["preflight"]["check_payment_lifecycle_wallet"] = {
        "decision": decision, "reserve_wei": reserve, "remaining_wei": remaining}
    print("lifecycle wallet checkPayment(challenge):", decision)
    balance_before = rpc.balance(own)
    sender, tx = send_sponsored(rpc, own_key, nonce, app_run_data(3), CHALLENGE_SPONSOR)
    entry = record(evidence, "4a_sponsored_declined_sender_pays", sender, tx, rpc,
                   "Declined sponsored request: included on-chain, status 0, "
                   "sender charged gas. This is why preflight matters.")
    entry["sender_balance_before_wei"] = balance_before
    entry["sender_balance_after_wei"] = rpc.balance(own)

    nonce = rpc.nonce(own)
    sender, tx = send_plain(rpc, own_key, nonce, REFERENCE_APP, 0, app_run_data(3))
    record(evidence, "4b_fallback_unsponsored_retry", sender, tx, rpc,
           "Fallback retry without sponsorship succeeds.")

    evidence["final_state"] = {
        "lifecycle_wallet_nonce": rpc.nonce(own),
        "lifecycle_wallet_balance_wei": rpc.balance(own),
        "account_a_nonce": rpc.nonce(addr["A"]),
        "account_b_nonce": rpc.nonce(addr["B"]),
        "account_c_nonce": rpc.nonce(addr["C"]),
        "account_a_budget_wei": remaining_budget(rpc, CHALLENGE_SPONSOR, addr["A"]),
        "account_b_budget_wei": remaining_budget(rpc, CHALLENGE_SPONSOR, addr["B"]),
        "account_c_budget_wei": remaining_budget(rpc, CHALLENGE_SPONSOR, addr["C"]),
    }
    out = os.path.join(os.path.dirname(__file__), "..", "evidence", "evidence.json")
    with open(out, "w") as fh:
        json.dump(evidence, fh, indent=2)
    print("evidence written to", os.path.normpath(out))
    print(json.dumps(evidence["final_state"], indent=2))


if __name__ == "__main__":
    main()
