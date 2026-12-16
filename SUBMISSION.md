# Submission — Build Gasless on Pharos (Wallet Lifecycle)

- Team: **muse rodeo**
- GitHub: https://github.com/zelucian
- Repo: https://github.com/zelucian/pharos-gasless-wallet-lifecycle
- Track: Wallet Lifecycle (activation → sponsored → unsponsored → fallback)
- Network: Pharos Atlantic Testnet, chainId 688689
- Explorer: https://atlantic.pharosscan.xyz
- Submission form: https://forms.gle/MZh3wVj4VYKg8qb36
- Campaign window (Notion page, checked 16 Dec 2026): 07/12/26–17/12/26

## Explanation

We implemented a complete gasless wallet lifecycle against Pharos native
sponsored transactions (type 0x53) and proved every stage on Atlantic:
(0) a fresh account must be activated by a plain transfer before sponsored
sends are accepted (otherwise errcode 80004 INVALID_ACCOUNT_ADDRESS);
(1) its nonce-0 transaction is sponsored by the warmup FaucetSponsor;
(2) pre-activated Accounts A and B call the reference app sponsored by the
ChallengeSponsor within their per-account budgets (checkPayment Approved,
reserve gasLimit × maxFeePerGas), while Account C's zero budget returns
InsufficientBudget at preflight; (3) the lifecycle wallet then pays its own
gas unsponsored; (4) a sponsored request the sponsor declines is included
with status 0 and charges the sender — so production wallets must preflight
with checkPayment and fall back to unsponsored, which we demonstrate
succeeding immediately after.

## Contracts

- Warmup sponsor: 0x0873E89858D3B08da1B7Bd63a8846a12FfdB1356
- Core sponsor: 0x78e4F60a08118F57b63f063bAC296cC38a4adA66
- Challenge sponsor: 0xfa219F1493D5ee63cEbC266327E40F0A299D431B
- Reference app: 0x8c8bd92385a2945b1c9dc3e6e33b4b24e09c0983

## Test accounts

- Lifecycle wallet: 0xC6028F9Fd7B875De4d87926eeaBBe57Bf2B12E6e (nonces 0–3)
- Account A: 0x38BAB77bdF1B75d2a6A61b270660c83A189Bd420 (budget 0.02 → 0.0198 PHRS)
- Account B (control): 0x4aaE069e870d8731021101F34921d1771ae72487 (budget 0.01 → 0.0098 PHRS)
- Account C (no budget): 0x556C8aC30bE8c291E4C8B306c98Cea5A9754e190

## Transaction hashes (Atlantic)

- 0 activation transfer: https://atlantic.pharosscan.xyz/tx/0xa0acc5eb0fdbc94d96e22117559a4ecdd123652b0a83eb4f25262e2cef9c900b
- 1 nonce-0 sponsored (warmup): https://atlantic.pharosscan.xyz/tx/0xd2d3473a48533a1fda42adef73de1ae290103f74afc948f41e3f46d5c419d448
- 2a sponsored Account A: https://atlantic.pharosscan.xyz/tx/0x77bdd800a6c6f080634ecd6b39aa6edfbd8442aa270e95b9604056c63722adca
- 2b sponsored Account B control: https://atlantic.pharosscan.xyz/tx/0x7cd423261fa5335db26cfd4437943f112546b61a962d2ef0a1c99c15429a1689
- 3 unsponsored self-paid: https://atlantic.pharosscan.xyz/tx/0x0ea3d3a50c0f664802c7e2327b0e7250dab66f9428c351906fc4e639466ce9a7
- 4a declined sponsored (status 0, sender pays): https://atlantic.pharosscan.xyz/tx/0x67387759280ce38da131c77ca2fd9df7ef88caeeaf04a83fe0b2fbfc6203e4d3
- 4b fallback unsponsored retry: https://atlantic.pharosscan.xyz/tx/0xc94391b6cc67f8b8246f11907222d41568f2c6896ef0675dc5ef5d7f3611391e

## Boundary evidence

- Sponsor payer of the warmup/core sponsored transaction = warmup sponsor
  0x0873E89858D3B08da1B7Bd63a8846a12FfdB1356 (stage 1 receipt payer field).
- Step-2 sponsored transactions payer = ChallengeSponsor, each within the
  sender's own budget (A 0.02→0.0198, B 0.01→0.0098, C 0 = InsufficientBudget).
- Nonces strictly increasing without gaps per sender (lifecycle 0,1,2,3;
  A 1,2; B 1) — re-verifiable read-only via `python src/verify_evidence.py`.
- Account B control transaction: stage 2b above.
- Full machine-readable evidence: `evidence/evidence.json`.

## How to test

```bash
pip install -r requirements.txt
python tests/test_offline.py     # encoding/signing vectors, no network
python src/verify_evidence.py    # re-check all hashes on Atlantic, no keys
```

Video demo: `video/demo.mp4` (in repo).
