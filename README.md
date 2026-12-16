# Pharos Gasless Wallet Lifecycle

**Build Gasless on Pharos: Developer Challenge — Wallet Lifecycle track**
Team: **muse rodeo** · Pharos Atlantic Testnet (chainId `688689`) ·
Explorer: https://atlantic.pharosscan.xyz

A complete, reproducible lifecycle for a gasless wallet on Pharos native
sponsored transactions (type `0x53`), proven end-to-end on Atlantic with
real transactions — activation, sponsored, unsponsored, and fallback.

## The lifecycle

| Stage | What happens | Proof |
|---|---|---|
| 0. Activation | A fresh account does not exist on-chain (`eth_getProof.isExist = false`) and sponsored sends are refused with errcode `80004 INVALID_ACCOUNT_ADDRESS`. A plain 0.005 PHRS transfer from Account A activates it (`isExist = true`). | [0xa0acc5…00b](https://atlantic.pharosscan.xyz/tx/0xa0acc5eb0fdbc94d96e22117559a4ecdd123652b0a83eb4f25262e2cef9c900b) |
| 1. Nonce-0 sponsored | The new wallet's first transaction (nonce 0) calls the reference app `run(1)`, sponsored by the warmup FaucetSponsor (`willPay = true` preflight). Type `0x53`, payer = warmup sponsor, status 1. | [0xd2d347…448](https://atlantic.pharosscan.xyz/tx/0xd2d3473a48533a1fda42adef73de1ae290103f74afc948f41e3f46d5c419d448) |
| 2a. Sponsored (Account A) | Pre-activated Account A calls `run(1)` sponsored by the ChallengeSponsor. `checkPayment` preflight: **Approved**, reserve 0.0002 PHRS; budget 0.02 → 0.0198 PHRS. | [0x77bdd8…dca](https://atlantic.pharosscan.xyz/tx/0x77bdd800a6c6f080634ecd6b39aa6edfbd8442aa270e95b9604056c63722adca) |
| 2b. Sponsored control (Account B) | Account B control transaction, same sponsor. Budget 0.01 → 0.0098 PHRS. | [0x7cd423…a89](https://atlantic.pharosscan.xyz/tx/0x7cd423261fa5335db26cfd4437943f112546b61a962d2ef0a1c99c15429a1689) |
| 2c. Boundary (Account C) | Account C has no budget: `checkPayment` returns **InsufficientBudget** (remaining 0). No transaction sent. | read-only preflight in `evidence/evidence.json` |
| 3. Unsponsored | The lifecycle wallet, now funded, pays its own gas with a plain EIP-1559 `run(2)`. | [0x0ea3d3…9a7](https://atlantic.pharosscan.xyz/tx/0x0ea3d3a50c0f664802c7e2327b0e7250dab66f9428c351906fc4e639466ce9a7) |
| 4a. Declined sponsored | `checkPayment` for the lifecycle wallet = **InsufficientBudget**. Sent once to prove the on-chain outcome: included, **status 0**, sender charged 28,612 gas × 1 gwei. The receipt `payer` field still names the sponsor — it does **not** show who paid. | [0x673877…e4d3](https://atlantic.pharosscan.xyz/tx/0x67387759280ce38da131c77ca2fd9df7ef88caeeaf04a83fe0b2fbfc6203e4d3) |
| 4b. Fallback retry | Same call retried unsponsored: status 1. Production code uses the `checkPayment` preflight to skip straight here. | [0xc94391…391e](https://atlantic.pharosscan.xyz/tx/0xc94391b6cc67f8b8246f11907222d41568f2c6896ef0675dc5ef5d7f3611391e) |

Key lessons for wallet developers:

- **Activate once**: an account must exist on-chain before any sponsored
  send; otherwise the node refuses with `80004 INVALID_ACCOUNT_ADDRESS`
  before inclusion (no nonce consumed, no gas charged).
- **Preflight every sponsored send** with `checkPayment` /
  `willPay(PaymentContext)`. A declined sponsored transaction is still
  included, fails with status 0, and charges the **sender**.
- **Reserve ≠ fee**: approval reserves `gasLimit × maxFeePerGas`
  (here 100,000 × 2 gwei = 0.0002 PHRS) against the sender's budget,
  while the actual fee was 34,266 gas × 1 gwei.
- **Nonce discipline**: lifecycle wallet nonces 0→1→2→3, Account A 1→2,
  Account B 1 — strictly increasing, no gaps (verified by
  `src/verify_evidence.py`).

## Contracts / addresses (Atlantic)

| Role | Address |
|---|---|
| Warmup sponsor (FaucetSponsor) | `0x0873E89858D3B08da1B7Bd63a8846a12FfdB1356` |
| Core sponsor (TargetedSponsor) | `0x78e4F60a08118F57b63f063bAC296cC38a4adA66` |
| Challenge sponsor (Step-2 budgets) | `0xfa219F1493D5ee63cEbC266327E40F0A299D431B` |
| Reference app (`allowedTarget`, `run(uint256)`) | `0x8c8bd92385a2945b1c9dc3e6e33b4b24e09c0983` |
| Lifecycle wallet | `0xC6028F9Fd7B875De4d87926eeaBBe57Bf2B12E6e` |
| Account A | `0x38BAB77bdF1B75d2a6A61b270660c83A189Bd420` |
| Account B | `0x4aaE069e870d8731021101F34921d1771ae72487` |
| Account C | `0x556C8aC30bE8c291E4C8B306c98Cea5A9754e190` |

## How it works

Sponsored transaction (type `0x53`):

```
signing payload = 0x53 || rlp([chainId, nonce, maxPriorityFeePerGas,
    maxFeePerGas, gas, to, value, data, accessList, payer, payerData])
raw transaction = 0x53 || rlp(fields + [yParity, r, s])
```

Sponsor previews take the 8-field `PaymentContext`:

```
(uint256 chainId, address sender, uint64 nonce, uint64 gas,
 uint256 maxFeePerGas, uint256 maxPriorityFeePerGas,
 (address to, uint256 value, bytes data)[] calls, bytes payerData)
```

`src/pharos_lifecycle.py` implements the encoding, signing, preflight
(`willPay` / `checkPayment` / `remainingBudgetWei`), and the full staged
run. Private keys are read from local files only
(`~/.config/pharos-challenge/cohort_43.env`,
`~/.config/testnet-wallet/credentials.json`) and never printed or committed.
Testnet only.

## Reproduce

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python tests/test_offline.py        # encoding/signing, no network
python src/verify_evidence.py       # re-check every hash against Atlantic RPC
python src/pharos_lifecycle.py      # full run (needs a fresh lifecycle
                                    # wallet + funded A/B/C pack; see code)
```

Reviewers can verify all evidence read-only with `verify_evidence.py`
(no keys needed), and reproduce the lifecycle with fresh accounts:
activate with a plain transfer, send nonce-0 sponsored by the warmup
sponsor, then follow stages 2–4. Account B's control transaction is
stage 2b above.

## Evidence

- `evidence/evidence.json` — every stage, hash, block, status, gas,
  preflight decision, and final budgets/nonces.
- `evidence/run.log`, `evidence/verify.log` — captured run + verification.
- `video/demo.mp4` — ≤3 minute demo walkthrough of the stages and hashes.
